"""One click "Add Guildizer": one Discord screen logs in AND adds the bot, then lands
on that server's dashboard (what MEE6-style dashboards do).
Run from discord-board/backend:  python -m pytest tests/test_one_click_add.py
Throwaway SQLite database; Discord is never contacted (discord_api is faked)."""
import os
import sys
import tempfile
from urllib.parse import parse_qs, urlparse

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "oc.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

USER, G = 4401, 4410


@pytest.fixture(scope="module")
def app():
    import app as appmod
    from database import init_db
    init_db()
    return appmod.create_app()


@pytest.fixture(autouse=True)
def cfg(monkeypatch):
    from config import Config
    monkeypatch.setattr(Config, "DISCORD_CLIENT_ID", "123")
    monkeypatch.setattr(Config, "DISCORD_REDIRECT_URI", "https://guild-api.example/auth/discord/callback")
    monkeypatch.setattr(Config, "FRONTEND_URL", "https://site.example")
    monkeypatch.setattr(Config, "GUILDIZER_FRONTEND_PATH", "/guildizer")


def _authorize_params(resp):
    assert resp.status_code == 302
    loc = urlparse(resp.headers["Location"])
    assert loc.netloc == "discord.com"
    return {k: v[0] for k, v in parse_qs(loc.query).items()}


def test_add_asks_for_login_and_bot_in_one_screen(app):
    q = _authorize_params(app.test_client().get("/auth/discord/add"))
    assert set(q["scope"].split()) == {"identify", "guilds", "bot", "applications.commands"}
    assert q["response_type"] == "code" and q["redirect_uri"] == "https://guild-api.example/auth/discord/callback"
    assert q["state"] and q["permissions"].isdigit() and int(q["permissions"]) & (1 << 3)        # Administrator by default
    limited = _authorize_params(app.test_client().get("/auth/discord/add?access=limited"))
    assert int(limited["permissions"]) & (1 << 3) == 0                                              # opt-out: no Administrator
    assert "guild_id" not in q


def test_add_for_a_specific_server_preselects_it(app):
    q = _authorize_params(app.test_client().get(f"/auth/discord/add?guild_id={G}"))
    assert q["guild_id"] == str(G) and q["disable_guild_select"] == "true"


def test_bad_guild_id_is_ignored(app):
    q = _authorize_params(app.test_client().get("/auth/discord/add?guild_id=12x<script>"))
    assert "guild_id" not in q


def _callback(app, monkeypatch, token_extra=None, query=""):
    import discord_api
    monkeypatch.setattr(discord_api, "exchange_code",
                        lambda code, redirect_uri=None: {"access_token": "at", "refresh_token": "rt", **(token_extra or {})})
    monkeypatch.setattr(discord_api, "get_current_user", lambda at: {"id": str(USER), "username": "ana"})
    monkeypatch.setattr(discord_api, "get_user_guilds", lambda at: [
        {"id": str(G), "name": "Pixel", "permissions": str(1 << 5), "owner": True}])
    c = app.test_client()
    start = c.get("/auth/discord/add")
    state = _authorize_params(start)["state"]
    return c.get(f"/auth/discord/callback?code=c&state={state}{query}")


def test_callback_lands_on_the_added_server(app, monkeypatch):
    r = _callback(app, monkeypatch, {"guild": {"id": str(G), "name": "Pixel"}})
    assert r.status_code == 302
    assert r.headers["Location"] == f"https://site.example/guildizer/servers/{G}?connected=1&added=1"
    assert any(h.startswith("guildizer_session=") for h in r.headers.getlist("Set-Cookie"))


def test_callback_reads_guild_id_from_query_when_token_has_none(app, monkeypatch):
    r = _callback(app, monkeypatch, query=f"&guild_id={G}&permissions=8")
    assert r.headers["Location"].endswith(f"/guildizer/servers/{G}?connected=1&added=1")


def test_plain_login_still_lands_on_the_server_list(app, monkeypatch):
    r = _callback(app, monkeypatch)
    assert r.headers["Location"] == "https://site.example/guildizer?connected=1"


def test_dashboard_add_buttons_use_the_one_click_route(app, monkeypatch):
    import guilds_api
    assert guilds_api._build_invite_url() == "https://guild-api.example/auth/discord/add"
    assert guilds_api._build_invite_url(G) == f"https://guild-api.example/auth/discord/add?guild_id={G}"
