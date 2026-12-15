"""Skill mini-games on Discord (games.py): unscramble, guess the number, the dashboard."""
import os
import random
import sys
import tempfile
from datetime import datetime, timedelta

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "gm.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

import games  # noqa: E402

OWNER, STRANGER = 6751, 6752
G = 6761
CH = 67711


@pytest.fixture(scope="module")
def app():
    import app as appmod
    from database import SessionLocal, init_db
    from models import Guild, User, UserGuild
    init_db()
    db = SessionLocal()
    db.add_all([User(id=u, username=f"u{u}") for u in (OWNER, STRANGER)])
    db.flush()
    db.add(Guild(id=G, name="Game server", owner_id=OWNER, bot_present=True))
    db.flush()
    db.add(UserGuild(user_id=OWNER, guild_id=G, is_owner=True, can_manage=True))
    db.commit()
    db.close()
    SessionLocal.remove()
    return appmod.create_app()


@pytest.fixture(autouse=True)
def env(app, monkeypatch):
    import auth
    import discord_api
    from config import Config
    from database import SessionLocal
    from models import GameGuess, GameRound, GuildSettings, Member, XpEvent
    db = SessionLocal()
    for m in (GameGuess, GameRound, XpEvent):
        db.query(m).delete()
    db.query(Member).filter_by(guild_id=G).delete()
    row = db.get(GuildSettings, G)
    if row is not None:
        row.extra = {}
    db.commit()
    db.close()
    SessionLocal.remove()
    monkeypatch.delenv("GAMES_ENABLED", raising=False)
    games._forget()
    posts = []
    monkeypatch.setattr(discord_api, "get_guild_channels", lambda gid, token=None: [{"id": str(CH), "name": "games", "type": 0}])
    monkeypatch.setattr(discord_api, "post_message", lambda cid, token, content, *a, **k: posts.append(content) or {"id": "1"})

    def client(uid):
        c = app.test_client()
        c.set_cookie(Config.SESSION_COOKIE_NAME, auth._issue_session(uid))
        return c
    return {"owner": client(OWNER), "stranger": client(STRANGER), "posts": posts}


URL = f"/api/guilds/{G}/games"


def _xp(uid):
    from database import SessionLocal
    from models import Member
    db = SessionLocal()
    try:
        m = db.query(Member).filter_by(guild_id=G, user_id=uid).first()
        return m.xp if m else 0
    finally:
        db.close()
        SessionLocal.remove()


def _round():
    from database import SessionLocal
    from models import GameRound
    db = SessionLocal()
    try:
        return db.query(GameRound).filter_by(guild_id=G).order_by(GameRound.id.desc()).first()
    finally:
        db.close()
        SessionLocal.remove()


def test_unscramble_first_right_answer_wins_once(env):
    r = env["owner"].post(URL, json={"kind": "unscramble", "minutes": 5, "xp": 40, "channel_id": str(CH)})
    assert r.status_code == 201 and r.get_json()["game"]["answer"] is None
    word = _round().answer
    assert word.upper() not in env["posts"][-1]
    assert games.answer(G, CH, 7, "ann", "nope") is None
    assert games.answer(G, CH + 1, 7, "ann", word) is None                   # another channel
    assert games.answer(G, CH, 7, "ann", word.upper() + "!").startswith("🎉 ann got it")
    assert games.answer(G, CH, 8, "bob", word) is None
    assert _xp(7) == 40 and _round().status == "won"


def test_number_closest_wins_three_tries(env):
    env["owner"].post(URL, json={"kind": "number", "minutes": 5, "xp": 25, "channel_id": str(CH)})
    target = int(_round().answer)
    near = target - 1 if target > 1 else target + 1
    far = 1 if target > 50 else 100
    for v in (far, far, far, target):                                         # the 4th try is ignored
        games.answer(G, CH, 7, "ann", str(v))
    games.answer(G, CH, 8, "bob", str(near))
    assert games.run_due(datetime.utcnow() + timedelta(minutes=6)) == 1
    assert _round().winner_id == 8 and _xp(8) == 25 and "bob was closest" in env["posts"][-1]


def test_one_at_a_time_stop_and_checks(env):
    o = env["owner"]
    assert o.post(URL, json={"kind": "number", "minutes": 5, "xp": 10, "channel_id": str(CH)}).status_code == 201
    assert o.post(URL, json={"kind": "number", "minutes": 5, "xp": 10, "channel_id": str(CH)}).status_code == 409
    assert o.post(f"{URL}/{_round().id}/stop").status_code == 200
    assert games.answer(G, CH, 7, "ann", "50") is None
    assert o.post(URL, json={"kind": "dice", "minutes": 5, "xp": 10, "channel_id": str(CH)}).status_code == 400
    assert o.post(URL, json={"kind": "number", "minutes": 5, "xp": 10, "channel_id": "999"}).status_code == 400
    assert env["stranger"].get(URL).status_code == 403


def test_custom_words_and_kill_switch(env, monkeypatch):
    o = env["owner"]
    assert o.put(f"{URL}/words", json={"words": "moon comet", "only_mine": True}).status_code == 200
    assert o.put(f"{URL}/words", json={"words": ["x1"]}).status_code == 400
    games.start(__import__("database").SessionLocal(), _guild(), {"kind": "unscramble", "minutes": 5, "xp": 5, "channel_id": str(CH)},
                rng=random.Random(2))
    assert _round().answer in ("moon", "comet")
    monkeypatch.setenv("GAMES_ENABLED", "0")
    assert games.answer(G, CH, 7, "ann", _round().answer) is None
    assert o.post(URL, json={"kind": "number", "minutes": 5, "xp": 10, "channel_id": str(CH)}).status_code == 503


def _guild():
    from database import SessionLocal
    from models import Guild
    return SessionLocal().get(Guild, G)


def test_a_game_started_by_the_api_process_is_seen_within_seconds(env):
    """The bot's cache isn't cleared by the API process: a stale "no game" lasts LIVE_TTL at most."""
    import time
    env["owner"].post(URL, json={"kind": "unscramble", "minutes": 5, "xp": 0, "channel_id": str(CH)})
    word = _round().answer
    games._live.update(at=time.time(), channels={})                          # the bot's view from before the start
    assert games.maybe_live(CH) is False and games.answer(G, CH, 7, "ann", word) is None
    games._live["at"] -= games.LIVE_TTL                                      # LIVE_TTL seconds later
    assert games.maybe_live(CH) is True
    assert games.answer(G, CH, 7, "ann", word).startswith("🎉 ann got it")
