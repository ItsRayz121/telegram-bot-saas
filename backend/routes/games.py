"""Dashboard endpoints for skill mini-games (games.py), for official groups and custom bots."""
from flask import Blueprint, jsonify, request

from .. import games
from ..group_ref import dual_route
from ..middleware.rate_limit import rate_limit

games_bp = Blueprint("games", __name__, url_prefix="/api")


def _body():
    return request.get_json(silent=True) or {}


@games_bp.errorhandler(games.GameError)
def _refused(exc):
    return jsonify({"error": exc.message, "code": exc.code}), exc.status


@dual_route(games_bp, "/games", ["GET"])
@rate_limit(requests_per_minute=60)
def games_overview(ref):
    return jsonify(games.overview(ref))


@dual_route(games_bp, "/games", ["POST"])
@rate_limit(requests_per_minute=10)
def start_game(ref):
    b = _body()
    try:
        minutes, xp = int(b.get("minutes")), int(b.get("xp", 0))
    except (TypeError, ValueError):
        raise games.GameError("Choose how long the game stays open and the XP.")
    return jsonify({"game": games.start(ref, b.get("kind"), minutes, xp, b.get("topic_id"))}), 201


@dual_route(games_bp, "/games/<int:game_id>/stop", ["POST"])
@rate_limit(requests_per_minute=30)
def stop_game(ref, game_id):
    return jsonify(games.stop(ref, game_id))


@dual_route(games_bp, "/games/words", ["PUT"])
@rate_limit(requests_per_minute=30)
def save_game_words(ref):
    return jsonify({"settings": games.save_words(ref, _body())})
