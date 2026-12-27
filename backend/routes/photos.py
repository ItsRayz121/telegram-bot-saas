"""GET /api/photos: a batch of Telegram pictures for the dashboard (photos.py)."""
from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt_identity, jwt_required

from .. import photos
from ..middleware.rate_limit import rate_limit

photos_bp = Blueprint("photos", __name__)


@photos_bp.route("/photos", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=90)
def get_photos():
    keys = list(dict.fromkeys(k for k in request.args.get("keys", "").split(",") if 0 < len(k) <= 80))[:photos.KEYS_MAX]
    if not keys or not photos.enabled():
        return jsonify({"photos": {}, "pending": []})
    user_id, scope = int(get_jwt_identity()), request.args.get("scope")
    allowed = keys
    if (scope or "").startswith("campaign:"):          # a participant's page, not a group they manage
        ref, allowed = photos.campaign_scope(user_id, scope, keys)
    else:
        ref = photos.scope_ref(user_id, scope)
    jobs = photos.resolve(user_id, allowed, scope, ref)
    ready, pending, failed = photos.fetch(jobs)
    # Keys the user may not see look the same as "no picture".
    out = {"photos": {k: ready.get(k) for k in keys if k not in pending}, "pending": pending}
    if "bot" in allowed:
        out["bot_name"] = photos.custom_bot_name(ref)
    res = jsonify(out)
    # The browser keeps a finished batch for hours, so reopening a page costs nothing. A failed
    # picture is not kept: the next visit asks again.
    res.headers["Cache-Control"] = "no-store" if pending or failed or len(allowed) < len(keys) else "private, max-age=21600"
    res.headers["Vary"] = "Cookie, Authorization"   # two accounts in one browser never share it
    return res
