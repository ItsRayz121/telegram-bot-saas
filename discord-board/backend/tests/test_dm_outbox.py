"""DM outbox (dm_outbox.py): the "add Guildizer to your first server" DM queued when a
Discord account is linked. Run from discord-board/backend:  python -m pytest tests/test_dm_outbox.py
Throwaway SQLite; Discord is faked."""
import asyncio
import os
import sys
import tempfile
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "ob.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import discord  # noqa: E402
import pytest  # noqa: E402

NEW, OWNER, CLOSED = 9_770_101, 9_770_102, 9_770_103
TG = 9_770_900
GUILD = 9_770_500


@pytest.fixture(scope="module", autouse=True)
def db_setup():
    from database import SessionLocal, init_db
    from models import Guild, User, UserGuild
    init_db()
    db = SessionLocal()
    for uid in (NEW, OWNER, CLOSED):
        db.merge(User(id=uid, username=f"u{uid}", telegizer_user_id=TG, telegizer_link_epoch=0, session_epoch=0))
    db.merge(Guild(id=GUILD, name="Has bot", bot_present=True))
    db.flush()
    db.merge(UserGuild(user_id=OWNER, guild_id=GUILD, can_manage=True))
    db.commit()
    db.close()


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    from database import SessionLocal
    from models import BotDm
    import dm_support
    monkeypatch.delenv("GUILDIZER_DM_NUDGE_ENABLED", raising=False)
    monkeypatch.setattr(dm_support, "fetch_account", lambda tg: None)
    db = SessionLocal()
    db.query(BotDm).delete()
    db.commit()
    db.close()


def queue(uid):
    import dm_outbox
    from database import SessionLocal
    db = SessionLocal()
    try:
        ok = dm_outbox.queue_first_server(db, uid)
        db.commit()
        return ok
    finally:
        db.close()
        SessionLocal.remove()


def rows():
    from database import SessionLocal
    from models import BotDm
    db = SessionLocal()
    out = {r.discord_user_id: (r.status, r.attempts, r.last_error) for r in db.query(BotDm)}
    db.close()
    return out


class FakeClient:
    def __init__(self, fail=None):
        self.custom_bot_id = None
        self.application_id = 42
        self.sent = []
        self.fail = fail or {}

    def get_user(self, uid):
        client = self

        class U:
            async def send(self_, text, view=None):
                exc = client.fail.get(uid)
                if exc:
                    raise exc
                client.sent.append((uid, text, view))
        return U()

    async def fetch_user(self, uid):
        return self.get_user(uid)


def deliver(client):
    import dm_outbox
    return asyncio.run(dm_outbox.deliver(client))


def _forbidden():
    return discord.Forbidden(NS(status=403, reason="Forbidden"), "Cannot send messages to this user")


def test_queued_once_per_account():
    assert queue(NEW) is True
    assert queue(NEW) is False
    assert rows()[NEW][0] == "pending"


def test_sent_once_with_add_button():
    queue(NEW)
    c = FakeClient()
    assert deliver(c) == 1
    uid, text, view = c.sent[0]
    assert uid == NEW and "add guildizer to a server you manage" in text.lower()
    assert [b.label for b in view.children] == ["Add to a server", "My dashboard"]
    assert rows()[NEW][0] == "sent"
    assert deliver(c) == 0 and len(c.sent) == 1


def test_skipped_when_they_already_have_a_server():
    queue(OWNER)
    c = FakeClient()
    assert deliver(c) == 0 and c.sent == []
    assert rows()[OWNER][:1] == ("skipped",)


def test_closed_dms_are_not_retried():
    queue(CLOSED)
    c = FakeClient(fail={CLOSED: _forbidden()})
    deliver(c)
    assert rows()[CLOSED][0] == "failed" and rows()[CLOSED][2] == "DMs closed"


def test_network_errors_retry_then_stop_after_three():
    from database import SessionLocal
    from models import BotDm
    queue(NEW)
    c = FakeClient(fail={NEW: RuntimeError("boom")})
    for expected in ("pending", "pending", "failed"):
        deliver(c)
        assert rows()[NEW][0] == expected
        db = SessionLocal()
        db.query(BotDm).update({BotDm.next_try_at: datetime.utcnow() - timedelta(seconds=1)})
        db.commit()
        db.close()
    assert rows()[NEW][1] == 3
    deliver(c)
    assert rows()[NEW][1] == 3          # stopped


def test_custom_bots_never_send():
    queue(NEW)
    c = FakeClient()
    c.custom_bot_id = 7
    assert deliver(c) == 0 and rows()[NEW][0] == "pending"


def test_kill_switch(monkeypatch):
    monkeypatch.setenv("GUILDIZER_DM_NUDGE_ENABLED", "0")
    assert queue(NEW) is False
    monkeypatch.delenv("GUILDIZER_DM_NUDGE_ENABLED")
    queue(NEW)
    monkeypatch.setenv("GUILDIZER_DM_NUDGE_ENABLED", "0")
    assert deliver(FakeClient()) == 0 and rows()[NEW][0] == "pending"


def test_a_row_is_claimed_only_once():
    import dm_outbox
    queue(NEW)
    first = dm_outbox.claim_due()
    second = dm_outbox.claim_due()
    assert [r["discord_user_id"] for r in first] == [NEW] and second == []


def test_linking_queues_the_dm(monkeypatch):
    """/auth/telegizer/link queues it in the same transaction as the link."""
    import account_link
    import auth
    import app as appmod
    from config import Config
    monkeypatch.setattr(account_link, "telegizer_user_id", lambda: TG)
    c = appmod.create_app().test_client()
    c.set_cookie(Config.SESSION_COOKIE_NAME, auth._issue_session(NEW, 0, fresh_login=True))
    r = c.post("/auth/telegizer/link", headers={"X-Telegizer-Token": "t"})
    assert r.status_code == 200
    assert rows()[NEW][0] == "pending"
    assert c.post("/auth/telegizer/link", headers={"X-Telegizer-Token": "t"}).status_code in (200, 403)
    assert len(rows()) == 1
