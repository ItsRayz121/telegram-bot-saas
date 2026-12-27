"""Telegram pictures: only for people who may open the group or bot, no token leaks, no waiting.

Run from the repo root:  python -m pytest backend/tests/test_photos.py
"""
import io
import os
import threading
import time

from cryptography.fernet import Fernet

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "x" * 40)
os.environ.setdefault("ENCRYPTION_KEY", Fernet.generate_key().decode())
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token
from PIL import Image

import backend.assistant.hub_models  # noqa: F401
from backend import photos
from backend.config import Config
from backend.models import (db, Bot, EngagementCampaign, EngagementSubmission, Group, OfficialMember, TelegramGroup,
                            User)

CHAT, TOKEN = "-1007", "111:official-secret"


@pytest.fixture()
def env(monkeypatch):
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", TESTING=True, SECRET_KEY="x",
                      JWT_SECRET_KEY="x" * 40,
                      SQLALCHEMY_ENGINE_OPTIONS={"connect_args": {"check_same_thread": False}})
    db.init_app(app)
    JWTManager(app)
    from backend.routes.photos import photos_bp
    app.register_blueprint(photos_bp, url_prefix="/api")
    photos._cache.clear()
    photos._running.clear()
    monkeypatch.setattr(Config, "TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setattr(Bot, "get_token", lambda self: "222:custom-secret")
    calls = []

    def call(token, method, **p):
        calls.append((token, method, p))
        if method == "getChatMember":
            return {"status": "administrator" if str(p["user_id"]) == "70" else "left"}
        if method == "getUserProfilePhotos":
            return {"photos": [] if str(p["user_id"]) == "6" else [[{"width": 160, "file_id": f"f{p['user_id']}"}]]}
        if method == "getChat":
            return {"photo": {"small_file_id": "chatpic"}}
        raise AssertionError(method)
    monkeypatch.setattr(photos, "_call", call)
    monkeypatch.setattr(photos, "_file", lambda token, fid: f"data:{fid}")
    with app.app_context():
        db.create_all()
        me = User(email="a@x.co", full_name="A", auth_provider="email", subscription_tier="pro")
        other = User(email="b@x.co", full_name="B", auth_provider="email", subscription_tier="pro")
        db.session.add_all([me, other])
        db.session.flush()
        db.session.add(TelegramGroup(telegram_group_id=CHAT, title="G", owner_user_id=me.id, bot_status="active"))
        bot = Bot(user_id=me.id, bot_username="b", bot_name="b", bot_token="t")
        db.session.add(bot)
        db.session.flush()
        g = Group(bot_id=bot.id, telegram_group_id="-55", group_name="L")
        db.session.add(g)
        db.session.add_all([OfficialMember(telegram_group_id=CHAT, telegram_user_id=u) for u in ("5", "6")])
        db.session.commit()
        c = app.test_client()

        def get(user, keys, scope=None):
            r = c.get("/api/photos", query_string={"keys": ",".join(keys), **({"scope": scope} if scope else {})},
                      headers={"Authorization": "Bearer " + create_access_token(identity=str(user.id))})
            assert b"secret" not in r.data
            return r
        yield dict(me=me, other=other, get=get, calls=calls, bot=bot.id, group=g.id)
        db.session.remove()


def test_members_group_and_bots(env):
    keys = ["u:5", "u:6", "u:70", "u:999", f"g:{CHAT}", f"lg:{env['bot']}:{env['group']}", f"b:{env['bot']}"]
    r = env["get"](env["me"], keys, f"official:{CHAT}")
    assert r.get_json() == {"pending": [], "photos": {
        "u:5": "data:f5", "u:6": None, "u:70": "data:f70", "u:999": None,     # an admin yes, a stranger no
        f"g:{CHAT}": "data:chatpic", keys[5]: "data:chatpic", keys[6]: "data:f222"}}
    assert "max-age" in r.headers["Cache-Control"]
    n = len(env["calls"])
    env["get"](env["me"], keys, f"official:{CHAT}")
    assert len(env["calls"]) == n                                             # all from memory


def test_strangers_get_nothing_and_telegram_is_not_asked(env):
    keys = ["u:5", f"g:{CHAT}", f"lg:{env['bot']}:{env['group']}", f"b:{env['bot']}", "cb:1", "hb:x", "hg:x", "zz", "u:x"]
    for scope in (f"official:{CHAT}", f"bot:{env['bot']}:{env['group']}", "bot:x", None):
        assert not any(env["get"](env["other"], keys, scope).get_json()["photos"].values())
    assert env["calls"] == []


def test_the_groups_own_bot(env):
    get, me = env["get"], env["me"]
    r = get(me, ["bot"], f"bot:{env['bot']}:{env['group']}").get_json()
    assert r["bot_name"] == "b" and r["photos"] == {"bot": "data:f222"}
    assert get(me, ["bot"], f"official:{CHAT}").get_json()["bot_name"] is None        # ours: no custom name
    r = get(env["other"], ["bot"], f"bot:{env['bot']}:{env['group']}").get_json()
    assert r == {"photos": {"bot": None}, "pending": [], "bot_name": None}


def test_slow_pictures_are_pending_then_ready(env, monkeypatch):
    monkeypatch.setattr(photos, "WAIT_SECONDS", 0.05)
    monkeypatch.setattr(photos, "_file", lambda t, f: (time.sleep(0.4), "data:late")[1])
    r = env["get"](env["me"], [f"g:{CHAT}"])
    assert r.get_json() == {"photos": {}, "pending": [f"g:{CHAT}"]} and r.headers["Cache-Control"] == "no-store"
    time.sleep(0.8)
    assert env["get"](env["me"], [f"g:{CHAT}"]).get_json()["photos"] == {f"g:{CHAT}": "data:late"}


def test_only_one_request_at_a_time_waits_for_telegram(env, monkeypatch):
    gate = threading.Event()
    monkeypatch.setattr(photos, "WAIT_SECONDS", 5)
    monkeypatch.setattr(photos, "_load", lambda token, what: gate.wait(5) and f"data:{what}")
    first = threading.Thread(target=photos.fetch, args=({"a": (TOKEN, "user:1")},))
    first.start()
    try:
        for _ in range(100):                              # until the first one is waiting
            if photos._may_wait._value == 0:
                break
            time.sleep(0.02)
        start = time.monotonic()
        assert photos.fetch({"b": (TOKEN, "user:2")}) == ({}, ["b"], False)
        assert time.monotonic() - start < 1
    finally:
        gate.set()
        first.join(5)
    assert photos.fetch({"b": (TOKEN, "user:2")})[0] == {"b": "data:user:2"}      # and the turn is given back


def test_errors_are_retried_soon_and_switch_off(env, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("https://api.telegram.org/bot111:official-secret/x")
    monkeypatch.setattr(photos, "_file", boom)
    assert env["get"](env["me"], [f"g:{CHAT}"]).get_json()["photos"] == {f"g:{CHAT}": None}
    assert next(iter(photos._cache.values()))[0] - time.monotonic() <= photos.TTL_ERROR
    monkeypatch.setenv("TELEGRAM_PHOTOS", "0")
    assert env["get"](env["me"], [f"g:{CHAT}"]).get_json() == {"photos": {}, "pending": []}


def test_shrink_is_small_and_square():
    buf = io.BytesIO()
    Image.effect_noise((640, 400), 60).convert("RGB").save(buf, "JPEG")
    uri = photos._shrink(buf.getvalue())
    assert uri.startswith("data:image/webp;base64,") and len(uri) < 12000


def test_a_member_the_bot_has_not_met_lately_is_looked_up_in_the_group_first(env, monkeypatch):
    met, asked = set(), []

    def call(token, method, **p):
        asked.append(method)
        if method == "getChatMember":
            met.add(p["user_id"])
            return {"status": "member"}
        return {"photos": [[{"width": 160, "file_id": "f5"}]]} if p["user_id"] in met else None
    monkeypatch.setattr(photos, "_call", call)
    assert env["get"](env["me"], ["u:5"], f"official:{CHAT}").get_json()["photos"] == {"u:5": "data:f5"}
    assert asked == ["getUserProfilePhotos", "getChatMember", "getUserProfilePhotos"]


def test_a_failed_picture_is_not_kept_by_the_browser(env, monkeypatch):
    def call(token, method, **p):
        raise RuntimeError("network")
    monkeypatch.setattr(photos, "_call", call)
    assert env["get"](env["me"], ["u:5"], f"official:{CHAT}").headers["Cache-Control"] == "no-store"


# ── A participant's campaign page ────────────────────────────────────────────

def _campaign(env, custom=False, **kw):
    """A campaign of `me`: 5 is on the board, 8 only waits for review. `other` is Telegram user 8."""
    home = {"group_id": env["group"]} if custom else {"telegram_group_id": CHAT}
    camp = EngagementCampaign(owner_user_id=env["me"].id, title="C", status=kw.pop("status", "active"), reward_xp=5,
                              settings=kw, **home)
    db.session.add(camp)
    db.session.flush()
    db.session.add_all([EngagementSubmission(campaign_id=camp.id, telegram_user_id="5", status="verified"),
                        EngagementSubmission(campaign_id=camp.id, telegram_user_id="8", status="pending")])
    env["other"].telegram_user_id = "8"
    db.session.commit()
    return f"campaign:{camp.id}"


@pytest.mark.parametrize("custom", [False, True])
def test_a_participant_sees_the_people_on_the_board_and_nothing_else(env, custom, monkeypatch):
    call = photos._call
    monkeypatch.setattr(photos, "_call", lambda token, method, **p: {"status": "member"}
                        if method == "getChatMember" else call(token, method, **p))
    keys = ["u:5", "u:8", "u:70", "bot", f"g:{CHAT}", f"b:{env['bot']}"]
    r = env["get"](env["other"], keys, _campaign(env, custom))
    assert r.get_json() == {"photos": {**dict.fromkeys(keys), "u:5": "data:f5"}, "pending": []}
    assert r.headers["Cache-Control"] == "no-store"
    assert {c[0] for c in env["calls"]} == {"222:custom-secret" if custom else TOKEN}      # that group's own bot


def test_the_campaign_page_shows_no_pictures_to_others(env):
    scope = _campaign(env)
    hidden, draft = _campaign(env, leaderboard=False), _campaign(env, status="draft")
    get, other = env["get"], env["other"]
    for s in (hidden, draft, "campaign:999", "campaign:x", "campaign:"):
        assert get(other, ["u:5"], s).get_json()["photos"] == {"u:5": None}
    other.telegram_user_id = "9"                          # logged in, but never took part
    db.session.commit()
    assert get(other, ["u:5"], scope).get_json()["photos"] == {"u:5": None}
    other.telegram_user_id = None
    db.session.commit()
    assert get(other, ["u:5"], scope).get_json()["photos"] == {"u:5": None}
    assert env["calls"] == []
