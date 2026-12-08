"""Tickets: types, intake questions, DM transcript, auto-close, recently closed."""
import asyncio
import os
import sys
import tempfile
from datetime import datetime, timedelta
from types import SimpleNamespace

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "tk7.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import discord  # noqa: E402
import pytest  # noqa: E402

OWNER, G = 74781, 74790
B = "/api/guilds/%d" % G


@pytest.fixture(scope="module", autouse=True)
def client():
    import app as appmod
    import auth
    from config import Config
    from database import SessionLocal, init_db
    from models import Guild, User, UserGuild
    init_db()
    db = SessionLocal()
    db.add(User(id=OWNER, username="o"))
    db.flush()
    db.add(Guild(id=G, name="Tk", owner_id=OWNER, plan="free"))
    db.flush()
    db.add(UserGuild(user_id=OWNER, guild_id=G, can_manage=True, is_owner=True))
    db.commit()
    db.close()
    cl = appmod.app.test_client()
    cl.set_cookie(Config.SESSION_COOKIE_NAME, auth._issue_session(OWNER))
    return cl


def test_api_cleans_types_questions_and_options(client):
    r = client.put(B + "/tickets", json={
        "enabled": True,
        "questions": ["What happened?", "", "x" * 80, 5, "a", "b", "c", "d"],
        "topics": [{"label": "Billing", "questions": ["Order id?"], "support_role_id": "123"},
                   {"label": "  "}, "junk",
                   {"label": "Report", "support_role_id": "notanid"}],
        "dm_transcript": False, "auto_close_hours": 9999, "delete_on_close": True,
    })
    assert r.status_code == 200, r.get_json()
    d = r.get_json()
    assert d["questions"][0] == "What happened?" and len(d["questions"]) == 5
    assert len(d["questions"][1]) == 45
    assert [t["label"] for t in d["topics"]] == ["Billing", "Report"]
    assert d["topics"][0] == {"id": 1, "label": "Billing", "questions": ["Order id?"], "support_role_id": "123"}
    assert d["topics"][1]["id"] == 2
    assert d["topics"][1]["support_role_id"] is None
    assert d["dm_transcript"] is False and d["delete_on_close"] is True
    assert d["auto_close_hours"] == 720
    assert d["recent_closed"] == []


def test_topic_lookup_and_questions():
    import tickets
    cfg = {"questions": ["Q1"], "topics": [{"id": 3, "label": "A", "questions": ["QA"]}, {"label": ""}]}
    assert tickets.topic_for(cfg, None)["questions"] == ["Q1"]
    assert tickets.topic_for(cfg, 3)["label"] == "A"
    assert tickets.topic_for(cfg, 1)["label"] == ""          # deleted / unknown type -> default
    assert tickets.questions_of({"questions": "nope"}) == []
    assert len(tickets.topics_of(cfg)) == 1


def test_open_button_custom_ids_stay_compatible():
    import re
    import tickets
    tpl = re.compile(tickets.TicketOpenButton.__discord_ui_compiled_template__.pattern)
    assert tpl.fullmatch("gz:ticket:42")["t"] is None          # panels posted before this change
    assert tpl.fullmatch("gz:ticket:42:3")["t"] == "3"


def test_close_records_recent_and_auto_close_candidates():
    import tickets
    tickets._update(G, {"enabled": True, "auto_close_hours": 2, "delete_on_close": False, "dm_transcript": True})
    for i, tid in enumerate((501, 502), start=1):
        tickets.record_open(G, tid, 77, "member#1", i, "Billing" if i == 1 else "", None)
    cands = [c for c in tickets.auto_close_candidates() if c[0] == G]
    assert cands and cands[0][1] == 2 and len(cands[0][2]) == 2

    class Thread:
        id, name, last_message_id = 501, "ticket-0001-m", None
        def __init__(self):
            self.archived = False
        async def edit(self, **kw):
            self.archived = kw.get("archived")
        def history(self, **kw):
            async def gen():
                if False:
                    yield None
            return gen()

    sent = []

    class Member:
        async def send(self, text, file=None):
            sent.append((text, file.filename))

    guild = SimpleNamespace(id=G, name="Tk", get_channel=lambda _id: None,
                            get_member=lambda _id: Member())
    th = Thread()
    cfg = tickets.snapshot(G)
    entry = cfg["open"]["501"]
    asyncio.run(tickets.close_ticket(guild, th, entry, cfg, closed_by="auto-close", reason="inactive"))
    assert th.archived is True
    assert sent and "inactivity" in sent[0][0] and sent[0][1] == "ticket-0001-m.txt"
    after = tickets.snapshot(G)
    assert "501" not in after["open"]
    assert after["recent_closed"][0]["number"] == 1 and after["recent_closed"][0]["topic"] == "Billing"
    # closing again is a no-op (someone else already closed it)
    asyncio.run(tickets.close_ticket(guild, th, entry, cfg, closed_by="x", reason="closed"))
    assert len(tickets.snapshot(G)["recent_closed"]) == 1


def test_auto_close_attempts_are_capped():
    import tickets
    tickets.record_open(G, 777, 78, "m", 9)
    for _ in range(tickets.AUTO_CLOSE_MAX_TRIES):
        tickets.bump_close_attempt(G, 777)
    assert "777" not in tickets.snapshot(G)["open"]


def test_last_activity_uses_last_message_or_opened_at():
    import tickets
    old = datetime.utcnow() - timedelta(hours=5)
    snow = discord.utils.time_snowflake(old.replace(tzinfo=__import__("datetime").timezone.utc))
    got = tickets._last_activity(SimpleNamespace(last_message_id=snow), {})
    assert abs((got - old).total_seconds()) < 2
    got2 = tickets._last_activity(SimpleNamespace(last_message_id=None), {"opened_at": old.isoformat()})
    assert got2 == old


def test_auto_close_kill_switch(monkeypatch):
    import tickets
    monkeypatch.setenv("TICKET_AUTO_CLOSE_ENABLED", "0")
    assert asyncio.run(tickets.auto_close_inactive(SimpleNamespace(), now=1e9)) == 0


def test_type_ids_are_stable_and_never_reused_while_free(client):
    r = client.put(B + "/tickets", json={"topics": [{"label": "A"}, {"label": "B"}, {"label": "C"}]})
    ids = {t["label"]: t["id"] for t in r.get_json()["topics"]}
    assert len(set(ids.values())) == 3 and all(1 <= v <= 9 for v in ids.values())
    # Delete A and reorder: B and C keep their ids; a new type never takes A's id.
    r = client.put(B + "/tickets", json={"topics": [
        {"id": ids["C"], "label": "C"}, {"id": ids["B"], "label": "B"}, {"label": "D"}]})
    got = {t["label"]: t["id"] for t in r.get_json()["topics"]}
    assert got["C"] == ids["C"] and got["B"] == ids["B"]
    assert got["D"] not in ids.values()
