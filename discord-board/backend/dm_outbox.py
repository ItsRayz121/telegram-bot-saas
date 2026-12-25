"""DM outbox: messages the API queues and the official bot sends.

The API service has no Discord gateway connection, so it can't DM anyone. It writes a
row to `bot_dms`; the official bot claims due rows every 30 seconds and sends them.

Today there is one message: "first_server". When someone links their Discord account to
a Telegizer account (Continue with Discord, or Connect Discord), the bot DMs them once:
"You're connected. Add Guildizer to your first server", with the one-click add button.
It is skipped if they already manage a server that runs Guildizer by the time it is sent.

Guarantees:
- At most once per Discord account (unique dedupe_key; enqueue ignores repeats).
- A row is claimed atomically (pending -> sending) before sending, so two bot processes
  can never both send it.
- Up to 3 tries (1 min, 10 min apart), then it stops. DMs closed (403) = no retry.
- Custom bots never send these: only the official bot runs the loop (bot.py).

Kill switch: GUILDIZER_DM_NUDGE_ENABLED=0 on the API service stops queueing, and on the
Discord Bot worker stops sending (queued rows stay pending and go out when re-enabled).
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

log = logging.getLogger("guildizer.dm_outbox")

MAX_ATTEMPTS = 3
BACKOFF = [timedelta(minutes=1), timedelta(minutes=10)]
STALE_SENDING = timedelta(minutes=10)   # a crash mid-send: try that row again
FIRST_SERVER = "first_server"


def enabled() -> bool:
    return os.environ.get("GUILDIZER_DM_NUDGE_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")


def enqueue(db, discord_user_id: int, kind: str, dedupe_key: str) -> bool:
    """Queue a DM once. True if queued now, False if off or already queued/sent.
    Uses a savepoint so a repeat never spoils the caller's transaction."""
    if not enabled():
        return False
    from models import BotDm
    try:
        with db.begin_nested():
            db.add(BotDm(discord_user_id=int(discord_user_id), kind=kind, dedupe_key=dedupe_key[:80],
                         status="pending", next_try_at=datetime.utcnow()))
        return True
    except IntegrityError:
        return False


def queue_first_server(db, discord_user_id: int) -> bool:
    return enqueue(db, discord_user_id, FIRST_SERVER, f"{FIRST_SERVER}:{int(discord_user_id)}")


def claim_due(limit: int = 20) -> list[dict]:
    """Atomically move due rows to 'sending' and return them."""
    from database import SessionLocal
    from models import BotDm
    db = SessionLocal()
    try:
        now = datetime.utcnow()
        # Rows stuck in 'sending' after a crash become due again.
        db.execute(update(BotDm).where(BotDm.status == "sending", BotDm.next_try_at < now - STALE_SENDING)
                   .values(status="pending"))
        ids = [r[0] for r in db.query(BotDm.id).filter(BotDm.status == "pending", BotDm.next_try_at <= now)
               .order_by(BotDm.id).limit(limit).all()]
        claimed = []
        for rid in ids:
            res = db.execute(update(BotDm).where(BotDm.id == rid, BotDm.status == "pending")
                             .values(status="sending", next_try_at=now, attempts=BotDm.attempts + 1))
            if res.rowcount == 1:
                row = db.get(BotDm, rid)
                claimed.append({"id": rid, "discord_user_id": int(row.discord_user_id), "kind": row.kind,
                                "attempts": int(row.attempts or 0)})
        db.commit()
        return claimed
    except Exception:  # noqa: BLE001
        db.rollback()
        log.warning("dm outbox claim failed", exc_info=True)
        return []
    finally:
        db.close()
        SessionLocal.remove()


def finish(row_id: int, status: str, error: str | None = None, attempts: int = 0) -> None:
    """status: sent | skipped | failed | retry (retry -> pending later, or failed after MAX_ATTEMPTS)."""
    from database import SessionLocal
    from models import BotDm
    db = SessionLocal()
    try:
        row = db.get(BotDm, row_id)
        if row is None:
            return
        now = datetime.utcnow()
        if status == "retry":
            if attempts >= MAX_ATTEMPTS:
                row.status = "failed"
            else:
                row.status = "pending"
                row.next_try_at = now + BACKOFF[min(attempts - 1, len(BACKOFF) - 1)]
        else:
            row.status = status
            if status == "sent":
                row.sent_at = now
        row.last_error = (error or "")[:200] or None
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        log.warning("dm outbox finish failed for %s", row_id, exc_info=True)
    finally:
        db.close()
        SessionLocal.remove()


def first_server_message(application_id=None):
    """(text, view) for the first-server nudge."""
    import discord
    import dm_support
    view = discord.ui.View(timeout=None)
    view.add_item(discord.ui.Button(label="Add to a server", url=dm_support.add_url(application_id, True)))
    view.add_item(discord.ui.Button(label="My dashboard", url=dm_support.app()))
    view.stop()   # link buttons only; nothing for discord.py to keep in memory
    text = ("You're connected. Your Discord account is now on your Telegizer account.\n\n"
            "Next step: add Guildizer to a server you manage. One click, then you land on that "
            "server's settings.")
    return text, view


async def deliver(client) -> int:
    """Send due DMs. Official bot only. Returns how many were sent."""
    import asyncio

    import discord
    import dm_support
    if client.custom_bot_id is not None or not enabled():
        return 0
    sent = 0
    for row in await asyncio.to_thread(claim_due):
        uid, rid, attempts = row["discord_user_id"], row["id"], row["attempts"]
        try:
            if row["kind"] != FIRST_SERVER:
                await asyncio.to_thread(finish, rid, "skipped", "unknown kind")
                continue
            status = await asyncio.to_thread(dm_support.account_status, uid, False)
            has_server = status.get("servers") or status.get("custom_servers")
            if not status.get("linked") or has_server:
                await asyncio.to_thread(finish, rid, "skipped",
                                        "has a server" if has_server else "not linked")
                continue
            user = client.get_user(uid) or await client.fetch_user(uid)
            text, view = first_server_message(client.application_id)
            await user.send(text, view=view)
            await asyncio.to_thread(finish, rid, "sent")
            await asyncio.to_thread(dm_support.record, uid, "out", "nudge:first_server", text)
            sent += 1
        except discord.Forbidden:
            await asyncio.to_thread(finish, rid, "failed", "DMs closed")
        except discord.NotFound:
            await asyncio.to_thread(finish, rid, "failed", "user not found")
        except Exception as exc:  # noqa: BLE001 - network / rate limit: try again later
            log.warning("dm outbox send failed for %s", rid, exc_info=True)
            await asyncio.to_thread(finish, rid, "retry", str(exc)[:200], attempts)
    return sent
