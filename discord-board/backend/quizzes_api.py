"""Dashboard endpoints for quizzes (quizzes.py)."""
from __future__ import annotations

from flask import Blueprint, g, jsonify

import quizzes
from social_alerts_api import guild_route

quizzes_bp = Blueprint("quizzes", __name__)
BASE = "/api/guilds/<int:guild_id>/quizzes"


@quizzes_bp.errorhandler(quizzes.QuizError)
def _refused(exc):
    return jsonify(error=exc.code, message=exc.message), exc.status


@guild_route(quizzes_bp, BASE, ["GET"])
def quiz_overview(guild, body):
    return jsonify(quizzes.overview(g.db, guild))


@guild_route(quizzes_bp, BASE + "/config", ["PUT"])
def save_quiz_config(guild, body):
    return jsonify(config=quizzes.config_dict(quizzes.save_config(g.db, guild, body)))


@guild_route(quizzes_bp, BASE + "/questions", ["POST"])
def add_quiz_question(guild, body):
    return jsonify(question=quizzes.create_question(g.db, guild, g.user_id, body).to_dict()), 201


@guild_route(quizzes_bp, BASE + "/questions/approve-all", ["POST"])
def approve_quiz_questions(guild, body):
    return jsonify(approved=quizzes.approve_all(g.db, guild.id))


@guild_route(quizzes_bp, BASE + "/questions/<int:question_id>", ["PUT"])
def edit_quiz_question(guild, body, question_id):
    q = quizzes.get_question(g.db, guild.id, question_id)
    return jsonify(question=quizzes.update_question(g.db, q, body).to_dict())


@guild_route(quizzes_bp, BASE + "/questions/<int:question_id>", ["DELETE"])
def delete_quiz_question(guild, body, question_id):
    quizzes.delete_question(g.db, quizzes.get_question(g.db, guild.id, question_id))
    return jsonify(ok=True)


@guild_route(quizzes_bp, BASE + "/generate", ["POST"])
def generate_quiz_questions(guild, body):
    made = quizzes.generate(g.db, guild, body.get("count", quizzes.BATCH), user_id=g.user_id)
    return jsonify(questions=[q.to_dict() for q in made]), 201


@guild_route(quizzes_bp, BASE + "/rounds", ["POST"])
def start_quiz_round(guild, body):
    return jsonify(round=quizzes.schedule(g.db, guild, g.user_id, body).to_dict()), 201


@guild_route(quizzes_bp, BASE + "/rounds/<int:round_id>/<action>", ["POST"])
def act_on_quiz_round(guild, body, round_id, action):
    r = quizzes.get_round(g.db, guild.id, round_id)
    if action == "end":
        quizzes.end_now(g.db, guild, r)
    elif action == "cancel":
        quizzes.cancel(g.db, guild, r)
    else:
        return jsonify(error="not_found"), 404
    return jsonify(ok=True)
