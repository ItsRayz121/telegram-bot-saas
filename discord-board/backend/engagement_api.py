"""Dashboard endpoints for suggestions, birthdays and live counters."""
from __future__ import annotations

from flask import Blueprint, g, jsonify

import birthdays
import counters
import suggestions
from social_alerts import AlertError
from social_alerts_api import guild_route

engagement_bp = Blueprint("engagement", __name__)
BASE = "/api/guilds/<int:guild_id>"


@engagement_bp.errorhandler(AlertError)
def _refused(exc):
    return jsonify(error=exc.code, message=exc.message), exc.status


@guild_route(engagement_bp, BASE + "/suggestions", ["GET"])
def get_suggestions(guild, body):
    return jsonify(suggestions.overview(g.db, guild))


@guild_route(engagement_bp, BASE + "/suggestions", ["PUT"])
def put_suggestions(guild, body):
    return jsonify(settings=suggestions.save_settings(g.db, guild, body))


@guild_route(engagement_bp, BASE + "/suggestions/<int:suggestion_id>", ["POST"])
def decide_suggestion(guild, body, suggestion_id):
    if body.get("decision") not in ("approve", "decline"):
        return jsonify(error="bad_decision", message="Approve or decline it."), 400
    suggestions.decide(g.db, guild, suggestion_id, body["decision"] == "approve", str(body.get("reply") or ""))
    return jsonify(ok=True)


@guild_route(engagement_bp, BASE + "/birthdays", ["GET"])
def get_birthdays(guild, body):
    return jsonify(birthdays.overview(g.db, guild))


@guild_route(engagement_bp, BASE + "/birthdays", ["PUT"])
def put_birthdays(guild, body):
    return jsonify(settings=birthdays.save_settings(g.db, guild, body))


@guild_route(engagement_bp, BASE + "/counters", ["GET"])
def list_counters(guild, body):
    return jsonify(counters.overview(g.db, guild))


@guild_route(engagement_bp, BASE + "/counters", ["POST"])
def create_counter(guild, body):
    return jsonify(counter=counters.create(g.db, guild, body).to_dict()), 201


@guild_route(engagement_bp, BASE + "/counters/<int:counter_id>", ["DELETE"])
def delete_counter(guild, body, counter_id):
    counters.remove(g.db, guild, counters.get(g.db, guild.id, counter_id))
    return jsonify(ok=True)


@guild_route(engagement_bp, BASE + "/counters/<int:counter_id>/retry", ["POST"])
def retry_counter(guild, body, counter_id):
    counters.resume(g.db, guild, counters.get(g.db, guild.id, counter_id))
    return jsonify(counters.overview(g.db, guild))
