"""Dashboard endpoints for join-request screening (join_requests.py). The settings are
saved with the group settings; these routes report the setup and make an approval link."""
from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt_identity

from .. import appeals, cas, edit_log, join_requests
from ..group_ref import dual_route, telegram_call
from ..middleware.rate_limit import rate_limit

join_requests_bp = Blueprint("join_requests", __name__, url_prefix="/api")


@dual_route(join_requests_bp, "/join-requests/status", ["GET"])
@rate_limit(requests_per_minute=30)
def join_requests_status(ref):
    return jsonify(join_requests.status(ref))


@dual_route(join_requests_bp, "/join-requests/link", ["POST"])
@rate_limit(requests_per_minute=10)
def join_requests_link(ref):
    ok, res = telegram_call(ref.token(), "createChatInviteLink", chat_id=ref.chat_id,
                            name="Telegizer approval", creates_join_request=True)
    if not ok:
        return jsonify({"error": f"Telegram refused: {res}"}), 502
    return jsonify({"link": res["invite_link"]}), 201


@dual_route(join_requests_bp, "/cas/status", ["GET"])
@rate_limit(requests_per_minute=60)
def cas_status(ref):
    """The dashboard shows the CAS card only when this server has a CAS key."""
    return jsonify({"available": cas.available()})


@dual_route(join_requests_bp, "/edit-log", ["GET"])
@rate_limit(requests_per_minute=60)
def edited_messages(ref):
    return jsonify({"entries": edit_log.latest(ref)})


@dual_route(join_requests_bp, "/appeals", ["GET"])
@rate_limit(requests_per_minute=60)
def list_appeals(ref):
    return jsonify(appeals.overview(ref))


@dual_route(join_requests_bp, "/appeals/<int:appeal_id>", ["POST"])
@rate_limit(requests_per_minute=30)
def decide_appeal(ref, appeal_id):
    body = request.get_json(silent=True) or {}
    if body.get("decision") not in ("accept", "decline"):
        return jsonify({"error": "decision must be accept or decline"}), 400
    problem = appeals.decide(ref, appeal_id, body["decision"] == "accept", int(get_jwt_identity()),
                             str(body.get("reply") or ""))
    return (jsonify({"error": problem}), 409) if problem else jsonify({"ok": True})
