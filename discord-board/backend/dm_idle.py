"""Quiet support chats in the official bot's DMs: ask once, then close.

After the bot's last message in an open support chat:
  PROMPT_AFTER (3 min) of silence  -> "Do you have any more questions?"
  CLOSE_AFTER  (2 min) more        -> the chat is closed and the person is told.
Any message or button press from them starts the clock again.

"End chat" is shown on the newest message only: `show_end` takes it off the one before.

Timers live in this process, so waiting costs no database traffic. `resume` picks open
chats up again after a restart. Official bot worker only.

Env (Discord Bot worker):
  GUILDIZER_SUPPORT_IDLE_ENABLED=0     no question and no automatic close message
                                       (a chat still ends quietly after 30 idle minutes).
  GUILDIZER_SUPPORT_IDLE_PROMPT_SECONDS / GUILDIZER_SUPPORT_IDLE_CLOSE_SECONDS
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

import dm_support
import governor

log = logging.getLogger("guildizer.dm_idle")

RESUME_WITHIN = timedelta(minutes=30)   # an older open chat is closed without a message
RESUME_MAX = 50

_timers: dict[int, asyncio.Task] = {}
_end_on: dict[int, tuple[object, int]] = {}      # user id -> (channel, message id) showing "End chat"


def enabled() -> bool:
    return dm_support._flag("GUILDIZER_SUPPORT_IDLE_ENABLED")


def prompt_after() -> int:
    return max(30, dm_support._int_env("GUILDIZER_SUPPORT_IDLE_PROMPT_SECONDS", 180))


def close_after() -> int:
    return max(30, dm_support._int_env("GUILDIZER_SUPPORT_IDLE_CLOSE_SECONDS", 120))


def _minutes(seconds: int) -> str:
    n = max(1, round(seconds / 60))
    return f"{n} minute{'s' if n != 1 else ''}"


def prompt_text() -> str:
    return ("Do you have any more questions? If not, I'll close this chat in "
            f"{_minutes(close_after())}.")


CLOSED_TEXT = ("I've closed this chat because it went quiet. Need anything else? "
               "Press **Talk to support** any time.")


# ── "End chat" on the newest message only ─────────────────────────────────────
async def _strip(channel, message_id: int) -> None:
    try:
        await channel.get_partial_message(message_id).edit(view=None)
    except Exception:  # noqa: BLE001 - deleted message, closed DMs: nothing to tidy
        log.debug("could not remove End chat from %s", message_id, exc_info=True)


async def hide_end(uid: int) -> None:
    old = _end_on.pop(uid, None)
    if old is not None:
        await _strip(*old)


async def show_end(uid: int, channel, message) -> None:
    """`message` now carries "End chat": take the button off the previous one."""
    old = _end_on.pop(uid, None)
    mid = getattr(message, "id", None)
    if channel is not None and mid is not None:
        _end_on[uid] = (channel, mid)
    if old is not None and old[1] != mid:
        await _strip(*old)


# ── the clock ─────────────────────────────────────────────────────────────────
def stop(uid: int) -> None:
    task = _timers.pop(uid, None)
    if task is not None:
        task.cancel()


def start(uid: int, channel, chat_id: int | None) -> None:
    """(Re)start the clock for this open chat."""
    stop(uid)
    if chat_id is None or channel is None or not enabled():
        return
    task = asyncio.get_running_loop().create_task(_run(uid, channel, chat_id))
    _timers[uid] = task
    task.add_done_callback(lambda t: _timers.pop(uid, None) if _timers.get(uid) is t else None)


async def _run(uid: int, channel, chat_id: int) -> None:
    try:
        await asyncio.sleep(prompt_after())
        if not await asyncio.to_thread(dm_support.chat_is_open, chat_id):
            return
        text = prompt_text()
        msg = await governor.safe(channel.send(text, view=dm_support.end_view()), what="dm support idle prompt")
        if msg:
            await show_end(uid, channel, msg)
            await asyncio.to_thread(dm_support.record, uid, "out", "support_idle_prompt", text, chat_id)
        await asyncio.sleep(close_after())
        if not await asyncio.to_thread(dm_support.close_idle, chat_id):
            return                       # they ended it, or a new chat replaced it
        await hide_end(uid)
        if await governor.safe(channel.send(CLOSED_TEXT, view=dm_support.answer_view(None)),
                               what="dm support idle close"):
            await asyncio.to_thread(dm_support.record, uid, "out", "support_idle_close", CLOSED_TEXT, chat_id)
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 - a timer must never take the bot down
        log.warning("support idle timer failed for %s", uid, exc_info=True)


async def _find_end(uid: int, channel) -> None:
    """After a restart: which recent message still shows "End chat"."""
    try:
        async for m in channel.history(limit=5):
            if any(getattr(c, "custom_id", None) == dm_support.END_ID
                   for row in m.components for c in getattr(row, "children", [])):
                _end_on[uid] = (channel, m.id)
                return
    except Exception:  # noqa: BLE001 - only tidying
        log.debug("could not read DM history for %s", uid, exc_info=True)


async def resume(client) -> int:
    """After a restart: restart the clock of recent open chats, quietly close old ones."""
    if not enabled():
        return 0
    n = 0
    try:
        rows = await asyncio.to_thread(dm_support.open_chats, datetime.utcnow() - RESUME_WITHIN, RESUME_MAX)
        for uid, chat_id in rows:
            if uid in _timers:
                continue
            try:
                user = client.get_user(uid) or await client.fetch_user(uid)
                channel = user.dm_channel or await user.create_dm()
            except Exception:  # noqa: BLE001 - account gone or DMs closed
                continue
            await _find_end(uid, channel)
            start(uid, channel, chat_id)
            n += 1
    except Exception:  # noqa: BLE001
        log.warning("could not resume support chats", exc_info=True)
    return n
