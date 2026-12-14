"""Quizzes (quizzes.py): bank, AI writing, rounds, answers, XP, automatic quizzes, with the right bot."""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "qz.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402
import requests  # noqa: E402

import discord_api  # noqa: E402
import quizzes  # noqa: E402

OWNER, STRANGER = 6631, 6632
G, CUSTOM = 6641, 6642
Q = {"question": "What colour is the sky?", "options": ["Blue", "Green", "Red"], "correct": 0,
     "explanation": "Rayleigh scattering."}


@pytest.fixture(scope="module")
def app():
    import app as appmod
    from database import SessionLocal, init_db
    from models import CustomBot, Guild, User, UserGuild
    init_db()
    db = SessionLocal()
    db.add_all([User(id=u, username=f"u{u}") for u in (OWNER, STRANGER)])
    db.flush()
    db.add(CustomBot(id=66, owner_user_id=OWNER, application_id=66, bot_user_id=67, token_encrypted="x"))
    for gid in (G, CUSTOM):
        db.add(Guild(id=gid, name=f"S{gid}", owner_id=OWNER, bot_present=gid != CUSTOM,
                     custom_bot_id=66 if gid == CUSTOM else None))
        db.flush()
        db.add(UserGuild(user_id=OWNER, guild_id=gid, is_owner=True, can_manage=True))
    db.commit()
    db.close()
    SessionLocal.remove()
    return appmod.create_app()


@pytest.fixture(autouse=True)
def env(app, monkeypatch):
    import auth
    import social_alerts
    from config import Config
    from database import SessionLocal
    from models import (AutoResponse, KnowledgeDocument, Member, QuizAnswer, QuizConfig, QuizQuestion, QuizRound,
                        UserNotification, XpEvent)
    db = SessionLocal()
    for m in (QuizAnswer, QuizConfig, QuizQuestion, QuizRound, UserNotification, KnowledgeDocument, AutoResponse,
              XpEvent, Member):
        db.query(m).delete()
    db.commit()
    db.close()
    SessionLocal.remove()
    for name in ("QUIZZES_ENABLED", "QUIZ_AI_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    e = NS(sent=[], edits=[], deleted=[], status=None)

    def token(db, guild):
        return f"tok{guild.custom_bot_id or ''}"

    def post(cid, tok, text, components=None, **kw):
        if e.status:
            raise requests.HTTPError(response=NS(status_code=e.status))
        e.sent.append(NS(channel=cid, token=tok, text=text, components=components, **kw))
        return {"id": str(700 + len(e.sent))}
    monkeypatch.setattr(quizzes, "bot_token_for", token)
    monkeypatch.setattr(social_alerts, "bot_token_for", token)
    monkeypatch.setattr(discord_api, "post_message", post)
    monkeypatch.setattr(discord_api, "edit_message", lambda cid, mid, tok, body: e.edits.append(body))
    monkeypatch.setattr(discord_api, "delete_message", lambda cid, mid, tok: e.deleted.append(mid))
    monkeypatch.setattr(discord_api, "get_guild_channels", lambda gid, token=None: [{"id": "5", "type": 0}])

    def client(uid):
        c = app.test_client()
        c.set_cookie(Config.SESSION_COOKIE_NAME, auth._issue_session(uid))
        return c
    e.owner, e.stranger = client(OWNER), client(STRANGER)
    return e


def _url(gid=G, path=""):
    return f"/api/guilds/{gid}/quizzes{path}"


def _add(e, gid=G, **over):
    r = e.owner.post(_url(gid, "/questions"), json={**Q, **over})
    assert r.status_code == 201, r.get_json()
    return r.get_json()["question"]


def _xp(gid, uid):
    from database import SessionLocal
    from models import Member
    db = SessionLocal()
    try:
        m = db.get(Member, (gid, uid))
        return m.xp if m else 0
    finally:
        db.close()
        SessionLocal.remove()


def _row(model, key):
    from database import SessionLocal
    db = SessionLocal()
    try:
        return db.get(model, key)
    finally:
        db.close()
        SessionLocal.remove()


def _kb(gid=G, text="Our token launched on the moon. " * 20):
    from database import SessionLocal
    from models import KnowledgeDocument
    db = SessionLocal()
    db.add(KnowledgeDocument(guild_id=gid, title="Guide", content=text, enabled=True))
    db.commit()
    db.close()
    SessionLocal.remove()


def test_questions_are_checked_and_strangers_are_refused(env):
    assert env.owner.post(_url(path="/questions"), json={"question": "Q?", "options": ["a"], "correct": 0}).status_code == 400
    assert env.owner.post(_url(path="/questions"), json={"question": "Q?", "options": ["a", "a"], "correct": 0}).status_code == 400
    _add(env)
    assert env.owner.post(_url(path="/questions"), json=Q).status_code == 409
    assert env.stranger.get(_url()).status_code in (403, 404)


@pytest.mark.parametrize("gid,tok", [(G, "tok"), (CUSTOM, "tok66")])
def test_post_answer_close_gives_xp_once_with_the_right_bot(env, gid, tok):
    q = _add(env, gid)
    r = env.owner.post(_url(gid, "/rounds"), json={"question_id": q["id"], "channel_id": "5"})
    assert r.status_code == 201, r.get_json()
    rid = r.get_json()["round"]["id"]
    sent = env.sent[-1]
    assert sent.token == tok and sent.components[0]["components"][1]["custom_id"] == f"gz:qz:{rid}:1"
    assert "What colour is the sky?" in sent.embeds[0]["description"]
    assert "first" in quizzes.answer(rid, gid, 11, "ann", 0)
    assert quizzes.answer(rid, gid, 11, "ann", 1).startswith("You've already answered")
    assert quizzes.answer(rid, gid, 12, "bob", 0).startswith("Correct!")
    assert quizzes.answer(rid, gid, 13, "cy", 2).startswith("Not this time")
    assert quizzes.answer(rid, 1, 14, "dee", 0) == "This quiz doesn't exist any more."
    assert env.owner.post(_url(gid, f"/rounds/{rid}/end")).status_code == 200
    assert env.owner.post(_url(gid, f"/rounds/{rid}/end")).status_code == 409
    assert (_xp(gid, 11), _xp(gid, 12), _xp(gid, 13)) == (25, 5, 0)
    assert "Answer: **A.** Blue" in env.edits[-1]["embeds"][0]["description"]
    assert env.edits[-1]["components"] == []
    ov = env.owner.get(_url(gid)).get_json()
    assert {x["id"] for x in ov["leaders"]} == {"11", "12"}


def test_the_loop_refreshes_and_closes(env):
    from models import QuizRound
    q = _add(env)
    rid = env.owner.post(_url(path="/rounds"), json={"question_id": q["id"], "channel_id": "5", "open_minutes": 5}).get_json()["round"]["id"]
    quizzes.answer(rid, G, 21, "ann", 0)
    assert quizzes.run_due()["refreshed"] == 1
    assert quizzes.run_due(datetime.utcnow() + timedelta(minutes=6))["closed"] == 1
    assert _row(QuizRound, rid).status == "ended" and _xp(G, 21) == 25


def test_scheduled_round_gives_up_on_a_missing_channel(env):
    from models import QuizRound, UserNotification
    q = _add(env)
    later = (datetime.utcnow() + timedelta(hours=1)).isoformat() + "Z"
    rid = env.owner.post(_url(path="/rounds"), json={"question_id": q["id"], "channel_id": "5", "post_at": later}).get_json()["round"]["id"]
    assert not env.sent
    env.status = 404
    quizzes.run_due(datetime.utcnow() + timedelta(hours=2))
    assert _row(QuizRound, rid).status == "cancelled"
    from database import SessionLocal
    db = SessionLocal()
    assert db.query(UserNotification).count() == 1
    db.close()
    SessionLocal.remove()


def test_cancel_and_kill_switch(env, monkeypatch):
    q = _add(env)
    rid = env.owner.post(_url(path="/rounds"), json={"question_id": q["id"], "channel_id": "5"}).get_json()["round"]["id"]
    assert env.owner.post(_url(path=f"/rounds/{rid}/cancel")).status_code == 200
    assert "cancelled" in env.edits[-1]["embeds"][0]["description"]
    monkeypatch.setenv("QUIZZES_ENABLED", "0")
    assert env.owner.post(_url(path="/rounds"), json={"question_id": q["id"], "channel_id": "5"}).status_code == 503
    assert quizzes.run_due() == {"posted": 0, "closed": 0, "refreshed": 0, "auto": 0}


def test_automatic_quizzes_need_a_channel_and_post_on_time(env):
    from database import SessionLocal
    from models import QuizRound
    _add(env)
    assert env.owner.put(_url(path="/config"), json={"auto": True}).status_code == 400
    cfg = env.owner.put(_url(path="/config"), json={"auto": True, "channel_id": "5", "every_hours": 6}).get_json()["config"]
    assert cfg["auto"] and cfg["next_at"] and cfg["channel_id"] == "5"
    assert quizzes.run_due(datetime.utcnow() + timedelta(minutes=11))["auto"] == 1
    db = SessionLocal()
    r = db.query(QuizRound).one()
    assert r.automatic and r.status == "live"
    db.close()
    SessionLocal.remove()


def test_automatic_quizzes_stop_after_five_empty_turns(env):
    from models import QuizConfig
    env.owner.put(_url(path="/config"), json={"auto": True, "channel_id": "5", "every_hours": 1})
    now = datetime.utcnow()
    for _ in range(5):
        now += timedelta(hours=1, minutes=11)
        quizzes.run_due(now)
    c = _row(QuizConfig, G)
    assert c.auto is False and c.failures == 5 and "empty" in c.last_error


def _ai_reply(n=3):
    items = [{"question": f"Fact number {i}?", "options": ["Yes", "No"], "answer": 0, "why": "It says so.",
              "from": "Knowledge: Guide"} for i in range(n)]
    items.append({"question": "Bad", "options": ["only"], "answer": 0})
    return json.dumps({"questions": items})


def test_ai_writes_questions_for_review_with_a_daily_cap(env, monkeypatch):
    seen = {}

    def fake(guild_id, system, prompt):
        seen["prompt"] = prompt
        return _ai_reply()
    monkeypatch.setattr(quizzes, "_call_ai", fake)
    assert env.owner.post(_url(path="/generate")).status_code == 409
    _kb()
    r = env.owner.post(_url(path="/generate"))
    assert r.status_code == 201, r.get_json()
    made = r.get_json()["questions"]
    assert len(made) == 3 and all(q["status"] == "pending" for q in made)
    assert "Our token launched on the moon" in seen["prompt"]
    assert env.owner.post(_url(path="/questions/approve-all")).get_json()["approved"] == 3
    monkeypatch.setattr(quizzes, "_call_ai", lambda *a: json.dumps({"questions": [
        {"question": f"New {i}?", "options": ["a", "b"], "answer": 1} for i in range(2)]}))
    assert env.owner.post(_url(path="/generate")).status_code == 201
    assert env.owner.post(_url(path="/generate")).status_code == 502        # all duplicates now
    capped = env.owner.post(_url(path="/generate"))
    assert capped.status_code == 429 and "today" in capped.get_json()["message"]
    ov = env.owner.get(_url()).get_json()
    assert ov["material"]["file"] == 1 and ov["ai"]["left"] == 0


def test_automatic_quiz_lets_ai_fill_an_empty_bank(env, monkeypatch):
    from database import SessionLocal
    from models import QuizRound
    monkeypatch.setattr(quizzes, "_call_ai", lambda *a: _ai_reply(2))
    _kb()
    env.owner.put(_url(path="/config"), json={"auto": True, "channel_id": "5", "ai_fill": True, "review": False})
    assert quizzes.run_due(datetime.utcnow() + timedelta(minutes=11))["auto"] == 1
    db = SessionLocal()
    assert db.query(QuizRound).one().question.startswith("Fact number")
    db.close()
    SessionLocal.remove()
