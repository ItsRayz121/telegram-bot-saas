"""Telegizer-wide spam list (spam_list.py): group dashboard routes and the platform
admin review queue. The take-part and auto-ban switches are saved with the group
settings."""
from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt_identity

from .. import spam_list
from ..group_ref import dual_route
from ..middleware.rate_limit import rate_limit
from ..models import db, SpamListEntry
from .admin import require_permission

spam_list_bp = Blueprint("spam_list", __name__, url_prefix="/api")

PAGE = 30
STATUSES = ("reported", "suspected", "confirmed", "cleared")


def _user_id(data):
    uid = str(data.get("user_id") or "").strip()
    return uid if uid.isdigit() and len(uid) <= 15 else None


def _flagged_entry(entry_id):
    return SpamListEntry.query.filter(SpamListEntry.id == entry_id,
                                      SpamListEntry.status.in_(spam_list.FLAGGED)).first()


# ── Group dashboard ──────────────────────────────────────────────────────────

@dual_route(spam_list_bp, "/spam-list", ["GET"])
@rate_limit(requests_per_minute=60)
def group_spam_list(ref):
    on = spam_list.taking_part(ref)
    return jsonify({
        "kill_switch": not spam_list.enabled(),
        "taking_part": on,
        "auto_ban": spam_list.auto_ban_on(ref),
        "is_owner": int(get_jwt_identity()) == ref.owner_id,
        "min_owners": spam_list.suspect_owners(),
        "window_days": spam_list.WINDOW_DAYS,
        "flagged": spam_list.flagged_in(ref) if on else [],
    })


@dual_route(spam_list_bp, "/spam-list/report", ["POST"])
@rate_limit(requests_per_minute=10)
def group_report_spammer(ref):
    if not spam_list.enabled():
        return jsonify({"error": "The spam list is paused right now."}), 503
    if not spam_list.taking_part(ref):
        return jsonify({"error": "This group doesn't take part in the spam list."}), 400
    data = request.get_json(silent=True) or {}
    uid = _user_id(data)
    if not uid:
        return jsonify({"error": "Enter the person's numeric Telegram ID."}), 400
    note = str(data.get("note") or "").strip()
    if len(note) < 5:
        return jsonify({"error": "Say briefly what they did, so the reviewer can check it."}), 400
    entry = spam_list.report(ref, uid, str(data.get("name") or "").strip(), note)
    return jsonify({"ok": True, "status": entry.status if entry else None}), 201


@dual_route(spam_list_bp, "/spam-list/<int:entry_id>/ban", ["POST"])
@rate_limit(requests_per_minute=20)
def group_ban_flagged(ref, entry_id):
    entry = _flagged_entry(entry_id)
    if not entry:
        return jsonify({"error": "Not on the spam list."}), 404
    ok, err = spam_list.ban_here(ref, entry)
    if not ok:
        return jsonify({"error": f"Telegram refused the ban: {err}"}), 502
    return jsonify({"ok": True})


@dual_route(spam_list_bp, "/spam-list/<int:entry_id>/vouch", ["POST"])
@rate_limit(requests_per_minute=20)
def group_vouch(ref, entry_id):
    entry = _flagged_entry(entry_id)
    if not entry or not spam_list.taking_part(ref):
        return jsonify({"error": "Not on the spam list."}), 404
    note = str((request.get_json(silent=True) or {}).get("note") or "").strip()
    spam_list.vouch(ref, entry.telegram_user_id, note)
    return jsonify({"ok": True})


# ── Platform admin review ────────────────────────────────────────────────────

@spam_list_bp.route("/admin/spam-list", methods=["GET"])
@require_permission("moderation.view")
def admin_spam_list():
    status = request.args.get("status", "queue")
    q = SpamListEntry.query
    if status == "queue":
        q = q.filter(SpamListEntry.status.in_(("reported", "suspected")))
    elif status in STATUSES:
        q = q.filter_by(status=status)
    search = (request.args.get("q") or "").strip()
    if search:
        q = q.filter(db.or_(SpamListEntry.telegram_user_id == search,
                            SpamListEntry.display_name.ilike(f"%{search}%")))
    page = max(1, request.args.get("page", 1, type=int))
    total = q.count()
    rows = q.order_by(SpamListEntry.owner_count.desc(), SpamListEntry.last_signal_at.desc()) \
        .offset((page - 1) * PAGE).limit(PAGE).all()
    counts = dict(db.session.query(SpamListEntry.status, db.func.count(SpamListEntry.id))
                  .group_by(SpamListEntry.status).all())
    return jsonify({"entries": [r.to_dict() for r in rows], "total": total, "page": page, "per_page": PAGE,
                    "counts": {s: counts.get(s, 0) for s in STATUSES},
                    "min_owners": spam_list.suspect_owners(), "kill_switch": not spam_list.enabled()})


@spam_list_bp.route("/admin/spam-list/<int:entry_id>", methods=["GET"])
@require_permission("moderation.view")
def admin_spam_entry(entry_id):
    entry = db.session.get(SpamListEntry, entry_id)
    if not entry:
        return jsonify({"error": "Not found"}), 404
    return jsonify({"entry": entry.to_dict(), "evidence": spam_list.evidence(entry)})


@spam_list_bp.route("/admin/spam-list/<int:entry_id>/<action>", methods=["POST"])
@require_permission("moderation.manage")
@rate_limit(requests_per_minute=30)
def admin_spam_decide(entry_id, action):
    if action not in ("confirm", "clear"):
        return jsonify({"error": "Unknown action"}), 400
    entry = db.session.get(SpamListEntry, entry_id)
    if not entry:
        return jsonify({"error": "Not found"}), 404
    note = str((request.get_json(silent=True) or {}).get("note") or "").strip()
    if action == "confirm" and len(note) < 5:
        return jsonify({"error": "Write a short note on why: owners' groups act on this."}), 400
    admin_id = int(get_jwt_identity())
    (spam_list.confirm if action == "confirm" else spam_list.clear)(entry, admin_id, note)
    return jsonify({"entry": entry.to_dict()})


@spam_list_bp.route("/admin/spam-list", methods=["POST"])
@require_permission("moderation.manage")
@rate_limit(requests_per_minute=20)
def admin_spam_add():
    data = request.get_json(silent=True) or {}
    uid = _user_id(data)
    if not uid:
        return jsonify({"error": "Enter the person's numeric Telegram ID."}), 400
    note = str(data.get("note") or "").strip()
    if len(note) < 5:
        return jsonify({"error": "Write a short note on why: owners' groups act on this."}), 400
    entry = spam_list.add_confirmed(uid, str(data.get("name") or "").strip(), int(get_jwt_identity()), note)
    return jsonify({"entry": entry.to_dict()}), 201
