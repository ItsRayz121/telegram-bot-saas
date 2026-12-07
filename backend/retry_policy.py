"""One retry rule for every scheduled job the bots run.

A job that fails is tried again a few times with growing gaps, then it stops
and the owner is told once. It never retries forever: a bot that keeps hitting
Telegram with requests that fail gets flood-limited, and a dashboard that
re-sends the same alert every tick trains people to ignore it.

    try 1 ─fail─ wait 1 min ─ try 2 ─fail─ wait 5 min ─ try 3 ─fail─ wait 15 min ─ try 4 ─fail─ stop

Errors that cannot fix themselves (bot removed from the group, blocked by the
user, missing admin rights, chat not found, bad token) are not retried at all.

Kill switch: RETRY_CAPS=off restores the old unlimited retries in ~30 seconds,
no deploy. RETRY_MAX_ATTEMPTS changes the cap (default 4 = 1 try + 3 retries).
"""
import logging
import os
from datetime import datetime

log = logging.getLogger(__name__)

# Seconds to wait before retry 1, 2, 3 (and any later retry while capped off).
BACKOFF = (60, 300, 900)

_PERMANENT_MARKERS = (
    "bot was blocked", "bot was kicked", "user is deactivated", "chat not found",
    "not enough rights", "have no rights", "need administrator rights",
    "not a member", "chat_write_forbidden", "group chat was upgraded",
    "bot is not a member", "peer_id_invalid", "invalid token", "unauthorized",
    "missing permissions", "missing access", "unknown channel", "unknown guild",
    "invalid_grant",
)


def enabled() -> bool:
    return os.environ.get("RETRY_CAPS", "on").strip().lower() not in ("0", "off", "false", "no")


def max_attempts() -> int:
    try:
        return max(1, int(os.environ.get("RETRY_MAX_ATTEMPTS", "4")))
    except ValueError:
        return 4


def is_permanent(exc) -> bool:
    """True when retrying cannot help: the owner has to fix something first."""
    if exc is None:
        return False
    names = {c.__name__ for c in type(exc).__mro__} if isinstance(exc, BaseException) else set()
    if names & {"Forbidden", "InvalidToken", "Unauthorized", "ChatMigrated", "NotFound"}:
        return True
    low = str(exc).lower()
    return any(m in low for m in _PERMANENT_MARKERS)


def wait_seconds(attempts: int) -> int:
    """Wait after `attempts` failed tries before the next one."""
    if attempts <= 0:
        return 0
    return BACKOFF[min(attempts, len(BACKOFF)) - 1]


def due(attempts: int, last_attempt_at, now=None) -> bool:
    """May we try again now? Always yes on the first try or with the kill switch on."""
    if not enabled() or not attempts or last_attempt_at is None:
        return True
    now = now or datetime.utcnow()
    return (now - last_attempt_at).total_seconds() >= wait_seconds(attempts)


def exhausted(attempts: int, exc=None) -> bool:
    """Stop retrying? True after the last allowed try, or at once on a permanent error."""
    if not enabled():
        return False
    return attempts >= max_attempts() or is_permanent(exc)


def friendly(exc) -> str:
    """A reason an owner can act on, instead of a raw exception string."""
    msg = str(exc or "") or (exc.__class__.__name__ if exc is not None else "Unknown error")
    low = msg.lower()
    if "not enough rights" in low or "administrator" in low or "missing permissions" in low:
        return "The bot is missing an admin permission it needs for this."
    if "chat not found" in low or "kicked" in low or "not a member" in low or "unknown channel" in low:
        return "The bot is no longer in this group or channel."
    if "blocked" in low:
        return "The user has blocked the bot."
    if "invalid_grant" in low:
        return "Google Calendar access was revoked. Reconnect it in Settings."
    if "unauthorized" in low or "invalid token" in low:
        return "The bot token was rejected. Check the bot in BotFather."
    return msg[:300]


def notify_owner(user_id, type_, title, message, url=None, group_id=None, platform="telegram", ref=None):
    """Tell the owner once that a job gave up. Best-effort; never raises."""
    if not user_id:
        return
    try:
        from .routes.notifications import create_notification
        meta = {"platform": platform}
        if url:
            meta["url"] = url
        if group_id is not None:
            meta["group_id"] = str(group_id)
        if ref:
            meta["ref"] = str(ref)  # one alert per item: never merged with another item's
        create_notification(user_id, type_, title, message, metadata=meta)
    except Exception as exc:  # noqa: BLE001
        log.debug("retry_policy.notify_owner failed: %s", exc)
