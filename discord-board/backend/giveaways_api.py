"""Dashboard endpoints for giveaways (giveaways.py)."""
from __future__ import annotations

from flask import Blueprint, g, jsonify

import giveaways
from social_alerts_api import guild_route

giveaways_bp = Blueprint("giveaways", __name__)
BASE = "/api/guilds/<int:guild_id>/giveaways"


@giveaways_bp.errorhandler(giveaways.GiveawayError)
def _refused(exc):
    return jsonify(error=exc.code, message=exc.message), exc.status


@guild_route(giveaways_bp, BASE, ["GET"])
def list_giveaways(guild, body):
    return jsonify(giveaways.overview(g.db, guild))


@guild_route(giveaways_bp, BASE, ["POST"])
def create_giveaway(guild, body):
    return jsonify(giveaway=giveaways.create(g.db, guild, g.user_id, body).to_dict()), 201


@guild_route(giveaways_bp, BASE + "/<int:giveaway_id>/<action>", ["POST"])
def act_on_giveaway(guild, body, giveaway_id, action):
    row = giveaways.get(g.db, guild.id, giveaway_id)
    warning = None
    if action == "end":
        giveaways.end_now(g.db, guild, row)
    elif action == "cancel":
        giveaways.cancel(g.db, guild, row)
    elif action == "reroll":
        warning = giveaways.reroll(g.db, guild, row, body.get("user_id"))
    else:
        return jsonify(error="not_found"), 404
    return jsonify(ok=True, warning=warning)
