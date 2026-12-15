"""Dashboard endpoints for the rewards shop (rewards.py), activity streaks (streaks.py) and night mode (night_mode.py)."""
from __future__ import annotations

from flask import Blueprint, Response, g, jsonify

import night_mode
import rewards
import streaks
from social_alerts_api import guild_route

rewards_bp = Blueprint("rewards", __name__)
BASE = "/api/guilds/<int:guild_id>/rewards"


@rewards_bp.errorhandler(rewards.RewardError)
def _refused(exc):
    return jsonify(error=exc.code, message=exc.message), exc.status


@guild_route(rewards_bp, BASE, ["GET"])
def rewards_overview(guild, body):
    return jsonify(rewards.overview(g.db, guild))


@guild_route(rewards_bp, BASE, ["POST"])
def add_reward(guild, body):
    return jsonify(reward=rewards.create_reward(g.db, guild, body).to_dict()), 201


@guild_route(rewards_bp, BASE + "/<int:reward_id>", ["PUT"])
def edit_reward(guild, body, reward_id):
    r = rewards.get_reward(g.db, guild.id, reward_id)
    return jsonify(reward=rewards.update_reward(g.db, guild, r, body).to_dict())


@guild_route(rewards_bp, BASE + "/<int:reward_id>", ["DELETE"])
def delete_reward(guild, body, reward_id):
    rewards.delete_reward(g.db, guild, rewards.get_reward(g.db, guild.id, reward_id))
    return jsonify(ok=True)


@guild_route(rewards_bp, BASE + "/shop", ["POST"])
def post_reward_shop(guild, body):
    rewards.post_shop(g.db, guild, body)
    return jsonify(ok=True), 201


@guild_route(rewards_bp, BASE + "/redemptions/<int:redemption_id>", ["POST"])
def decide_redemption(guild, body, redemption_id):
    if body.get("decision") not in ("approve", "decline"):
        return jsonify(error="invalid", message="decision must be approve or decline"), 400
    x = rewards.get_redemption(g.db, guild.id, redemption_id)
    return jsonify(ok=True, warning=rewards.decide(g.db, guild, x, body["decision"] == "approve", g.user_id))


@guild_route(rewards_bp, BASE + "/redemptions.csv", ["GET"])
def export_redemptions(guild, body):
    return Response(rewards.export_csv(g.db, guild.id), mimetype="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="reward-redemptions.csv"'})


@guild_route(rewards_bp, "/api/guilds/<int:guild_id>/streaks", ["GET"])
def streaks_overview(guild, body):
    return jsonify(streaks.overview(g.db, guild))


@guild_route(rewards_bp, "/api/guilds/<int:guild_id>/streaks", ["PUT"])
def save_streaks(guild, body):
    streaks.save_settings(g.db, guild, body)
    return jsonify(streaks.overview(g.db, guild))


@guild_route(rewards_bp, "/api/guilds/<int:guild_id>/night-mode", ["GET"])
def night_mode_overview(guild, body):
    return jsonify(night_mode.overview(g.db, guild))


@guild_route(rewards_bp, "/api/guilds/<int:guild_id>/night-mode", ["PUT"])
def save_night_mode(guild, body):
    night_mode.save_settings(g.db, guild, body)
    return jsonify(night_mode.overview(g.db, guild))
