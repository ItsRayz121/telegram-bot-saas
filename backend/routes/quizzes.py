"""Dashboard endpoints for quizzes (quizzes.py), for official groups and custom bots."""
from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt_identity

from .. import quizzes
from ..group_ref import dual_route
from ..middleware.rate_limit import rate_limit

quizzes_bp = Blueprint("quizzes", __name__, url_prefix="/api")


def _body():
    return request.get_json(silent=True) or {}


@quizzes_bp.errorhandler(quizzes.QuizError)
def _refused(exc):
    return jsonify({"error": exc.message, "code": exc.code}), exc.status


@dual_route(quizzes_bp, "/quizzes", ["GET"])
@rate_limit(requests_per_minute=60)
def quiz_overview(ref):
    return jsonify(quizzes.overview(ref))


@dual_route(quizzes_bp, "/quizzes/config", ["PUT"])
@rate_limit(requests_per_minute=30)
def save_quiz_config(ref):
    return jsonify({"config": quizzes.config_dict(quizzes.save_config(ref, _body()))})


@dual_route(quizzes_bp, "/quizzes/questions", ["POST"])
@rate_limit(requests_per_minute=60)
def add_quiz_question(ref):
    q = quizzes.create_question(ref, int(get_jwt_identity()), _body())
    return jsonify({"question": q.to_dict()}), 201


@dual_route(quizzes_bp, "/quizzes/questions/approve-all", ["POST"])
@rate_limit(requests_per_minute=20)
def approve_quiz_questions(ref):
    return jsonify({"approved": quizzes.approve_all(ref)})


@dual_route(quizzes_bp, "/quizzes/questions/<int:question_id>", ["PUT", "DELETE"])
@rate_limit(requests_per_minute=60)
def change_quiz_question(ref, question_id):
    q = quizzes.get_question(ref, question_id)
    if request.method == "DELETE":
        quizzes.delete_question(q)
        return jsonify({"ok": True})
    return jsonify({"question": quizzes.update_question(ref, q, _body()).to_dict()})


@dual_route(quizzes_bp, "/quizzes/generate", ["POST"])
@rate_limit(requests_per_minute=6)
def generate_quiz_questions(ref):
    made = quizzes.generate(ref, _body().get("count", quizzes.BATCH), user_id=int(get_jwt_identity()))
    return jsonify({"questions": [q.to_dict() for q in made]}), 201


@dual_route(quizzes_bp, "/quizzes/rounds", ["POST"])
@rate_limit(requests_per_minute=20)
def start_quiz_round(ref):
    r = quizzes.schedule(ref, int(get_jwt_identity()), _body())
    return jsonify({"round": r.to_dict()}), 201


@dual_route(quizzes_bp, "/quizzes/rounds/<int:round_id>/<action>", ["POST"])
@rate_limit(requests_per_minute=30)
def act_on_quiz_round(ref, round_id, action):
    r = quizzes.get_round(ref, round_id)
    if action == "end":
        quizzes.end_now(ref, r)
    elif action == "cancel":
        quizzes.cancel(ref, r)
    else:
        return jsonify({"error": "Unknown action"}), 404
    return jsonify({"ok": True})
