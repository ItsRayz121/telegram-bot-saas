"""Owner alerts when the bot is removed or loses permissions (removal_alerts.py).
Run from discord-board/backend:  python -m pytest tests/test_removal_alerts.py
Throwaway SQLite; Discord is faked."""
import asyncio
import os
import sys
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import guild_sync  # noqa: E402
import removal_alerts as ra  # noqa: E402
from config import Config  # noqa: E402
from models import Base, CustomBot, Guild, User, UserGuild, UserNotification  # noqa: E402

G, OWNER, MOD, OTHER = 5100, 5101, 5102, 5103
ADMIN = 1 << 3
EVERYTHING_BUT_ADMIN = ((1 << 41) - 1) & ~ADMIN


@pytest.fixture(autouse=True)
def urls(monkeypatch):
    monkeypatch.setattr(Config, "DISCORD_REDIRECT_URI", "https://api.example/auth/discord/callback")
    monkeypatch.setattr(Config, "FRONTEND_URL", "https://telegizer.com")
    monkeypatch.delenv("GUILDIZER_REMOVAL_ALERTS_ENABLED", raising=False)
    monkeypatch.setattr("web_push.maybe_push_notification", lambda *a, **k: None, raising=False)


def _db(owner_signed_in=True):
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    db = sessionmaker(bind=eng)()
    for uid in (OWNER, MOD, OTHER):
        db.add(User(id=uid, username=f"u{uid}"))
    db.flush()
    db.add(Guild(id=G, name="Pixel Club", bot_present=True))
    db.flush()
    if owner_signed_in:
        db.add(UserGuild(user_id=OWNER, guild_id=G, is_owner=True, can_manage=True))
    db.add(UserGuild(user_id=MOD, guild_id=G, is_owner=False, can_manage=True))
    db.add(UserGuild(user_id=OTHER, guild_id=G, is_owner=False, can_manage=False))
    db.commit()
    return db


def _notes(db, uid):
    return db.query(UserNotification).filter(UserNotification.user_id == uid).all()


def test_removed_notifies_owner_only_and_sets_badge():
    db = _db()
    guild_sync.mark_bot_left(db, G)
    to_dm = ra.record_removed(db, G, "Pixel Club")
    db.commit()
    assert to_dm == [OWNER]
    assert [n.title for n in _notes(db, OWNER)] == ["Guildizer was removed from Pixel Club"]
    assert _notes(db, MOD) == [] and _notes(db, OTHER) == []
    data = db.get(Guild, G).to_dict()
    assert data["bot_present"] is False and data["bot_removed_at"]


def test_no_owner_signed_in_falls_back_to_managers():
    db = _db(owner_signed_in=False)
    assert ra.record_removed(db, G, "Pixel Club") == [MOD]


def test_badge_clears_when_bot_comes_back_and_expires():
    db = _db()
    ra.record_removed(db, G, "Pixel Club")
    db.commit()
    dguild = NS(id=G, name="Pixel Club", icon=None, member_count=3, owner_id=None, channels=[], roles=[])
    guild_sync.upsert_guild(db, dguild)
    assert db.get(Guild, G).bot_removed_at is None
    g = db.get(Guild, G)
    g.bot_present = False
    g.bot_removed_at = datetime.utcnow() - timedelta(days=ra.REMOVED_BADGE_DAYS + 1)
    assert g.to_dict()["bot_removed_at"] is None


def test_kill_switch_records_badge_but_sends_nothing(monkeypatch):
    monkeypatch.setenv("GUILDIZER_REMOVAL_ALERTS_ENABLED", "0")
    db = _db()
    assert ra.record_removed(db, G, "Pixel Club") == []
    db.commit()
    assert _notes(db, OWNER) == [] and db.get(Guild, G).bot_removed_at is not None


def test_readd_link_preselects_the_server():
    url = ra.removed_embed_payload("Pixel Club", G)["url"]
    assert url == f"https://api.example/auth/discord/add?guild_id={G}"


def test_custom_bot_removal_tells_its_owner():
    db = _db()
    bot = CustomBot(owner_user_id=MOD, application_id=1, bot_user_id=2, bot_username="mybot", token_encrypted="x")
    db.add(bot)
    db.commit()
    ra.record_custom_removed(db, bot, G, "Pixel Club")
    db.commit()
    assert [n.title for n in _notes(db, MOD)] == ["@mybot was removed from Pixel Club"]


# --- lost permissions -------------------------------------------------------------
def test_admin_or_full_set_is_never_missing():
    assert ra.missing_permissions(ADMIN) == []
    assert ra.missing_permissions(EVERYTHING_BUT_ADMIN) == []


def test_new_loss_alerts_once_and_dm_is_rate_limited():
    db = _db()
    no_ban = EVERYTHING_BUT_ADMIN & ~(1 << 2)
    t0 = datetime(2026, 12, 1, 12, 0)
    to_dm, missing = ra.record_permissions(db, G, no_ban, now=t0)
    db.commit()
    assert to_dm == [OWNER] and [m["name"] for m in missing] == ["Ban Members"]
    assert len(_notes(db, OWNER)) == 1
    # Same state again (another role edit): no new alert, no DM.
    assert ra.record_permissions(db, G, no_ban, now=t0 + timedelta(minutes=5))[0] == []
    db.commit()
    assert len(_notes(db, OWNER)) == 1
    # Something else goes missing an hour later: dashboard alert, but DM waits (6 h cap).
    to_dm, missing = ra.record_permissions(db, G, no_ban & ~(1 << 1), now=t0 + timedelta(hours=1))
    db.commit()
    assert to_dm == [] and {m["name"] for m in missing} == {"Ban Members", "Kick Members"}
    # Restored: the stored set clears, so a later loss alerts again.
    ra.record_permissions(db, G, EVERYTHING_BUT_ADMIN, now=t0 + timedelta(hours=2))
    assert db.get(Guild, G).perm_alert_missing is None
    to_dm, _ = ra.record_permissions(db, G, no_ban, now=t0 + timedelta(hours=8))
    assert to_dm == [OWNER]


def test_missing_permissions_show_on_served_guild_dict():
    db = _db()
    ra.record_permissions(db, G, EVERYTHING_BUT_ADMIN & ~(1 << 28))
    assert db.get(Guild, G).to_dict()["missing_permissions"] == ["Manage Roles"]


# --- DM delivery --------------------------------------------------------------------
class _User:
    def __init__(self, fail=False):
        self.fail, self.sent = fail, []

    async def send(self, **kw):
        if self.fail:
            raise RuntimeError("Cannot send messages to this user")
        self.sent.append(kw)


def test_dm_one_try_each_and_custom_bots_never_dm():
    ok, closed = _User(), _User(fail=True)
    users = {1: ok, 2: closed}
    client = NS(custom_bot_id=None, get_user=lambda uid: users[uid])
    sent = asyncio.run(ra.dm_users(client, [1, 2], "t", "d", "https://x", "Re-add Guildizer"))
    assert sent == 1 and len(ok.sent) == 1
    custom = NS(custom_bot_id=7, get_user=lambda uid: users[uid])
    assert asyncio.run(ra.dm_users(custom, [1], "t", "d", "https://x", "Re-add")) == 0


def test_official_bot_leaving_a_custom_bot_server_is_not_an_alert():
    db = _db()
    db.get(Guild, G).custom_bot_id = 7
    db.commit()
    assert ra.record_removed(db, G, "Pixel Club") == []
    db.commit()
    assert _notes(db, OWNER) == [] and db.get(Guild, G).bot_removed_at is None


def test_seed_records_missing_silently_so_later_edits_only_report_real_losses():
    db = _db()
    limited = EVERYTHING_BUT_ADMIN & ~(1 << 5)            # Manage Server unticked when added
    ra.seed_permissions(db, G, limited)
    db.commit()
    assert _notes(db, OWNER) == []
    assert db.get(Guild, G).to_dict()["missing_permissions"] == ["Manage Server"]
    # An unrelated role edit: same set, nothing "lost".
    assert ra.record_permissions(db, G, limited)[0] == []
    assert _notes(db, OWNER) == []
    # A real loss alerts.
    assert ra.record_permissions(db, G, limited & ~(1 << 2))[0] == [OWNER]
