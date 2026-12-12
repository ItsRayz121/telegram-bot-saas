"""Social alerts (social_alerts.py) on both bot types: dashboard, plan limit, posting, failures.

Run from the repo root:  python -m pytest backend/tests/test_social_alerts.py
"""
import os
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token
from sqlalchemy.pool import StaticPool

from backend import group_ref, social_alerts
from backend import social_feeds as feeds
from backend.models import db, Bot, Group, SocialAlert, TelegramGroup, User, UserNotification
import backend.assistant.hub_models  # noqa: F401
from backend.routes.join_requests import join_requests_bp

CHAT = "-5001"
NOW = datetime.utcnow() + timedelta(minutes=30)


@pytest.fixture(params=["official", "custom"])
def env(request, monkeypatch):
    monkeypatch.delenv("SOCIAL_ALERTS_ENABLED", raising=False)
    monkeypatch.setattr("backend.middleware.rate_limit._get_redis", lambda: None)
    monkeypatch.setattr("backend.middleware.rate_limit._fallback_check", lambda *a: True)
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                      SQLALCHEMY_ENGINE_OPTIONS={"poolclass": StaticPool, "connect_args": {"check_same_thread": False}},
                      JWT_TOKEN_LOCATION=["headers"], TESTING=True, SECRET_KEY="x")
    db.init_app(app)
    JWTManager(app)
    app.register_blueprint(join_requests_bp)
    e = NS(sent=[], refuse=None, posts=[], reads=0)

    def call(token, method, timeout=15, **p):
        if e.refuse:
            return False, e.refuse
        e.sent.append(p)
        return True, {}

    def fetch(kind, key, x=""):
        e.reads += 1
        if isinstance(e.posts, Exception):
            raise e.posts
        return list(e.posts)
    monkeypatch.setattr(group_ref, "telegram_call", call)
    monkeypatch.setattr(feeds, "fetch", fetch)
    monkeypatch.setattr(feeds, "resolve", lambda kind, text, x="": (text.lower(), text))
    with app.app_context():
        db.create_all()
        owner, other = (User(email=f"{n}@x.io", full_name=n, auth_provider="email") for n in "ab")
        db.session.add_all([owner, other])
        db.session.flush()
        if request.param == "official":
            db.session.add(TelegramGroup(telegram_group_id=CHAT, title="Crypto", owner_user_id=owner.id, bot_status="active", settings={}))
            e.url = f"/api/telegram-groups/{CHAT}/social-alerts"
        else:
            bot = Bot(user_id=owner.id, bot_username="my_bot", bot_token="x", is_active=True)
            bot.set_token("1:abc")
            db.session.add(bot)
            db.session.flush()
            g = Group(bot_id=bot.id, telegram_group_id=CHAT, group_name="Crypto", settings={})
            db.session.add(g)
            db.session.flush()
            e.url = f"/api/bots/{bot.id}/groups/{g.id}/social-alerts"
        db.session.commit()
        e.owner = owner
        auth = {"Authorization": f"Bearer {create_access_token(str(owner.id))}"}
        e.stranger = {"Authorization": f"Bearer {create_access_token(str(other.id))}"}
        client = app.test_client()
        e.client = client
        e.api = lambda method, path="", **body: getattr(client, method)(e.url + path, headers=auth, json=body or None)
        yield e
        db.session.remove()


def _post(i, hours=1):
    return feeds.Post(str(i), f"t{i}", f"https://e.example/{i}", NOW - timedelta(hours=hours))


def _add(e, source="Blog", **kw):
    r = e.api("post", kind="rss", source=source, **kw)
    assert r.status_code == 201, r.get_json()
    return r.get_json()["alert"]["id"]


def test_posts_only_what_is_new(env):
    aid = _add(env, topic_id="12", template="{name}: {title} {link}")
    env.posts = [_post(1)]
    assert social_alerts.run_due(NOW) == {"checked": 1, "sent": 0}          # the starting point
    env.posts = [_post(3), _post(2), _post(1)]
    assert social_alerts.run_due(NOW)["checked"] == 0                       # not due again yet
    later = NOW + timedelta(minutes=16)
    assert social_alerts.run_due(later) == {"checked": 1, "sent": 2}
    assert [m["text"] for m in env.sent] == ["Blog: t2 https://e.example/2", "Blog: t3 https://e.example/3"]
    assert env.sent[0]["chat_id"] == CHAT and env.sent[0]["message_thread_id"] == 12
    assert social_alerts.run_due(later + timedelta(minutes=16))["sent"] == 0
    assert db.session.get(SocialAlert, aid).last_posted_at == later


def test_plan_limit_on_create_and_resume(env):
    first = _add(env)
    r = env.api("post", kind="rss", source="Other")
    assert r.status_code == 403 and "1 active alert " in r.get_json()["error"]
    assert env.api("put", f"/{first}", active=False).status_code == 200
    _add(env, "Other")
    assert env.api("put", f"/{first}", active=True).status_code == 403
    env.owner.subscription_tier = "pro"
    db.session.commit()
    d = env.api("get").get_json()
    if d["limit"] == 10:                                                    # an active paid plan
        assert env.api("put", f"/{first}", active=True).status_code == 200
        assert env.api("post", kind="rss", source="Blog").status_code == 409
    assert len(d["alerts"]) == 2


def test_resume_starts_from_now(env):
    aid = _add(env)
    env.posts = [_post(1)]
    social_alerts.run_due(NOW)
    env.api("put", f"/{aid}", active=False)
    env.posts = [_post(2), _post(1)]
    assert social_alerts.run_due(NOW + timedelta(hours=1))["checked"] == 0
    env.api("put", f"/{aid}", active=True)
    assert social_alerts.run_due(NOW + timedelta(hours=2)) == {"checked": 1, "sent": 0}


def test_five_failures_then_one_notice(env):
    aid = _add(env)
    env.posts = feeds.FeedError("That website couldn't be found.")
    now = NOW
    for n in range(1, 6):
        assert social_alerts.run_due(now)["checked"] == 1
        row = db.session.get(SocialAlert, aid)
        assert (row.failures, row.active) == (n, n < 5)
        now = row.next_check_at + timedelta(seconds=1)
    assert social_alerts.run_due(now + timedelta(days=9))["checked"] == 0
    assert UserNotification.query.count() == 1
    assert env.api("get").get_json()["alerts"][0]["last_error"].startswith("That website")


def test_a_good_check_clears_old_failures(env):
    aid = _add(env)
    env.posts = feeds.FeedError("down")
    social_alerts.run_due(NOW)
    env.posts = []
    social_alerts.run_due(NOW + timedelta(minutes=16))
    row = db.session.get(SocialAlert, aid)
    assert row.failures == 0 and row.last_error is None


def test_refused_post_is_tried_again_or_stops(env):
    aid = _add(env)
    social_alerts.run_due(NOW)
    env.posts = [_post(1)]
    env.refuse = "Internal Server Error"
    t = NOW + timedelta(minutes=16)
    assert social_alerts.run_due(t)["sent"] == 0
    env.refuse = None
    assert social_alerts.run_due(t + timedelta(minutes=16))["sent"] == 1    # not lost
    env.posts, env.refuse = [_post(2)], "Forbidden: bot was kicked from the supergroup chat"
    social_alerts.run_due(t + timedelta(hours=3))
    row = db.session.get(SocialAlert, aid)
    assert not row.active and "no longer in this group" in row.last_error


def test_x_alerts_use_the_owners_key_else_the_platforms(env, monkeypatch):
    seen = []
    monkeypatch.setattr(feeds, "resolve", lambda kind, text, x="": seen.append(x) or (f"me{len(seen)}", "@me"))
    monkeypatch.setattr("backend.twitter_verify._platform_key", lambda: "PLATFORM")
    env.api("post", kind="x", source="@me")
    assert seen == ["PLATFORM"] and env.api("get").get_json()["has_x_key"] is True
    monkeypatch.setattr("backend.twitter_verify._owner_key", lambda owner: "OWN")
    assert social_alerts.x_key(1) == "OWN"
    monkeypatch.setattr("backend.twitter_verify._owner_key", lambda owner: "")
    monkeypatch.setattr("backend.twitter_verify._platform_key", lambda: "")
    assert env.api("get").get_json()["has_x_key"] is False


def test_kill_switch_and_access(env, monkeypatch):
    _add(env)
    assert env.client.get(env.url, headers=env.stranger).status_code == 404
    monkeypatch.setenv("SOCIAL_ALERTS_ENABLED", "0")
    assert social_alerts.run_due(NOW)["checked"] == 0 and env.reads == 0
    assert env.api("get").get_json()["kill_switch"] is True


def test_test_message_edit_and_delete(env):
    aid = _add(env)
    assert env.api("post", f"/{aid}/test").status_code == 200 and "Blog" in env.sent[0]["text"]
    env.refuse = "Bad Request: not enough rights to send text messages to the chat"
    assert env.api("post", f"/{aid}/test").status_code == 502
    assert env.api("put", f"/{aid}", template="x" * 900).get_json()["alert"]["template"] == "x" * 500
    assert env.api("put", f"/{aid}", topic_id="abc").status_code == 400
    assert env.api("delete", f"/{aid}").status_code == 200 and env.api("delete", f"/{aid}").status_code == 404
    assert env.api("post", kind="twitch", source="a").status_code == 400    # not offered any more


def test_scheduler_runs_it():
    src = open(os.path.join(os.path.dirname(__file__), "..", "app.py"), encoding="utf-8").read()
    assert 'label="_run_social_alerts"' in src
