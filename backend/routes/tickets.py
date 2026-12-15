"""Dashboard endpoints for support tickets (tickets.py), for official groups and custom bots."""
from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt_identity

from .. import tickets
from ..group_ref import dual_route
from ..middleware.rate_limit import rate_limit

tickets_bp = Blueprint("tickets", __name__, url_prefix="/api")


def _body():
    return request.get_json(silent=True) or {}


@tickets_bp.errorhandler(tickets.TicketError)
def _refused(exc):
    return jsonify({"error": exc.message, "code": exc.code}), exc.status


def _staff_name():
    from ..models import User, db
    user = db.session.get(User, int(get_jwt_identity()))
    return ((user.full_name or "").strip() or "Admin")[:120] if user else "Admin"


@dual_route(tickets_bp, "/tickets", ["GET"])
@rate_limit(requests_per_minute=60)
def tickets_overview(ref):
    return jsonify(tickets.overview(ref))


@dual_route(tickets_bp, "/tickets/settings", ["PUT"])
@rate_limit(requests_per_minute=30)
def save_ticket_settings(ref):
    tickets.save_settings(ref, _body())
    return jsonify(tickets.overview(ref))


@dual_route(tickets_bp, "/tickets/button", ["POST"])
@rate_limit(requests_per_minute=10)
def post_ticket_button(ref):
    tickets.post_button(ref, _body())
    return jsonify({"ok": True}), 201


@dual_route(tickets_bp, "/tickets/<int:ticket_id>", ["GET"])
@rate_limit(requests_per_minute=120)
def ticket_thread(ref, ticket_id):
    return jsonify(tickets.thread(ref, tickets.get_ticket(ref, ticket_id)))


@dual_route(tickets_bp, "/tickets/<int:ticket_id>/reply", ["POST"])
@rate_limit(requests_per_minute=30)
def reply_ticket(ref, ticket_id):
    t = tickets.get_ticket(ref, ticket_id)
    return jsonify(tickets.reply(ref, t, str(_body().get("text") or ""), _staff_name()))


@dual_route(tickets_bp, "/tickets/<int:ticket_id>/status", ["POST"])
@rate_limit(requests_per_minute=30)
def ticket_status(ref, ticket_id):
    t = tickets.get_ticket(ref, ticket_id)
    return jsonify({"ticket": tickets.set_status(ref, t, _body().get("status"))})
