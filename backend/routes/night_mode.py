"""Dashboard endpoints for scheduled group close (night_mode.py).

Official groups:  /api/telegram-groups/<chat_id>/night-mode/...
Custom bots:      /api/bots/<bot_id>/groups/<group_id>/night-mode/...

The schedule itself is saved with the rest of the group settings
(settings["night_mode"]); these routes only handle the notice image and the
live status (closed now? last error?). Removing the image is just
clearing settings["night_mode"]["image_id"]; old uploads are pruned on upload.
"""
import io
import logging

from flask import Blueprint, Response, jsonify, request
from flask_jwt_extended import get_jwt_identity, jwt_required

from ..models import db, GroupMedia

logger = logging.getLogger(__name__)
night_mode_bp = Blueprint("night_mode", __name__, url_prefix="/api")

MAX_UPLOAD = 5 * 1024 * 1024
MAX_SIDE = 1600
KEEP_IMAGES = 3
MAX_PIXELS = 40_000_000


def _official(chat_id):
    from ..group_access import get_group_for_user
    g = get_group_for_user(int(get_jwt_identity()), chat_id)
    return (str(g.telegram_group_id), "official") if g else (None, None)


def _custom(bot_id, group_id):
    from ..group_access import get_legacy_bot_group
    bot, group = get_legacy_bot_group(int(get_jwt_identity()), bot_id, group_id)
    if not bot or not group:
        return None, None
    return str(group.telegram_group_id), f"bot:{bot.id}"


def _not_found():
    return jsonify({"error": "Not found"}), 404


def _reencode(raw):
    """JPEG, longest side <= 1600 px. Telegram re-compresses photos anyway; this
    keeps the stored copy small and strips metadata (EXIF location etc.)."""
    from PIL import Image
    img = Image.open(io.BytesIO(raw))
    # Check size from the header before decoding: a small PNG can expand to
    # gigabytes of pixels (decompression bomb) and kill the worker.
    if img.width * img.height > MAX_PIXELS:
        raise ValueError("image too large")
    img.load()
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        bg = Image.new("RGB", img.size, (255, 255, 255))
        bg.paste(img, mask=img.split()[-1])
        img = bg
    else:
        img = img.convert("RGB")
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=85, optimize=True)
    return out.getvalue(), img.width, img.height


def _upload(chat_id, bot_key):
    f = request.files.get("file")
    raw = f.read(MAX_UPLOAD + 1) if f else b""
    if not raw:
        return jsonify({"error": "Choose an image to upload."}), 400
    if len(raw) > MAX_UPLOAD:
        return jsonify({"error": "Images can be up to 5 MB."}), 413
    try:
        data, w, h = _reencode(raw)
    except Exception:
        return jsonify({"error": "That file isn't an image we can read (use JPG, PNG or WebP)."}), 400
    # Keep the newest few, not just one: the saved settings may still point at
    # the previous image until the admin presses Save.
    old = (GroupMedia.query.filter_by(chat_id=chat_id, bot_key=bot_key, purpose="night_mode")
           .order_by(GroupMedia.id.desc()).offset(KEEP_IMAGES - 1).all())
    for m in old:
        db.session.delete(m)
    m = GroupMedia(chat_id=chat_id, bot_key=bot_key, purpose="night_mode", content_type="image/jpeg",
                   data=data, byte_size=len(data), width=w, height=h, uploaded_by=int(get_jwt_identity()))
    db.session.add(m)
    db.session.commit()
    return jsonify(m.to_dict()), 201


def _serve(chat_id, bot_key, media_id):
    m = GroupMedia.query.filter_by(id=media_id, chat_id=chat_id, bot_key=bot_key).first()
    if not m:
        return _not_found()
    resp = Response(bytes(m.data), content_type=m.content_type)
    resp.headers["Cache-Control"] = "private, max-age=3600"
    return resp


def _status(chat_id, bot_key):
    from .. import night_mode
    out = night_mode.status_for(chat_id, bot_key)
    out["kill_switch"] = night_mode.kill_switch_on()
    return jsonify(out)


# ── Official groups ───────────────────────────────────────────────────────────

@night_mode_bp.route("/telegram-groups/<chat_id>/night-mode/image", methods=["POST"])
@jwt_required()
def official_upload(chat_id):
    c, k = _official(chat_id)
    return _upload(c, k) if c else _not_found()


@night_mode_bp.route("/telegram-groups/<chat_id>/night-mode/image/<int:media_id>", methods=["GET"])
@jwt_required()
def official_image(chat_id, media_id):
    c, k = _official(chat_id)
    return _serve(c, k, media_id) if c else _not_found()


@night_mode_bp.route("/telegram-groups/<chat_id>/night-mode/status", methods=["GET"])
@jwt_required()
def official_status(chat_id):
    c, k = _official(chat_id)
    return _status(c, k) if c else _not_found()


# ── Custom bots ───────────────────────────────────────────────────────────────

@night_mode_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/night-mode/image", methods=["POST"])
@jwt_required()
def custom_upload(bot_id, group_id):
    c, k = _custom(bot_id, group_id)
    return _upload(c, k) if c else _not_found()


@night_mode_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/night-mode/image/<int:media_id>", methods=["GET"])
@jwt_required()
def custom_image(bot_id, group_id, media_id):
    c, k = _custom(bot_id, group_id)
    return _serve(c, k, media_id) if c else _not_found()


@night_mode_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/night-mode/status", methods=["GET"])
@jwt_required()
def custom_status(bot_id, group_id):
    c, k = _custom(bot_id, group_id)
    return _status(c, k) if c else _not_found()
