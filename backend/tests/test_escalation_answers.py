"""Answering escalations: from the dashboard, and by an admin replying in the group.

Run from the repo root:  python -m pytest backend/tests/test_escalation_answers.py
"""
import asyncio
import os
from types import SimpleNamespace

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token

from backend.models import db, User, TelegramGroup, EscalationEvent, AutoResponse
import backend.assistant.hub_models  # noqa: F401
from backend.routes.settings import settings_bp
from backend.bot_features import escalation as esc


@pytest.fixture()
def env():
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                      JWT_TOKEN_LOCATION=["headers"], TESTING=True, SECRET_KEY="x",
                      SQLALCHEMY_ENGINE_OPTIONS={"connect_args": {"check_same_thread": False}})
    db.init_app(app)
    JWTManager(app)
    app.register_blueprint(settings_bp)
    with app.app_context():
        db.create_all()
        owner = User(email="o@x.io", full_name="Owner", auth_provider="email")
        db.session.add(owner)
        db.session.flush()
        db.session.add(TelegramGroup(telegram_group_id="-100A", title="A", owner_user_id=owner.id,
                                     bot_status="active", settings={"escalation": {"auto_learn": True}}))
        q1 = EscalationEvent(telegram_group_id="-100A", bot_id=None, issue_type="ai_kb", user_username="ann",
                             original_content="When is the token launch?", status="pending",
                             context_data={"message_id": 501, "thread_id": 9})
        q2 = EscalationEvent(telegram_group_id="-100A", bot_id=None, issue_type="ai_kb",
                             original_content="Where is the roadmap?", status="pending",
                             context_data={"message_id": 600, "ack_message_id": 601})
        done = EscalationEvent(telegram_group_id="-100A", bot_id=None, issue_type="ai_kb",
                               original_content="old", status="resolved", learned=True)
        db.session.add_all([q1, q2, done])
        db.session.commit()
        hdr = {"Authorization": "Bearer " + create_access_token(identity=str(owner.id))}
        ids = dict(q1=q1.id, q2=q2.id, done=done.id)
    return app.test_client(), hdr, ids, app


def test_list_has_counts_and_status_filter(env):
    client, hdr, ids, _ = env
    d = client.get("/api/telegram-groups/-100A/escalations?status=pending", headers=hdr).get_json()
    assert d["counts"] == {"pending": 2, "resolved": 1, "ignored": 0, "learned": 1}
    assert sorted(e["id"] for e in d["escalations"]) == sorted([ids["q1"], ids["q2"]])
    d = client.get("/api/telegram-groups/-100A/escalations?status=learned", headers=hdr).get_json()
    assert [e["id"] for e in d["escalations"]] == [ids["done"]]


def test_dashboard_answer_resolves_learns_and_posts(env, monkeypatch):
    client, hdr, ids, app = env
    sent = {}
    monkeypatch.setattr("backend.group_invite_flow.bot_for_chat",
                        lambda chat, owner: SimpleNamespace(token="T", official=True))

    class _Resp:
        ok = True
        text = ""

        def json(self):
            return {"ok": True}

    def _post(url, json=None, timeout=None):
        sent.update(url=url, payload=json)
        return _Resp()
    monkeypatch.setattr("requests.post", _post)
    r = client.patch(f"/api/telegram-groups/-100A/escalations/{ids['q1']}", headers=hdr,
                     json={"answer": "  Launch is on Friday.  ", "post_to_group": True})
    d = r.get_json()
    assert r.status_code == 200 and d["status"] == "resolved" and d["learned"] and d["learned_now"] and d["posted"]
    assert d["admin_answer"] == "Launch is on Friday." and d["context_data"]["answered_via"] == "dashboard"
    assert sent["payload"]["reply_parameters"]["message_id"] == 501 and sent["payload"]["message_thread_id"] == 9
    assert sent["payload"]["text"].startswith("@ann ")
    with app.app_context():
        ar = AutoResponse.query.filter_by(telegram_group_id="-100A").one()
        assert ar.trigger_text == "When is the token launch?" and ar.response_text == "Launch is on Friday."


def test_dashboard_answer_can_skip_learning(env):
    client, hdr, ids, app = env
    d = client.patch(f"/api/telegram-groups/-100A/escalations/{ids['q2']}", headers=hdr,
                     json={"answer": "On the website", "learn": False}).get_json()
    assert d["status"] == "resolved" and not d["learned"] and not d["posted"]
    with app.app_context():
        assert AutoResponse.query.count() == 0


def _msg(reply_to_id, text="It launches Friday", is_bot=False):
    return SimpleNamespace(reply_to_message=SimpleNamespace(message_id=reply_to_id), text=text,
                           from_user=SimpleNamespace(id=77, is_bot=is_bot))


async def _yes():
    return True


async def _no():
    return False


def test_admin_group_reply_to_question_or_ack_resolves_and_learns(env):
    _, _, ids, app = env
    run = asyncio.run
    assert run(esc.maybe_learn_from_group_reply(_msg(501), app, _yes, telegram_group_id="-100A"))
    assert run(esc.maybe_learn_from_group_reply(_msg(601, "See the docs"), app, _yes, telegram_group_id="-100A"))
    with app.app_context():
        q1, q2 = db.session.get(EscalationEvent, ids["q1"]), db.session.get(EscalationEvent, ids["q2"])
        assert q1.status == q2.status == "resolved" and q1.learned and q2.learned
        assert q1.context_data["answered_via"] == "group_reply" and q1.resolved_admin_telegram_id == "77"
        assert AutoResponse.query.count() == 2


def test_group_reply_ignored_for_non_admins_unrelated_messages_and_kill_switch(env, monkeypatch):
    _, _, ids, app = env
    run = asyncio.run
    assert not run(esc.maybe_learn_from_group_reply(_msg(501), app, _no, telegram_group_id="-100A"))
    assert not run(esc.maybe_learn_from_group_reply(_msg(999), app, _yes, telegram_group_id="-100A"))
    assert not run(esc.maybe_learn_from_group_reply(_msg(501, "/ban"), app, _yes, telegram_group_id="-100A"))
    assert not run(esc.maybe_learn_from_group_reply(_msg(501), app, _yes, telegram_group_id="-100OTHER"))
    monkeypatch.setenv("ESCALATION_GROUP_REPLY_LEARN", "0")
    assert not run(esc.maybe_learn_from_group_reply(_msg(501), app, _yes, telegram_group_id="-100A"))
    with app.app_context():
        assert db.session.get(EscalationEvent, ids["q1"]).status == "pending"
