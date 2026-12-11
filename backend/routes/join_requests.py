"""Dashboard endpoints for join-request screening (join_requests.py). The settings are
saved with the group settings; these routes report the setup and make an approval link."""
from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt_identity

from .. import appeals, birthdays, cas, edit_log, giveaways, join_requests, social_alerts, suggestions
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


@join_requests_bp.errorhandler(social_alerts.AlertError)
@join_requests_bp.errorhandler(giveaways.GiveawayError)
def _refused(exc):
    return jsonify({"error": exc.message, "code": exc.code}), exc.status


@dual_route(join_requests_bp, "/social-alerts", ["GET"])
@rate_limit(requests_per_minute=60)
def list_social_alerts(ref):
    return jsonify(social_alerts.overview(ref))


@dual_route(join_requests_bp, "/social-alerts", ["POST"])
@rate_limit(requests_per_minute=10)
def create_social_alert(ref):
    row = social_alerts.create(ref, int(get_jwt_identity()), request.get_json(silent=True) or {})
    return jsonify({"alert": row.to_dict()}), 201


@dual_route(join_requests_bp, "/social-alerts/<int:alert_id>", ["PUT"])
@rate_limit(requests_per_minute=30)
def update_social_alert(ref, alert_id):
    row = social_alerts.update(ref, social_alerts.get(ref, alert_id), request.get_json(silent=True) or {})
    return jsonify({"alert": row.to_dict()})


@dual_route(join_requests_bp, "/social-alerts/<int:alert_id>", ["DELETE"])
@rate_limit(requests_per_minute=30)
def delete_social_alert(ref, alert_id):
    social_alerts.delete(social_alerts.get(ref, alert_id))
    return jsonify({"ok": True})


@dual_route(join_requests_bp, "/social-alerts/<int:alert_id>/test", ["POST"])
@rate_limit(requests_per_minute=10)
def test_social_alert(ref, alert_id):
    social_alerts.send_test(ref, social_alerts.get(ref, alert_id))
    return jsonify({"ok": True})


@dual_route(join_requests_bp, "/giveaways", ["GET"])
@rate_limit(requests_per_minute=60)
def list_giveaways(ref):
    return jsonify(giveaways.overview(ref))


@dual_route(join_requests_bp, "/giveaways", ["POST"])
@rate_limit(requests_per_minute=10)
def create_giveaway(ref):
    g = giveaways.create(ref, int(get_jwt_identity()), request.get_json(silent=True) or {})
    return jsonify({"giveaway": g.to_dict()}), 201


@dual_route(join_requests_bp, "/giveaways/<int:giveaway_id>/<action>", ["POST"])
@rate_limit(requests_per_minute=30)
def act_on_giveaway(ref, giveaway_id, action):
    g = giveaways.get(ref, giveaway_id)
    warning = None
    if action == "end":
        giveaways.end_now(ref, g)
    elif action == "cancel":
        giveaways.cancel(ref, g)
    elif action == "reroll":
        warning = giveaways.reroll(ref, g, (request.get_json(silent=True) or {}).get("user_id"))
    else:
        return jsonify({"error": "Unknown action"}), 404
    return jsonify({"ok": True, "warning": warning})


@join_requests_bp.errorhandler(suggestions.SuggestionError)
def _suggestion_refused(exc):
    return jsonify({"error": exc.message}), exc.status


@dual_route(join_requests_bp, "/suggestions", ["GET"])
@rate_limit(requests_per_minute=60)
def list_suggestions(ref):
    return jsonify(suggestions.overview(ref))


@dual_route(join_requests_bp, "/suggestions", ["PUT"])
@rate_limit(requests_per_minute=30)
def save_suggestions(ref):
    return jsonify({"settings": suggestions.save_settings(ref, request.get_json(silent=True) or {})})


@dual_route(join_requests_bp, "/suggestions/<int:suggestion_id>", ["POST"])
@rate_limit(requests_per_minute=60)
def decide_suggestion(ref, suggestion_id):
    body = request.get_json(silent=True) or {}
    if body.get("decision") not in ("approve", "decline"):
        return jsonify({"error": "decision must be approve or decline"}), 400
    suggestions.decide(ref, suggestion_id, body["decision"] == "approve", str(body.get("reply") or ""))
    return jsonify({"ok": True})


@dual_route(join_requests_bp, "/birthdays", ["GET"])
@rate_limit(requests_per_minute=60)
def list_birthdays(ref):
    return jsonify(birthdays.overview(ref))


@dual_route(join_requests_bp, "/birthdays", ["PUT"])
@rate_limit(requests_per_minute=30)
def save_birthdays(ref):
    return jsonify({"settings": birthdays.save_settings(ref, request.get_json(silent=True) or {})})
