"""Quizzes (quizzes.py) on both bot types: bank, AI writing, rounds, answers, XP, automatic quizzes.

Run from the repo root:  python -m pytest backend/tests/test_quizzes.py
"""
import base64
import json
import os
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-" + "j" * 40)                       # throwaway, built at runtime
os.environ.setdefault("ENCRYPTION_KEY", base64.urlsafe_b64encode(b"t" * 32).decode())
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token
from sqlalchemy.pool import StaticPool

from backend import group_ref, quizzes
from backend.models import (db, Bot, Group, KnowledgeDocument, Member, OfficialMember, QuizAnswer, QuizConfig,
                            QuizQuestion, QuizRound, TelegramGroup, User, UserNotification)
import backend.assistant.hub_models  # noqa: F401
from backend.routes.quizzes import quizzes_bp

CHAT = "-5002"
Q = {"question": "What colour is the sky?", "options": ["Blue", "Green", "Red"], "correct": 0,
     "explanation": "Rayleigh scattering."}


@pytest.fixture(params=["official", "custom"])
def env(request, monkeypatch):
    for name in ("QUIZZES_ENABLED", "QUIZ_AI_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("backend.middleware.rate_limit._get_redis", lambda: None)
    monkeypatch.setattr("backend.middleware.rate_limit._fallback_check", lambda *a: True)
    monkeypatch.setattr("backend.ai_preview.ai_enabled", lambda: True)
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                      SQLALCHEMY_ENGINE_OPTIONS={"poolclass": StaticPool, "connect_args": {"check_same_thread": False}},
                      JWT_TOKEN_LOCATION=["headers"], TESTING=True, SECRET_KEY="x")
    db.init_app(app)
    JWTManager(app)
    app.register_blueprint(quizzes_bp)
    e = NS(app=app, sent=[], edits=[], refuse=None, kind=request.param)

    def call(token, method, timeout=15, **p):
        if method == "editMessageText":
            e.edits.append(p)
            return True, True
        if method == "deleteMessage":
            return True, True
        if e.refuse:
            return False, e.refuse
        e.sent.append(p)
        return True, {"message_id": 700 + len(e.sent)}
    monkeypatch.setattr(group_ref, "telegram_call", call)
    with app.app_context():
        db.create_all()
        owner, other = (User(email=f"{n}@x.io", full_name=n, auth_provider="email") for n in "ab")
        owner.subscription_tier = "pro"
        db.session.add_all([owner, other])
        db.session.flush()
        e.owner_id = owner.id
        if request.param == "official":
            db.session.add(TelegramGroup(telegram_group_id=CHAT, title="Crypto", owner_user_id=owner.id,
                                         bot_status="active", settings={}))
            db.session.flush()
            e.url, e.bot_key = f"/api/telegram-groups/{CHAT}/quizzes", "official"
            e.doc = dict(telegram_group_id=CHAT)
        else:
            bot = Bot(user_id=owner.id, bot_username="my_bot", bot_token="x", is_active=True)
            bot.set_token("1:abc")
            db.session.add(bot)
            db.session.flush()
            g = Group(bot_id=bot.id, telegram_group_id=CHAT, group_name="Crypto", settings={})
            db.session.add(g)
            db.session.flush()
            e.url, e.bot_key = f"/api/bots/{bot.id}/groups/{g.id}/quizzes", f"bot:{bot.id}"
            e.doc = dict(group_id=g.id)
        db.session.commit()
        auth = {"Authorization": f"Bearer {create_access_token(str(owner.id))}"}
        e.stranger = {"Authorization": f"Bearer {create_access_token(str(other.id))}"}
        e.client = client = app.test_client()
        e.api = lambda method, path="", **body: getattr(client, method)(e.url + path, headers=auth, json=body or None)
        e.ref = lambda: group_ref.get(CHAT, e.bot_key)
        yield e
        db.session.remove()


def xp_of(e, user_id):
    if e.kind == "official":
        m = OfficialMember.query.filter_by(telegram_group_id=CHAT, telegram_user_id=str(user_id)).first()
    else:
        m = Member.query.filter_by(telegram_user_id=str(user_id)).first()
    return m.xp if m else 0


def add_question(e, **over):
    r = e.api("post", "/questions", **{**Q, **over})
    assert r.status_code == 201, r.get_json()
    return r.get_json()["question"]


# ── The bank ─────────────────────────────────────────────────────────────────

def test_questions_are_checked_before_they_are_saved(env):
    assert env.api("post", "/questions", question="", options=["a", "b"], correct=0).status_code == 400
    assert env.api("post", "/questions", question="Q?", options=["a"], correct=0).status_code == 400
    assert env.api("post", "/questions", question="Q?", options=["a", "A "], correct=0).status_code == 400
    assert env.api("post", "/questions", question="Q?", options=["a", "b"], correct=2).status_code == 400
    assert env.api("post", "/questions", question="Q?", options=["a", "b"], correct=True).status_code == 400
    q = add_question(env)
    assert q["status"] == "ready" and q["origin"] == "manual"
    dup = env.api("post", "/questions", **{**Q, "question": "what colour is the sky"})
    assert dup.status_code == 409


def test_edit_and_delete_a_question(env):
    q = add_question(env)
    r = env.api("put", f"/questions/{q['id']}", options=["Blue", "Grey"], correct=1)
    assert r.get_json()["question"]["options"] == ["Blue", "Grey"] and r.get_json()["question"]["correct"] == 1
    assert env.api("delete", f"/questions/{q['id']}").status_code == 200
    assert env.api("put", f"/questions/{q['id']}", correct=0).status_code == 404


def test_a_stranger_sees_nothing(env):
    assert env.client.get(env.url, headers=env.stranger).status_code == 404


# ── Rounds and answers ───────────────────────────────────────────────────────

def test_post_now_answer_and_close_gives_xp_once(env):
    q = add_question(env)
    r = env.api("post", "/rounds", question_id=q["id"])
    assert r.status_code == 201
    rnd = r.get_json()["round"]
    assert rnd["status"] == "live" and env.sent[-1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == f"qz:{rnd['id']}:0"
    assert "What colour is the sky?" in env.sent[-1]["text"]
    with env.app.app_context():
        assert "first" in quizzes.answer(rnd["id"], CHAT, 11, "@ann", 0)
        assert quizzes.answer(rnd["id"], CHAT, 11, "@ann", 1).startswith("You've already answered")
        assert quizzes.answer(rnd["id"], CHAT, 12, "Bob", 0).startswith("Correct!")
        assert quizzes.answer(rnd["id"], CHAT, 13, "Cy", 2).startswith("Not this time")
        assert quizzes.answer(rnd["id"], "-1", 14, "Dee", 0) == "This quiz doesn't exist any more."
        row = db.session.get(QuizRound, rnd["id"])
        assert (row.answer_count, row.correct_count, row.first_user_id) == (3, 2, 11)
    assert env.api("post", f"/rounds/{rnd['id']}/end").status_code == 200
    assert env.api("post", f"/rounds/{rnd['id']}/end").status_code == 409
    with env.app.app_context():
        assert (xp_of(env, 11), xp_of(env, 12), xp_of(env, 13)) == (25, 5, 0)
        assert quizzes.answer(rnd["id"], CHAT, 15, "Eve", 0) == "This quiz has closed."
        assert db.session.get(QuizQuestion, q["id"]).times_asked == 1
    reveal = env.edits[-1]
    assert "Answer: A. Blue" in reveal["text"] and "2 of 3 got it right" in reveal["text"]
    assert reveal["reply_markup"] == {"inline_keyboard": []}
    leaders = env.api("get").get_json()["leaders"]
    assert [x["id"] for x in leaders] == ["11", "12"] or [x["id"] for x in leaders] == ["12", "11"]


def test_a_round_is_closed_by_the_loop_when_time_is_up(env):
    q = add_question(env)
    rnd = env.api("post", "/rounds", question_id=q["id"], open_minutes=5).get_json()["round"]
    with env.app.app_context():
        quizzes.answer(rnd["id"], CHAT, 21, "Ann", 0)
        assert quizzes.run_due()["refreshed"] == 1
        assert "Answers: 1" in env.edits[-1]["text"]
        assert quizzes.run_due(datetime.utcnow() + timedelta(minutes=6))["closed"] == 1
        assert db.session.get(QuizRound, rnd["id"]).status == "ended"
        assert xp_of(env, 21) == 25


def test_scheduled_round_posts_later_and_gives_up_after_three_tries(env):
    q = add_question(env)
    later = (datetime.utcnow() + timedelta(hours=1)).isoformat() + "Z"
    rnd = env.api("post", "/rounds", question_id=q["id"], post_at=later).get_json()["round"]
    assert rnd["status"] == "scheduled" and not env.sent
    env.refuse = "Forbidden: bot is not a member of the supergroup chat"
    with env.app.app_context():
        assert quizzes.run_due(datetime.utcnow() + timedelta(hours=2))["posted"] == 0
        row = db.session.get(QuizRound, rnd["id"])
        assert row.status == "cancelled"
        assert UserNotification.query.count() == 1


def test_a_failed_post_now_keeps_nothing(env):
    q = add_question(env)
    env.refuse = "Bad Request: chat not found"
    assert env.api("post", "/rounds", question_id=q["id"]).status_code == 502
    with env.app.app_context():
        assert QuizRound.query.count() == 0


def test_cancel_a_live_round(env):
    q = add_question(env)
    rnd = env.api("post", "/rounds", question_id=q["id"]).get_json()["round"]
    assert env.api("post", f"/rounds/{rnd['id']}/cancel").status_code == 200
    assert "cancelled" in env.edits[-1]["text"]
    assert env.api("post", f"/rounds/{rnd['id']}/cancel").status_code == 409


def test_pending_questions_cannot_be_asked(env):
    q = add_question(env)
    env.api("put", f"/questions/{q['id']}", status="pending")
    assert env.api("post", "/rounds", question_id=q["id"]).status_code == 409


def test_kill_switch_stops_posting_and_answers(env, monkeypatch):
    q = add_question(env)
    rnd = env.api("post", "/rounds", question_id=q["id"]).get_json()["round"]
    monkeypatch.setenv("QUIZZES_ENABLED", "0")
    assert env.api("post", "/rounds", question_id=q["id"]).status_code == 503
    with env.app.app_context():
        assert quizzes.answer(rnd["id"], CHAT, 1, "A", 0).startswith("Quizzes are paused")
        assert quizzes.run_due(datetime.utcnow() + timedelta(days=1)) == {"posted": 0, "closed": 0, "refreshed": 0, "auto": 0}
    assert env.api("get").get_json()["kill_switch"] is True


# ── Automatic quizzes ────────────────────────────────────────────────────────

def test_automatic_quiz_posts_on_schedule(env):
    add_question(env)
    cfg = env.api("put", "/config", auto=True, every_hours=6, open_minutes=15, xp_first=10, xp_correct=2).get_json()["config"]
    assert cfg["auto"] and cfg["next_at"]
    with env.app.app_context():
        now = datetime.utcnow() + timedelta(minutes=11)
        assert quizzes.run_due(now)["auto"] == 1
        r = QuizRound.query.one()
        assert r.automatic and r.status == "live" and (r.xp_first, r.xp_correct, r.open_minutes) == (10, 2, 15)
        c = QuizConfig.query.one()
        assert abs((c.next_at - now) - timedelta(hours=6)) < timedelta(seconds=5)
        assert quizzes.run_due(now + timedelta(minutes=1))["auto"] == 0


def test_automatic_quizzes_stop_after_five_empty_turns(env):
    env.api("put", "/config", auto=True, every_hours=1)
    with env.app.app_context():
        now = datetime.utcnow()
        for i in range(5):
            now += timedelta(hours=1, minutes=11)
            quizzes.run_due(now)
        c = QuizConfig.query.one()
        assert c.auto is False and c.failures == 5 and "empty" in c.last_error
        assert UserNotification.query.count() == 1


def test_bad_settings_are_refused(env):
    assert env.api("put", "/config", every_hours=5).status_code == 400
    assert env.api("put", "/config", open_minutes=0).status_code == 400
    assert env.api("put", "/config", xp_first=501).status_code == 400


# ── AI writing ───────────────────────────────────────────────────────────────

def _ai_reply(n=3, bad=False):
    items = [{"question": f"Fact number {i}?", "options": ["Yes", "No", "Maybe"], "answer": 0,
              "why": "It says so.", "from": "File: guide.txt"} for i in range(n)]
    if bad:
        items += [{"question": "Broken", "options": ["Only one"], "answer": 0},
                  {"question": "Silly?", "options": ["A", "All of the above"], "answer": 1}]
    return "```json\n" + json.dumps({"questions": items}) + "\n```"


def test_ai_writes_questions_that_wait_for_review(env, monkeypatch):
    seen = {}

    def fake(resolved, system, prompt):
        seen["prompt"] = prompt
        return _ai_reply(3, bad=True)
    monkeypatch.setattr(quizzes, "_resolve_ai", lambda ref: {"provider": "openai", "api_key": "k", "source": "group"})
    monkeypatch.setattr(quizzes, "_call_ai", fake)
    assert env.api("post", "/generate").status_code == 409          # no material yet
    with env.app.app_context():
        db.session.add(KnowledgeDocument(filename="guide.txt", file_type="txt",
                                         content_text="Our token launched on the moon. " * 20, **env.doc))
        db.session.commit()
    r = env.api("post", "/generate", count=5)
    assert r.status_code == 201, r.get_json()
    made = r.get_json()["questions"]
    assert len(made) == 3 and all(q["status"] == "pending" and q["origin"] == "ai" for q in made)
    assert "Our token launched on the moon" in seen["prompt"] and "File: guide.txt" in seen["prompt"]
    again = env.api("post", "/generate")                              # same questions again: all duplicates
    assert again.status_code == 502
    assert env.api("post", "/questions/approve-all").get_json()["approved"] == 3
    ov = env.api("get").get_json()
    assert ov["material"]["file"] == 1 and ov["ai"]["left"] == 18


def test_ai_has_a_daily_cap(env, monkeypatch):
    monkeypatch.setattr(quizzes, "_resolve_ai", lambda ref: {"provider": "openai", "api_key": "k", "source": "group"})
    monkeypatch.setattr(quizzes, "_call_ai", lambda *a: _ai_reply(1))
    with env.app.app_context():
        db.session.add(KnowledgeDocument(filename="g.txt", file_type="txt", content_text="Plenty of text here. " * 20, **env.doc))
        db.session.add(QuizConfig(chat_id=CHAT, bot_key=env.bot_key, ai_day=quizzes._today(), ai_batches=20))
        db.session.commit()
    r = env.api("post", "/generate")
    assert r.status_code == 429 and "today" in r.get_json()["error"]


def test_free_plan_without_own_key_is_refused_platform_ai(env, monkeypatch):
    # the fixture's app context (and so its session) is the one the requests below use
    db.session.get(User, env.owner_id).subscription_tier = "free"
    db.session.commit()
    monkeypatch.setattr("backend.assistant.ai_key_resolver.resolve_ai_provider_for_group",
                        lambda *a, **k: {"provider": "openrouter", "api_key": "k", "source": "platform"})
    with pytest.raises(quizzes.QuizError) as exc:
        quizzes._resolve_ai(env.ref())
    assert exc.value.status == 403
    assert env.api("get").get_json()["ai"] == {"available": False, "reason": "plan", "left": 3}


def test_automatic_quiz_lets_ai_fill_an_empty_bank(env, monkeypatch):
    monkeypatch.setattr(quizzes, "_resolve_ai", lambda ref: {"provider": "openai", "api_key": "k", "source": "group"})
    monkeypatch.setattr(quizzes, "_call_ai", lambda *a: _ai_reply(2))
    with env.app.app_context():
        db.session.add(KnowledgeDocument(filename="g.txt", file_type="txt", content_text="Plenty of text here. " * 20, **env.doc))
        db.session.commit()
    env.api("put", "/config", auto=True, ai_fill=True, review=False)
    with env.app.app_context():
        assert quizzes.run_due(datetime.utcnow() + timedelta(minutes=11))["auto"] == 1
        assert QuizRound.query.one().question.startswith("Fact number")


def test_parse_drops_anything_that_fails_the_checks():
    assert quizzes.parse_questions("no json here") == []
    got = quizzes.parse_questions(_ai_reply(2, bad=True))
    assert [q["question"] for q in got] == ["Fact number 0?", "Fact number 1?"]
    assert got[0]["source"] == "File: guide.txt"
