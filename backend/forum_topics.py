"""Topic lists for the dashboard's topic pickers.

Until Dec 2026 the bots saved the message_thread_id of every message as a
"forum topic". In a normal (non-forum) group every reply carries one too, so
such groups collected hundreds of fake "Topic 61239" entries. The capture is
fixed; this module cleans up what was already stored.

On read we ask Telegram (getChat) whether the chat is a forum. Only a "yes" is
cached; a "no" is always asked again, so a group that has just turned Topics on
never loses its real topics to a stale answer. If the chat is not a forum, the
stored rows are fake: they are deleted along with the matching auto-named
entries in settings.command_routing.topics, and an empty list is returned. If
Telegram cannot be reached, nothing is deleted.
"""
import logging
import os
import time

import requests

_log = logging.getLogger(__name__)
_CACHE_SECONDS = 6 * 3600
_cache: dict = {}  # chat_id -> checked_at, for chats Telegram said ARE forums


def chat_is_forum(token: str, chat_id) -> bool | None:
    """True/False from Telegram, or None if it could not be checked."""
    key = str(chat_id)
    hit = _cache.get(key)
    if hit and time.time() - hit < _CACHE_SECONDS:
        return True
    if not token:
        return None
    try:
        r = requests.get(f"https://api.telegram.org/bot{token}/getChat",
                         params={"chat_id": key}, timeout=5).json()
        if not r.get("ok"):
            return None
        is_forum = bool((r.get("result") or {}).get("is_forum"))
    except Exception as exc:
        _log.debug("forum_topics: getChat failed for %s: %s", key, type(exc).__name__)  # text may hold the token
        return None
    if is_forum:
        _cache[key] = time.time()
    return is_forum


def _is_fake(t) -> bool:
    return isinstance(t, dict) and t.get("name") == f"Topic {t.get('thread_id')}"


def topics_for(db, owner, chat_id, token):
    """Return topic dicts for the picker. `owner` is the TelegramGroup / Group
    row whose settings may hold command_routing.topics."""
    from .models import GroupForumTopic
    key = str(chat_id)
    rows = (GroupForumTopic.query.filter_by(telegram_group_id=key)
            .order_by(GroupForumTopic.name).all())
    routing = (owner.settings or {}).get("command_routing")
    saved = routing.get("topics") if isinstance(routing, dict) else None
    fake_saved = isinstance(saved, list) and any(_is_fake(t) for t in saved)
    # Rows are shared by every bot in the chat, so another owner may already have
    # deleted them; this owner's auto-named entries still need cleaning.
    if not rows and not fake_saved:
        return []
    if chat_is_forum(token, key) is not False:
        return [t.to_dict() for t in rows]

    # Not a forum: every stored "topic" is a reply thread. Remove them.
    try:
        if rows:
            GroupForumTopic.query.filter_by(telegram_group_id=key).delete()
        if fake_saved:
            settings = dict(owner.settings or {})
            settings["command_routing"] = dict(routing, topics=[t for t in saved if not _is_fake(t)])
            owner.settings = settings  # a new dict, so SQLAlchemy sees the change
        db.session.commit()
        _log.info("forum_topics: removed %d reply-thread 'topics' from non-forum chat %s", len(rows), key)
    except Exception as exc:
        db.session.rollback()
        _log.warning("forum_topics: cleanup failed for %s: %s", key, exc)
    return []


def clean_fake_topics(limit=50):
    """Daily: remove fake topics from groups nobody opens in the dashboard. Returns groups cleaned.

    The bot reads a group's whole settings on every message, and in three busy groups the fake
    list had grown to 33-182 KB. Same rule as topics_for(): Telegram must say the chat is NOT a
    forum; if it can't be asked, nothing is deleted. Only auto-named "Topic N" entries go.
    Kill switch: FAKE_TOPIC_CLEANUP_ENABLED=0. Needs an app context.
    """
    if os.environ.get("FAKE_TOPIC_CLEANUP_ENABLED", "1").strip().lower() in ("0", "false", "off", "no"):
        return 0
    from sqlalchemy import func
    from .config import Config
    from .models import db, GroupForumTopic, TelegramGroup
    token = (Config.TELEGRAM_BOT_TOKEN or "").strip()
    first = TelegramGroup.settings[("command_routing", "topics", 0, "thread_id")].as_string()
    rows = (db.session.query(TelegramGroup.id, TelegramGroup.telegram_group_id)
            .filter(first.isnot(None)).order_by(func.random()).limit(limit).all())     # so every group gets a turn
    db.session.commit()                      # hold no transaction open while asking Telegram
    cleaned = 0
    for gid, chat_id in rows:
        if chat_is_forum(token, chat_id) is not False:
            continue
        try:
            # Lock and re-read: a dashboard save made meanwhile must not be overwritten.
            tg = (TelegramGroup.query.filter_by(id=gid).populate_existing().with_for_update().first())
            routing = (tg.settings or {}).get("command_routing") if tg else None
            saved = routing.get("topics") if isinstance(routing, dict) else None
            keep = [t for t in saved if not _is_fake(t)] if isinstance(saved, list) else None
            if keep is None or len(keep) == len(saved):
                db.session.rollback()
                continue
            tg.settings = dict(tg.settings, command_routing=dict(routing, topics=keep))
            GroupForumTopic.query.filter_by(telegram_group_id=str(chat_id)).delete()
            db.session.commit()
            cleaned += 1
            _log.info("forum_topics: removed %d fake topics from non-forum chat %s", len(saved) - len(keep), chat_id)
        except Exception as exc:
            db.session.rollback()
            _log.warning("forum_topics: cleanup failed for %s: %s", chat_id, exc)
    return cleaned
