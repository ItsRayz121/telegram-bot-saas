""""Continue with Discord" on the Guildizer side: the sign-in route and the ticket the
callback hands to telegizer.com. Run from discord-board/backend:
python -m pytest tests/test_discord_signin.py"""
import os
import sys
import tempfile
from urllib.parse import parse_qs, urlparse

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "ds.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402
from itsdangerous import URLSafeTimedSerializer  # noqa: E402

SECRET = "bridge-secret"
DID = 7701


@pytest.fixture(scope="module")
def app():
    import app as appmod
    from database import init_db
    init_db()
    return appmod.create_app()


@pytest.fixture(autouse=True)
def secret(monkeypatch):
    from config import Config
    monkeypatch.setattr(Config, "BRIDGE_SECRET", SECRET)
    monkeypatch.setattr(Config, "DISCORD_CLIENT_ID", "123")
    monkeypatch.setattr(Config, "FRONTEND_URL", "https://site.example")


@pytest.fixture()
def discord(monkeypatch):
    import discord_api
    profile = {"id": str(DID), "username": "neo", "global_name": "Neo", "email": "neo@x.io", "verified": True}
    monkeypatch.setattr(discord_api, "exchange_code", lambda code: {"access_token": "a", "refresh_token": "r"})
    monkeypatch.setattr(discord_api, "get_current_user", lambda tok: dict(profile))
    monkeypatch.setattr(discord_api, "get_user_guilds", lambda tok: [])
    return profile


def _read(ticket):
    return URLSafeTimedSerializer(SECRET, salt="telegizer-discord-signin").loads(ticket, max_age=120)


def _start(c):
    r = c.get("/auth/discord/signin")
    assert r.status_code == 302
    q = parse_qs(urlparse(r.headers["Location"]).query)
    assert "email" in q["scope"][0].split()
    return q["state"][0]


def test_signin_returns_a_ticket_to_the_site(app, discord):
    c = app.test_client()
    state = _start(c)
    r = c.get(f"/auth/discord/callback?code=x&state={state}")
    loc = urlparse(r.headers["Location"])
    assert loc.netloc == "site.example" and loc.path == "/auth/discord"
    claims = _read(parse_qs(loc.query)["ticket"][0])
    assert claims["d"] == str(DID) and claims["e"] == "neo@x.io" and "t" not in claims
    # A fresh Discord session is set, so the page can link the accounts right after.
    assert "guildizer_session" in r.headers.get("Set-Cookie", "")


def test_unverified_email_is_not_sent(app, discord):
    discord["verified"] = False
    c = app.test_client()
    state = _start(c)
    loc = urlparse(c.get(f"/auth/discord/callback?code=x&state={state}").headers["Location"])
    assert "e" not in _read(parse_qs(loc.query)["ticket"][0])


def test_linked_account_is_named_in_the_ticket(app, discord):
    import account_link
    from database import SessionLocal
    c = app.test_client()
    c.get(f"/auth/discord/callback?code=x&state={_start(c)}")      # creates the user row
    db = SessionLocal()
    account_link.link(db, DID, 4242)
    db.commit()
    db.close()
    loc = urlparse(c.get(f"/auth/discord/callback?code=x&state={_start(c)}").headers["Location"])
    assert _read(parse_qs(loc.query)["ticket"][0])["t"] == 4242


def test_normal_connect_is_unchanged(app, discord):
    c = app.test_client()
    _start(c)
    r = c.get("/auth/discord/login")                 # a later plain connect clears the intent
    state = parse_qs(urlparse(r.headers["Location"]).query)["state"][0]
    loc = c.get(f"/auth/discord/callback?code=x&state={state}").headers["Location"]
    assert "/guildizer?connected=1" in loc


def test_cancel_goes_back_to_login(app):
    c = app.test_client()
    _start(c)
    loc = c.get("/auth/discord/callback?error=access_denied").headers["Location"]
    assert loc.startswith("https://site.example/login?error=access_denied")


def test_off_without_secret(app, monkeypatch):
    from config import Config
    monkeypatch.setattr(Config, "BRIDGE_SECRET", "")
    loc = app.test_client().get("/auth/discord/signin").headers["Location"]
    assert loc.endswith("/login?error=discord_signin_off")


def _ticket_and_client(app):
    c = app.test_client()
    state = _start(c)
    loc = urlparse(c.get(f"/auth/discord/callback?code=x&state={state}").headers["Location"])
    return c, parse_qs(loc.query)["ticket"][0]


def test_confirm_accepts_the_browser_that_signed_in(app, discord):
    c, ticket = _ticket_and_client(app)
    assert c.post("/auth/discord/confirm", json={"ticket": ticket}).get_json() == {"ok": True}


def test_confirm_refuses_a_ticket_from_someone_else(app, discord):
    import auth
    from config import Config
    _, ticket = _ticket_and_client(app)
    victim = app.test_client()
    # The victim just signed in to Discord as someone else in their own browser.
    victim.set_cookie(Config.SESSION_COOKIE_NAME, auth._issue_session(5550001, 0, fresh_login=True))
    r = victim.post("/auth/discord/confirm", json={"ticket": ticket})
    assert r.status_code == 403 and r.get_json()["error"] == "other_browser"
    assert app.test_client().post("/auth/discord/confirm", json={"ticket": ticket}).status_code == 403


def test_confirm_refuses_forged_tickets(app, discord):
    c, _ = _ticket_and_client(app)
    forged = URLSafeTimedSerializer("wrong", salt="telegizer-discord-signin").dumps({"d": str(DID), "j": "x"})
    assert c.post("/auth/discord/confirm", json={"ticket": forged}).status_code == 401
