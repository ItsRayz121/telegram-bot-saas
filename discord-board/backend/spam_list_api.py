"""Dashboard endpoints for the Guildizer-wide spam list (spam_list.py), per server and for
platform admins."""
from __future__ import annotations

from flask import Blueprint, g, jsonify, request

import spam_list
from admin import admin_required, audit
from social_alerts_api import guild_route

spam_list_bp = Blueprint("spam_list", __name__)
BASE = "/api/guilds/<int:guild_id>/spam-list"


@spam_list_bp.errorhandler(spam_list.SpamListError)
def _refused(exc):
    return jsonify(error=exc.code, message=exc.message), exc.status


@guild_route(spam_list_bp, BASE, ["GET"])
def spam_list_overview(guild, body):
    return jsonify(spam_list.overview(g.db, guild, g.user_id))


@guild_route(spam_list_bp, BASE + "/settings", ["PUT"])
def save_spam_list(guild, body):
    spam_list.save_settings(g.db, guild, g.user_id, body)
    return jsonify(spam_list.overview(g.db, guild, g.user_id))


@guild_route(spam_list_bp, BASE + "/report", ["POST"])
def report_spammer(guild, body):
    note = str(body.get("note") or "").strip()
    if len(note) < 5:
        return jsonify(error="invalid", message="Say what they did, in a few words."), 400
    spam_list.report(g.db, guild, str(body.get("user_id") or "").strip(), note=note[:300])
    return jsonify(ok=True), 201          # never the entry: a report must not reveal what others said


@guild_route(spam_list_bp, BASE + "/<int:entry_id>/ban", ["POST"])
def ban_spammer_here(guild, body, entry_id):
    return jsonify(entry=spam_list.ban_here(g.db, guild, entry_id))


@guild_route(spam_list_bp, BASE + "/<int:entry_id>/vouch", ["POST"])
def vouch_member(guild, body, entry_id):
    spam_list.vouch(g.db, guild, entry_id, str(body.get("note") or "")[:300])
    return jsonify(ok=True)


# ── Platform admin ───────────────────────────────────────────────────────────

@spam_list_bp.route("/api/admin/spam-list", methods=["GET"])
@admin_required
def admin_spam_queue():
    status = request.args.get("status") or None
    if status not in (None, "suspected", "reported", "confirmed", "cleared"):
        return jsonify(error="invalid", message="Unknown status."), 400
    return jsonify(entries=spam_list.review_queue(g.db, status))


@spam_list_bp.route("/api/admin/spam-list/<int:entry_id>", methods=["POST"])
@admin_required
def admin_spam_decide(entry_id):
    body = request.get_json(silent=True) or {}
    if body.get("decision") not in ("confirm", "clear"):
        return jsonify(error="invalid", message="decision must be confirm or clear"), 400
    try:
        entry = spam_list.decide(g.db, entry_id, body["decision"] == "confirm", g.user_id, str(body.get("note") or ""))
    except spam_list.SpamListError as exc:
        return jsonify(error=exc.code, message=exc.message), exc.status
    audit(g.db, g.user_id, f"spam_list_{body['decision']}", str(entry["user_id"]), str(body.get("note") or ""))
    g.db.commit()
    return jsonify(entry=entry)
