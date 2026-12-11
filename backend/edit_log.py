"""Edited-message log for Telegram groups (official + custom bots).

With settings["edit_log"]["enabled"] (off by default) an edit made more than a minute
after posting is recorded in the group's activity log with the text before and after.

The old text comes from a small in-memory copy of recent messages, kept only for groups
that switched this on, so an edit of a message from before the last restart has no
"before". Telegram never tells bots about deleted messages, so there is no delete log.

Entries older than KEEP_DAYS are removed when a new one is written.
Kill switch: MESSAGE_LOG_ENABLED=0.
"""
import logging
import os
import time
from collections import OrderedDict, deque
from datetime import datetime, timedelta

from . import group_ref

log = logging.getLogger(__name__)

EVENT = "message_edited"
GRACE_SECONDS = 60            # typo fixes right after posting aren't worth an entry
TEXT_MAX = 200
REMEMBER_MAX = 5000
PER_HOUR = 30                 # per group, so one person can't fill the activity log
KEEP_DAYS = 30

_texts = OrderedDict()        # (chat id, message id) -> text
_recent = {}                  # (bot key, chat id) -> times of the last entries


def enabled() -> bool:
    return os.environ.get("MESSAGE_LOG_ENABLED", "1").strip().lower() not in ("0", "off", "false", "no")


def is_on(settings) -> bool:
    cfg = (settings or {}).get("edit_log")
    return isinstance(cfg, dict) and bool(cfg.get("enabled")) and enabled()


def _text(message) -> str:
    raw = " ".join((getattr(message, "text", None) or getattr(message, "caption", None) or "").split())
    return raw if len(raw) <= TEXT_MAX else raw[:TEXT_MAX - 1] + "…"


def remember(settings, message):
    """Keep a new message's text so a later edit can show what it said."""
    user = getattr(message, "from_user", None)
    if not is_on(settings) or user is None or user.is_bot:
        return
    _texts[(str(message.chat_id), message.message_id)] = _text(message)
    while len(_texts) > REMEMBER_MAX:
        _texts.popitem(last=False)


def record(app, bot_key, message):
    """Write an entry for an edited message when the group wants it. Never raises."""
    try:
        user = getattr(message, "from_user", None)
        if not enabled() or app is None or user is None or user.is_bot or getattr(message, "location", None):
            return
        with app.app_context():
            ref = group_ref.get(message.chat_id, bot_key)
            if not ref or not is_on(ref.settings):
                return
            key = (ref.chat_id, message.message_id)
            before, after = _texts.get(key), _text(message)
            if before == after:
                return
            if before is not None:
                _texts[key] = after
            if not message.edit_date or (message.edit_date - message.date).total_seconds() < GRACE_SECONDS:
                return
            now = time.monotonic()
            times = _recent.setdefault((bot_key, ref.chat_id), deque())
            while times and now - times[0] > 3600:
                times.popleft()
            if len(times) >= PER_HOUR:
                return
            times.append(now)
            from .models import db
            name = f"@{user.username}" if user.username else (user.first_name or str(user.id))
            old = "(not known)" if before is None else before or "(no text)"
            _rows(ref).filter(_time(ref) < datetime.utcnow() - timedelta(days=KEEP_DAYS)).delete(
                synchronize_session=False)
            ref.log(EVENT, f"{name[:40]}: {old} → {after or '(no text)'}", user.id, str(message.message_id))
            db.session.commit()
    except Exception as exc:  # noqa: BLE001 - a log entry must never break the bot
        log.warning("[edit-log] failed in %s: %s", getattr(message, "chat_id", "?"), exc)


def _rows(ref):
    from .models import AuditLog, BotEvent
    if ref.bot_key == "official":
        return BotEvent.query.filter(BotEvent.telegram_group_id == ref.chat_id, BotEvent.event_type == EVENT)
    return AuditLog.query.filter(AuditLog.group_id == ref.row.id, AuditLog.action_type == EVENT)


def _time(ref):
    from .models import AuditLog, BotEvent
    return BotEvent.created_at if ref.bot_key == "official" else AuditLog.timestamp


def latest(ref, limit=20):
    out = []
    for r in _rows(ref).order_by(_time(ref).desc()).limit(limit).all():
        official = ref.bot_key == "official"
        out.append({"id": r.id, "detail": r.message if official else r.reason,
                    "created_at": (r.created_at if official else r.timestamp).isoformat()})
    return out
