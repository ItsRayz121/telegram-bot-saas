"""Dashboard endpoints for the rewards shop (rewards.py) and activity streaks (streaks.py),
for official groups and custom bots."""
from flask import Blueprint, Response, jsonify, request
from flask_jwt_extended import get_jwt_identity

from .. import rewards, streaks
from ..group_ref import dual_route
from ..middleware.rate_limit import rate_limit

rewards_bp = Blueprint("rewards", __name__, url_prefix="/api")


def _body():
    return request.get_json(silent=True) or {}


@rewards_bp.errorhandler(rewards.RewardError)
@rewards_bp.errorhandler(streaks.StreakError)
def _refused(exc):
    return jsonify({"error": exc.message, "code": exc.code}), exc.status


@dual_route(rewards_bp, "/rewards", ["GET"])
@rate_limit(requests_per_minute=60)
def rewards_overview(ref):
    return jsonify(rewards.overview(ref))


@dual_route(rewards_bp, "/rewards", ["POST"])
@rate_limit(requests_per_minute=30)
def add_reward(ref):
    return jsonify({"reward": rewards.create_reward(ref, _body()).to_dict()}), 201


@dual_route(rewards_bp, "/rewards/<int:reward_id>", ["PUT", "DELETE"])
@rate_limit(requests_per_minute=30)
def change_reward(ref, reward_id):
    r = rewards.get_reward(ref, reward_id)
    if request.method == "DELETE":
        rewards.delete_reward(ref, r)
        return jsonify({"ok": True})
    return jsonify({"reward": rewards.update_reward(ref, r, _body()).to_dict()})


@dual_route(rewards_bp, "/rewards/shop", ["POST"])
@rate_limit(requests_per_minute=10)
def post_reward_shop(ref):
    rewards.post_shop(ref, _body())
    return jsonify({"ok": True}), 201


@dual_route(rewards_bp, "/rewards/redemptions/<int:redemption_id>", ["POST"])
@rate_limit(requests_per_minute=60)
def decide_redemption(ref, redemption_id):
    body = _body()
    if body.get("decision") not in ("approve", "decline"):
        return jsonify({"error": "decision must be approve or decline"}), 400
    x = rewards.get_redemption(ref, redemption_id)
    warning = rewards.decide(ref, x, body["decision"] == "approve", int(get_jwt_identity()))
    return jsonify({"ok": True, "warning": warning})


@dual_route(rewards_bp, "/rewards/redemptions.csv", ["GET"])
@rate_limit(requests_per_minute=10)
def export_redemptions(ref):
    return Response(rewards.export_csv(ref), mimetype="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="reward-redemptions.csv"'})


# ── Activity streaks (streaks.py) ───────────────────────────────────────────

@dual_route(rewards_bp, "/streaks", ["GET"])
@rate_limit(requests_per_minute=60)
def streaks_overview(ref):
    return jsonify(streaks.overview(ref))


@dual_route(rewards_bp, "/streaks", ["PUT"])
@rate_limit(requests_per_minute=30)
def save_streaks(ref):
    streaks.save_settings(ref, _body())
    return jsonify(streaks.overview(ref))
