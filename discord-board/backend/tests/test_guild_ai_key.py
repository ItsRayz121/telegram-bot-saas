"""Per-server own AI key and model choice: stored encrypted, never returned, used for
that server only, and a broken own key falls back to the platform key."""
import os
import sys
import tempfile

_DB = os.path.join(tempfile.mkdtemp(), "aikey.db")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_DB}")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

OWNER, STRANGER, G, G2 = 7101, 7102, 7110, 7111
URL = "/api/guilds/%d/ai-settings" % G
OWN_KEY = "sk-own-1234567890abcdefWXYZ"


@pytest.fixture(scope="module")
def world():
    import app as appmod
    import auth
    from config import Config
    from database import SessionLocal, init_db
    from models import Guild, User, UserGuild
    init_db()
    db = SessionLocal()
    db.add_all([User(id=OWNER, username="o"), User(id=STRANGER, username="s")])
    db.flush()
    db.add_all([Guild(id=G, name="A", owner_id=OWNER, plan="pro"), Guild(id=G2, name="B", owner_id=OWNER, plan="pro")])
    db.flush()
    db.add(UserGuild(user_id=OWNER, guild_id=G, can_manage=True, is_owner=True))
    db.commit()
    db.close()

    def c(uid):
        cl = appmod.app.test_client()
        cl.set_cookie(Config.SESSION_COOKIE_NAME, auth._issue_session(uid))
        return cl
    return {OWNER: c(OWNER), STRANGER: c(STRANGER)}


@pytest.fixture(autouse=True)
def fake_ai(monkeypatch):
    """Record which key/model each OpenAI call used; never touch the network."""
    import ai
    from config import Config
    calls = []
    monkeypatch.setattr(Config, "AI_PROVIDER", "openai", raising=False)
    monkeypatch.setattr(Config, "OPENAI_API_KEY", "sk-platform", raising=False)
    monkeypatch.setattr(Config, "AI_MODEL", "", raising=False)
    bad = {"keys": set()}

    def run(api_key, base_url, headers, model, system, prompt, max_tokens, image_url=None, **_kw):
        calls.append((api_key, model))
        if api_key in bad["keys"]:
            raise RuntimeError("401 invalid key")
        return ai.AIResult(text="hi", model=model, input_tokens=1, output_tokens=1)
    monkeypatch.setattr(ai, "_run_openai", run)
    ai._guild_ai_cache.clear()
    getattr(ai, "_own_key_down", {}).clear()
    return {"calls": calls, "bad": bad}


def test_key_is_stored_encrypted_and_never_returned(world):
    o = world[OWNER]
    r = o.put(URL, json={"api_key": OWN_KEY})
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert OWN_KEY not in body
    d = o.get(URL).get_json()
    assert d["has_own_key"] is True and d["key_last4"] == "WXYZ"
    assert OWN_KEY not in o.get(URL).get_data(as_text=True)
    from database import SessionLocal
    from models import Guild
    db = SessionLocal()
    stored = db.get(Guild, G).ai_key_encrypted
    db.close()
    assert stored and OWN_KEY not in stored


def test_strangers_cannot_read_or_set(world):
    assert world[STRANGER].get(URL).status_code in (401, 403, 404)
    assert world[STRANGER].put(URL, json={"api_key": "sk-x"}).status_code in (401, 403, 404)


def test_own_key_is_used_for_that_server_only(world, fake_ai):
    import ai
    world[OWNER].put(URL, json={"api_key": OWN_KEY})
    ai._guild_ai_cache.clear()
    assert ai.complete("s", "p", guild_id=G).text == "hi"
    assert fake_ai["calls"][-1][0] == OWN_KEY
    ai.complete("s", "p", guild_id=G2)
    assert fake_ai["calls"][-1][0] == "sk-platform"
    ai.complete("s", "p")
    assert fake_ai["calls"][-1][0] == "sk-platform"


def test_broken_own_key_falls_back_to_platform(world, fake_ai):
    import ai
    world[OWNER].put(URL, json={"api_key": OWN_KEY})
    ai._guild_ai_cache.clear()
    fake_ai["bad"]["keys"].add(OWN_KEY)
    assert ai.complete("s", "p", guild_id=G).text == "hi"
    assert [k for k, _ in fake_ai["calls"]] == [OWN_KEY, "sk-platform"]


def test_model_choice_is_allow_listed(world, fake_ai):
    import ai
    o = world[OWNER]
    assert o.put(URL, json={"model": "gpt-4o"}).status_code == 200
    assert o.put(URL, json={"model": "made-up-model"}).status_code == 400
    ai._guild_ai_cache.clear()
    ai.complete("s", "p", guild_id=G)
    assert fake_ai["calls"][-1][1] == "gpt-4o"
    # A stale value outside the list falls back to the default model.
    from database import SessionLocal
    from models import Guild
    db = SessionLocal()
    db.get(Guild, G).ai_model = "retired-model"
    db.commit(); db.close()
    ai._guild_ai_cache.clear()
    ai.complete("s", "p", guild_id=G)
    assert fake_ai["calls"][-1][1] == "gpt-4o-mini"


def test_clearing_the_key_and_kill_switch(world, fake_ai, monkeypatch):
    import ai
    o = world[OWNER]
    o.put(URL, json={"api_key": OWN_KEY})
    monkeypatch.setenv("GUILDIZER_BYOK_ENABLED", "0")
    ai._guild_ai_cache.clear()
    ai.complete("s", "p", guild_id=G)
    assert fake_ai["calls"][-1][0] == "sk-platform"
    monkeypatch.delenv("GUILDIZER_BYOK_ENABLED")
    assert o.delete(URL + "/key").status_code == 200
    assert o.get(URL).get_json()["has_own_key"] is False
    ai._guild_ai_cache.clear()
    ai.complete("s", "p", guild_id=G)
    assert fake_ai["calls"][-1][0] == "sk-platform"


def test_model_choice_never_changes_the_platform_model(world, fake_ai):
    """A pricier model is only ever used on the server's OWN key, never billed to the platform."""
    import ai
    from database import SessionLocal
    from models import Guild
    db = SessionLocal()
    row = db.get(Guild, G2)
    row.ai_model = "gpt-4.1"
    row.ai_key_encrypted = None
    db.commit(); db.close()
    ai._guild_ai_cache.clear()
    ai.complete("s", "p", guild_id=G2)
    assert fake_ai["calls"][-1] == ("sk-platform", "gpt-4o-mini")


def test_dead_own_key_rests_instead_of_being_called_on_every_message(world, fake_ai):
    """An out-of-quota or revoked own key must not add a failing call (and its delay)
    in front of every moderation check; saving a key again retries it at once."""
    import ai
    o = world[OWNER]
    o.put(URL, json={"api_key": OWN_KEY})
    ai._guild_ai_cache.clear()
    fake_ai["bad"]["keys"].add(OWN_KEY)
    ai.complete("s", "p", guild_id=G)
    ai.complete("s", "p", guild_id=G)
    assert [k for k, _ in fake_ai["calls"]] == [OWN_KEY, "sk-platform", "sk-platform"]
    fake_ai["bad"]["keys"].clear()
    o.put(URL, json={"api_key": OWN_KEY})
    ai.complete("s", "p", guild_id=G)
    assert fake_ai["calls"][-1][0] == OWN_KEY


def test_own_key_client_fails_fast(monkeypatch):
    """The SDK default (10 min timeout, 2 retries) would stall the bot on a slow key."""
    import sys, types
    import ai
    seen = {}

    class FakeOpenAI:
        def __init__(self, **kw):
            seen.update(kw)
    monkeypatch.setitem(sys.modules, "openai", types.SimpleNamespace(OpenAI=FakeOpenAI))
    ai._oai_clients.clear()
    ai._openai_client("sk-own-fastfail-0000000000", None, None, own=True)
    assert seen["max_retries"] == 0 and seen["timeout"] <= 30
