"""One handle for "a Telegram group run by one of our bots", whichever system it lives in.

A group can be a TelegramGroup row (bot_key "official": the /groups/<chat> page, usually
the official bot, sometimes a linked custom bot) or a legacy Group row under a Bot
(bot_key "bot:<id>": the custom-bot page). Features that must behave the same on both
use a GroupRef instead of branching on the two models.
"""
import logging

log = logging.getLogger(__name__)


class GroupRef:
    __slots__ = ("chat_id", "bot_key", "owner_id", "title", "settings", "timezone", "row", "token")

    def __init__(self, row, bot_key, owner_id, title, token):
        self.row = row
        self.bot_key = bot_key
        self.chat_id = str(row.telegram_group_id)
        self.owner_id = owner_id
        self.title = title or "Group"
        self.settings = row.settings or {}
        self.timezone = row.timezone or self.settings.get("timezone") or "UTC"
        self.token = token  # callable, so listing groups never decrypts tokens

    def section(self, key) -> dict:
        value = self.settings.get(key)
        return value if isinstance(value, dict) else {}

    def save_section(self, key, value):
        """Store one settings section that has its own endpoint (routes/settings.py _SERVER_MANAGED_KEYS). Commits."""
        from sqlalchemy.orm.attributes import flag_modified
        from .models import db
        self.row.settings = {**(self.row.settings or {}), key: value}
        flag_modified(self.row, "settings")
        db.session.commit()
        self.settings = self.row.settings

    def log(self, event_type, message, user_id=None, reason=""):
        """Add an entry to the group's activity log. The caller commits."""
        from .models import db, AuditLog, BotEvent
        if self.bot_key == "official":
            db.session.add(BotEvent(
                telegram_group_id=self.chat_id, event_type=event_type, message=message,
                metadata_={"target_user_id": str(user_id or ""), "reason": reason}))
        else:
            db.session.add(AuditLog(
                group_id=self.row.id, action_type=event_type,
                target_user_id=str(user_id or ""), moderator_id="telegizer",
                moderator_username="Telegizer", reason=(message or reason)[:500]))


def _official(g):
    def token():
        from .config import Config
        if (g.linked_via_bot_type or "official") == "custom" and g.linked_bot_id:
            from .models import CustomBot
            cb = CustomBot.query.get(g.linked_bot_id)
            return cb.get_token() if cb else None
        return Config.TELEGRAM_BOT_TOKEN or None
    return GroupRef(g, "official", g.owner_user_id, g.title, token)


def _legacy(g, bot):
    return GroupRef(g, f"bot:{bot.id}", bot.user_id, g.group_name, bot.get_token)


def get(chat_id, bot_key):
    """GroupRef or None."""
    from .models import Bot, Group, TelegramGroup
    if bot_key == "official":
        g = TelegramGroup.query.filter_by(telegram_group_id=str(chat_id), is_disabled=False).first()
        return _official(g) if g else None
    try:
        bot = Bot.query.get(int(str(bot_key).split(":", 1)[1]))
    except (IndexError, ValueError):
        return None
    g = Group.query.filter_by(bot_id=bot.id, telegram_group_id=str(chat_id)).first() if bot else None
    return _legacy(g, bot) if g else None


def owned_by(owner_id):
    """Every usable group of one owner, in both systems."""
    from .models import db, Bot, Group, TelegramGroup
    if not owner_id:
        return []
    out = [_official(g) for g in TelegramGroup.query.filter_by(owner_user_id=owner_id, is_disabled=False).all()
           if g.bot_status != "removed"]
    rows = (db.session.query(Group, Bot).join(Bot, Bot.id == Group.bot_id)
            .filter(Bot.user_id == owner_id, Bot.is_active.is_(True)).all())
    return out + [_legacy(g, b) for g, b in rows if (g.chat_type or "group") in ("group", "supergroup")]


# ── Dashboard routes ─────────────────────────────────────────────────────────

def from_request(user_id, chat_id=None, bot_id=None, group_id=None, owner_only=False):
    """GroupRef for /api/telegram-groups/<chat_id>/... or /api/bots/<bot_id>/groups/<group_id>/...
    with the usual access rules (shared managers yes, viewers read-only), or None."""
    from .group_access import get_group_for_user, get_legacy_bot_group
    if chat_id is not None:
        g = get_group_for_user(user_id, chat_id, owner_only=owner_only)
        return _official(g) if g else None
    bot, g = get_legacy_bot_group(user_id, bot_id, group_id, owner_only=owner_only)
    return _legacy(g, bot) if bot and g else None


def dual_route(bp, path, methods):
    """Register a view for official groups and custom bots. The view receives a GroupRef first."""
    from functools import wraps
    from flask import jsonify
    from flask_jwt_extended import get_jwt_identity, jwt_required

    def deco(fn):
        @wraps(fn)
        @jwt_required()
        def view(chat_id=None, bot_id=None, group_id=None, **kw):
            ref = from_request(int(get_jwt_identity()), chat_id, bot_id, group_id)
            if not ref:
                return jsonify({"error": "Group not found"}), 404
            return fn(ref, **kw)
        bp.add_url_rule(f"/telegram-groups/<chat_id>{path}", fn.__name__ + "_official", view, methods=methods)
        bp.add_url_rule(f"/bots/<int:bot_id>/groups/<int:group_id>{path}", fn.__name__ + "_custom", view, methods=methods)
        return fn
    return deco


# ── Telegram calls from any thread or process ────────────────────────────────

def telegram_call(token, method, timeout=15, **params):
    """POST one Bot API method. Waits out a single flood limit. Returns (ok, result_or_error)."""
    import time
    import requests
    if not token:
        return False, "Bot token unavailable"
    for attempt in (1, 2):
        try:
            body = requests.post(f"https://api.telegram.org/bot{token}/{method}", json=params, timeout=timeout).json()
        except Exception as exc:  # noqa: BLE001 - the exception text can hold the URL, and so the token
            return False, exc.__class__.__name__
        if body.get("ok"):
            return True, body.get("result")
        wait = (body.get("parameters") or {}).get("retry_after")
        if wait and attempt == 1 and wait <= 30:
            time.sleep(wait)
            continue
        return False, body.get("description") or "Telegram refused"
    return False, "Telegram refused"
