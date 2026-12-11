"""Dashboard endpoints for the shared ban list (shared_bans.py). The on/off switch is
saved with the group settings; these routes list, add and remove people."""
from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt_identity

from .. import shared_bans
from ..group_ref import dual_route
from ..middleware.rate_limit import rate_limit
from ..models import db, SharedBan

shared_bans_bp = Blueprint("shared_bans", __name__, url_prefix="/api")

PAGE = 50


def _owner(ref):
    return int(get_jwt_identity()) == ref.owner_id


def _deny():
    return jsonify({"error": "Only the group owner can change the shared ban list."}), 403


@dual_route(shared_bans_bp, "/shared-bans", ["GET"])
@rate_limit(requests_per_minute=60)
def list_shared_bans(ref):
    owner = _owner(ref)
    groups = shared_bans.members(ref.owner_id)
    out = {"is_owner": owner, "kill_switch": not shared_bans.enabled(),
           "group_count": len(groups), "bans": [], "total": 0}
    if not owner:
        return jsonify(out)  # the list covers groups this person may not have access to
    page = max(1, request.args.get("page", 1, type=int))
    q = SharedBan.query.filter_by(owner_user_id=ref.owner_id, lifted_at=None)
    search = (request.args.get("q") or "").strip()
    if search:
        q = q.filter(db.or_(SharedBan.telegram_user_id == search,
                            SharedBan.display_name.ilike(f"%{search}%")))
    out["total"] = q.count()
    titles = {r.chat_id: r.title for r in groups}
    out["groups"] = sorted(titles.values())
    out["bans"] = [r.to_dict(titles) for r in
                   q.order_by(SharedBan.created_at.desc()).offset((page - 1) * PAGE).limit(PAGE).all()]
    return jsonify(out)


@dual_route(shared_bans_bp, "/shared-bans", ["POST"])
@rate_limit(requests_per_minute=20)
def add_shared_ban(ref):
    if not _owner(ref):
        return _deny()
    if not shared_bans.enabled():
        return jsonify({"error": "Shared bans are paused right now."}), 503
    data = request.get_json(silent=True) or {}
    uid = str(data.get("user_id") or "").strip()
    if not uid.isdigit() or len(uid) > 15:
        return jsonify({"error": "Enter the person's numeric Telegram ID."}), 400
    if not shared_bans.members(ref.owner_id):
        return jsonify({"error": "Switch on the shared ban list and save first."}), 400
    row, is_new = shared_bans.add(ref.owner_id, uid, str(data.get("name") or ""),
                                  str(data.get("reason") or "Added from the dashboard"))
    return jsonify({"ban": row.to_dict(), "already_listed": not is_new}), (201 if is_new else 200)


@dual_route(shared_bans_bp, "/shared-bans/<int:ban_id>", ["DELETE"])
@rate_limit(requests_per_minute=30)
def remove_shared_ban(ref, ban_id):
    if not _owner(ref):
        return _deny()
    row = SharedBan.query.filter_by(id=ban_id, owner_user_id=ref.owner_id, lifted_at=None).first()
    if not row:
        return jsonify({"error": "Not on the list."}), 404
    shared_bans.lift(row)
    return jsonify({"ok": True})
