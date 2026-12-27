"""
Official Telegizer shared bot.

Key design decisions:
- flask_app (not app_context) stored in bot_data; every handler creates
  a FRESH with flask_app.app_context() per call.
- /start connect_<code>: links Telegram user ID to website account, then
  auto-links any pending groups created by this Telegram user.
- /linkgroup: if the running user already has a linked website account,
  the group is linked directly (no code exchange needed).  Otherwise
  a TLG-XXXXXXXX code is generated and DMed privately.
- on_private_text: accepts bot tokens from linked users when
  context.user_data["awaiting_bot_token"] is True.  The token message
  is deleted immediately and rate-limited to 3 attempts per 10 min.
- Tokens and codes are never logged.
"""

import asyncio
import logging
import os
import random
import re
import threading
from datetime import datetime, timedelta

import requests as _http

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, BotCommand, ChatPermissions, WebAppInfo
from telegram.constants import ChatType, ParseMode
from telegram.error import Forbidden, BadRequest
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    CallbackQueryHandler, ChatJoinRequestHandler, ChatMemberHandler, ContextTypes, filters,
)
try:
    from telegram.ext import MessageReactionHandler as _MsgReactionHandler
    _REACTION_HANDLER_AVAILABLE = True
except ImportError:
    _REACTION_HANDLER_AVAILABLE = False

from .config import Config
from .group_defaults import apply_group_defaults, fill_missing_defaults
from .bot_features.group_context import GroupContext
from .bot_features.welcome import WelcomeSystem
from .bot_features.moderation import (
    normalize_homoglyphs,
    normalize_hidden_urls,
    PROMO_PATTERNS as _PROMO_RE,
    promo_rule_match as _promo_rule_match,
    is_trusted_user,
    URL_PATTERN as _URL_RE,
    TELEGRAM_LINK_PATTERN as _TELEGRAM_LINK_RE,
    EMAIL_PATTERN as _EMAIL_RE,
    EMOJI_PATTERN as _EMOJI_RE,
    LANGUAGE_RANGES as _LANG_RANGES,
)
import re as _re_mod  # for the referral-code exemption regex (smart_mod L2)
from .bot_features import content_filter as _cf
from .bot_features.levels import level_from_xp as _level_from_xp, xp_for_level as _xp_for_level, role_for_level as _role_for_level

_log = logging.getLogger(__name__)

# ─── Meeting link detection patterns (compiled once at module load) ───────────
_MEETING_URL_RE = re.compile(
    r"https?://(?:"
    r"(?:[\w-]+\.)?zoom\.us/[jJwW]/[\w?=&%-]+"
    r"|meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3}"
    r"|teams\.microsoft\.com/l/meetup-join/[\w%./!@#$^&*()_+=-]+"
    r"|(?:[\w-]+\.)?calendly\.com/[\w/-]+"
    r"|(?:[\w-]+\.)?webex\.com/meet/[\w/-]+"
    r"|goto(?:meeting|webinar)\.com/join/\d+"
    r")",
    re.IGNORECASE,
)
_MEETING_PLATFORM_MAP = [
    ("zoom",        re.compile(r"zoom\.us", re.I)),
    ("meet",        re.compile(r"meet\.google\.com", re.I)),
    ("teams",       re.compile(r"teams\.microsoft\.com", re.I)),
    ("calendly",    re.compile(r"calendly\.com", re.I)),
    ("webex",       re.compile(r"webex\.com", re.I)),
    ("gotomeeting", re.compile(r"gotomeeting\.com|gotowebinar\.com", re.I)),
]

# ─── Telegram ToS outgoing rate limiter ──────────────────────────────────────
# Telegram's Bot API allows at most 20 messages/second globally, but for a
# single group the recommended limit is much lower. We enforce 20 msg/min
# per group to stay well under ToS limits and avoid getting the shared bot
# banned for flooding.

_OUTGOING_RATE_LIMIT = 20   # messages per minute per group


def _can_send_to_group(group_id: str, limit: int = _OUTGOING_RATE_LIMIT) -> bool:
    """Return True if we are under the per-group outgoing rate limit.

    Uses Redis INCR + EXPIRE for an atomic sliding-window check. Falls back
    to True (allow) when Redis is unavailable so messages are never silently
    dropped due to a Redis outage.
    """
    try:
        import redis as _redis
        r = _redis.from_url(
            Config.REDIS_URL or "redis://localhost:6379/0",
            socket_connect_timeout=1,
            socket_timeout=1,
        )
        key = f"bot_send_rate:{group_id}"
        count = r.incr(key)
        if count == 1:
            r.expire(key, 60)
        if count > limit:
            _log.warning(
                "[OfficialBot] Per-group send rate limit hit for group=%s (count=%d > %d/min) — skipping",
                group_id, count, limit,
            )
            return False
        return True
    except Exception:
        return True  # Redis down — allow (degrade gracefully)


def _user_by_tg_id(tg_id: str):
    """Two-step lookup: legacy User.telegram_user_id first, then UserTelegramAccount junction table.
    Always use this instead of User.query.filter_by(telegram_user_id=...) directly.
    """
    from .models import User, UserTelegramAccount
    user = User.query.filter_by(telegram_user_id=str(tg_id)).first()
    if not user:
        acct = UserTelegramAccount.query.filter_by(telegram_user_id=str(tg_id)).first()
        if acct:
            user = User.query.get(acct.user_id)
    return user


# ─── In-process verification state ───────────────────────────────────────────
# Key: "{chat_id}:{user_id}" → {method, msg_id, answer, expires_at, ...}
# Phase 3 item 15: move to Redis/DB for persistence across restarts.
_pending_verifications: dict = {}

# ─── DM mode state ────────────────────────────────────────────────────────────
# Tracks whether each user is in "assistant" mode or "menu" mode in private chat.
# Resets to "menu" on bot restart (intentional — safe default).
# Key: telegram user_id (int) → "menu" | "assistant"
_dm_modes: dict[int, str] = {}


def _get_dm_mode(user_id: int) -> str:
    return _dm_modes.get(user_id, "menu")


def _set_dm_mode(user_id: int, mode: str) -> None:
    _dm_modes[user_id] = mode


def _save_pending_verification(flask_app, chat_id: int, user_id: int, pending: dict):
    """Write-through: persist a pending verification to the DB.

    Scoped by bot_type="official" — a group can have BOTH the official bot and a
    custom bot as members (this platform explicitly supports that elsewhere), and
    since custom bots now write into this same table too (bot_features/verification.py),
    an unscoped lookup here would find and silently overwrite/steal a custom bot's
    row for the same (chat_id, user_id), or vice versa.
    """
    if not flask_app:
        return
    try:
        with flask_app.app_context():
            from .models import db, PendingVerification
            row = PendingVerification.query.filter_by(
                chat_id=chat_id, user_id=user_id, bot_type="official",
            ).first()
            if not row:
                row = PendingVerification(chat_id=chat_id, user_id=user_id, bot_type="official")
                db.session.add(row)
            row.method = pending.get("method", "button")
            row.msg_id = pending.get("msg_id")
            row.answer = str(pending.get("answer", "")) if pending.get("answer") is not None else None
            row.expires_at = pending["expires_at"]
            row.kick_on_fail = bool(pending.get("kick_on_fail", True))
            row.max_attempts = int(pending.get("max_attempts", 3))
            row.attempts = int(pending.get("attempts", 0))
            db.session.commit()
    except Exception as exc:
        _log.debug("_save_pending_verification failed: %s", exc)


def _remove_pending_verification(flask_app, chat_id: int, user_id: int):
    """Delete a pending verification from DB. bot_type-scoped — see _save_pending_verification."""
    if not flask_app:
        return
    try:
        with flask_app.app_context():
            from .models import db, PendingVerification
            PendingVerification.query.filter_by(
                chat_id=chat_id, user_id=user_id, bot_type="official",
            ).delete()
            db.session.commit()
    except Exception as exc:
        _log.debug("_remove_pending_verification failed: %s", exc)


def _load_pending_verifications_from_db(flask_app):
    """On startup: load non-expired OFFICIAL-bot verifications from DB into memory dict.

    bot_type-scoped — without this filter, restoring after a restart would also
    load custom bots' in-flight challenges (same shared table) into the official
    bot's own dict, which would then try to manage them with the wrong bot token
    and delete the custom bot's row out from under it.
    """
    if not flask_app:
        return
    try:
        with flask_app.app_context():
            from .models import PendingVerification
            rows = PendingVerification.query.filter(
                PendingVerification.expires_at > datetime.utcnow(),
                PendingVerification.bot_type == "official",
            ).all()
            for row in rows:
                key = f"{row.chat_id}:{row.user_id}"
                _pending_verifications[key] = {
                    "method": row.method,
                    "msg_id": row.msg_id,
                    "answer": row.answer,
                    "expires_at": row.expires_at,
                    "kick_on_fail": row.kick_on_fail,
                    "max_attempts": row.max_attempts,
                    "attempts": row.attempts,
                }
            _log.info("[OfficialBot] Restored %d pending verifications from DB", len(rows))
    except Exception as exc:
        _log.warning("[OfficialBot] Failed to load pending verifications from DB: %s", exc)

# ─── AutoMod patterns — imported from bot_features/moderation.py ─────────────
# _URL_RE, _TELEGRAM_LINK_RE, _EMAIL_RE, _EMOJI_RE, _LANG_RANGES are imported above.
# Spam rate tracker — {"{chat_id}:{user_id}": [datetime, ...]}
_spam_tracker: dict = {}
# Per-(chat,user) cooldown for the OPTIONAL Smart AI Moderation layer.
_official_ai_cooldown: dict = {}
# Slow mode (per-user minimum gap between messages) — distinct from _spam_tracker
# (burst detection). "{chat_id}:{user_id}" → datetime of last ACCEPTED message,
# and a separate tracker for the throttled "please wait" notice.
_official_slow_tracker: dict = {}
_official_slow_warn_tracker: dict = {}
# Per (group,user) cooldown so /ask spam can't flood admin DMs with escalations.
_kb_escalation_cooldown: dict = {}


# ─── Retention for the in-process trackers above ─────────────────────────────
# _spam_tracker / _official_slow_tracker / _official_slow_warn_tracker /
# _official_ai_cooldown / _kb_escalation_cooldown are all keyed per
# (chat, user) — one entry for every member who has ever sent a message in an
# official-bot group — and none of them ever shrank. They grew in step with the
# member base for the life of the process; only a redeploy reclaimed them, which
# is exactly the "slow RAM creep" the Gunicorn worker recycle was hiding.
#
# Eviction is behaviour-preserving by construction: every call site reads these
# as `now - last < window`, so an entry older than the widest window any config
# can express already fails that test and is indistinguishable from a missing
# key. The 24h cutoff is far wider than any real setting (spam windows are
# seconds, slow-mode gaps minutes, the AI and escalation cooldowns ≤ a few
# minutes), so no live cooldown is ever cut short.
#
# _dm_modes is NOT pruned: it holds a mode ("menu"/"assistant"), not a
# timestamp, and dropping an entry would silently kick a user out of assistant
# mode. It is one small int→str pair per user who has ever DM'd the bot.
_TRACKER_TTL_SECONDS = 24 * 3600


def collect_official_cache_sizes() -> dict:
    """Read-only sizes of the trackers above — no eviction. For diagnostics."""
    return {
        "spam_tracker": len(_spam_tracker),
        "slow_tracker": len(_official_slow_tracker),
        "slow_warn_tracker": len(_official_slow_warn_tracker),
        "ai_cooldown": len(_official_ai_cooldown),
        "kb_escalation_cooldown": len(_kb_escalation_cooldown),
        "pending_verifications": len(_pending_verifications),
        "dm_modes": len(_dm_modes),
    }


def prune_official_caches() -> dict:
    """Drop stale entries from the module-level trackers. Never raises.

    Returns post-prune sizes, for the memory diagnostics endpoint.
    """
    cutoff = datetime.utcnow() - timedelta(seconds=_TRACKER_TTL_SECONDS)
    try:
        # _spam_tracker values are LISTS of timestamps, not a single timestamp.
        for key, stamps in list(_spam_tracker.items()):
            if not stamps or max(stamps) < cutoff:
                _spam_tracker.pop(key, None)

        for tracker in (
            _official_slow_tracker,
            _official_slow_warn_tracker,
            _official_ai_cooldown,
            _kb_escalation_cooldown,
        ):
            for key, last in list(tracker.items()):
                if last is None or last < cutoff:
                    tracker.pop(key, None)

        # Pending verifications carry an explicit expires_at and are popped on
        # answer/timeout — but a lost timeout handler (bot restart, loop
        # teardown) orphans the entry. Sweep anything well past expiry.
        for key, val in list(_pending_verifications.items()):
            exp = (val or {}).get("expires_at")
            if exp is None or datetime.utcnow() > exp + timedelta(minutes=10):
                _pending_verifications.pop(key, None)
    except Exception as exc:  # pragma: no cover - defensive
        _log.debug("[OfficialBot] prune_official_caches failed (ignored): %s", exc)

    return {
        "spam_tracker": len(_spam_tracker),
        "slow_tracker": len(_official_slow_tracker),
        "slow_warn_tracker": len(_official_slow_warn_tracker),
        "ai_cooldown": len(_official_ai_cooldown),
        "kb_escalation_cooldown": len(_kb_escalation_cooldown),
        "pending_verifications": len(_pending_verifications),
        "dm_modes": len(_dm_modes),
    }


# ─── Tiny DB helpers ──────────────────────────────────────────────────────────

def _log_event(flask_app, group_id, event_type, message=None, meta=None):
    try:
        with flask_app.app_context():
            from .models import db, BotEvent
            db.session.add(BotEvent(
                telegram_group_id=str(group_id) if group_id else None,
                event_type=event_type,
                message=message,
                metadata_=meta or {},
            ))
            db.session.commit()
    except Exception as exc:
        _log.debug("BotEvent log failed (%s): %s", event_type, exc)


def _upsert_group(flask_app, group_id: str, title: str, username=None):
    try:
        with flask_app.app_context():
            from .models import db, TelegramGroup
            tg = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
            if not tg:
                tg = TelegramGroup(
                    telegram_group_id=group_id, title=title,
                    username=username, bot_status="pending",
                )
                fill_missing_defaults(tg)
                db.session.add(tg)
            else:
                tg.title = title
                # Fill in any setting sections added since this group was first seen.
                fill_missing_defaults(tg)
            db.session.commit()
    except Exception as exc:
        _log.debug("_upsert_group failed: %s", exc)


async def _refresh_permissions(bot, group_id: str, flask_app):
    """Fetch live bot permissions from Telegram and persist them to the DB cache."""
    try:
        me = await bot.get_chat_member(chat_id=int(group_id), user_id=bot.id)
        # Mirror _PERMISSION_DEFS in official_settings.py — only real Telegram API fields.
        perms = {
            "can_delete_messages":    getattr(me, "can_delete_messages",    False) or False,
            "can_restrict_members":   getattr(me, "can_restrict_members",   False) or False,
            "can_pin_messages":       getattr(me, "can_pin_messages",       False) or False,
            "can_manage_chat":        getattr(me, "can_manage_chat",        False) or False,
            "can_invite_users":       getattr(me, "can_invite_users",       False) or False,
            "can_promote_members":    getattr(me, "can_promote_members",    False) or False,
            "can_change_info":        getattr(me, "can_change_info",        False) or False,
            "can_manage_video_chats": getattr(me, "can_manage_video_chats", False) or False,
        }
        with flask_app.app_context():
            from .models import db, TelegramGroup
            tg = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
            if tg:
                tg.bot_permissions = perms
                tg.bot_status = "active"
                db.session.commit()
        return perms
    except Exception as exc:
        _log.debug("_refresh_permissions failed for group %s: %s", group_id, exc)
        return {}


def _bot_username():
    raw = Config.TELEGRAM_BOT_USERNAME or "telegizer_bot"
    return raw.strip().lstrip("@").split("/")[-1]


def _frontend():
    return Config.FRONTEND_URL or "https://telegizer.com"


def _app_link(code="dashboard"):
    """Open the Telegizer Mini App (signed in with Telegram) at a section.

    Same entry point as the profile's "Open App": the bot's Main Mini App via a
    t.me deep link. Works in DMs and groups. A plain website URL opened the site
    in Telegram's browser, logged out. code: see MiniApp resolveStartDestination.
    """
    return f"https://t.me/{_bot_username()}?startapp={code}"


# ─── /start ───────────────────────────────────────────────────────────────────

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type != ChatType.PRIVATE:
        return

    flask_app = context.bot_data.get("flask_app")
    user = update.effective_user
    first = user.first_name or "there"
    frontend = _frontend()
    bot_un = _bot_username()
    args = context.args or []

    _log.info("[OfficialBot] /start from tg_user=%s username=%s args=%s flask_app=%s",
              user.id, user.username, args, "ok" if flask_app else "MISSING")

    # ── Record that this user has started the bot (enables private DMs) ───────
    if flask_app:
        try:
            with flask_app.app_context():
                from .models import db, TelegramBotStarted, User as _U
                TelegramBotStarted.record(user.id)
                # Re-/starting the bot clears a prior "blocked" flag so proactive
                # DMs (if opted-in) can resume — they've plainly un-blocked it.
                _acct = _U.query.filter_by(telegram_user_id=str(user.id)).first()
                if _acct is not None and getattr(_acct, "bot_blocked", False):
                    _acct.bot_blocked = False
                db.session.commit()
        except Exception as _exc:
            _log.debug("TelegramBotStarted.record failed: %s", _exc)

    # ── Handle ?start=eng_<id> / engmy_<id> / englb_<id> engagement deep-link ──
    # Handled inline (single /start handler) so the normal menu below is never
    # shadowed by a competing handler.
    if flask_app and args and (
        args[0].startswith("eng_") or args[0].startswith("engmy_") or args[0].startswith("englb_")
    ):
        try:
            from .engagement_bot import on_start as _eng_on_start
            if await _eng_on_start(update, context, args[0], flask_app=flask_app, lineage="official"):
                return
        except Exception:
            _log.exception("[OfficialBot] engagement deep-link failed")
        return

    # ── Handle ?start=login_<token>: "Continue with Telegram" on the website ──
    if args and args[0].startswith("login_"):
        await _handle_web_login_start(update, args[0][len("login_"):])
        return

    # ── Handle ?start=connect_<code> deep-link ────────────────────────────────
    if args and args[0].startswith("connect_"):
        code = args[0][len("connect_"):]
        if flask_app:
            await _handle_account_connect(update, context, user, flask_app, frontend, bot_un, code)
        else:
            await update.message.reply_text("⚠️ Service temporarily unavailable. Try again shortly.")
        return

    # ── Handle ?start=ref_<code> referral deep-link ───────────────────────────
    # The account doesn't exist yet (it's auto-created when the Mini App opens), so
    # stash the referral code keyed by Telegram user ID for miniapp_auth to consume.
    if flask_app and args and args[0].startswith("ref_"):
        ref_code = args[0][len("ref_"):].strip()
        if ref_code:
            try:
                with flask_app.app_context():
                    from .models import db, TelegramBotStarted
                    # Ignore if this user already has an account (returning user, not a new referral)
                    if not _user_by_tg_id(user.id):
                        TelegramBotStarted.set_pending_referral(user.id, ref_code)
                        db.session.commit()
            except Exception as _exc:
                _log.debug("pending referral capture failed: %s", _exc)

    # ── Regular /start: companion hub ────────────────────────────────────────
    pending_groups = []
    is_linked = False
    email_verified = False
    tg_username_on_account = None

    if flask_app:
        try:
            with flask_app.app_context():
                from .models import TelegramConnectCode, TelegramGroup, User
                website_user = _user_by_tg_id(user.id)
                is_linked = website_user is not None
                if website_user:
                    tg_username_on_account = website_user.email
                    email_verified = bool(getattr(website_user, "email_verified", False))

                codes = TelegramConnectCode.query if False else None  # unused path below
                from .models import TelegramGroupLinkCode
                codes = TelegramGroupLinkCode.query.filter_by(
                    created_by_telegram_user_id=str(user.id),
                    used_at=None,
                ).filter(
                    TelegramGroupLinkCode.expires_at > datetime.utcnow()
                ).all()
                for c in codes:
                    tg = TelegramGroup.query.filter_by(
                        telegram_group_id=c.telegram_group_id
                    ).first()
                    if tg and not tg.owner_user_id:
                        pending_groups.append({
                            "title": tg.title,
                            "code": c.code,
                            "group_id": tg.telegram_group_id,
                        })
        except Exception as exc:
            _log.debug("cmd_start context fetch failed: %s", exc)

    text = (
        f"👋 *Welcome, {first}! I'm your Telegizer control center.*\n\n"
        "Here's what I can do:\n\n"
        "🏘️ *Group Management*\n"
        "• Add groups, set up automod, welcome messages\n"
        "• Track XP, run verification flows\n"
        "• Schedule announcements & digests\n\n"
        "🤖 *Bot Control*\n"
        "• Connect your own Telegram bot\n"
        "• Configure custom commands & auto-replies\n\n"
        "🧠 *AI + Automation*\n"
        "• AI assistant that watches your groups\n"
        "• Smart reminders, meeting capture, task tracking\n\n"
        "Just tap a button below or type a command."
    )

    from .bot_features.bot_ui import build_main_menu
    keyboard = build_main_menu(
        frontend=frontend,
        official_username=bot_un,
        echo_username=Config.ECHO_BOT_USERNAME,
        is_official=True,
        is_linked=is_linked,
        email_verified=email_verified,
        pending_count=len(pending_groups),
    )

    await update.message.reply_text(
        text,
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=keyboard,
    )


_WEB_LOGIN_EXPIRED = ("This sign-in link has expired or was already used.\n\n"
                      "Go back to the website and press Continue with Telegram again.")


async def _handle_web_login_start(update, token):
    """/start login_<token>: ask before signing a browser in. Nothing is approved
    until the person taps Yes, so a forwarded link can't sign anyone in by itself."""
    from .routes.telegram_signin import load_request
    state = load_request(token)
    if not state or state.get("st") != "pending":
        await update.message.reply_text(_WEB_LOGIN_EXPIRED)
        return
    browser = state.get("ua") or "a browser"
    await update.message.reply_text(
        "Sign in to Telegizer on the website?\n\n"
        f"Requested from: {browser}\n\n"
        "Only tap Yes if you just pressed \"Continue with Telegram\" yourself. "
        "If someone sent you this link, tap No: it would sign them in to your account.",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("Yes, sign me in", callback_data=f"tglogin:yes:{token}"),
            InlineKeyboardButton("No", callback_data=f"tglogin:no:{token}"),
        ]]),
    )


async def on_web_login_action(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    parts = (q.data or "").split(":", 2)
    if len(parts) != 3 or update.effective_chat is None or update.effective_chat.type != ChatType.PRIVATE:
        await q.answer()
        return
    _, choice, token = parts
    from .routes.telegram_signin import approve_request, deny_request
    if choice == "yes":
        ok = approve_request(token, q.from_user)
        text = ("Done. Go back to the website: you're being signed in."
                if ok else _WEB_LOGIN_EXPIRED)
    else:
        ok = deny_request(token)
        text = "Cancelled. Nobody was signed in." if ok else _WEB_LOGIN_EXPIRED
    _log.info("[OfficialBot] web login %s tg_user=%s ok=%s", choice, q.from_user.id, ok)
    await q.answer()
    try:
        await q.edit_message_text(text)
    except Exception:  # noqa: BLE001 - message too old to edit: send instead
        await context.bot.send_message(chat_id=update.effective_chat.id, text=text)


async def _handle_account_connect(update, context, user, flask_app, frontend, bot_un, code):
    """Process /start connect_<code>: link Telegram identity to website account."""
    _log.info("[OfficialBot] account_connect attempt tg_user=%s code_prefix=%s", user.id, code[:8])
    linked_email = None
    error_msg = None
    auto_linked_groups = []

    try:
        with flask_app.app_context():
            from .models import db, TelegramConnectCode, User, TelegramGroup, TelegramGroupLinkCode

            tc = TelegramConnectCode.query.filter_by(code=code, used_at=None).filter(
                TelegramConnectCode.expires_at > datetime.utcnow()
            ).first()

            if not tc:
                error_msg = "❌ This link has expired or already been used.\n\nGenerate a new one from *Settings → Connect Telegram* on the website."
            else:
                # Check if this Telegram account is already linked to a different user
                from .models import UserTelegramAccount
                tg_id_str = str(user.id)
                existing = User.query.filter_by(telegram_user_id=tg_id_str).first()
                existing_linked = UserTelegramAccount.query.filter_by(telegram_user_id=tg_id_str).first()
                already_other_user = (
                    (existing and existing.id != tc.user_id) or
                    (existing_linked and existing_linked.user_id != tc.user_id)
                )
                if already_other_user:
                    error_msg = "❌ This Telegram account is already linked to a different Telegizer account.\n\nDisconnect it first from Settings on the website."
                else:
                    website_user = User.query.get(tc.user_id)
                    if not website_user:
                        error_msg = "❌ Website account not found."
                    else:
                        # Backfill legacy primary columns on first connect
                        if not website_user.telegram_user_id:
                            website_user.telegram_user_id = tg_id_str
                            website_user.telegram_username = user.username
                            website_user.telegram_first_name = user.first_name
                            website_user.telegram_connected_at = datetime.utcnow()

                        # Upsert into UserTelegramAccount for all accounts (primary + additional)
                        is_primary = not bool(
                            UserTelegramAccount.query.filter_by(user_id=website_user.id).first()
                        )
                        if not existing_linked or existing_linked.user_id != website_user.id:
                            new_linked = UserTelegramAccount(
                                user_id=website_user.id,
                                telegram_user_id=tg_id_str,
                                telegram_username=user.username,
                                telegram_first_name=user.first_name,
                                is_primary=is_primary,
                            )
                            db.session.add(new_linked)

                        tc.used_at = datetime.utcnow()
                        tc.telegram_user_id = tg_id_str
                        linked_email = website_user.email
                        _log.info("[OfficialBot] account_connect success tg_user=%s linked_to_user_id=%s email=%s",
                                  user.id, website_user.id, linked_email)

                        # Auto-link any pending groups this Telegram user created
                        pending_codes = TelegramGroupLinkCode.query.filter_by(
                            created_by_telegram_user_id=str(user.id),
                            used_at=None,
                        ).filter(
                            TelegramGroupLinkCode.expires_at > datetime.utcnow()
                        ).all()
                        for pc in pending_codes:
                            tg = TelegramGroup.query.filter_by(
                                telegram_group_id=pc.telegram_group_id,
                                owner_user_id=None,
                            ).first()
                            if tg:
                                tg.owner_user_id = website_user.id
                                tg.bot_status = "active"
                                tg.linked_at = datetime.utcnow()
                                tg.linked_via_bot_type = "official"
                                tg.group_context = "group_management"
                                pc.used_at = datetime.utcnow()
                                auto_linked_groups.append(tg.title)

                        db.session.commit()
    except Exception as exc:
        _log.error("Account connect failed for tg user %s: %s", user.id, exc)
        error_msg = "❌ An error occurred. Please try again."

    if error_msg:
        await update.message.reply_text(
            error_msg,
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🖥️ Go to Settings", url=f"{frontend}/settings")],
            ]),
        )
        return

    lines = [
        f"✅ *Telegram connected successfully.*\n\n"
        f"Your Telegram is now linked with your Telegizer account ({linked_email}).\n\n"
        f"• Groups added by you will belong to your account\n"
        f"• Custom bot tokens sent here are saved under your account\n"
        f"• My Groups / My Bots in this bot show only your data"
    ]
    if auto_linked_groups:
        lines.append(f"\n\n🔗 *Auto-linked {len(auto_linked_groups)} pending group(s):*")
        for title in auto_linked_groups[:5]:
            lines.append(f"• {title}")

    await update.message.reply_text(
        "".join(lines),
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("📋 My Groups", url=_app_link("mygroups"))],
            [InlineKeyboardButton("🚀 Open App", url=_app_link("dashboard"))],
        ]),
    )

    _log_event(flask_app, None, "telegram_account_connected",
               f"tg user {user.id} linked to {linked_email}",
               {"telegram_user_id": str(user.id)})


# ─── /help ────────────────────────────────────────────────────────────────────

async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    bot_un = _bot_username()
    frontend = _frontend()
    await update.message.reply_text(
        "*Telegizer Help*\n\n"
        "*How to link your account:*\n"
        f"1. Go to {frontend}/settings → Connect Telegram\n"
        "2. Click the link to open this bot\n"
        "3. Your Telegram is now linked!\n\n"
        "*How to link a group:*\n"
        f"1. Add @{bot_un} to your Telegram group as admin\n"
        "2. Run `/linkgroup` inside the group\n"
        "3. If your account is linked, the group links automatically\n"
        "4. Otherwise, paste the code at Dashboard → Add Group\n\n"
        "*Group commands:*\n"
        "`/linkgroup` — start the link flow (run in group)\n"
        "`/status` — check bot status & permissions\n\n"
        "*Private commands:*\n"
        "`/start` — open companion hub\n\n"
        "*Support:*\n"
        "📢 [Official Channel](https://t.me/telegizer)\n"
        "👥 [Community Group](https://t.me/telegizer_community)\n"
        "✉️ fazalelahi5577@gmail.com\n\n"
        f"Dashboard: {frontend}",
        parse_mode=ParseMode.MARKDOWN,
    )


# ─── 1-B-05: Bot permissions extractor ───────────────────────────────────────

def extract_bot_permissions(bot_member) -> dict:
    """Extract and score bot permissions from a ChatMember object."""
    perms = {
        "can_delete_messages":  getattr(bot_member, "can_delete_messages", False),
        "can_restrict_members": getattr(bot_member, "can_restrict_members", False),
        "can_ban_users":        getattr(bot_member, "can_restrict_members", False),
        "can_pin_messages":     getattr(bot_member, "can_pin_messages", False),
        "can_invite_users":     getattr(bot_member, "can_invite_users", False),
        "can_change_info":      getattr(bot_member, "can_change_info", False),
        "can_manage_chat":      getattr(bot_member, "can_manage_chat", False),
        "can_send_messages":    True,
    }
    score = sum(1 for v in perms.values() if v) / len(perms) * 100
    perms["permission_score"] = int(score)
    if score == 100:
        perms["access_tier"] = "Full Access"
    elif score >= 50:
        perms["access_tier"] = "Partial Access"
    else:
        perms["access_tier"] = "Limited Access"
    return perms


# ─── /linkgroup ───────────────────────────────────────────────────────────────

async def cmd_linkgroup(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Group-only. If the running user has a linked website account the group is
    linked directly.  Otherwise a private code is generated and DMed.
    """
    chat = update.effective_chat
    user = update.effective_user
    flask_app = context.bot_data.get("flask_app")
    frontend = _frontend()

    if chat.type == ChatType.PRIVATE:
        await update.message.reply_text(
            "⚠️ Use `/linkgroup` *inside your Telegram group*, not here.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    if not flask_app:
        await update.message.reply_text("⚠️ Service temporarily unavailable. Try again shortly.")
        return

    # Anonymous admins post via @GroupAnonymousBot, so their real identity (and admin
    # rights) can't be verified and no code can be DMed — guide them to post visibly.
    from .bot_features.bot_ui import is_anonymous_admin, ANON_ADMIN_LINKGROUP_HTML
    if is_anonymous_admin(update):
        await update.message.reply_text(ANON_ADMIN_LINKGROUP_HTML, parse_mode=ParseMode.HTML)
        return

    try:
        cm = await context.bot.get_chat_member(chat.id, user.id)
        if cm.status not in ("creator", "administrator"):
            await update.message.reply_text("❌ Only group admins can link this group.")
            return
    except Exception:
        pass

    # ── 1-B-03: Dashboard-first flow — /linkgroup TLG-XXXXXXXX ────────────────
    args = context.args or []
    if args and args[0].upper().startswith("TLG-"):
        code = args[0].upper()
        with flask_app.app_context():
            from .models import db, TelegramGroup, TelegramGroupLinkCode
            from datetime import datetime

            link_code = TelegramGroupLinkCode.query.filter_by(code=code, used=False).first()
            if not link_code or not link_code.user_id:
                await update.message.reply_text(
                    "❌ Invalid or expired code. Generate a new one at telegizer.com",
                )
                return
            if link_code.expires_at < datetime.utcnow():
                await update.message.reply_text(
                    "❌ This code has expired. Generate a new one at telegizer.com",
                )
                return

            existing = TelegramGroup.query.filter_by(
                telegram_group_id=str(chat.id)
            ).first()
            if existing and existing.owner_user_id:
                await update.message.reply_text("⚠️ This group is already linked to a Telegizer account.")
                return

            # Get bot permissions
            bot_perms = {}
            try:
                bot_member = await context.bot.get_chat_member(chat.id, context.bot.id)
                bot_perms = extract_bot_permissions(bot_member)
            except Exception:
                pass

            member_count = 0
            try:
                member_count = await context.bot.get_chat_member_count(chat.id)
            except Exception:
                pass

            if existing:
                existing.owner_user_id = link_code.user_id
                existing.bot_status = "active"
                existing.linked_at = datetime.utcnow()
                existing.linked_via_bot_type = "official"
                existing.bot_permissions = bot_perms
                existing.member_count = member_count
                group = existing
            else:
                group = TelegramGroup(
                    telegram_group_id=str(chat.id),
                    title=chat.title or "Untitled",
                    username=chat.username,
                    owner_user_id=link_code.user_id,
                    bot_status="active",
                    linked_at=datetime.utcnow(),
                    linked_via_bot_type="official",
                    bot_permissions=bot_perms,
                    member_count=member_count,
                    is_forum=getattr(chat, "is_forum", False),
                    settings={},
                )
                from .group_defaults import fill_missing_defaults
                fill_missing_defaults(group)
                db.session.add(group)

            link_code.used = True
            link_code.used_at = datetime.utcnow()
            db.session.commit()

        await update.message.reply_text(
            f"✅ *{chat.title}* is now linked to your Telegizer dashboard!\n\n"
            f"🚀 [Open App]({_app_link('mygroups')})\n\n"
            "Your bot features are now active. Configure them at telegizer.com",
            parse_mode=ParseMode.MARKDOWN,
        )
        return
    # ── End dashboard-first flow (fall through to bot-generated code flow) ───────

    group_id = str(chat.id)
    group_title = chat.title or "Untitled Group"
    bot_un = _bot_username()

    _log.info("[OfficialBot] /linkgroup from tg_user=%s group=%s (%s)", user.id, group_id, group_title)

    # -- Gather everything needed inside one context block --------------------
    already_linked = False
    linked_user_id = None   # if Telegram account is already linked to website
    code = None             # set when falling back to code flow
    _limit_hit = None       # set to (max_groups, tier) when group limit exceeded
    _limit_tier = None

    with flask_app.app_context():
        from .models import db, TelegramGroup, TelegramGroupLinkCode, User

        # SELECT ... FOR UPDATE prevents two concurrent /linkgroup calls on the
        # same group from both seeing owner_user_id=None and double-linking.
        tg = TelegramGroup.query.filter_by(
            telegram_group_id=group_id
        ).with_for_update().first()
        if not tg:
            tg = TelegramGroup(
                telegram_group_id=group_id, title=group_title,
                username=chat.username, bot_status="pending",
            )
            fill_missing_defaults(tg)
            db.session.add(tg)
            db.session.flush()
        else:
            fill_missing_defaults(tg)

        if tg.owner_user_id and tg.bot_status == "active":
            already_linked = True
            db.session.commit()
        else:
            # Check if this Telegram user has a linked website account
            website_user = _user_by_tg_id(user.id)

            if website_user:
                # Enforce per-tier official group limit before auto-linking
                max_groups = Config.MAX_OFFICIAL_GROUPS.get(website_user.subscription_tier, 3)
                if max_groups != -1:
                    current_count = TelegramGroup.query.filter_by(
                        owner_user_id=website_user.id, is_disabled=False
                    ).count()
                    if current_count >= max_groups:
                        db.session.commit()
                        # Respond outside the context block (set flag)
                        linked_user_id = None
                        _limit_hit = max_groups
                        _limit_tier = website_user.subscription_tier
                    else:
                        _limit_hit = None
                        _limit_tier = None
                else:
                    _limit_hit = None
                    _limit_tier = None

                if _limit_hit is None:
                    # Auto-link: no code exchange needed
                    tg.owner_user_id = website_user.id
                    tg.bot_status = "active"
                    tg.linked_at = datetime.utcnow()
                    tg.linked_via_bot_type = "official"
                    # Expire any leftover codes for this group from this user
                    TelegramGroupLinkCode.query.filter_by(
                        telegram_group_id=group_id,
                        created_by_telegram_user_id=str(user.id),
                        used_at=None,
                    ).update({"expires_at": datetime.utcnow()})
                    db.session.commit()
                    linked_user_id = website_user.id
            else:
                # Code flow
                TelegramGroupLinkCode.query.filter_by(
                    telegram_group_id=group_id,
                    used_at=None,
                ).filter(
                    TelegramGroupLinkCode.expires_at > datetime.utcnow()
                ).update({"expires_at": datetime.utcnow()})

                code = TelegramGroupLinkCode.generate_code()
                while TelegramGroupLinkCode.query.filter_by(code=code).first():
                    code = TelegramGroupLinkCode.generate_code()

                link_code = TelegramGroupLinkCode(
                    code=code,
                    telegram_group_id=group_id,
                    telegram_group_title=group_title,
                    created_by_telegram_user_id=str(user.id),
                    expires_at=datetime.utcnow() + timedelta(minutes=15),
                )
                db.session.add(link_code)
                db.session.commit()

    # -- Send Telegram messages outside the DB context -------------------------
    if _limit_hit is not None:
        await update.message.reply_text(
            f"⚠️ Your {_limit_tier.capitalize()} plan allows {_limit_hit} linked group(s).\n\n"
            f"Upgrade to Pro for unlimited groups at {_frontend()}/billing",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    if already_linked:
        # Still tied to a custom bot that is gone from the group: finish the swap.
        def _adopt():
            with flask_app.app_context():
                from .official_move import adopt_if_replaced
                owner = _user_by_tg_id(user.id)
                return bool(owner) and adopt_if_replaced(group_id, owner.id)
        if await asyncio.to_thread(_adopt):
            await update.message.reply_text("✅ This group is now run by Telegizer. Its settings and XP came along.")
            return
        await update.message.reply_text(
            "✅ This group is already linked to a Telegizer account.\n"
            "Use `/status` to view details.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    if linked_user_id:
        # Auto-linked — minimal group message + DM confirmation
        await update.message.reply_text(
            f"✅ *{group_title}* has been linked to your Telegizer account.\n\n"
            "View it in your dashboard.",
            parse_mode=ParseMode.MARKDOWN,
        )
        try:
            await context.bot.send_message(
                chat_id=user.id,
                text=(
                    f"✅ *Group linked!*\n\n"
                    f"*{group_title}* is now in your dashboard.\n"
                    f"[Open My Groups]({frontend}/my-groups)"
                ),
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("📋 My Groups", url=_app_link("mygroups"))],
                ]),
            )
        except Exception:
            pass
        _log_event(flask_app, group_id, "group_auto_linked",
                   f"Auto-linked by tg user {user.id}",
                   {"telegram_user_id": str(user.id), "website_user_id": linked_user_id})
        return

    # Code flow: post non-revealing group message + DM the code
    _log_event(flask_app, group_id, "link_code_generated",
               f"Code generated by tg user {user.id}",
               {"telegram_user_id": str(user.id)})

    await update.message.reply_text(
        f"✅ *Link request created.*\n\n"
        f"Open @{bot_un} privately to complete secure setup.\n"
        "_Your verification code will only be shown there._",
        parse_mode=ParseMode.MARKDOWN,
    )

    private_text = (
        f"🔐 *Your Group Link Code*\n\n"
        f"Group: *{group_title}*\n\n"
        f"Verification code:\n"
        f"`{code}`\n\n"
        f"⏱ Expires in *15 minutes* — single use only.\n\n"
        f"Paste this code at:\n"
        f"{frontend}/my-groups\n\n"
        f"_Or connect your Telegram account at Settings to skip codes in future._"
    )

    try:
        await context.bot.send_message(
            chat_id=user.id,
            text=private_text,
            parse_mode=ParseMode.MARKDOWN,
        )
    except (Forbidden, BadRequest):
        try:
            await context.bot.send_message(
                chat_id=chat.id,
                text=(
                    f"⚠️ @{user.username or user.first_name}, I couldn't DM you the code.\n\n"
                    f"Please start a private chat with @{bot_un} first, "
                    "then run `/linkgroup` again here."
                ),
                parse_mode=ParseMode.MARKDOWN,
            )
        except Exception:
            pass
    except Exception as exc:
        _log.warning("DM code failed for user %s: %s", user.id, exc)


# ─── /status ──────────────────────────────────────────────────────────────────

async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    flask_app = context.bot_data.get("flask_app")

    if chat.type == ChatType.PRIVATE:
        await update.message.reply_text(
            "Use `/status` *inside your Telegram group*.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    group_id = str(chat.id)
    perms = {}
    if flask_app:
        perms = await _refresh_permissions(context.bot, group_id, flask_app)

    tg = None
    if flask_app:
        try:
            with flask_app.app_context():
                from .models import TelegramGroup
                tg = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
        except Exception:
            pass

    if not tg:
        bot_un = _bot_username()
        await update.message.reply_text(
            "ℹ️ This group is not yet registered.\n"
            f"Run `/linkgroup` here, then open @{bot_un} privately.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    linked = "✅ Linked to dashboard" if tg.owner_user_id else "⏳ Not linked — run /linkgroup"
    missing = [k for k, v in (perms or {}).items() if not v]
    perm_line = "✅ All permissions granted" if not missing else f"⚠️ Missing: {', '.join(missing)}"

    await update.message.reply_text(
        f"*Telegizer Status — {chat.title}*\n\n"
        f"🔗 {linked}\n"
        f"🤖 Bot: {tg.linked_via_bot_type.capitalize()}\n"
        f"🛡️ Permissions: {perm_line}"
        + ("\n\n_Grant admin rights to enable all features._" if missing else ""),
        parse_mode=ParseMode.MARKDOWN,
    )


# ─── Assistant suggestion keyboard helpers ────────────────────────────────────

def _build_suggestion_keyboard(suggestions: list | None) -> InlineKeyboardMarkup | None:
    """
    Build an InlineKeyboardMarkup from a list of {"label": str, "value": str|None}.
    Items with value=None are "Custom…" prompts that dismiss the keyboard.
    Returns None (no keyboard) when suggestions is empty/None.
    """
    if not suggestions:
        return None
    rows = []
    row = []
    for s in suggestions:
        label = s.get("label", "")
        value = s.get("value")
        if value is None:
            # Custom input sentinel — just closes the keyboard, user types freely
            cb = "assist_custom"
        else:
            # Encode: assist_pick:<value> (value max 50 chars to stay within 64-byte limit)
            cb = f"assist_pick:{value[:50]}"
        row.append(InlineKeyboardButton(label, callback_data=cb))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return InlineKeyboardMarkup(rows) if rows else None


async def on_assistant_pick(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handles inline button taps from assistant suggestion keyboards.
    Feeds the tapped value back into process_message() as if the user typed it.
    """
    query = update.callback_query
    await query.answer()

    data = query.data or ""
    flask_app = context.bot_data.get("flask_app")
    tg_user = query.from_user
    chat_id = query.message.chat_id

    if data == "assist_custom":
        await query.edit_message_reply_markup(reply_markup=None)
        await context.bot.send_message(chat_id=chat_id, text="Go ahead — type your response:")
        return

    if not data.startswith("assist_pick:"):
        return

    value = data[len("assist_pick:"):]
    if not value or not flask_app:
        return

    # __done__ sentinel — just close the keyboard silently
    if value == "__done__":
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        return

    if Config.ECHO_BOT_TOKEN:
        _echo_un = (Config.ECHO_BOT_USERNAME or "TelegizerEcho_bot").lstrip("@")
        try:
            await query.edit_message_reply_markup(reply_markup=None)
            await context.bot.send_message(
                chat_id=chat_id,
                text=f"For AI assistance, message @{_echo_un}.",
            )
        except Exception:
            pass
        return

    try:
        await query.edit_message_reply_markup(reply_markup=None)

        with flask_app.app_context():
            from .models import User as _User, BotDMMessage as _BotDM, db as _db
            from .assistant.personal_assistant import process_message as _process_message

            _u = _User.query.filter_by(telegram_user_id=str(tg_user.id)).first()
            if not _u:
                return

            _db.session.add(_BotDM(user_id=_u.id, direction="in", content=value[:4000], intent="assistant_pick"))
            _db.session.commit()

            _result = _process_message(user_id=_u.id, message=value)
            _reply_text = _result.get("reply") or "Got it!"

            _db.session.add(_BotDM(user_id=_u.id, direction="out", content=_reply_text[:4000], intent=_result.get("intent", "general")))
            _db.session.commit()

            # Show selected value as user echo (skip internal sentinels)
            if value not in ("__skip__", "__done__"):
                await context.bot.send_message(chat_id=chat_id, text=f"▶ {value}")

            _keyboard = _build_suggestion_keyboard(_result.get("suggestions"))
            await context.bot.send_message(
                chat_id=chat_id,
                text=_reply_text,
                reply_markup=_keyboard,
            )
    except Exception as exc:
        _log.warning("on_assistant_pick failed: %s", exc)


# ─── Private message handler (bot token submission) ───────────────────────────

async def on_private_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles free-text in private chat: note capture shortcut + bot token submission."""
    if update.effective_chat.type != ChatType.PRIVATE:
        return

    flask_app = context.bot_data.get("flask_app")
    user = update.effective_user
    message = update.message
    frontend = _frontend()

    # ── Email verification flow (email → password → code) takes priority ──────
    from .bot_features import email_verify
    if email_verify.is_active(context):
        if await email_verify.handle_text(update, context, flask_app, _user_by_tg_id):
            return

    # ── Escalation reply: an admin replying to an escalation DM resolves the
    #    event and (if auto-learn is on) saves the answer into the KB. ─────────
    if message and message.reply_to_message and flask_app:
        try:
            from .bot_features.escalation import handle_admin_reply
            matched = handle_admin_reply(
                reply_text=(message.text or ""),
                admin_telegram_id=str(user.id),
                replied_to_message_id=message.reply_to_message.message_id,
                app=flask_app,
            )
            if matched:
                await message.reply_text(
                    "✅ Thanks — your answer was recorded and saved to the knowledge "
                    "base, so the bot can answer this next time."
                )
                return
        except Exception as _exc:
            _log.debug("escalation admin-reply handling failed: %s", _exc)

    # ── Note capture shortcut ─────────────────────────────────────────────────
    _raw = (message.text or "").strip()
    _low = _raw.lower()
    _NOTE_STARTS = ("note this", "save this", "remember this", "note:", "save:")
    if any(_low == s or _low.startswith(s) for s in _NOTE_STARTS):
        content = None
        if message.reply_to_message and message.reply_to_message.text:
            content = message.reply_to_message.text
        else:
            for _pfx in ("note:", "save:"):
                if _low.startswith(_pfx):
                    content = _raw[len(_pfx):].strip()
                    break
        if not content:
            content = _raw
        if content and flask_app:
            try:
                with flask_app.app_context():
                    from .models import User as _User, Note as _Note, db as _db
                    _u = _user_by_tg_id(user.id)
                    if _u:
                        _db.session.add(_Note(user_id=_u.id, content=content[:5000], source="bot", tags=[]))
                        _db.session.commit()
                        await message.reply_text("✓ Saved to your notes.")
                    else:
                        await message.reply_text(
                            "⚠️ Connect your Telegram account on telegizer.com first to save notes."
                        )
            except Exception as _exc:
                _log.warning("Note capture failed: %s", _exc)
        return

    # ── Reminder intent detection ─────────────────────────────────────────────
    _REMINDER_PATS = re.compile(
        r"\b(remind me|set a reminder|reminder for|don.t let me forget|remind|reminder)\b",
        re.IGNORECASE,
    )
    if _REMINDER_PATS.search(_raw) and flask_app:
        try:
            with flask_app.app_context():
                from .models import (
                    User as _User, BotDMMessage as _BotDM,
                    PendingReminderState as _PRS, db as _db,
                )
                _u = _user_by_tg_id(user.id)
                if not _u:
                    await message.reply_text(
                        "⚠️ Connect your Telegram account on the website first."
                    )
                else:
                    # Strip trigger phrase to get the subject
                    _subject = _REMINDER_PATS.sub("", _raw).strip().strip(",. ") or _raw
                    _expires = datetime.utcnow() + timedelta(minutes=10)
                    # Upsert pending state (one per user)
                    _prs = _PRS.query.filter_by(user_id=_u.id).first()
                    if _prs:
                        _prs.subject = _subject[:500]
                        _prs.remind_at = None
                        _prs.expires_at = _expires
                    else:
                        _prs = _PRS(user_id=_u.id, subject=_subject[:500], expires_at=_expires)
                        _db.session.add(_prs)
                    # Log inbound DM
                    _db.session.add(_BotDM(user_id=_u.id, direction="in", content=_raw[:4000], intent="reminder"))
                    _db.session.commit()
                    # Ask when
                    _kb = InlineKeyboardMarkup([
                        [
                            InlineKeyboardButton("30 min", callback_data="remind_time:30m"),
                            InlineKeyboardButton("1 hour", callback_data="remind_time:1h"),
                            InlineKeyboardButton("2 hours", callback_data="remind_time:2h"),
                        ],
                        [
                            InlineKeyboardButton("Today 6 pm", callback_data="remind_time:today18"),
                            InlineKeyboardButton("Tomorrow 9 am", callback_data="remind_time:tmr9"),
                        ],
                    ])
                    _reply = f"⏰ Got it! When should I remind you?\n\n*{_subject[:200]}*"
                    _sent = await message.reply_text(_reply, parse_mode=ParseMode.MARKDOWN, reply_markup=_kb)
                    # Log outbound DM
                    _db.session.add(_BotDM(user_id=_u.id, direction="out", content=_reply[:4000], intent="reminder"))
                    _db.session.commit()
        except Exception as _exc:
            _log.warning("Reminder intent failed: %s", _exc)
        return

    # ── Mode gate: only route to AI if user has activated assistant mode ─────
    # Users in "menu" mode get a nudge to open the menu instead of spamming AI.
    if _get_dm_mode(user.id) != "assistant":
        if Config.ECHO_BOT_TOKEN:
            _echo_un = (Config.ECHO_BOT_USERNAME or "TelegizerEcho_bot").lstrip("@")
            await message.reply_text(
                f"I handle community management.\n\n"
                f"For AI assistance, message @{_echo_un}.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton(f"Open @{_echo_un}", url=f"https://t.me/{_echo_un}")],
                    [InlineKeyboardButton("📋 My Groups", callback_data="menu:my_groups"),
                     InlineKeyboardButton("⚙️ Settings", callback_data="qs:groups")],
                ]),
            )
        else:
            await message.reply_text(
                "Use the menu to navigate, or tap *AI Assistant* to chat with AI.",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🧠 AI Assistant", callback_data="menu:ai_assistant")],
                    [InlineKeyboardButton("📋 My Groups", callback_data="menu:my_groups"),
                     InlineKeyboardButton("⚙️ Settings", callback_data="qs:groups")],
                ]),
            )
        return

    # ── AI assistant routing — only reached when mode == "assistant" ──────────
    if flask_app and _raw:
        _BOT_TOKEN_RE = re.compile(r'\d{9,10}:[A-Za-z0-9_-]{35,}')
        _safe_raw = _BOT_TOKEN_RE.sub("[REDACTED_BOT_TOKEN]", _raw)
        _looks_like_token = bool(_BOT_TOKEN_RE.search(_raw))

        # Don't route bot-token-shaped messages through the assistant.
        # Also covers the case where awaiting_bot_token was lost after a bot restart —
        # if the message pattern matches a Telegram bot token, skip the assistant entirely.
        if not context.user_data.get("awaiting_bot_token") and not _looks_like_token:
            # When Echo is configured Telegizer is community-management only.
            # Redirect any free-text AI conversation to Echo.
            if Config.ECHO_BOT_TOKEN:
                _echo_un = (Config.ECHO_BOT_USERNAME or "TelegizerEcho_bot").lstrip("@")
                try:
                    await message.reply_text(
                        f"I handle community management for your groups.\n\n"
                        f"For AI conversations, message @{_echo_un}.",
                    )
                except Exception:
                    pass
                return

            _reply_text = None
            _keyboard = None
            _unlinked = False
            try:
                with flask_app.app_context():
                    from .models import User as _User, BotDMMessage as _BotDM, db as _db
                    from .assistant.personal_assistant import process_message as _process_message

                    _u = _user_by_tg_id(user.id)
                    if _u:
                        # Clear any expired PendingReminderState so it can't corrupt future sessions
                        try:
                            from .models import PendingReminderState as _PRS
                            _expired = _PRS.query.filter(
                                _PRS.user_id == _u.id,
                                _PRS.expires_at < datetime.utcnow(),
                            ).first()
                            if _expired:
                                _db.session.delete(_expired)
                                _db.session.commit()
                        except Exception:
                            _db.session.rollback()
                        try:
                            _db.session.add(_BotDM(user_id=_u.id, direction="in", content=_safe_raw[:4000], intent="assistant"))
                            _db.session.commit()
                        except Exception:
                            _db.session.rollback()

                        _result = _process_message(user_id=_u.id, message=_safe_raw)
                        _reply_text = _result.get("reply") or "I'm not sure how to help with that."

                        try:
                            _db.session.add(_BotDM(user_id=_u.id, direction="out", content=_reply_text[:4000], intent=_result.get("intent", "general")))
                            _db.session.commit()
                        except Exception:
                            _db.session.rollback()

                        _keyboard = _build_suggestion_keyboard(_result.get("suggestions"))
                    else:
                        _unlinked = True
            except Exception as _exc:
                _log.warning("Assistant DM process_message failed: %s", _exc, exc_info=True)

            # Send reply OUTSIDE the app_context block to isolate Telegram API errors
            if _unlinked:
                try:
                    await message.reply_text(
                        "👋 Hi! To use the Telegizer assistant, connect your Telegram account at telegizer.com/settings.\n\n"
                        "Once linked, I can schedule meetings, save notes, set reminders, and more!",
                        reply_markup=InlineKeyboardMarkup([[
                            InlineKeyboardButton("🔗 Connect Account", url=f"{frontend}/settings"),
                        ]]),
                    )
                except Exception as _exc:
                    _log.warning("Unlinked user reply failed: %s", _exc)
            elif _reply_text:
                # Convert AI markdown (**bold** etc.) to Telegram HTML
                _html = re.sub(r'\*\*([^*\n]+?)\*\*', r'<b>\1</b>', _reply_text)
                _html = re.sub(r'\*([^*\n]+?)\*', r'<i>\1</i>', _html)
                _html = re.sub(r'^#{1,3}\s+(.+)$', r'<b>\1</b>', _html, flags=re.MULTILINE)
                try:
                    await message.reply_text(_html, parse_mode=ParseMode.HTML, reply_markup=_keyboard)
                except Exception:
                    # Strip all formatting and send plain text as last resort
                    try:
                        _plain = re.sub(r'<[^>]+>', '', _html)
                        await message.reply_text(_plain, reply_markup=_keyboard)
                    except Exception as _exc:
                        _log.warning("Assistant DM send failed: %s", _exc)
            else:
                try:
                    await message.reply_text("I had trouble with that. Please try again in a moment.")
                except Exception:
                    pass
            return

    # ── Bot token submission ──────────────────────────────────────────────────
    # If the message looks like a bot token (even after a bot restart that wiped context.user_data),
    # treat it as a token submission attempt.
    _BOT_TOKEN_RE2 = re.compile(r'\d{9,10}:[A-Za-z0-9_-]{35,}')
    _is_token_msg = bool(_BOT_TOKEN_RE2.search(_raw or ""))
    if not context.user_data.get("awaiting_bot_token") and not _is_token_msg:
        return  # nothing left to handle

    # Rate limit: 10 failed attempts per 10 minutes (only failed attempts count)
    now = datetime.utcnow()
    attempts = [t for t in context.user_data.get("bot_token_attempts", [])
                if (now - t).total_seconds() < 600]
    if len(attempts) >= 10:
        await message.reply_text(
            "⚠️ Too many failed attempts. Please wait 10 minutes before trying again."
        )
        return

    token = (message.text or "").strip()

    # Basic format check — token stays visible in chat on failure so user can retry
    if ":" not in token or len(token) < 30:
        context.user_data["bot_token_attempts"] = attempts + [now]
        await message.reply_text(
            "❌ Invalid token format. Expected: `1234567890:AAAA...`\n\nPlease try again.",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("❌ Cancel", callback_data="cancel_bot_token")],
            ]),
        )
        return

    # Only users with linked website accounts may submit tokens
    website_user_id = None
    website_tier = "free"
    if flask_app:
        try:
            with flask_app.app_context():
                from .models import User
                u = _user_by_tg_id(user.id)
                if u:
                    website_user_id = u.id
                    website_tier = u.subscription_tier
        except Exception:
            pass

    if not website_user_id:
        await message.reply_text(
            "❌ Your Telegram account is not linked to a Telegizer account.\n\n"
            "Go to *Settings → Connect Telegram* on the website first.",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🖥️ Go to Settings", url=f"{frontend}/settings")],
            ]),
        )
        return

    # Verify token with Telegram — keep message visible until we know it's valid
    bot_name = None
    bot_username_verified = None
    try:
        resp = _http.get(
            f"https://api.telegram.org/bot{token}/getMe",
            timeout=10,
        )
        result = resp.json()
        if not result.get("ok"):
            context.user_data["bot_token_attempts"] = attempts + [now]
            await message.reply_text(
                "❌ Telegram rejected this token. Please check it is correct and try again.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("❌ Cancel", callback_data="cancel_bot_token")],
                ]),
            )
            return
        tg_data = result.get("result", {})
        bot_name = tg_data.get("first_name")
        bot_username_verified = tg_data.get("username")
    except Exception as exc:
        context.user_data["bot_token_attempts"] = attempts + [now]
        await message.reply_text("❌ Could not reach Telegram to verify the token. Please try again.")
        return

    # Pre-flight: check bot limits
    pre_error = None
    if flask_app:
        try:
            with flask_app.app_context():
                from .models import CustomBot, User as _User
                from .custom_bot_access import decide
                u = _User.query.get(website_user_id)
                mine = CustomBot.query.filter_by(owner_user_id=u.id, bot_username=bot_username_verified).first()
                verdict = decide(u, token.split(":")[0])
                if not mine and not verdict["ok"]:
                    pre_error = f"❌ {verdict['message']}"
        except Exception as exc:
            _log.error("Bot token pre-flight failed (tg user %s): %s", user.id, exc)
            pre_error = "❌ Could not verify quota. Please try again."

    if pre_error:
        context.user_data["awaiting_bot_token"] = False
        await message.reply_text(
            pre_error,
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🚀 Open App", url=_app_link("mybots"))],
                [InlineKeyboardButton("« Back to Menu", callback_data="menu:main")],
            ]),
        )
        return

    # ✅ Token is valid and quota is fine — NOW delete it from chat history
    try:
        await message.delete()
    except Exception:
        pass

    # Store pending token and ask for confirmation — never log the raw token
    context.user_data["pending_bot_token"] = token
    context.user_data["pending_bot_name"] = bot_name
    context.user_data["pending_bot_username"] = bot_username_verified
    context.user_data["awaiting_bot_token"] = False  # stop re-reading plain text

    await context.bot.send_message(
        chat_id=user.id,
        text=(
            f"🗑️ Token deleted from chat for security.\n\n"
            f"🤖 *Confirm bot connection*\n\n"
            f"Name: *{bot_name}*\n"
            f"Username: @{bot_username_verified}\n\n"
            f"Connect this bot to your Telegizer account?"
        ),
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup([
            [
                InlineKeyboardButton("✅ Confirm", callback_data="confirm_bot_token"),
                InlineKeyboardButton("❌ Cancel",  callback_data="cancel_bot_token"),
            ]
        ]),
    )


# ─── Inline keyboard callbacks ────────────────────────────────────────────────

async def on_group_invite_action(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Accept / Reject buttons on a direct team invitation DM (callback_data gti:<a|r>:<invite_id>)."""
    from . import group_invite_flow as _gif
    from .group_access import OFFICIAL_KEY
    await _gif.handle_invite_press(update, context, context.bot_data.get("flask_app"),
                                   bot_key=OFFICIAL_KEY, official=True)


async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    data = query.data
    flask_app = context.bot_data.get("flask_app")
    frontend = _frontend()
    user = update.effective_user
    bot_un = _bot_username()

    # ── official bot verification callbacks ───────────────────────────────────
    if data.startswith("v:"):
        await _handle_verification_callback(update, context)
        return


    await query.answer()

    # Any menu navigation other than (re)entering verification aborts an in-progress
    # email flow, so a later unrelated message isn't mistaken for an email/code.
    if data != "menu:email_verify":
        from .bot_features import email_verify as _ev
        _ev.cancel(context)

    # ── Email verification (optional email+password setup) ────────────────────
    if data == "menu:email_verify":
        from .bot_features import email_verify
        await email_verify.start(update, context, flask_app, _user_by_tg_id)
        return

    # ── Referral screen ───────────────────────────────────────────────────────
    if data == "menu:referral":
        from .bot_features import referral_ui
        await referral_ui.render(query, context, flask_app, _user_by_tg_id, frontend, _bot_username())
        return

    # ── AI Assistant quick-action buttons ─────────────────────────────────────
    if data.startswith("ai:"):
        if Config.ECHO_BOT_TOKEN:
            _echo_un = (Config.ECHO_BOT_USERNAME or "TelegizerEcho_bot").lstrip("@")
            await query.edit_message_text(
                f"AI features are handled by @{_echo_un}.",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("« Back", callback_data="menu:main"),
                ]]),
            )
            return
        _ai_messages = {
            "ai:analyze_day":   "Analyze my day",
            "ai:schedule":      "What's on my schedule?",
            "ai:group_health":  "Any issues in my groups?",
            "ai:remind":        "Remind me",
        }
        _ai_msg = _ai_messages.get(data)
        if _ai_msg and flask_app:
            try:
                with flask_app.app_context():
                    from .models import User as _User
                    from .assistant.personal_assistant import process_message as _pm
                    _wu = _user_by_tg_id(user.id)
                    if _wu:
                        _result = _pm(_wu.id, _ai_msg)
                        _reply = _result.get("reply") or "I'm here — just type your question!"
                        await query.edit_message_text(
                            _reply,
                            parse_mode=ParseMode.MARKDOWN,
                            reply_markup=InlineKeyboardMarkup([
                                [InlineKeyboardButton("« Back to Menu", callback_data="menu:main")],
                            ]),
                        )
                        return
            except Exception as _e:
                _log.warning("AI quick-action failed: %s", _e)
        await query.edit_message_text(
            "Just type your message below and I'll respond! 👇",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("« Back", callback_data="menu:main")],
            ]),
        )
        return

    # ── remind_time: user picked when ────────────────────────────────────────
    if data.startswith("remind_time:"):
        _slot = data.split(":", 1)[1]
        if flask_app:
            try:
                with flask_app.app_context():
                    from .models import User as _User, PendingReminderState as _PRS, BotDMMessage as _BotDM, db as _db
                    _u = _user_by_tg_id(user.id)
                    _prs = _PRS.query.filter_by(user_id=_u.id).first() if _u else None
                    if not _u or not _prs:
                        await query.edit_message_text("⚠️ Session expired. Please start over.")
                        return
                    _now = datetime.utcnow()
                    if _slot == "30m":
                        _t = _now + timedelta(minutes=30)
                    elif _slot == "1h":
                        _t = _now + timedelta(hours=1)
                    elif _slot == "2h":
                        _t = _now + timedelta(hours=2)
                    elif _slot == "today18":
                        _t = _now.replace(hour=18, minute=0, second=0, microsecond=0)
                        if _t <= _now:
                            _t += timedelta(days=1)
                    else:  # tmr9
                        _t = (_now + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
                    _prs.remind_at = _t
                    _db.session.commit()
                    _kb = InlineKeyboardMarkup([
                        [
                            InlineKeyboardButton("Once", callback_data="remind_freq:1"),
                            InlineKeyboardButton("2× (15 min early too)", callback_data="remind_freq:2"),
                            InlineKeyboardButton("3× (30/15/0)", callback_data="remind_freq:3"),
                        ],
                    ])
                    _msg = f"How many times should I remind you?\n\n*{_prs.subject[:200]}*\nat {_t.strftime('%H:%M UTC')}"
                    await query.edit_message_text(_msg, parse_mode=ParseMode.MARKDOWN, reply_markup=_kb)
                    _db.session.add(_BotDM(user_id=_u.id, direction="out", content=_msg[:4000], intent="reminder"))
                    _db.session.commit()
            except Exception as _exc:
                _log.warning("remind_time callback failed: %s", _exc)
        return

    # ── remind_freq: user picked frequency → create WorkspaceReminder(s) ─────
    if data.startswith("remind_freq:"):
        _freq = int(data.split(":", 1)[1])
        if flask_app:
            try:
                with flask_app.app_context():
                    from .models import (
                        User as _User, PendingReminderState as _PRS,
                        WorkspaceReminder as _WR, BotDMMessage as _BotDM, db as _db,
                    )
                    _u = _user_by_tg_id(user.id)
                    _prs = _PRS.query.filter_by(user_id=_u.id).first() if _u else None
                    if not _u or not _prs or not _prs.remind_at:
                        await query.edit_message_text("⚠️ Session expired. Please start over.")
                        return
                    _base = _prs.remind_at
                    _offsets = {1: [timedelta(0)], 2: [timedelta(minutes=-15), timedelta(0)], 3: [timedelta(minutes=-30), timedelta(minutes=-15), timedelta(0)]}
                    for _off in _offsets.get(_freq, [timedelta(0)]):
                        _fire = _base + _off
                        if _fire > datetime.utcnow():
                            _db.session.add(_WR(
                                owner_user_id=_u.id,
                                reminder_text=_prs.subject,
                                remind_at=_fire,
                                is_delivered=False,
                            ))
                    _db.session.delete(_prs)
                    _db.session.commit()
                    _confirm = f"✅ Reminder set for *{_base.strftime('%H:%M UTC')}*!\n\n_{_prs.subject[:200]}_"
                    await query.edit_message_text(_confirm, parse_mode=ParseMode.MARKDOWN)
                    _db.session.add(_BotDM(user_id=_u.id, direction="out", content=_confirm[:4000], intent="reminder"))
                    _db.session.commit()
            except Exception as _exc:
                _log.warning("remind_freq callback failed: %s", _exc)
        return

    # ── cancel bot token submission ───────────────────────────────────────────
    if data == "cancel_bot_token":
        context.user_data["awaiting_bot_token"] = False
        context.user_data.pop("pending_bot_token", None)
        context.user_data.pop("pending_bot_username", None)
        context.user_data.pop("pending_bot_name", None)
        await _render_main_menu(query, user, flask_app, frontend)
        return

    # ── confirm bot token (after confirmation prompt) ─────────────────────────
    if data == "confirm_bot_token":
        token = context.user_data.pop("pending_bot_token", None)
        bot_name = context.user_data.pop("pending_bot_name", None)
        bot_username_verified = context.user_data.pop("pending_bot_username", None)

        if not token or not bot_username_verified:
            await query.answer("Session expired. Please try again.", show_alert=True)
            await _render_main_menu(query, user, flask_app, frontend)
            return

        website_user_id = None
        if flask_app:
            try:
                with flask_app.app_context():
                    from .models import User as _User
                    u = _user_by_tg_id(user.id)
                    if u:
                        website_user_id = u.id
            except Exception:
                pass

        if not website_user_id:
            await query.answer("Account not linked.", show_alert=True)
            return

        save_error = None
        if flask_app:
            try:
                with flask_app.app_context():
                    from .models import User as _User
                    from . import custom_bot_connect as _cbc
                    u = _User.query.get(website_user_id)
                    try:
                        _cbc.connect(u, token, {"username": bot_username_verified, "first_name": bot_name}, flask_app)
                        _log_event(flask_app, None, "custom_bot_added_via_telegram",
                                   f"@{bot_username_verified} confirmed by tg user {user.id}",
                                   {"bot_username": bot_username_verified, "telegram_user_id": str(user.id)})
                    except _cbc.Refused as no:
                        save_error = f"❌ {no.message}"
            except Exception as exc:
                _log.error("Bot confirm-save failed (tg user %s): %s", user.id, exc)
                save_error = "❌ Failed to save. Please try the website dashboard."

        if save_error:
            await query.edit_message_text(
                save_error,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🚀 Open App", url=_app_link("mybots"))],
                    [InlineKeyboardButton("« Back", callback_data="menu:main")],
                ]),
            )
            return

        await query.edit_message_text(
            f"✅ *@{bot_username_verified} connected!*\n\n"
            f"*{bot_name}* is now powered by Telegizer. View it in My Bots.",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🤖 View My Bots", url=_app_link("mybots"))],
                [InlineKeyboardButton("« Back to Menu", callback_data="menu:main")],
            ]),
        )
        return

    # ── account info ──────────────────────────────────────────────────────────
    if data == "menu:account_info":
        tg_email = None
        if flask_app:
            try:
                with flask_app.app_context():
                    from .models import User
                    u = _user_by_tg_id(user.id)
                    if u:
                        tg_email = u.email
            except Exception:
                pass
        text = (
            f"✅ *Account Connected*\n\n"
            f"Your Telegram is linked to: `{tg_email}`\n\n"
            f"Groups you add will appear in your dashboard automatically."
        ) if tg_email else (
            "ℹ️ No Telegizer account linked.\n\n"
            f"Visit {frontend}/settings to connect."
        )
        await query.edit_message_text(
            text,
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🚀 Open App", url=_app_link("dashboard"))],
                [InlineKeyboardButton("⚙️ Settings", url=_app_link("settings"))],
                [InlineKeyboardButton("« Back", callback_data="menu:main")],
            ]),
        )
        return

    # ── pending_groups ────────────────────────────────────────────────────────
    if data == "menu:pending_groups":
        pending = []
        if flask_app:
            try:
                with flask_app.app_context():
                    from .models import TelegramGroupLinkCode, TelegramGroup
                    codes = TelegramGroupLinkCode.query.filter_by(
                        created_by_telegram_user_id=str(user.id),
                        used_at=None,
                    ).filter(
                        TelegramGroupLinkCode.expires_at > datetime.utcnow()
                    ).all()
                    for c in codes:
                        tg = TelegramGroup.query.filter_by(
                            telegram_group_id=c.telegram_group_id
                        ).first()
                        if tg and not tg.owner_user_id:
                            pending.append({"title": tg.title, "code": c.code})
            except Exception:
                pass

        if not pending:
            text = (
                "✅ *No groups awaiting setup.*\n\n"
                "All your groups are already linked, or your codes have expired.\n"
                "Run `/linkgroup` in a group to generate a new code."
            )
            keyboard = [[InlineKeyboardButton("« Back", callback_data="menu:main")]]
        else:
            lines = ["*Groups Awaiting Setup*\n"]
            for p in pending:
                lines.append(f"• *{p['title']}*")
            lines.append("\nTap a group to see its code.")
            text = "\n".join(lines)

            code_buttons = [
                [InlineKeyboardButton(
                    f"📋 {p['title']}",
                    callback_data=f"show_code:{p['code']}",
                )]
                for p in pending[:5]
            ]
            keyboard = code_buttons + [
                [InlineKeyboardButton("🚀 Open App", url=_app_link("mygroups"))],
                [InlineKeyboardButton("➕ Add Another Group", callback_data="menu:add_group")],
                [InlineKeyboardButton("« Back", callback_data="menu:main")],
            ]

        await query.edit_message_text(
            text, parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup(keyboard),
        )

    # ── show individual code ──────────────────────────────────────────────────
    elif data.startswith("show_code:"):
        code = data.split(":", 1)[1]
        valid = False
        group_title = ""
        if flask_app:
            try:
                with flask_app.app_context():
                    from .models import TelegramGroupLinkCode
                    lc = TelegramGroupLinkCode.query.filter_by(
                        code=code,
                        created_by_telegram_user_id=str(user.id),
                        used_at=None,
                    ).filter(
                        TelegramGroupLinkCode.expires_at > datetime.utcnow()
                    ).first()
                    if lc:
                        valid = True
                        group_title = lc.telegram_group_title or ""
            except Exception:
                pass

        if not valid:
            await query.edit_message_text(
                "⚠️ This code has expired or already been used. "
                "Run `/linkgroup` in the group again.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("« Back", callback_data="menu:pending_groups")]
                ]),
            )
            return

        await query.edit_message_text(
            f"🔐 *Link Code for {group_title}*\n\n"
            f"`{code}`\n\n"
            f"Paste this at:\n{frontend}/my-groups\n\n"
            "_Single use · expires in 15 min_",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🚀 Open App", url=_app_link("mygroups"))],
                [InlineKeyboardButton("« Back", callback_data="menu:pending_groups")],
            ]),
        )

    # ── my_groups ─────────────────────────────────────────────────────────────
    elif data == "menu:my_groups":
        groups = []
        is_linked = False
        if flask_app:
            try:
                with flask_app.app_context():
                    from .models import User, TelegramGroup
                    wu = _user_by_tg_id(user.id)
                    is_linked = wu is not None
                    if wu:
                        groups = TelegramGroup.query.filter_by(
                            owner_user_id=wu.id, is_disabled=False,
                        ).order_by(TelegramGroup.linked_at.desc()).limit(10).all()
                        groups = [{"title": g.title, "status": g.bot_status,
                                   "group_id": g.telegram_group_id,
                                   "cmd_count": len(g.custom_commands)} for g in groups]
            except Exception:
                pass

        if not is_linked:
            await query.edit_message_text(
                "📋 *My Groups*\n\n"
                "Connect your Telegizer website account to see your groups here.",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔗 Connect Account", url=f"{frontend}/settings")],
                    [InlineKeyboardButton("« Back", callback_data="menu:main")],
                ]),
            )
            return

        if not groups:
            text = (
                "📋 *My Groups*\n\n"
                "You have no linked groups yet.\n"
                "Add the bot to a group and run `/linkgroup` to get started."
            )
            keyboard = [
                [InlineKeyboardButton("➕ Add Group", callback_data="menu:add_group")],
                [InlineKeyboardButton("🚀 Open App", url=_app_link("mygroups"))],
                [InlineKeyboardButton("« Back", callback_data="menu:main")],
            ]
        else:
            status_icon = {"active": "🟢", "pending": "🟡", "removed": "🔴", "disabled": "⛔"}
            lines = ["📋 *My Linked Groups*\n"]
            for g in groups:
                icon = status_icon.get(g["status"], "⚪")
                cmd_txt = f" · {g['cmd_count']} cmd" if g["cmd_count"] else ""
                lines.append(f"{icon} *{g['title']}*{cmd_txt}")
            text = "\n".join(lines)
            keyboard = [
                [InlineKeyboardButton("🚀 Manage in App", url=_app_link("mygroups"))],
                [InlineKeyboardButton("➕ Add Another Group", callback_data="menu:add_group")],
                [InlineKeyboardButton("« Back", callback_data="menu:main")],
            ]

        await query.edit_message_text(
            text,
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup(keyboard),
        )

    # ── add_group ─────────────────────────────────────────────────────────────
    elif data == "menu:add_group":
        add_url = f"https://t.me/{bot_un}?startgroup=setup"
        await query.edit_message_text(
            "*Add Group to Telegizer*\n\n"
            "1️⃣ Add the bot to your group using the button below\n"
            "2️⃣ In the group, run `/linkgroup`\n"
            "3️⃣ If your account is connected, it links automatically\n"
            "   Otherwise paste the code from here into the Dashboard",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("➕ Add Bot to Group", url=add_url)],
                [InlineKeyboardButton("🚀 Add Group in App", url=_app_link("mygroups"))],
                [InlineKeyboardButton("« Back", callback_data="menu:main")],
            ]),
        )

    # ── advanced ──────────────────────────────────────────────────────────────
    elif data == "menu:advanced":
        # Advanced Options now only contains Settings — My Bots and Connect Own Bot
        # are surfaced on the main menu directly.
        await query.edit_message_text(
            "*Settings*",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("⚙️ Account Settings", url=_app_link("settings"))],
                [InlineKeyboardButton("« Back", callback_data="menu:main")],
            ]),
        )

    elif data == "menu:my_bots":
        custom_bots_list = []
        is_linked = False
        if flask_app:
            try:
                with flask_app.app_context():
                    from .models import User, CustomBot
                    wu = _user_by_tg_id(user.id)
                    is_linked = wu is not None
                    if wu:
                        custom_bots_list = CustomBot.query.filter_by(
                            owner_user_id=wu.id,
                        ).order_by(CustomBot.created_at.desc()).limit(10).all()
                        custom_bots_list = [{"username": b.bot_username, "name": b.bot_name,
                                             "status": b.status,
                                             "groups": len(b.linked_groups)} for b in custom_bots_list]
            except Exception:
                pass

        if not is_linked:
            await query.edit_message_text(
                "🤖 *My Bots*\n\n"
                "Connect your Telegizer website account to see your bots here.",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔗 Connect Account", url=f"{frontend}/settings")],
                    [InlineKeyboardButton("« Back", callback_data="menu:main")],
                ]),
            )
            return

        status_icon = {"active": "🟢", "inactive": "🟡", "error": "🔴"}
        lines = [
            "🤖 *My Bots*\n",
            "🟢 *Official Telegizer Bot* (shared · always active)",
        ]
        if custom_bots_list:
            lines.append("\n*Custom Bots:*")
            for b in custom_bots_list:
                icon = status_icon.get(b["status"], "⚪")
                grp_txt = f" · {b['groups']} group{'s' if b['groups'] != 1 else ''}" if b["groups"] else ""
                lines.append(f"{icon} @{b['username']}{grp_txt}")
        else:
            lines.append("\n_No custom bots connected yet._")

        await query.edit_message_text(
            "\n".join(lines),
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🤖 Manage Bots", url=_app_link("mybots"))],
                [InlineKeyboardButton("🔌 Connect Own Bot", callback_data="menu:connect_bot")],
                [InlineKeyboardButton("« Back", callback_data="menu:main")],
            ]),
        )

    elif data == "menu:connect_bot":
        # Check website account is linked before accepting a token
        is_linked = False
        if flask_app:
            try:
                with flask_app.app_context():
                    from .models import User
                    u = _user_by_tg_id(user.id)
                    is_linked = u is not None
            except Exception:
                pass

        if not is_linked:
            await query.edit_message_text(
                "*Connect Your Own Bot*\n\n"
                "⚠️ You need to link your Telegram account to a Telegizer website account first.\n\n"
                "Go to *Settings → Connect Telegram* on the website, then come back here.",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🖥️ Go to Settings", url=f"{frontend}/settings")],
                    [InlineKeyboardButton("« Back", callback_data="menu:main")],
                ]),
            )
            return

        context.user_data["awaiting_bot_token"] = True
        await query.edit_message_text(
            "*Connect Your Own Bot*\n\n"
            "Paste your *BotFather token* in the next message.\n\n"
            "⚠️ Your message will be deleted immediately after processing.\n"
            "Format: `1234567890:AAAA...`",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("❌ Cancel", callback_data="cancel_bot_token")],
            ]),
        )

    elif data == "menu:support":
        await query.edit_message_text(
            "*Telegizer Support*\n\n"
            "Here's how to get help:\n\n"
            "📢 *Official Channel* — product updates & announcements\n"
            "👥 *Community Group* — get help from other users\n"
            "✉️ *Email Support* — fazalelahi5577@gmail.com",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("📢 Official Channel", url="https://t.me/telegizer")],
                [InlineKeyboardButton("👥 Community Group", url="https://t.me/telegizer_community")],
                [InlineKeyboardButton("✉️ Email Support", url="https://mail.google.com/mail/?view=cm&to=fazalelahi5577@gmail.com&su=Telegizer+Support")],
                [InlineKeyboardButton("« Back", callback_data="menu:main")],
            ]),
        )

    elif data == "menu:ai_assistant":
        if Config.ECHO_BOT_TOKEN:
            _echo_un = (Config.ECHO_BOT_USERNAME or "TelegizerEcho_bot").lstrip("@")
            await query.edit_message_text(
                f"🧠 *AI Assistant*\n\n"
                f"AI features are handled by @{_echo_un}.\n\n"
                f"Open Echo to chat, set reminders, manage tasks, and more.",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton(f"Open @{_echo_un}", url=f"https://t.me/{_echo_un}")],
                    [InlineKeyboardButton("« Back to Menu", callback_data="menu:main")],
                ]),
            )
            return
        _set_dm_mode(query.from_user.id, "assistant")
        await query.edit_message_text(
            "🧠 *AI Assistant — Active*\n\n"
            "I'm your AI co-pilot. Just type anything naturally right here.\n\n"
            "*Productivity:*\n"
            "• \"Schedule a meeting with Ahmed Friday 3pm\"\n"
            "• \"Remind me to send the proposal tomorrow morning\"\n"
            "• \"Create task: review analytics report — high priority\"\n\n"
            "*Workspace:*\n"
            "• \"What's happening in my groups?\"\n"
            "• \"Analyze my day\"\n"
            "• \"Any issues I should fix?\"\n\n"
            "Type freely — I'll reply below. Tap *Back to Menu* when done.",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("🧠 Analyze My Day", callback_data="ai:analyze_day"),
                    InlineKeyboardButton("📅 My Schedule", callback_data="ai:schedule"),
                ],
                [
                    InlineKeyboardButton("👥 Group Health", callback_data="ai:group_health"),
                    InlineKeyboardButton("⏰ Set Reminder", callback_data="ai:remind"),
                ],
                [InlineKeyboardButton("« Back to Menu", callback_data="menu:exit_assistant")],
            ]),
        )

    elif data == "menu:exit_assistant":
        _set_dm_mode(query.from_user.id, "menu")
        _frontend_url = _frontend()
        await query.edit_message_text(
            "👋 *Telegizer Main Menu*\n\n"
            "AI assistant mode is off. Choose an option or use /start anytime.",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("➕ Add Group", callback_data="menu:add_group"),
                    InlineKeyboardButton("📋 My Groups", callback_data="menu:my_groups"),
                ],
                [
                    InlineKeyboardButton("🧠 AI Assistant", callback_data="menu:ai_assistant"),
                    InlineKeyboardButton("⚡ Automations", url=f"{_frontend_url}/workspace/automations"),
                ],
                [
                    InlineKeyboardButton("💬 Support", callback_data="menu:support"),
                    InlineKeyboardButton("⚙️ Quick Settings", callback_data="qs:groups"),
                ],
            ]),
        )

    elif data == "menu:main":
        await _render_main_menu(query, user, flask_app, frontend)

    elif data.startswith("qs:"):
        await _handle_qs_callback(query, user, data, flask_app, frontend)


# ── Quick Settings inline toggle panel ────────────────────────────────────────

_QS_FEATURES = [
    ("automod",       "automod.enabled",                   "🛡 AutoMod"),
    ("verification",  "verification.enabled",              "✅ Verification"),
    ("welcome",       "welcome.enabled",                   "👋 Welcome Messages"),
    ("levels",        "levels.enabled",                    "📊 XP / Levels"),
    ("ai_reply",      "knowledge_base.auto_reply_enabled", "🤖 AI Auto-Reply"),
]


def _qs_get(settings: dict, dotkey: str) -> bool:
    val = settings
    for k in dotkey.split("."):
        val = val.get(k, {}) if isinstance(val, dict) else {}
    return bool(val)


def _qs_set(settings: dict, dotkey: str, value: bool) -> dict:
    import copy
    s = copy.deepcopy(settings) if settings else {}
    keys = dotkey.split(".")
    node = s
    for k in keys[:-1]:
        node = node.setdefault(k, {})
    node[keys[-1]] = value
    return s


def _qs_toggle_keyboard(group_id: int, settings: dict, frontend: str) -> InlineKeyboardMarkup:
    rows = []
    for feat_key, dotkey, label in _QS_FEATURES:
        on = _qs_get(settings, dotkey)
        state = "🟢 ON" if on else "🔴 OFF"
        rows.append([InlineKeyboardButton(
            f"{label}  {state}",
            callback_data=f"qs:toggle:{group_id}:{feat_key}",
        )])
    rows.append([InlineKeyboardButton("🌐 Full Settings on Web", url=f"{frontend}/groups/{group_id}")])
    rows.append([InlineKeyboardButton("« Back", callback_data="menu:main")])
    return InlineKeyboardMarkup(rows)


async def _handle_qs_callback(query, user, data: str, flask_app, frontend: str):
    parts = data.split(":")

    if data == "qs:groups":
        groups = []
        if flask_app:
            try:
                with flask_app.app_context():
                    from .models import TelegramGroup
                    wu = _user_by_tg_id(user.id)
                    if wu:
                        gs = TelegramGroup.query.filter_by(
                            owner_user_id=wu.id, is_disabled=False,
                        ).order_by(TelegramGroup.linked_at.desc()).limit(10).all()
                        groups = [{"id": g.id, "title": g.title or f"Group {g.id}"} for g in gs]
            except Exception as exc:
                _log.warning("qs:groups load failed: %s", exc)

        if not groups:
            await query.edit_message_text(
                "⚙️ *Quick Settings*\n\nNo groups linked yet.\n"
                "Add @TelegizerBot to a group and run /linkgroup first.",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("« Back", callback_data="menu:main")],
                ]),
            )
            return

        if len(groups) == 1:
            await _handle_qs_callback(query, user, f"qs:group:{groups[0]['id']}", flask_app, frontend)
            return

        rows = [[InlineKeyboardButton(g["title"], callback_data=f"qs:group:{g['id']}")] for g in groups]
        rows.append([InlineKeyboardButton("« Back", callback_data="menu:main")])
        await query.edit_message_text(
            "⚙️ *Quick Settings*\n\nChoose a group to configure:",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup(rows),
        )
        return

    if len(parts) == 3 and parts[1] == "group":
        group_id = int(parts[2])
        settings = {}
        title = ""
        if flask_app:
            try:
                with flask_app.app_context():
                    from .models import TelegramGroup
                    g = TelegramGroup.query.get(group_id)
                    if not g:
                        await query.edit_message_text("⚠️ Group not found.")
                        return
                    settings = dict(g.settings or {})
                    title = g.title or f"Group {group_id}"
            except Exception as exc:
                _log.warning("qs:group load failed: %s", exc)
                await query.edit_message_text("⚠️ Could not load group settings.")
                return

        await query.edit_message_text(
            f"⚙️ *Quick Settings — {title}*\n\nTap any feature to toggle it on/off instantly:",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=_qs_toggle_keyboard(group_id, settings, frontend),
        )
        return

    if len(parts) == 4 and parts[1] == "toggle":
        group_id = int(parts[2])
        feat_key = parts[3]
        dotkey = next((d for k, d, _ in _QS_FEATURES if k == feat_key), None)
        if not dotkey:
            await query.answer("Unknown feature.", show_alert=True)
            return

        new_val = False
        settings = {}
        title = ""
        if flask_app:
            try:
                with flask_app.app_context():
                    from .models import db, TelegramGroup
                    from sqlalchemy.orm.attributes import flag_modified
                    g = TelegramGroup.query.get(group_id)
                    if not g:
                        await query.answer("Group not found.", show_alert=True)
                        return
                    settings = dict(g.settings or {})
                    new_val = not _qs_get(settings, dotkey)
                    g.settings = _qs_set(settings, dotkey, new_val)
                    flag_modified(g, "settings")
                    db.session.commit()
                    settings = dict(g.settings)
                    title = g.title or f"Group {group_id}"
            except Exception as exc:
                _log.warning("qs:toggle failed: %s", exc)
                await query.answer("Failed to save. Try again.", show_alert=True)
                return

        label = next((l for k, _, l in _QS_FEATURES if k == feat_key), feat_key)
        await query.answer(f"{label} {'enabled' if new_val else 'disabled'}")
        await query.edit_message_text(
            f"⚙️ *Quick Settings — {title}*\n\nTap any feature to toggle it on/off instantly:",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=_qs_toggle_keyboard(group_id, settings, frontend),
        )
        return

    await query.answer("Unknown action.", show_alert=True)


async def _render_main_menu(query, user, flask_app, frontend):
    pending_count = 0
    is_linked = False
    email_verified = False
    if flask_app:
        try:
            with flask_app.app_context():
                from .models import TelegramGroupLinkCode, TelegramGroup, User
                wu = _user_by_tg_id(user.id)
                is_linked = wu is not None
                email_verified = bool(wu and getattr(wu, "email_verified", False))
                codes = TelegramGroupLinkCode.query.filter_by(
                    created_by_telegram_user_id=str(user.id),
                    used_at=None,
                ).filter(
                    TelegramGroupLinkCode.expires_at > datetime.utcnow()
                ).all()
                for c in codes:
                    tg = TelegramGroup.query.filter_by(
                        telegram_group_id=c.telegram_group_id
                    ).first()
                    if tg and not tg.owner_user_id:
                        pending_count += 1
        except Exception:
            pass

    from .bot_features.bot_ui import build_main_menu
    keyboard = build_main_menu(
        frontend=frontend,
        official_username=_bot_username(),
        echo_username=Config.ECHO_BOT_USERNAME,
        is_official=True,
        is_linked=is_linked,
        email_verified=email_verified,
        pending_count=pending_count,
    )
    await query.edit_message_text(
        "*Telegizer — Telegram Growth & Management Hub*\n\nWhat would you like to do?",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=keyboard,
    )


# ─── Group membership events ──────────────────────────────────────────────────

async def on_my_chat_member(update: Update, context: ContextTypes.DEFAULT_TYPE):
    flask_app = context.bot_data.get("flask_app")
    chat = update.effective_chat
    if not chat or chat.type == ChatType.PRIVATE:
        return

    my_member = update.my_chat_member
    if not my_member:
        return

    new_status = my_member.new_chat_member.status
    group_id = str(chat.id)
    group_title = chat.title or "Untitled Group"
    added_by = str(my_member.from_user.id) if my_member.from_user else None
    bot_un = _bot_username()

    if new_status in ("member", "administrator"):
        _upsert_group(flask_app, group_id, group_title, chat.username)
        _log_event(flask_app, group_id, "bot_added",
                   f"Bot added to {group_title}",
                   {"added_by_telegram_id": added_by})
        if flask_app:
            await _refresh_permissions(context.bot, group_id, flask_app)

        auto_linked = False
        limit_hit = False

        # Try to auto-link the group when the adder has a linked website account.
        if flask_app and added_by:
            try:
                with flask_app.app_context():
                    from .models import db, TelegramGroup, TelegramGroupLinkCode
                    from datetime import datetime as _dt
                    website_user = _user_by_tg_id(added_by)
                    if website_user:
                        max_groups = Config.MAX_OFFICIAL_GROUPS.get(website_user.subscription_tier, 3)
                        current_count = TelegramGroup.query.filter_by(
                            owner_user_id=website_user.id, is_disabled=False
                        ).count()
                        if max_groups != -1 and current_count >= max_groups:
                            limit_hit = True
                            try:
                                await context.bot.send_message(
                                    chat_id=int(added_by),
                                    text=(
                                        f"⚠️ *Group limit reached*\n\n"
                                        f"You've added the bot to *{group_title}* but your "
                                        f"{website_user.subscription_tier.capitalize()} plan allows "
                                        f"{max_groups} linked group(s).\n\n"
                                        f"To link this group, upgrade your plan or unlink an "
                                        f"existing group from the dashboard."
                                    ),
                                    parse_mode=ParseMode.MARKDOWN,
                                )
                            except Exception:
                                pass
                        else:
                            tg = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
                            if tg:
                                tg.owner_user_id = website_user.id
                                tg.bot_status = "active"
                                tg.linked_at = _dt.utcnow()
                                tg.linked_via_bot_type = "official"
                                TelegramGroupLinkCode.query.filter_by(
                                    telegram_group_id=group_id,
                                    created_by_telegram_user_id=str(added_by),
                                    used_at=None,
                                ).update({"expires_at": _dt.utcnow()})
                                db.session.commit()
                                auto_linked = True
                                _log_event(flask_app, group_id, "group_auto_linked",
                                           f"Group auto-linked to user {website_user.id}",
                                           {"telegram_user_id": added_by})
                            else:
                                _log.warning(
                                    "Auto-link skipped for group %s: no TelegramGroup "
                                    "row (upsert must have failed)", group_id,
                                )
                    else:
                        # The most common reason a group never reaches the
                        # dashboard: whoever added the bot has no website
                        # account connected to their Telegram identity.
                        _log.info(
                            "Auto-link skipped for group %s: telegram user %s is not "
                            "linked to a website account", group_id, added_by,
                        )
            except Exception as exc:
                # Was debug, so a group silently failing to link left no trace
                # and the group then showed up nowhere in the dashboard.
                _log.warning(
                    "Auto-link on join failed for group %s (added_by=%s): %s",
                    group_id, added_by, exc, exc_info=True,
                )

        # The owner asked to move this group from their own bot: bring its setup along.
        # In a thread: it copies rows and may wait for the old bot to stop.
        moved = False
        if auto_linked and new_status == "administrator":
            def _finish_move():
                with flask_app.app_context():
                    from .official_move import adopt_if_replaced, finish_group
                    owner = _user_by_tg_id(added_by)
                    # Asked for with the Move button, or done by hand in Telegram.
                    return bool(owner) and (finish_group(group_id, owner.id)
                                            or adopt_if_replaced(group_id, owner.id))
            moved = await asyncio.to_thread(_finish_move)

        if moved:
            try:
                await chat.send_message("✅ This group is now run by Telegizer. Its settings and XP came along.")
            except Exception as exc:
                _log.debug("Move message failed: %s", exc)
        elif auto_linked:
            try:
                await chat.send_message(
                    f"✅ *Group linked!*\n\n"
                    f"This group is now connected to your Telegizer account. "
                    f"Open the dashboard to configure it.",
                    parse_mode=ParseMode.MARKDOWN,
                )
            except Exception as exc:
                _log.debug("Auto-link welcome failed: %s", exc)
        else:
            try:
                await chat.send_message(
                    f"✅ *Telegizer connected.*\n\n"
                    f"Run `/linkgroup` here, then open @{bot_un} privately to complete setup.",
                    parse_mode=ParseMode.MARKDOWN,
                )
            except Exception as exc:
                _log.debug("Group welcome failed: %s", exc)

    elif new_status in ("left", "kicked"):
        if flask_app:
            try:
                with flask_app.app_context():
                    from .models import db, TelegramGroup
                    tg = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
                    if tg:
                        tg.bot_status = "removed"
                        db.session.commit()
            except Exception:
                pass
        _log_event(flask_app, group_id, "bot_removed", f"Bot removed from {group_title}")


# ─── Group message handler (last_activity + custom commands) ──────────────────

_ACTIVITY_SEEN: dict = {}          # (group_id, user_id) -> monotonic time of last DB write
_ACTIVITY_THROTTLE_S = 60
_ACTIVITY_MAX_KEYS = 50000


def _note_member_activity(flask_app, group_id, user):
    """Stamp OfficialMember.last_message_at for any group message, so "Active
    members" counts everyone who spoke (not only members earning XP).

    Throttled to one write per member per minute so it adds ~no DB load on the
    hot path. Kill switch: MEMBER_ACTIVITY_TRACKING=0. Never raises."""
    import os
    import time
    if os.getenv("MEMBER_ACTIVITY_TRACKING", "1") == "0":
        return
    try:
        key = (group_id, user.id)
        now_m = time.monotonic()
        last = _ACTIVITY_SEEN.get(key)
        if last is not None and now_m - last < _ACTIVITY_THROTTLE_S:
            return
        if len(_ACTIVITY_SEEN) > _ACTIVITY_MAX_KEYS:
            _ACTIVITY_SEEN.clear()
        _ACTIVITY_SEEN[key] = now_m
        with flask_app.app_context():
            from .models import db, OfficialMember
            m = OfficialMember.query.filter_by(
                telegram_group_id=group_id, telegram_user_id=str(user.id),
            ).first()
            if not m:
                m = OfficialMember(
                    telegram_group_id=group_id, telegram_user_id=str(user.id),
                    username=user.username, first_name=user.first_name,
                )
                db.session.add(m)
            m.last_message_at = datetime.utcnow()
            db.session.commit()
    except Exception as exc:
        _log.debug("member activity stamp failed: %s", exc)


def _ensure_member_row(flask_app, group_id, user):
    """Create the OfficialMember row at join time so every join counts as a new
    member whether or not they verify or ever speak. Never raises."""
    try:
        with flask_app.app_context():
            from .models import db, OfficialMember
            exists = OfficialMember.query.filter_by(
                telegram_group_id=group_id, telegram_user_id=str(user.id),
            ).first()
            if not exists:
                db.session.add(OfficialMember(
                    telegram_group_id=group_id, telegram_user_id=str(user.id),
                    username=user.username, first_name=user.first_name,
                ))
                db.session.commit()
    except Exception as exc:
        _log.debug("join member row failed: %s", exc)


async def on_edited_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """AutoMod for edits: a clean message can be edited into a scam link. Only the
    content rules run; XP, auto-replies, forwarding and counters are for new messages."""
    from .bot_features.moderation import edit_moderation_enabled, is_moderatable_edit
    message = update.edited_message
    flask_app = context.bot_data.get("flask_app")
    if not flask_app or not is_moderatable_edit(message):
        return
    from . import edit_log
    await asyncio.to_thread(edit_log.record, flask_app, "official", message)
    if not edit_moderation_enabled():
        return
    group_id = str(message.chat_id)
    try:
        with flask_app.app_context():
            from .models import TelegramGroup
            tg = TelegramGroup.query.filter_by(telegram_group_id=group_id, is_disabled=False).first()
            am_cfg = dict(((tg.settings or {}).get("automod") or {})) if tg else {}
        if am_cfg.get("enabled"):
            await _automod_check(context.bot, message, am_cfg, group_id, flask_app, edited=True)
    except Exception as exc:
        _log.warning("edited-message moderation failed for %s: %s", group_id, exc)


async def on_command_links(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """AutoMod for a command that carries a link (moderation.command_has_link). Content rules only."""
    from .bot_features.moderation import command_has_link
    message = update.message
    flask_app = context.bot_data.get("flask_app")
    if not flask_app or not command_has_link(message):
        return
    group_id = str(message.chat_id)
    try:
        with flask_app.app_context():
            from .models import TelegramGroup
            tg = TelegramGroup.query.filter_by(telegram_group_id=group_id, is_disabled=False).first()
            am_cfg = dict(((tg.settings or {}).get("automod") or {})) if tg else {}
        if am_cfg.get("enabled"):
            await _automod_check(context.bot, message, am_cfg, group_id, flask_app, edited=True)
    except Exception as exc:
        _log.warning("command link check failed for %s: %s", group_id, exc)


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    message = update.message
    flask_app = context.bot_data.get("flask_app")
    if not chat or chat.type == ChatType.PRIVATE or not message or not flask_app:
        return

    group_id = str(chat.id)
    text = (message.text or "").strip()

    thread_id = getattr(message, "message_thread_id", None)

    tg = None
    try:
        with flask_app.app_context():
            from .models import db, TelegramGroup
            from sqlalchemy.orm.attributes import flag_modified
            tg = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
            if tg:
                tg.last_activity = datetime.utcnow()
                # Passively discover forum topics. Only real topic messages: in a
                # normal group every reply has a message_thread_id as well.
                is_topic = bool(getattr(message, "is_topic_message", False)) and bool(
                    getattr(chat, "is_forum", False))
                if thread_id and is_topic and _capture_topic_official(tg, thread_id, None):
                    flag_modified(tg, "settings")
                db.session.commit()
                from . import edit_log
                edit_log.remember(tg.settings, message)
                from . import report_review
                report_review.remember(tg.settings, message)
    except Exception:
        pass

    # Count every human message as activity (independent of XP/levels).
    if tg is not None and message.from_user and not message.from_user.is_bot:
        _note_member_activity(flask_app, group_id, message.from_user)

    if text.startswith("/"):
        cmd_raw = text.split()[0].lstrip("/").split("@")[0].lower()
        cmd_data = None
        try:
            with flask_app.app_context():
                from .models import CustomCommand
                obj = CustomCommand.query.filter_by(
                    telegram_group_id=group_id,
                    command=cmd_raw,
                    enabled=True,
                ).first()
                if obj:
                    cmd_data = {
                        "text": obj.response_text,
                        "type": obj.response_type,
                        "buttons": obj.buttons,
                    }
        except Exception:
            pass

        if cmd_data:
            if not _routing_allowed(tg, f"/{cmd_raw}", thread_id):
                await _routing_reject(update, tg, f"/{cmd_raw}")
                return
            keyboard = None
            if cmd_data["buttons"]:
                rows = [
                    [InlineKeyboardButton(b["text"], url=b["url"])
                     for b in row if b.get("url")]
                    for row in cmd_data["buttons"]
                ]
                rows = [r for r in rows if r]
                if rows:
                    keyboard = InlineKeyboardMarkup(rows)
            try:
                await message.reply_text(
                    cmd_data["text"],
                    parse_mode=ParseMode.MARKDOWN if cmd_data["type"] == "markdown" else None,
                    reply_markup=keyboard,
                )
                _log_event(flask_app, group_id, "command_triggered",
                           f"/{cmd_raw}", {"command": cmd_raw})
                # Feature-usage spine (best-effort). Official-bot lineage.
                try:
                    from .feature_usage import log_feature_usage
                    _uid = message.from_user.id if message.from_user else None
                    with flask_app.app_context():
                        log_feature_usage(
                            "official", "command", group_ref=group_id, bot_ref="official",
                            user_ref=(str(_uid) if _uid else None), action=f"/{cmd_raw}", commit=True,
                        )
                except Exception:
                    pass
            except Exception as exc:
                _log.debug("Custom command reply failed: %s", exc)
                try:
                    from .health import record_bot_error
                    record_bot_error("official", group_id, "command",
                                     f"/{cmd_raw}: {exc}")
                except Exception:
                    pass

    # Auto-responses + Smart Links — check triggers for non-command messages
    if not text.startswith("/") and flask_app:
        try:
            with flask_app.app_context():
                from .models import AutoResponse, TelegramGroup
                # Group-scoped auto-responses and smart links
                responses = AutoResponse.query.filter_by(
                    telegram_group_id=group_id, is_enabled=True
                ).all()
                # User-scoped smart links (scope='user') for the group owner
                tg_group = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
                if tg_group:
                    user_links = AutoResponse.query.filter_by(
                        owner_user_id=tg_group.owner_user_id,
                        scope="user",
                        response_type="smart_link",
                        is_enabled=True,
                    ).all()
                    # Merge, group-scoped first so they take priority
                    seen_ids = {ar.id for ar in responses}
                    responses = list(responses) + [ar for ar in user_links if ar.id not in seen_ids]

                for ar in responses:
                    # Smart links may have comma-separated trigger phrases
                    trigger_phrases = [p.strip() for p in ar.trigger_text.split(",") if p.strip()] \
                        if ar.response_type == "smart_link" else [ar.trigger_text]

                    matched = False
                    for t in trigger_phrases:
                        check = text if ar.is_case_sensitive else text.lower()
                        trigger = t if ar.is_case_sensitive else t.lower()
                        if ar.match_type == "exact":
                            matched = check == trigger
                        elif ar.match_type == "starts_with":
                            matched = check.startswith(trigger)
                        else:
                            matched = trigger in check
                        if matched:
                            break

                    if matched:
                        # Smart links reply with link_url if set, else response_text
                        reply = (ar.link_url or ar.response_text) if ar.response_type == "smart_link" else ar.response_text
                        try:
                            await message.reply_text(reply)
                        except Exception:
                            pass
                        # Log the trigger
                        try:
                            from .models import AutoReplyLog, db as _db
                            log_user_id = ar.owner_user_id or (tg_group.owner_user_id if tg_group else None)
                            if log_user_id:
                                _db.session.add(AutoReplyLog(
                                    user_id=log_user_id,
                                    auto_response_id=ar.id,
                                    telegram_group_id=group_id,
                                    trigger_text=ar.trigger_text,
                                    message_text=(text or "")[:500],
                                ))
                                _db.session.commit()
                        except Exception:
                            pass
                        break
        except Exception as exc:
            _log.debug("Auto-response check failed: %s", exc)

    # ── Group settings, fetched ONCE for the optional features below ─────────────
    # Each of the next three blocks used to open its own app_context and re-query the
    # SAME TelegramGroup row purely to read one on/off flag — so every message paid
    # for several identical round-trips to Postgres, for features that are off for
    # almost every group (image AI, social replies and AI digest are all Pro, and the
    # free tier has no platform AI at all). Read the flags once here, then let each
    # block bail out before it opens a context.
    #
    # None means "we could not read the settings" — the gates below fall through to
    # the original behaviour in that case, so a lookup failure can never silently
    # disable a feature the group has paid for.
    _msg_settings = None
    if flask_app and group_id:
        try:
            with flask_app.app_context():
                from .models import TelegramGroup as _TGCfg
                _cfg_row = _TGCfg.query.filter_by(telegram_group_id=group_id).first()
                _msg_settings = (_cfg_row.settings or {}) if _cfg_row else {}
        except Exception as _cfg_exc:
            _log.debug("group settings prefetch failed: %s", _cfg_exc)
            _msg_settings = None

    def _feature_off(*path):
        """True only when we positively know the feature is disabled."""
        if _msg_settings is None:
            return False
        node = _msg_settings
        for key in path:
            if not isinstance(node, dict):
                return True
            node = node.get(key)
        return not bool(node)

    # Multimodal image AI
    if (
        flask_app and (message.photo or message.document)
        and message.from_user and not message.from_user.is_bot
        and not _feature_off("image_ai", "enabled")
    ):
        try:
            with flask_app.app_context():
                from .models import TelegramGroup as _TGImg
                _tg_img = _TGImg.query.filter_by(telegram_group_id=group_id).first()
                if _tg_img:
                    _img_cfg = (_tg_img.settings or {}).get("image_ai", {})
                    if _img_cfg.get("enabled", False):
                        from .bot_features.image_ai import maybe_handle_image
                        from .bot_features.knowledge_base import KnowledgeBaseSystem
                        _kb_sys = KnowledgeBaseSystem(flask_app)
                        _key_cfg = _kb_sys._load_group_api_key(None, group_id)
                        _api_key = _key_cfg["api_key"] if _key_cfg else None
                        _base_url = _key_cfg.get("base_url") if _key_cfg else None
                        _grp_name = _tg_img.name or _tg_img.title or "this community"
                        _kb_cfg = (_tg_img.settings or {}).get("knowledge_base", {})
                        await maybe_handle_image(
                            bot=context.bot,
                            message=message,
                            group_id=None,
                            telegram_group_id=group_id,
                            image_settings=_img_cfg,
                            kb_settings=_kb_cfg,
                            group_name=_grp_name,
                            app=flask_app,
                            api_key=_api_key,
                            base_url=_base_url,
                        )
        except Exception as _img_exc:
            _log.debug("image_ai error in on_message: %s", _img_exc)

    # Social / human-like appreciation replies
    if (
        text and not text.startswith("/") and flask_app
        and message.from_user and not message.from_user.is_bot
        and not _feature_off("social_replies", "enabled")
    ):
        try:
            with flask_app.app_context():
                from .models import TelegramGroup as _TGSocial
                _tg_social = _TGSocial.query.filter_by(telegram_group_id=group_id).first()
                if _tg_social:
                    _social_cfg = (_tg_social.settings or {}).get("social_replies", {})
                    _kb_cfg = (_tg_social.settings or {}).get("knowledge_base", {})
                    if _social_cfg.get("enabled", False):
                        from .bot_features.social_reply import maybe_handle_social_reply
                        await maybe_handle_social_reply(
                            bot=context.bot,
                            message=message,
                            group_id=group_id,
                            user_id=str(message.from_user.id),
                            social_settings=_social_cfg,
                            kb_settings=_kb_cfg,
                        )
        except Exception as _se:
            _log.debug("social_reply error: %s", _se)

    # An admin replying in the group to an escalated question answers it: the
    # escalation is resolved and (with auto-learn on) the answer is saved for next
    # time. Only text replies reach a DB lookup; admin rights are checked only on a
    # match. Kill switch: ESCALATION_GROUP_REPLY_LEARN=0.
    _answered_escalation = False
    if text and flask_app and message.reply_to_message and message.from_user:
        try:
            from .bot_features.escalation import maybe_learn_from_group_reply

            async def _sender_is_admin():
                try:
                    cm = await context.bot.get_chat_member(message.chat_id, message.from_user.id)
                    return cm.status in ("creator", "administrator")
                except Exception:
                    return False

            _answered_escalation = await maybe_learn_from_group_reply(
                message, flask_app, _sender_is_admin, telegram_group_id=group_id)
        except Exception as _esc_exc:
            _log.debug("escalation group-reply error: %s", _esc_exc)

    # AI Knowledge-Base auto-reply — the "AI Auto-Reply" toggle. Off by default;
    # requires _msg_settings so we never call the AI on a settings-lookup failure.
    if (
        text and not text.startswith("/") and flask_app
        and message.from_user and not message.from_user.is_bot
        and _msg_settings is not None
        and not _answered_escalation
        and not _feature_off("knowledge_base", "auto_reply_enabled")
    ):
        try:
            await _maybe_auto_kb_reply(context, message, group_id, _msg_settings, flask_app)
        except Exception as _kb_exc:
            _log.debug("auto KB reply error: %s", _kb_exc)

    # Message buffering for AI Daily Digest (opt-in per group)
    if (
        text and not text.startswith("/") and flask_app
        and not _feature_off("ai_message_storage_enabled")
        and not _feature_off("assistant", "ai_digest_enabled")
    ):
        try:
            with flask_app.app_context():
                from .models import TelegramGroup, MessageBuffer, db as _db
                _tg_buf = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
                _settings = _tg_buf.settings or {} if _tg_buf else {}
                if _tg_buf and _settings.get("ai_message_storage_enabled") and _settings.get("assistant", {}).get("ai_digest_enabled"):
                    sender = message.from_user
                    sender_name = None
                    if sender:
                        sender_name = sender.first_name or sender.username or str(sender.id)
                    _db.session.add(MessageBuffer(
                        telegram_group_id=group_id,
                        sender_user_id=str(sender.id) if sender else "unknown",
                        sender_name=sender_name,
                        message_text=text[:2000],
                    ))
                    _db.session.commit()
        except Exception:
            pass

    # Meeting link capture — detect Zoom/Meet/Teams/Calendly/Webex URLs in group messages
    if text and flask_app:
        _meeting_urls = _MEETING_URL_RE.findall(text)
        if _meeting_urls:
            try:
                with flask_app.app_context():
                    from .models import GroupMeetingLink, TelegramGroup, db as _mdb
                    _mtg_grp = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
                    if _mtg_grp and _mtg_grp.owner_user_id:
                        for _url in _meeting_urls[:5]:  # cap at 5 per message
                            _platform = "other"
                            for _name, _pat in _MEETING_PLATFORM_MAP:
                                if _pat.search(_url):
                                    _platform = _name
                                    break
                            _poster = message.from_user.username if message.from_user else None
                            _mdb.session.add(GroupMeetingLink(
                                owner_user_id=_mtg_grp.owner_user_id,
                                telegram_group_id=group_id,
                                group_title=_mtg_grp.title,
                                url=_url,
                                platform=_platform,
                                context_text=(text or "")[:500],
                                posted_by_username=_poster,
                            ))
                        _mdb.session.commit()
            except Exception as _me:
                _log.debug("Meeting link capture failed: %s", _me)

    # Reminder auto-detection: "remind me to X in Y / tomorrow / on Friday"
    if text and not text.startswith("/") and flask_app:
        _REMIND_PATTERNS = [
            r"remind me to (.+?) in (\d+)\s*(hour|hr|h|minute|min|m|day|d)s?",
            r"remind me to (.+?) tomorrow",
            r"remind me about (.+?) in (\d+)\s*(hour|hr|h|minute|min|m|day|d)s?",
            r"remind me about (.+?) tomorrow",
        ]
        _detected_reminder = None
        _detected_delta = None
        text_lower = text.lower()
        for pat in _REMIND_PATTERNS:
            m = re.search(pat, text_lower)
            if m:
                groups = m.groups()
                subject = groups[0].strip()
                if "tomorrow" in pat:
                    _detected_delta = timedelta(hours=24)
                else:
                    count, unit = int(groups[1]), groups[2]
                    if unit in ("day", "d"):
                        _detected_delta = timedelta(days=count)
                    elif unit in ("hour", "hr", "h"):
                        _detected_delta = timedelta(hours=count)
                    else:
                        _detected_delta = timedelta(minutes=count)
                _detected_reminder = subject
                break

        if _detected_reminder and _detected_delta and _detected_delta.total_seconds() >= 60:
            try:
                with flask_app.app_context():
                    from .models import db, TelegramGroup, User as DBUser, WorkspaceReminder
                    _tg_r = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
                    _owner_r = DBUser.query.get(_tg_r.owner_user_id) if _tg_r and _tg_r.owner_user_id else None
                    if not _owner_r:
                        _sender_r = message.from_user
                        if _sender_r:
                            _owner_r = DBUser.query.filter_by(telegram_user_id=str(_sender_r.id)).first()
                    if _owner_r:
                        _remind_at_r = datetime.utcnow() + _detected_delta
                        db.session.add(WorkspaceReminder(
                            owner_user_id=_owner_r.id,
                            telegram_group_id=group_id,
                            original_message=text[:500],
                            reminder_text=_detected_reminder[:500],
                            remind_at=_remind_at_r,
                        ))
                        db.session.commit()
                        try:
                            await message.reply_text(
                                f"📝 Reminder saved! I'll DM you about: _{_detected_reminder}_",
                                parse_mode=ParseMode.MARKDOWN,
                            )
                        except Exception:
                            pass
            except Exception as exc:
                _log.debug("Auto-reminder detection failed: %s", exc)

    # Automation workflows — message_received trigger
    if text and flask_app:
        try:
            from .automation.engine import fire_trigger as _fire_trigger
            await _fire_trigger(
                flask_app=flask_app,
                bot=context.bot,
                trigger_type="message_received",
                group_id=group_id,
                trigger_data={
                    "text": text,
                    "user_id": str(message.from_user.id) if message.from_user else None,
                    "chat_id": group_id,
                    "message_id": message.message_id,
                },
            )
        except Exception as _ae:
            _log.debug("Automation fire_trigger failed: %s", _ae)

    # Message forwarding rules — delegated to the shared, bot-agnostic runtime
    # (many→many, forum topics, anti-ban governor). Same engine the custom bots use.
    if flask_app:
        try:
            from .automation.forwarding_runtime import run_forwarding
            await run_forwarding(
                flask_app, context.bot, group_id, message, bot_type="official",
            )
        except Exception as exc:
            _log.debug("Forward rule check failed: %s", exc)

    # AutoMod — runs on every non-command group message
    if not text.startswith("/"):
        am_cfg = {}
        full_settings = {}
        group_tz = None
        try:
            with flask_app.app_context():
                from .models import TelegramGroup
                tg_obj = TelegramGroup.query.filter_by(
                    telegram_group_id=group_id, is_disabled=False
                ).first()
                if tg_obj:
                    full_settings = (tg_obj.settings or {})
                    am_cfg = full_settings.get("automod", {})
                    group_tz = tg_obj.timezone or full_settings.get("timezone")
        except Exception:
            pass

        # Phase 3 raid mode — duplicate-flood detection (behaviour-based, never
        # join-rate). Detection here; the lockdown response runs at join time and,
        # when lockdown_scope='all', also per-message below.
        try:
            from .bot_features import raid_guard
            uid = message.from_user.id if message.from_user else None
            if raid_guard.note_message(group_id, uid, text, full_settings, name=raid_guard.name_of(message)):
                await _announce_raid(context.bot, group_id, full_settings, flask_app)
            # scope='all' → restrict messaging for every non-admin during the raid.
            elif (raid_guard.lockdown_scope(full_settings) == "all"
                    and message.from_user and not message.from_user.is_bot
                    and raid_guard.is_locked_down(group_id, full_settings)):
                if not await _is_raid_exempt(context.bot, group_id, message.from_user.id, flask_app):
                    if await raid_guard.restrict_message_sender(
                        context.bot, chat.id, message, message.from_user.id
                    ):
                        return
        except Exception as _re:
            _log.debug("raid_guard message handling failed: %s", _re)

        if am_cfg.get("enabled"):
            if await _automod_check(context.bot, message, am_cfg, group_id, flask_app):
                return

        # Award XP for non-command messages
        if message.from_user and flask_app:
            old_level = None
            lvl_cfg = {}
            try:
                with flask_app.app_context():
                    from .models import OfficialMember, TelegramGroup
                    tg_xp = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
                    if tg_xp and (tg_xp.settings or {}).get("levels", {}).get("enabled"):
                        lvl_cfg = (tg_xp.settings or {}).get("levels", {})
                        m_xp = OfficialMember.query.filter_by(
                            telegram_group_id=group_id,
                            telegram_user_id=str(message.from_user.id),
                        ).first()
                        if m_xp:
                            old_level = m_xp.level
            except Exception:
                pass

            await _award_xp(flask_app, group_id, message.from_user)

            if old_level is not None:
                try:
                    with flask_app.app_context():
                        from .models import OfficialMember
                        m_xp2 = OfficialMember.query.filter_by(
                            telegram_group_id=group_id,
                            telegram_user_id=str(message.from_user.id),
                        ).first()
                        if m_xp2 and m_xp2.level > old_level:
                            tpl = lvl_cfg.get(
                                "level_up_message",
                                "🎉 {name} just reached Level {level}! Keep it up 🚀",
                            )
                            _u = message.from_user
                            _first = _u.first_name or ""
                            _last  = _u.last_name  or ""
                            _uname = _u.username   or ""
                            if _first and _last:
                                _display = f"{_first} {_last}"
                            elif _uname:
                                _display = f"@{_uname}"
                            else:
                                _display = _first or "User"
                            lvl_up_text = tpl.format(
                                name=_display,
                                first_name=_first or "User",
                                username=f"@{_uname}" if _uname else _first,
                                level=m_xp2.level,
                                user_id=_u.id,
                            )
                            lvl_up_msg = await context.bot.send_message(
                                chat_id=chat.id,
                                text=lvl_up_text,
                            )
                            asyncio.get_running_loop().call_later(
                                15, lambda: asyncio.ensure_future(
                                    _safe_delete(context.bot, chat.id, lvl_up_msg.message_id)
                                )
                            )
                except Exception:
                    pass

        # Activity streaks (streaks.py): one write per member per day, a post at milestones.
        if (message.from_user and not message.from_user.is_bot and flask_app
                and (full_settings.get("streaks") or {}).get("enabled")):
            try:
                _su = message.from_user
                with flask_app.app_context():
                    from . import streaks as _streaks
                    note = _streaks.touch(group_id, "official", _su.id,
                                          _su.first_name or (f"@{_su.username}" if _su.username else None),
                                          full_settings, group_tz)
                if note:
                    thread = message.message_thread_id if getattr(message, "is_topic_message", False) else None
                    await context.bot.send_message(chat_id=chat.id, text=note, message_thread_id=thread)
            except Exception as _se:
                _log.debug("streak failed: %s", _se)

        # Mini-games (games.py): answers are short; with no live game it's an in-memory check only.
        from . import games as _games
        if (message.from_user and not message.from_user.is_bot and flask_app and message.text
                and len(message.text) <= 25 and _games.maybe_live(group_id, "official")):
            try:
                _gu = message.from_user
                with flask_app.app_context():
                    win = _games.answer(group_id, "official", _gu.id,
                                        _gu.first_name or (f"@{_gu.username}" if _gu.username else "A member"), message.text)
                if win:
                    await message.reply_text(win)
            except Exception as _ge:
                _log.debug("game answer failed: %s", _ge)

    # ── Assistant Hub: buffer this message for extraction ─────────────────────
    # Only buffer here when Echo is not configured. When ECHO_BOT_TOKEN is set,
    # Echo handles buffering — doing it here too would double-buffer every message
    # and consume extraction quota twice for groups that have both bots present.
    if not Config.ECHO_BOT_TOKEN:
        try:
            from .assistant.hub_message_router import buffer_hub_message
            buffer_hub_message(flask_app, chat.id, message)
        except Exception:
            pass

    # ── Assistant Hub: @mention reply engine ──────────────────────────────────
    msg_text = update.effective_message.text if update.effective_message else None
    if msg_text and flask_app:
        try:
            bot_username = context.bot.username
            if bot_username and f"@{bot_username}" in msg_text:
                from .assistant.hub_models import HubBotIdentity, HubConnectedGroup
                from .assistant.hub_reply import handle_mention_async
                with flask_app.app_context():
                    group_rec = HubConnectedGroup.query.filter_by(
                        telegram_group_id=chat.id,
                        is_active=True,
                    ).first()
                    if group_rec and group_rec.consent_confirmed_at:
                        bot_rec = HubBotIdentity.query.filter_by(
                            id=group_rec.bot_id, is_active=True
                        ).first()
                        if bot_rec:
                            token = Config.TELEGRAM_BOT_TOKEN
                            asyncio.ensure_future(handle_mention_async(
                                bot_token=token,
                                bot_username=bot_username,
                                message_text=msg_text,
                                chat_id=chat.id,
                                message_id=update.effective_message.message_id,
                                bot_id=group_rec.bot_id,
                                user_id=bot_rec.user_id,
                                flask_app=flask_app,
                            ))
        except Exception as _exc:
            _log.debug("hub_reply mention handler error: %s", _exc)


# ─── Bot-join policy enforcement (Phase 1: bot-spam protection) ───────────────

def _auto_trusted_bot_usernames(flask_app, group_id: str) -> set:
    """Usernames that are always trusted: the Telegizer official bot + every
    custom bot owned by this group's owner. Lowercased, no @."""
    trusted = set()
    try:
        trusted.add(_bot_username().lower())
    except Exception:
        pass
    if not flask_app:
        return trusted
    try:
        with flask_app.app_context():
            from .models import TelegramGroup, CustomBot
            tg = TelegramGroup.query.filter_by(telegram_group_id=str(group_id)).first()
            if tg and tg.owner_user_id:
                for cb in CustomBot.query.filter_by(owner_user_id=tg.owner_user_id).all():
                    if getattr(cb, "bot_username", None):
                        trusted.add(cb.bot_username.strip().lstrip("@").lower())
    except Exception as exc:
        _log.debug("auto-trusted bot lookup failed for %s: %s", group_id, exc)
    return trusted


async def _handle_bot_join(context, chat, bot_user, added_by_name, group_id, settings, added_by_id=None):
    """Apply the group's Bot Policy to a newly added bot member."""
    from .bot_features import bot_guard
    flask_app = context.bot_data.get("flask_app")
    auto_trusted = _auto_trusted_bot_usernames(flask_app, group_id)

    outcome = await bot_guard.enforce_bot_join(
        bot=context.bot,
        chat=chat,
        bot_user=bot_user,
        added_by_name=added_by_name,
        settings=settings,
        auto_trusted_usernames=auto_trusted,
    )

    policy = outcome["policy"]
    label = ("@" + bot_user.username) if bot_user.username else (bot_user.first_name or str(bot_user.id))

    if policy.get("log_events", True):
        _log_event(
            flask_app, group_id,
            {"trusted": "bot_join_trusted", "restricted": "bot_restricted",
             "banned": "bot_banned", "alert_only": "bot_join_unhandled"}.get(outcome["outcome"], "bot_join"),
            f"Bot {label}: {outcome['reason']}",
            {"bot_user_id": str(bot_user.id), "bot_username": bot_user.username,
             "outcome": outcome["outcome"]},
        )

    if not outcome.get("show_alert"):
        return

    notify = policy.get("notify", "dm")
    timeout_min = int(policy.get("approval_timeout_minutes", 60) or 0)
    group_title = chat.title or ""
    delivered_dm = False

    # 1) Private DM to the admin who added the bot, falling back to the owner.
    if notify in ("dm", "both"):
        text, keyboard = bot_guard.build_dm_alert(
            bot_user, group_title, added_by_name, outcome["outcome"], group_id,
            timeout_minutes=(timeout_min if outcome["outcome"] == "restricted" else None),
        )
        delivered_dm = await _dm_bot_join_alert(
            context.bot, flask_app, group_id, added_by_id, text, keyboard,
        )

    # 2) In-group notice — linkless (never exposes the bot's @username). Carries
    #    buttons only when group is the chosen channel or DM couldn't be delivered.
    post_group = notify in ("group", "both") or (notify == "dm" and not delivered_dm)
    if post_group:
        try:
            if _can_send_to_group(str(chat.id)):
                with_buttons = (notify in ("group", "both")) or not delivered_dm
                text, keyboard = bot_guard.build_group_notice(
                    bot_user, outcome["outcome"], group_id, with_buttons=with_buttons,
                )
                await context.bot.send_message(
                    chat_id=chat.id, text=text,
                    parse_mode=ParseMode.MARKDOWN, reply_markup=keyboard,
                )
        except Exception as exc:
            _log.debug("[OfficialBot] bot-join group notice failed: %s", exc)

    # 3) Schedule the approval timeout (auto-action if no admin decides).
    if outcome["outcome"] == "restricted" and timeout_min > 0:
        on_timeout = policy.get("on_timeout", "ban")
        loop = asyncio.get_running_loop()
        loop.call_later(
            timeout_min * 60,
            lambda: asyncio.ensure_future(
                _bot_approval_timeout(context.bot, flask_app, group_id, bot_user.id, on_timeout)
            ),
        )


async def _dm_bot_join_alert(bot, flask_app, group_id, added_by_id, text, keyboard) -> bool:
    """DM the bot-join alert to the best reachable admin. Tries the adder first,
    then the group owner. Returns True if a DM was delivered."""
    candidates = []
    if added_by_id:
        candidates.append(str(added_by_id))
    if flask_app:
        try:
            with flask_app.app_context():
                from .models import TelegramGroup, User
                tg = TelegramGroup.query.filter_by(telegram_group_id=str(group_id)).first()
                if tg and tg.owner_user_id:
                    owner = User.query.get(tg.owner_user_id)
                    if owner and owner.telegram_user_id:
                        candidates.append(str(owner.telegram_user_id))
        except Exception:
            pass
    seen = set()
    for cid in candidates:
        if not cid or cid in seen:
            continue
        seen.add(cid)
        try:
            await bot.send_message(
                chat_id=int(cid), text=text,
                parse_mode=ParseMode.MARKDOWN, reply_markup=keyboard,
            )
            return True
        except Exception as exc:
            _log.debug("[OfficialBot] bot-join DM to %s failed: %s", cid, exc)
    return False


async def _bot_approval_timeout(bot, flask_app, group_id, bot_id, on_timeout):
    """Fires after the approval window. No-op if an admin already decided."""
    from .bot_features import bot_guard
    try:
        action = await bot_guard.apply_timeout_action(bot, group_id, bot_id, on_timeout)
        if action == "ban":
            _log_event(flask_app, group_id, "bot_banned",
                       f"bot {bot_id} auto-banned (approval timeout)", {"bot_user_id": str(bot_id)})
    except Exception as exc:
        _log.debug("[OfficialBot] bot approval timeout failed: %s", exc)


async def on_bot_guard_action(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Admin taps Approve / Ban / Keep on a bot-join alert (works in DM or group)."""
    from .bot_features import bot_guard
    query = update.callback_query
    flask_app = context.bot_data.get("flask_app")
    action, group_id, bot_id = bot_guard.parse_callback(query.data or "")
    if not action:
        await query.answer()
        return

    chat_id = int(group_id)
    presser = update.effective_user

    # Admin-gate against the GROUP the bot is in (not the chat the button is in,
    # which may be a private DM). Only that group's admins/creator may decide.
    try:
        pm = await context.bot.get_chat_member(chat_id, presser.id)
        if pm.status not in ("creator", "administrator"):
            await query.answer("Only that group's admins can decide this.", show_alert=True)
            return
    except Exception:
        await query.answer("Couldn't verify your admin status for that group.", show_alert=True)
        return

    bot_guard.clear_pending(group_id, bot_id)
    bot_username = await bot_guard.resolve_bot_username(context.bot, chat_id, bot_id)
    label = ("@" + bot_username) if bot_username else f"bot {bot_id}"
    decided_by = presser.first_name if presser else "an admin"

    if action == "approve":
        await bot_guard.lift_restriction(context.bot, chat_id, bot_id)
        if bot_username and flask_app:
            try:
                with flask_app.app_context():
                    from .models import db, TelegramGroup
                    tg = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
                    if tg:
                        s = dict(tg.settings or {})
                        bp = dict(s.get("bot_policy", {}))
                        lst = list(bp.get("trusted_bot_usernames", []) or [])
                        uname = bot_username.strip().lstrip("@").lower()
                        if uname not in [u.lower() for u in lst]:
                            lst.append(uname)
                            bp["trusted_bot_usernames"] = lst
                            s["bot_policy"] = bp
                            tg.settings = s
                            db.session.commit()
            except Exception as exc:
                _log.debug("approve allowlist persist failed: %s", exc)
        _log_event(flask_app, group_id, "bot_approved",
                   f"{label} approved by {decided_by}", {"bot_user_id": str(bot_id)})
        await query.answer("Bot approved.")
        verdict = f"✅ {label} approved by {decided_by}. It can now post."
    elif action == "ban":
        await bot_guard.ban_bot(context.bot, chat_id, bot_id)
        _log_event(flask_app, group_id, "bot_banned",
                   f"{label} banned by {decided_by}", {"bot_user_id": str(bot_id)})
        await query.answer("Bot banned.")
        verdict = f"⛔ {label} banned by {decided_by}."
    else:  # keep
        _log_event(flask_app, group_id, "bot_kept_restricted",
                   f"{label} kept restricted by {decided_by}", {"bot_user_id": str(bot_id)})
        await query.answer("Kept restricted.")
        verdict = f"🔇 {label} kept restricted by {decided_by}."

    # Replace the alert with the final verdict.
    try:
        await query.edit_message_text(verdict)
    except Exception as exc:
        _log.debug("bot-guard verdict edit failed: %s", exc)


# ─── Join requests ────────────────────────────────────────────────────────────

async def on_join_request(update: Update, context: ContextTypes.DEFAULT_TYPE):
    from .join_requests import on_request
    await on_request(context.bot_data.get("flask_app"), context.bot, "official", update.chat_join_request)


async def on_join_request_answer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    from .join_requests import on_answer
    await on_answer(context.bot_data.get("flask_app"), context.bot, update.callback_query)


# ─── New member join handler ──────────────────────────────────────────────────

async def on_chat_member(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Fires when any member's status changes in the group.
    Handles new member joins: logs the event and triggers verification if enabled.
    """
    flask_app = context.bot_data.get("flask_app")
    chat_member = update.chat_member
    if not chat_member:
        return

    chat = update.effective_chat
    if not chat or chat.type == ChatType.PRIVATE:
        return

    old_status = chat_member.old_chat_member.status if chat_member.old_chat_member else "left"
    new_status = chat_member.new_chat_member.status

    # Handle bans/kicks separately for automation
    is_banned = (
        new_status in ("kicked", "banned")
        and old_status not in ("kicked", "banned")
    )

    # Only handle new joins (left/kicked/banned → member/restricted)
    is_new_join = (
        old_status in ("left", "kicked", "banned")
        and new_status in ("member", "restricted")
    )

    user = chat_member.new_chat_member.user
    group_id = str(chat.id)

    from .shared_bans import on_member_update
    await on_member_update(flask_app, "official", chat_member)

    if is_banned and flask_app:
        try:
            from .automation.engine import fire_trigger as _fire_trigger_ban
            await _fire_trigger_ban(
                flask_app=flask_app,
                bot=context.bot,
                trigger_type="member_banned",
                group_id=group_id,
                trigger_data={"user_id": str(user.id), "username": user.username},
            )
        except Exception:
            pass

    if not is_new_join:
        return

    # ── Bot members: never give them human verification/welcome. Apply Bot Policy.
    # (Telegram won't deliver another bot's messages to us, so join-time control
    #  is the only protection against bot-posted spam.)
    if getattr(user, "is_bot", False):
        added_by_name = None
        added_by_id = None
        if chat_member.from_user and chat_member.from_user.id != user.id:
            added_by_name = chat_member.from_user.first_name
            added_by_id = chat_member.from_user.id
        bp_settings = {}
        if flask_app:
            try:
                with flask_app.app_context():
                    from .models import TelegramGroup
                    tg = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
                    bp_settings = (tg.settings if tg else {}) or {}
            except Exception:
                pass
        try:
            await _handle_bot_join(context, chat, user, added_by_name, group_id, bp_settings, added_by_id)
        except Exception as exc:
            _log.warning("[OfficialBot] bot-join handling failed for %s: %s", group_id, exc)
        return

    from . import shared_bans
    if await shared_bans.enforce_join(flask_app, context.bot, "official", group_id, user):
        return
    from . import spam_list
    if await spam_list.enforce_join(flask_app, context.bot, "official", group_id, user):
        return

    # Every join is a "new member" (verified or not, even if locked down below).
    if flask_app:
        _ensure_member_row(flask_app, group_id, user)

    # ── Raid mode: lock down members who join while a raid is active ──────────
    # Either an auto-detected raid (in-memory) OR an admin's persisted emergency
    # lockdown locks the group, so we load settings once to consult both. Joins
    # are infrequent and the handler hits the DB right after anyway.
    try:
        from .bot_features import raid_guard
        settings = {}
        with flask_app.app_context():
            from .models import TelegramGroup
            tg = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
            settings = (tg.settings if tg else {}) or {}
        if raid_guard.is_locked_down(group_id, settings):
            action = await raid_guard.lockdown_joiner(context.bot, chat.id, user.id, settings)
            _log_event(flask_app, group_id, "raid_lockdown_join",
                       f"{user.first_name} (id={user.id}): {action} on join during lockdown",
                       {"telegram_user_id": str(user.id), "action": action})
            return  # skip welcome/verification while locked down
    except Exception as exc:
        _log.debug("[OfficialBot] raid lockdown on join failed: %s", exc)

    _log.info(
        "[OfficialBot] New member: user_id=%s name=%s group=%s (%s)",
        user.id, user.first_name, group_id, chat.title,
    )

    # ── Referral links: record the join through a stored invite link and pay the inviter ──
    _handle_invite_join(flask_app, group_id, user, getattr(chat_member, "invite_link", None))

    _log_event(flask_app, group_id, "member_joined",
               f"{user.first_name} (id={user.id}) joined",
               {"telegram_user_id": str(user.id)})

    if not flask_app:
        return

    # Automation workflows — member_joined trigger
    try:
        from .automation.engine import fire_trigger as _fire_trigger_join
        await _fire_trigger_join(
            flask_app=flask_app,
            bot=context.bot,
            trigger_type="member_joined",
            group_id=group_id,
            trigger_data={"user_id": str(user.id), "first_name": user.first_name, "username": user.username},
        )
    except Exception:
        pass

    # Single query: increment member count AND build GroupContext for feature dispatch.
    group_ctx = None
    try:
        with flask_app.app_context():
            from .models import db, TelegramGroup
            tg = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
            if tg:
                tg.member_count = (tg.member_count or 0) + 1
                db.session.commit()
                if not tg.is_disabled:
                    group_ctx = GroupContext.from_telegram_group(tg)
    except Exception as exc:
        _log.error("[OfficialBot] Failed to load group on new member: %s", exc)
        return

    if not group_ctx:
        return

    v_cfg = group_ctx.settings.get("verification", {})
    _log.info(
        "[OfficialBot] Group %s verification.enabled=%s method=%s",
        group_id, v_cfg.get("enabled", False), v_cfg.get("method", "button"),
    )

    from .join_requests import passed_screening
    if v_cfg.get("enabled", False) and not passed_screening(flask_app, "official", group_id, user.id):
        await _start_verification(context.bot, chat, user, v_cfg, flask_app, group_id)
    elif group_ctx.settings.get("welcome", {}).get("enabled", True):
        try:
            if _can_send_to_group(str(chat.id)):
                await WelcomeSystem(flask_app).send_welcome(context.bot, chat.id, user, group_ctx)
        except Exception as _we:
            _log.debug("[OfficialBot] Welcome on join failed: %s", _we)


# ─── Verification helpers ─────────────────────────────────────────────────────

async def _start_verification(bot, chat, user, v_cfg, flask_app, group_id):
    """Restrict and challenge a newly joined user."""
    chat_id = chat.id
    user_id = user.id
    key = f"{chat_id}:{user_id}"
    method = v_cfg.get("method", "button")
    if method == "word":
        # Retired: a muted user cannot type an answer, so word mode could never pass.
        method = "button"
    timeout = int(v_cfg.get("timeout_seconds", 300))

    # Restrict immediately
    try:
        await bot.restrict_chat_member(
            chat_id=chat_id,
            user_id=user_id,
            permissions=ChatPermissions(can_send_messages=False),
        )
        _log.info("[OfficialBot] Restricted new member %s in group %s", user_id, chat_id)
    except Exception as exc:
        _log.warning("[OfficialBot] Cannot restrict member %s in %s: %s", user_id, chat_id, exc)
        return

    msg = None
    answer = None

    try:
        if method == "math":
            a = random.randint(1, 20)
            b = random.randint(1, 20)
            answer = a + b
            wrong_set: set = set()
            while len(wrong_set) < 3:
                w = answer + random.randint(-5, 5)
                if w != answer and w > 0:
                    wrong_set.add(w)
            options = [answer] + list(wrong_set)[:3]
            random.shuffle(options)
            keyboard = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(str(o), callback_data=f"v:{chat_id}:{user_id}:m:{o}")
                    for o in options[:2]
                ],
                [
                    InlineKeyboardButton(str(o), callback_data=f"v:{chat_id}:{user_id}:m:{o}")
                    for o in options[2:]
                ],
            ])
            msg = await bot.send_message(
                chat_id=chat_id,
                text=(
                    f"🔢 Welcome {user.first_name}!\n\n"
                    f"Solve to verify: *{a} + {b} = ?*\n"
                    f"You have {timeout}s."
                ),
                reply_markup=keyboard,
                parse_mode=ParseMode.MARKDOWN,
            )
        else:
            # Default: button
            keyboard = InlineKeyboardMarkup([[
                InlineKeyboardButton(
                    "✅ I am human — Click to verify",
                    callback_data=f"v:{chat_id}:{user_id}:b",
                )
            ]])
            msg = await bot.send_message(
                chat_id=chat_id,
                text=(
                    f"👋 Welcome {user.first_name}!\n\n"
                    f"Click the button below to verify you're human.\n"
                    f"You have {timeout} seconds."
                ),
                reply_markup=keyboard,
            )
    except Exception as exc:
        _log.error("[OfficialBot] Failed to send verification challenge: %s", exc)
        return

    _pending_verifications[key] = {
        "method": method,
        "msg_id": msg.message_id if msg else None,
        "answer": answer,
        "expires_at": datetime.utcnow() + timedelta(seconds=timeout),
        "kick_on_fail": bool(v_cfg.get("kick_on_fail", True)),
        "max_attempts": int(v_cfg.get("max_attempts", 3)),
        "attempts": 0,
        "auto_delete_on_timeout": bool(v_cfg.get("auto_delete_on_timeout", True)),
    }
    _save_pending_verification(flask_app, chat_id, user_id, _pending_verifications[key])

    asyncio.get_running_loop().call_later(
        timeout,
        lambda: asyncio.ensure_future(_verification_timeout(bot, chat_id, user_id, flask_app)),
    )

    _log.info(
        "[OfficialBot] Verification challenge sent: user=%s group=%s method=%s timeout=%ds",
        user_id, chat_id, method, timeout,
    )
    _log_event(flask_app, group_id, "verification_started",
               f"User {user_id} ({user.first_name}) challenged",
               {"telegram_user_id": str(user_id), "method": method})


async def _handle_verification_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle v: prefixed callback_data for official bot verification."""
    query = update.callback_query
    data = query.data  # "v:{chat_id}:{user_id}:b" or "v:{chat_id}:{user_id}:m:{chosen}:{correct}"
    flask_app = context.bot_data.get("flask_app")

    parts = data.split(":")
    try:
        chat_id = int(parts[1])
        user_id_target = int(parts[2])
        vtype = parts[3]
    except (IndexError, ValueError):
        await query.answer()
        return

    actual_user_id = update.effective_user.id
    if actual_user_id != user_id_target:
        await query.answer("This verification is not for you.", show_alert=True)
        return

    key = f"{chat_id}:{user_id_target}"
    pending = _pending_verifications.get(key)

    if not pending:
        await query.answer("Verification already completed or expired.")
        return

    if datetime.utcnow() > pending["expires_at"]:
        await query.answer("Verification expired!", show_alert=True)
        await _fail_verification(context.bot, chat_id, user_id_target, pending, flask_app)
        return

    verified = False
    if vtype == "b":
        verified = True
    elif vtype == "m":
        try:
            # Correct answer comes from server-side state, never from the button.
            verified = (int(parts[4]) == int(pending.get("answer")))
        except (IndexError, ValueError, TypeError):
            verified = False

    if verified:
        await _complete_verification(context.bot, query, chat_id, user_id_target, pending, flask_app, user=query.from_user)
    else:
        pending["attempts"] += 1
        max_att = pending["max_attempts"]
        if pending["attempts"] >= max_att:
            await query.answer(f"❌ Too many wrong answers. Removing you.", show_alert=True)
            await _fail_verification(context.bot, chat_id, user_id_target, pending, flask_app)
        else:
            remaining = max_att - pending["attempts"]
            await query.answer(f"❌ Wrong! {remaining} attempt(s) left.")


async def _complete_verification(bot, query, chat_id, user_id, pending, flask_app, word_mode=False, user=None):
    key = f"{chat_id}:{user_id}"
    group_id = str(chat_id)
    try:
        from .telegram_permissions import full_member_permissions
        await bot.restrict_chat_member(
            chat_id=chat_id,
            user_id=user_id,
            permissions=full_member_permissions(),
        )
        if pending.get("msg_id"):
            try:
                await bot.delete_message(chat_id=chat_id, message_id=pending["msg_id"])
            except Exception:
                pass
        if not word_mode and query is not None:
            await query.answer("✅ Verified! Welcome!")
        first_name = (
            query.from_user.first_name
            if (not word_mode and query is not None and query.from_user)
            else f"User {user_id}"
        )
        try:
            notif = await bot.send_message(
                chat_id=chat_id,
                text=f"✅ {first_name} verified and joined!",
            )
            asyncio.get_running_loop().call_later(
                8, lambda: asyncio.ensure_future(_safe_delete(bot, chat_id, notif.message_id))
            )
        except Exception:
            pass
        _log.info("[OfficialBot] User %s verified in group %s", user_id, chat_id)
        _log_event(flask_app, group_id, "verification_passed",
                   f"User {user_id} passed verification",
                   {"telegram_user_id": str(user_id)})
        if flask_app:
            try:
                with flask_app.app_context():
                    from .models import db, OfficialMember
                    m = OfficialMember.query.filter_by(
                        telegram_group_id=group_id,
                        telegram_user_id=str(user_id),
                    ).first()
                    if m:
                        m.is_verified = True
                        db.session.commit()
            except Exception as _ve:
                _log.debug("[OfficialBot] Failed to set is_verified: %s", _ve)
        # Send welcome message now that the user is unrestricted
        if flask_app and user is not None:
            try:
                grp_ctx = None
                with flask_app.app_context():
                    from .models import TelegramGroup
                    _tg_w = TelegramGroup.query.filter_by(
                        telegram_group_id=group_id, is_disabled=False
                    ).first()
                    if _tg_w and (_tg_w.settings or {}).get("welcome", {}).get("enabled", True):
                        grp_ctx = GroupContext.from_telegram_group(_tg_w)
                if grp_ctx and _can_send_to_group(str(chat_id)):
                    await WelcomeSystem(flask_app).send_welcome(bot, chat_id, user, grp_ctx)
            except Exception as _we:
                _log.debug("[OfficialBot] Post-verification welcome failed: %s", _we)
    except Exception as exc:
        _log.error("[OfficialBot] Complete verification error user=%s: %s", user_id, exc)
    finally:
        _pending_verifications.pop(key, None)
        _remove_pending_verification(flask_app, chat_id, user_id)


async def _fail_verification(bot, chat_id, user_id, pending, flask_app):
    key = f"{chat_id}:{user_id}"
    group_id = str(chat_id)
    try:
        if pending.get("kick_on_fail", True):
            # 1-C-02: temp ban + write PendingUnban; scheduler retries unban after 1h
            await bot.ban_chat_member(chat_id=chat_id, user_id=user_id)
            _log.info("[OfficialBot] Temp-banned unverified user %s from group %s", user_id, chat_id)
            if flask_app:
                try:
                    with flask_app.app_context():
                        from .models import db, PendingUnban
                        from datetime import timedelta
                        db.session.add(PendingUnban(
                            telegram_chat_id=chat_id,
                            telegram_user_id=user_id,
                            unban_at=datetime.utcnow() + timedelta(hours=1),
                        ))
                        db.session.commit()
                except Exception as db_exc:
                    _log.warning("PendingUnban write failed: %s", db_exc)
        if pending.get("msg_id"):
            try:
                await bot.delete_message(chat_id=chat_id, message_id=pending["msg_id"])
            except Exception:
                pass
        _log_event(flask_app, group_id, "verification_failed",
                   f"User {user_id} failed verification",
                   {"telegram_user_id": str(user_id), "kick": pending.get("kick_on_fail", True)})
    except Exception as exc:
        _log.error("[OfficialBot] Fail verification error user=%s: %s", user_id, exc)
    finally:
        _pending_verifications.pop(key, None)
        _remove_pending_verification(flask_app, chat_id, user_id)


async def _verification_timeout(bot, chat_id, user_id, flask_app=None):
    key = f"{chat_id}:{user_id}"
    pending = _pending_verifications.get(key)
    if not pending:
        return
    if datetime.utcnow() <= pending["expires_at"]:
        return
    _log.info("[OfficialBot] Verification timed out: user=%s group=%s", user_id, chat_id)

    if pending.get("kick_on_fail", True):
        # Full fail: kick + delete message. flask_app must be threaded through here —
        # without it, _fail_verification silently skips writing the PendingUnban row,
        # so the scheduled 1-hour unban never gets scheduled. The 5-minute
        # expire_pending_verifications sweep then finds this row still present and
        # immediately bans+unbans the user, undoing the temp-ban within minutes
        # instead of the intended hour.
        await _fail_verification(bot, chat_id, user_id, pending, flask_app)
    else:
        # Restrict-only: just auto-delete the challenge message if enabled
        if pending.get("auto_delete_on_timeout", True) and pending.get("msg_id"):
            try:
                await bot.delete_message(chat_id=chat_id, message_id=pending["msg_id"])
            except Exception:
                pass
        try:
            await bot.send_message(
                chat_id=chat_id,
                text=f"⏰ Verification timed out for user {user_id}. They remain restricted until manually verified.",
            )
        except Exception:
            pass
        _pending_verifications.pop(key, None)
        _remove_pending_verification(flask_app, chat_id, user_id)


async def _safe_delete(bot, chat_id, message_id):
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception:
        pass


# ─── AutoMod helper ───────────────────────────────────────────────────────────

def _msg_preview(msg, max_len=500):
    """Return a best-effort text preview of a Telegram message before deletion."""
    text = (msg.text or msg.caption or "").strip()
    if not text:
        entities = list(msg.entities or []) + list(msg.caption_entities or [])
        urls = [getattr(e, "url", None) for e in entities if getattr(e, "url", None)]
        if urls:
            text = "  ".join(urls[:3])
    if not text:
        if getattr(msg, "photo", None):          text = "📷 Photo"
        elif getattr(msg, "video", None):        text = "🎥 Video"
        elif getattr(msg, "voice", None):        text = "🎤 Voice message"
        elif getattr(msg, "audio", None):        text = "🎵 Audio"
        elif getattr(msg, "document", None):     text = "📄 Document"
        elif getattr(msg, "sticker", None):
            emoji = getattr(msg.sticker, "emoji", "") or ""
            text = f"🎴 Sticker {emoji}".strip()
        elif getattr(msg, "animation", None):    text = "🎞️ GIF"
        elif getattr(msg, "video_note", None):   text = "📹 Video note"
        elif getattr(msg, "contact", None):      text = "📞 Contact"
        elif getattr(msg, "location", None):     text = "📍 Location"
        elif getattr(msg, "poll", None):         text = "📊 Poll"
    if not text:
        return None
    return (text[: max_len - 1] + "…") if len(text) >= max_len else text


async def _is_raid_exempt(bot, group_id, user_id, flask_app) -> bool:
    """Admins / creator are exempt from the scope='all' raid message-lock.

    Tries the cached OfficialMember.is_admin first (no Telegram call); falls back
    to a live status check so a not-yet-cached admin is never muted."""
    try:
        if flask_app:
            with flask_app.app_context():
                from .models import OfficialMember
                m = OfficialMember.query.filter_by(
                    telegram_group_id=str(group_id), telegram_user_id=str(user_id)
                ).first()
                if m and m.is_admin:
                    return True
        member = await bot.get_chat_member(chat_id=int(group_id), user_id=int(user_id))
        return getattr(member, "status", None) in ("administrator", "creator")
    except Exception:
        return False


async def _announce_raid(bot, group_id, settings, flask_app):
    """Post the one-time in-group raid-mode alert and log the event (best-effort)."""
    from .bot_features import raid_guard
    # Raid Guard feature event — logged before the notify gate so silent
    # (notify=off) activations still count. Official lineage, best-effort.
    try:
        from .feature_usage import log_feature_usage
        if flask_app:
            with flask_app.app_context():
                log_feature_usage("official", "raid", group_ref=str(group_id),
                                  bot_ref="official", action="raid_mode_activated", commit=True)
    except Exception:
        pass
    cfg = raid_guard.get_config(settings)
    if not cfg.get("notify", True):
        return
    try:
        if _can_send_to_group(str(group_id)):
            notice = await bot.send_message(
                chat_id=int(group_id),
                text=raid_guard.activation_notice(
                    raid_guard.seconds_remaining(group_id),
                    raid_guard.lockdown_scope(settings),
                ),
                parse_mode=ParseMode.MARKDOWN,
            )
            # Optionally auto-delete the in-group alert after N seconds (0 = keep),
            # mirroring the custom-bot path so both lineages behave identically.
            try:
                auto_del = int(cfg.get("notice_auto_delete_seconds", 0) or 0)
            except (TypeError, ValueError):
                auto_del = 0
            if notice and auto_del > 0:
                asyncio.get_running_loop().call_later(
                    auto_del,
                    lambda: asyncio.ensure_future(_safe_delete(bot, int(group_id), notice.message_id)),
                )
    except Exception as exc:
        _log.debug("[OfficialBot] raid announce failed: %s", exc)
    _log_event(flask_app, str(group_id), "raid_mode_activated",
               raid_guard.explain(raid_guard.why(group_id)),
               {"moderator_username": "RaidGuard", "raid": raid_guard.why(group_id)})
    # Dashboard alert for the group owner (in-app bell + web push). Best-effort.
    try:
        if flask_app:
            with flask_app.app_context():
                from .models import TelegramGroup
                from .routes.notifications import create_notification
                tg = TelegramGroup.query.filter_by(telegram_group_id=str(group_id)).first()
                if tg and tg.owner_user_id:
                    from .dashboard_links import official_group
                    create_notification(
                        tg.owner_user_id, "raid_alert",
                        f"🚨 Raid mode on in {tg.title or 'your group'}",
                        "Coordinated spam detected — group messaging is temporarily restricted. "
                        "See Moderation → AutoMod → Protection activity.",
                        # /groups/<chat id> is the official group page (was a dead /bot/official/... link)
                        {"url": official_group(group_id), "group_id": str(group_id), "platform": "telegram"},
                    )
    except Exception:
        pass


def _automod_warn_enabled(settings: dict, rule: str) -> bool:
    """The rule's "Warn user" switch. Rules without their own config block
    (hidden URLs, promo patterns, Smart AI) use Smart moderation's switch."""
    am = (settings or {}).get("automod", {}) or {}
    cfg = am.get(rule)
    if not isinstance(cfg, dict):
        cfg = am.get("smart_mod", {}) or {}
    return bool(cfg.get("warn_user"))


def _record_automod_warning(flask_app, group_id: str, message, reason: str, msg_text=None):
    """Store an AutoMod warning; returns the member's active warning count, or
    None when disabled or on error. Kill switch: AUTOMOD_WARNINGS=0."""
    if not flask_app or os.environ.get("AUTOMOD_WARNINGS", "1").strip().lower() in ("0", "false", "off", "no"):
        return None
    user = message.from_user if message else None
    if user is None:
        return None
    try:
        with flask_app.app_context():
            from .models import db, OfficialMember, OfficialWarning
            db.session.add(OfficialWarning(
                telegram_group_id=str(group_id),
                target_user_id=str(user.id),
                target_username=user.username or "",
                moderator_user_id="automod",
                moderator_username="AutoMod",
                reason=f"AutoMod: {reason}",
                message_text=(msg_text or None),
            ))
            db.session.commit()
            count = OfficialWarning.query.filter_by(
                telegram_group_id=str(group_id), target_user_id=str(user.id), active=True,
            ).count()
            m = OfficialMember.query.filter_by(
                telegram_group_id=str(group_id), telegram_user_id=str(user.id)).first()
            if m:
                m.warnings = count
                db.session.commit()
            return count
    except Exception as exc:
        _log.warning("[OfficialBot] AutoMod warning save failed: %s", exc)
        try:
            from .models import db
            db.session.rollback()
        except Exception:
            pass
        return None


async def _automod_execute(bot, message, group_id: str, flask_app, rule: str, action: str,
                           mute_minutes: int = 5, notify_seconds: int = 10):
    """Delete the offending message and apply the configured action."""
    chat_id = message.chat_id
    user_id = message.from_user.id
    username = message.from_user.username if message.from_user else None
    first_name = (message.from_user.first_name or "User") if message.from_user else "User"
    rule_label = rule.replace("_", " ")
    msg_text = _msg_preview(message)

    try:
        await bot.delete_message(chat_id=chat_id, message_id=message.message_id)
    except Exception:
        pass

    # #10 — auto-delete behavior comes from the group's moderation settings.
    auto_delete = True
    _full_settings = {}
    try:
        if flask_app:
            with flask_app.app_context():
                from .models import TelegramGroup
                _tg = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
                if _tg:
                    _full_settings = (_tg.settings or {})
                    _mod = _full_settings.get("moderation", {})
                    auto_delete = _mod.get("auto_delete_warnings", True)
                    notify_seconds = int(_mod.get("auto_delete_warn_seconds", notify_seconds) or notify_seconds)
    except Exception:
        pass

    # Phase 3 raid mode — a burst of DISTINCT violators is a raid signature. Feed
    # the detector; on activation it locks down new joins and alerts once.
    try:
        from .bot_features import raid_guard
        if raid_guard.note_violation(group_id, user_id, _full_settings, name=raid_guard.name_of(message),
                                     rule=rule, text=message.text or message.caption or ""):
            await _announce_raid(bot, group_id, _full_settings, flask_app)
    except Exception as _re:
        _log.debug("raid_guard violation note failed: %s", _re)

    async def _timed_notify(text):
        try:
            nm = await bot.send_message(chat_id=chat_id, text=text)
            if auto_delete and notify_seconds > 0:
                asyncio.get_running_loop().call_later(
                    notify_seconds,
                    lambda: asyncio.ensure_future(_safe_delete(bot, chat_id, nm.message_id)),
                )
        except Exception:
            pass

    # AutoMod warnings count like /warn ones: a stored OfficialWarning, then the
    # group's escalation. Before this, "Warn user" only posted a notice, so
    # warnings never added up and escalation never ran for AutoMod hits.
    warn_count = None
    if action == "warn" or (action == "delete" and _automod_warn_enabled(_full_settings, rule)):
        warn_count = _record_automod_warning(flask_app, group_id, message, rule_label, msg_text)

    if action in ("delete", "warn"):
        suffix = f" Warning {warn_count}." if warn_count else ""
        await _timed_notify(f"⚠️ {first_name}, your message was removed: {rule_label}.{suffix}")
        if warn_count:
            await _check_warn_escalation(bot, chat_id, group_id, user_id,
                                         ("@" + username) if username else first_name,
                                         warn_count, flask_app)
    elif action == "mute":
        try:
            await bot.restrict_chat_member(
                chat_id=chat_id, user_id=user_id,
                permissions=ChatPermissions(can_send_messages=False),
                until_date=datetime.utcnow() + timedelta(minutes=mute_minutes),
            )
            await _timed_notify(f"🔇 {first_name} muted {mute_minutes}min: {rule_label}.")
        except Exception as exc:
            _log.warning("[OfficialBot] AutoMod mute failed: %s", exc)
    elif action == "ban":
        try:
            await bot.ban_chat_member(chat_id=chat_id, user_id=user_id)
            from .shared_bans import share_from_bot
            await share_from_bot(flask_app, "official", group_id, user_id,
                                 ("@" + username) if username else first_name, f"AutoMod: {rule_label}")
        except Exception as exc:
            _log.warning("[OfficialBot] AutoMod ban failed: %s", exc)
    elif action == "kick":
        try:
            await bot.ban_chat_member(chat_id=chat_id, user_id=user_id)
            await bot.unban_chat_member(chat_id=chat_id, user_id=user_id)
        except Exception as exc:
            _log.warning("[OfficialBot] AutoMod kick failed: %s", exc)

    _log.info("[OfficialBot] AutoMod: group=%s user=%s rule=%s action=%s", group_id, user_id, rule, action)
    meta = {
        "target_user_id": str(user_id),
        "target_username": username or "",
        "moderator_username": "AutoMod",
        "rule": rule,
        "action": action,
    }
    if msg_text:
        meta["message_text"] = msg_text
    _log_event(flask_app, group_id, "automod_action",
               f"User {user_id}: {rule} → {action}", meta)

    # Feature-usage spine (best-effort, never raises). Official-bot lineage.
    # feature = what was DETECTED (spam/link/nsfw/automod); the enforcement
    # action (warn/mute/ban/kick) is kept in meta for the breakdown.
    try:
        from .feature_usage import log_feature_usage, automod_feature
        if flask_app:
            with flask_app.app_context():
                log_feature_usage(
                    "official", automod_feature(rule), group_ref=str(group_id), user_ref=str(user_id),
                    bot_ref="official", action=rule, meta={"automod_action": action}, commit=True,
                )
                # Enforcement actions also get their own feature row (rare events)
                # so Warnings/Muting/Bans/Kicks have clean, queryable counts.
                if action in ("warn", "mute", "ban", "kick"):
                    log_feature_usage(
                        "official", action, group_ref=str(group_id), user_ref=str(user_id),
                        bot_ref="official", action=rule, commit=True,
                    )
                # Content Filter module (NSFW words + inline-button scan) gets its
                # own count so it isn't hidden behind the nsfw/automod buckets.
                if rule in ("nsfw_filter", "inline_button_scan"):
                    log_feature_usage(
                        "official", "content_filter", group_ref=str(group_id), user_ref=str(user_id),
                        bot_ref="official", action=rule, commit=True,
                    )
    except Exception:
        pass


async def _automod_check(bot, message, am_cfg: dict, group_id: str, flask_app, edited: bool = False) -> bool:
    """Apply all configured automod rules. Returns True if message was blocked.

    A retried / re-delivered update (same chat + message id) is not moderated or
    notified about a second time; it reports what the first delivery decided.

    edited=True: content rules only. Flood and slow-mode counters measure new
    messages, so an edit must not count towards them."""
    from .bot_features.moderation import (
        claim_message_event, finish_message_event, duplicate_event_result)
    first, key = claim_message_event(getattr(message, "chat_id", None), message)
    if not first:
        return duplicate_event_result(key)
    result = False
    try:
        result = await _automod_check_impl(bot, message, am_cfg, group_id, flask_app, edited)
        return result
    finally:
        finish_message_event(key, result)


async def _automod_check_impl(bot, message, am_cfg: dict, group_id: str, flask_app, edited: bool = False) -> bool:
    # Never moderate linked-channel auto-forwards (the comment-section anchor),
    # anonymous admins, or admin-allowlisted bots/channels. Without this the
    # channel post that opens a comment thread gets deleted as a "forwarded"
    # message and the comment section silently disappears.
    from .bot_features.bot_ui import is_moderation_exempt
    if is_moderation_exempt(message, am_cfg):
        return False

    text = (message.text or message.caption or "").strip()
    chat_id = message.chat_id
    user_id = message.from_user.id if message.from_user else None
    if not user_id:
        return False

    # Skip admins/creator
    try:
        member = await bot.get_chat_member(chat_id, user_id)
        if member.status in ("creator", "administrator"):
            return False
    except Exception:
        pass

    # Normalize homoglyphs so all subsequent text checks use the normalized form
    if am_cfg.get("homoglyphs", {}).get("enabled") and text:
        text = normalize_homoglyphs(text)

    # ── 0. NSFW / adult content + inline-button spam ─────────────────────────
    # Runs first so obvious adult spam dies before any softer rule. Shared
    # content_filter module keeps this identical to the custom-bot lineage
    # (bot-lineage rule). Plain text is conservative (humans may quote); NSFW or
    # scam links riding on inline buttons — which ordinary clients can't attach —
    # get the harsher action. CSAM is always the hardest action.
    nsfw_cfg = am_cfg.get("nsfw_filter", {})
    btn_cfg = am_cfg.get("inline_button_scan", {})
    if nsfw_cfg.get("enabled") or btn_cfg.get("enabled"):
        btn_texts, btn_urls = _cf.extract_buttons(message)
        entity_urls = _cf.extract_entity_urls(message)
        if nsfw_cfg.get("enabled"):
            extra = nsfw_cfg.get("extra_words", [])
            term, is_csam = _cf.nsfw_match(text, extra)
            on_button = False
            if not term:
                for bt in btn_texts:
                    t, c = _cf.nsfw_match(bt, extra)
                    if t:
                        term, is_csam, on_button = t, c, True
                        break
            if term:
                if is_csam:
                    act = nsfw_cfg.get("csam_action", "ban")
                elif on_button:
                    act = nsfw_cfg.get("button_action", "ban")
                else:
                    act = nsfw_cfg.get("action", "delete")
                await _automod_execute(bot, message, group_id, flask_app,
                                       "nsfw_filter", act)
                return True
        if btn_cfg.get("enabled") and _cf.has_inline_buttons(message):
            suspicious = any(_cf.is_suspicious_link(u) for u in (btn_urls + entity_urls))
            act = (btn_cfg.get("suspicious_action", "ban") if suspicious
                   else btn_cfg.get("action", "delete"))
            await _automod_execute(bot, message, group_id, flask_app,
                                   "inline_button_scan", act)
            return True

    # ── 1. Bad words ─────────────────────────────────────────────────────────
    bw_cfg = am_cfg.get("bad_words", {})
    if bw_cfg.get("enabled") and text:
        words = bw_cfg.get("words", [])
        text_lower = text.lower()
        for w in words:
            if w.lower() in text_lower:
                await _automod_execute(bot, message, group_id, flask_app,
                                       "bad_words", bw_cfg.get("action", "delete"))
                return True

    # ── 2. Spam detection ────────────────────────────────────────────────────
    spam_cfg = am_cfg.get("spam", {})
    if spam_cfg.get("enabled") and not edited:
        skey = f"{chat_id}:{user_id}"
        now = datetime.utcnow()
        window = spam_cfg.get("time_window_seconds", 10)
        max_msgs = spam_cfg.get("max_messages", 5)
        _spam_tracker.setdefault(skey, [])
        _spam_tracker[skey] = [t for t in _spam_tracker[skey] if (now - t).total_seconds() < window]
        _spam_tracker[skey].append(now)
        if len(_spam_tracker[skey]) > max_msgs:
            _spam_tracker[skey] = []
            await _automod_execute(bot, message, group_id, flask_app,
                                   "spam", spam_cfg.get("action", "mute"),
                                   mute_minutes=spam_cfg.get("mute_duration_minutes", 10))
            return True

    # ── 3. External links ────────────────────────────────────────────────────
    ext_cfg = am_cfg.get("external_links", {})
    if ext_cfg.get("enabled") and text and _URL_RE.search(text):
        whitelist = ext_cfg.get("whitelist", [])
        urls = _URL_RE.findall(text)
        blocked = any(not any(a in u for a in whitelist) for u in urls)
        if blocked:
            await _automod_execute(bot, message, group_id, flask_app,
                                   "external_links", ext_cfg.get("action", "delete"))
            return True

    # ── 4. Telegram links ────────────────────────────────────────────────────
    tl_cfg = am_cfg.get("telegram_links", {})
    if tl_cfg.get("enabled") and text and _TELEGRAM_LINK_RE.search(text):
        await _automod_execute(bot, message, group_id, flask_app,
                               "telegram_links", tl_cfg.get("action", "delete"))
        return True

    # ── 5. Caps lock ─────────────────────────────────────────────────────────
    caps_cfg = am_cfg.get("caps_lock", {})
    if caps_cfg.get("enabled") and text:
        min_len = caps_cfg.get("min_length", 10)
        threshold = caps_cfg.get("threshold_percent", caps_cfg.get("threshold", 70))
        letters = [c for c in text if c.isalpha()]
        if len(letters) >= min_len:
            ratio = sum(1 for c in letters if c.isupper()) / len(letters) * 100
            if ratio >= threshold:
                await _automod_execute(bot, message, group_id, flask_app,
                                       "caps_lock", caps_cfg.get("action", "delete"))
                return True

    # ── 6. Excessive emojis ──────────────────────────────────────────────────
    em_cfg = am_cfg.get("excessive_emojis", {})
    if em_cfg.get("enabled") and text:
        count = len(_EMOJI_RE.findall(text))
        if count > em_cfg.get("max_emojis", 10):
            await _automod_execute(bot, message, group_id, flask_app,
                                   "excessive_emojis", em_cfg.get("action", "delete"))
            return True

    # ── 7. Forwarded messages ────────────────────────────────────────────────
    fwd_cfg = am_cfg.get("forwarded_messages", {})
    # PTB 21.x replaced forward_date/forward_from/forward_from_chat with
    # forward_origin; getattr keeps this working across versions without
    # raising AttributeError on the removed attributes.
    _is_forward = (getattr(message, "forward_origin", None)
                   or getattr(message, "forward_date", None)
                   or getattr(message, "forward_from", None)
                   or getattr(message, "forward_from_chat", None))
    if fwd_cfg.get("enabled") and _is_forward:
        await _automod_execute(bot, message, group_id, flask_app,
                               "forwarded_messages", fwd_cfg.get("action", "delete"))
        return True

    # ── 8. Email detection ───────────────────────────────────────────────────
    mail_cfg = am_cfg.get("email_detection", {})
    if mail_cfg.get("enabled") and text and _EMAIL_RE.search(text):
        await _automod_execute(bot, message, group_id, flask_app,
                               "email_detection", mail_cfg.get("action", "delete"))
        return True

    # ── 9. Language filter ───────────────────────────────────────────────────
    lang_cfg = am_cfg.get("language_filter", {})
    if lang_cfg.get("enabled") and text:
        for lang in lang_cfg.get("languages", []):
            pattern = _LANG_RANGES.get(lang)
            if pattern and pattern.search(text):
                await _automod_execute(bot, message, group_id, flask_app,
                                       "language_filter", lang_cfg.get("action", "delete"))
                return True

    # ── 10. Bot mentions ─────────────────────────────────────────────────────
    bm_cfg = am_cfg.get("bot_mentions", {})
    if bm_cfg.get("enabled"):
        entities = message.entities or []
        for entity in entities:
            if str(entity.type) in ("MessageEntityType.MENTION", "mention"):
                mention = text[entity.offset: entity.offset + entity.length].lstrip("@")
                if mention.lower().endswith("bot"):
                    await _automod_execute(bot, message, group_id, flask_app,
                                           "bot_mentions", bm_cfg.get("action", "delete"))
                    return True

    # ── 11. Spoiler content ──────────────────────────────────────────────────
    sp_cfg = am_cfg.get("spoiler_content", {})
    if sp_cfg.get("enabled"):
        entities = message.entities or message.caption_entities or []
        for entity in entities:
            if str(entity.type) in ("MessageEntityType.SPOILER", "spoiler"):
                await _automod_execute(bot, message, group_id, flask_app,
                                       "spoiler_content", sp_cfg.get("action", "delete"))
                return True

    # ── Media-type checks ────────────────────────────────────────────────────
    _media_checks = [
        ("contact_sharing",  message.contact is not None),
        ("location_sharing", message.location is not None),
        ("voice_notes",      message.voice is not None),
        ("video_notes",      message.video_note is not None),
        ("file_attachments", message.document is not None),
        ("photos",           bool(message.photo)),
        ("videos",           message.video is not None),
        ("gifs",             message.animation is not None),
        ("stickers",         message.sticker is not None),
        ("games",            getattr(message, "game", None) is not None),
    ]
    for rule_key, present in _media_checks:
        mc = am_cfg.get(rule_key, {})
        if mc.get("enabled") and present:
            await _automod_execute(bot, message, group_id, flask_app,
                                   rule_key, mc.get("action", "delete"))
            return True

    # ── Smart Moderation Layer 2: hidden-URL + promotional pattern detection ─
    # Regex-based, no AI key needed — mirrors the custom-bot lineage
    # (moderation.check_hidden_urls / check_promotional_content). Gated by the
    # same smart_mod toggles so behaviour matches across all bots.
    sm_l2 = am_cfg.get("smart_mod", {})
    # Same trusted-user bypass as the custom-bot lineage (smart_mod.trusted_users).
    if is_trusted_user(user_id, sm_l2.get("trusted_users")):
        sm_l2 = {}
    if sm_l2.get("enabled") and text:
        l2_action = sm_l2.get("action", "delete")
        # Hidden/obfuscated URLs (hxxp://, t(.)me, "site dot com", example_com …).
        if sm_l2.get("hidden_url_detection", True):
            normalized = normalize_hidden_urls(text)
            if normalized != text and (_URL_RE.search(normalized)
                                       or _TELEGRAM_LINK_RE.search(normalized)):
                await _automod_execute(bot, message, group_id, flask_app,
                                       "hidden_url", l2_action)
                return True
        # Promotional / ads / referral / fake-earnings patterns.
        if sm_l2.get("promotional_detection", True):
            promo_rule = _promo_rule_match(
                text, bool(sm_l2.get("allow_referral_codes")),
                trusted_hosts=(am_cfg.get("external_links", {}) or {}).get("whitelist", []))
            if promo_rule:
                await _automod_execute(bot, message, group_id, flask_app,
                                       promo_rule, l2_action)
                return True

    # ── Smart AI Moderation (OPTIONAL — off by default) ──────────────────────
    # The official bot is rule-based by default. AI relevance/promo moderation
    # runs ONLY when an admin explicitly enables Smart AI Moderation, sets a
    # group topic, AND a workspace AI key resolves. Otherwise it silently no-ops
    # so we never act as if AI is on when it isn't.
    sm_cfg = am_cfg.get("smart_mod", {})
    if is_trusted_user(user_id, sm_cfg.get("trusted_users")):
        sm_cfg = {}
    if (sm_cfg.get("enabled") and sm_cfg.get("ai_enabled") and text
            and len((sm_cfg.get("group_topic") or "").strip()) > 0
            and len(text.split()) >= 10):
        if await _official_ai_moderation(bot, message, text, group_id, sm_cfg, flask_app):
            return True

    # ── Slow mode (per-user steady-pace gap) ─────────────────────────────────
    # Runs LAST so a too-fast message that is ALSO a content violation gets the
    # harsher content-specific action above, not a silent slow-mode delete.
    # Mirrors the custom-bot lineage (bot_features.moderation.check_slow_mode).
    slow_cfg = am_cfg.get("slow_mode", {})
    from . import platform_config as _pc
    if slow_cfg.get("enabled") and not edited and _pc.is_feature_enabled("bot_slow_mode_enabled", default=False):
        gap = max(5, int(slow_cfg.get("seconds_between_messages", 60) or 60))
        skey = f"{chat_id}:{user_id}"
        now = datetime.utcnow()
        last = _official_slow_tracker.get(skey)
        if last is not None and (now - last).total_seconds() < gap:
            # Optional high-XP exemption (rare path — only touches DB on a hit).
            min_level = int(slow_cfg.get("exempt_min_level", 0) or 0)
            if min_level > 0:
                try:
                    with flask_app.app_context():
                        from .models import OfficialMember
                        m = OfficialMember.query.filter_by(
                            telegram_group_id=str(group_id),
                            telegram_user_id=str(user_id),
                        ).first()
                        if m and (m.level or 0) >= min_level:
                            _official_slow_tracker[skey] = now  # treat as accepted
                            return False
                except Exception:
                    pass

            action = slow_cfg.get("action", "delete")
            notify = slow_cfg.get("notify", True)
            remaining = max(1, int(gap - (now - last).total_seconds()))
            uname = message.from_user.username if message.from_user else None
            display = ('@' + uname) if uname else (
                (message.from_user.first_name if message.from_user else None) or "there")

            if action == "restrict":
                # Restrict only until the next allowed time (auto-lifting cooldown);
                # floor 31s so Telegram never treats it as a permanent restriction.
                try:
                    await bot.delete_message(chat_id=chat_id, message_id=message.message_id)
                except Exception:
                    pass
                try:
                    await bot.restrict_chat_member(
                        chat_id=chat_id, user_id=user_id,
                        permissions=ChatPermissions(can_send_messages=False),
                        until_date=now + timedelta(seconds=max(remaining, 31)),
                    )
                except Exception as exc:
                    _log.debug("[OfficialBot] slow_mode restrict failed: %s", exc)
                if notify:
                    lw = _official_slow_warn_tracker.get(skey)
                    if lw is None or (now - lw).total_seconds() >= gap:
                        _official_slow_warn_tracker[skey] = now
                        try:
                            nm = await bot.send_message(
                                chat_id=chat_id,
                                text=f"⏳ Slow mode — {display}, please wait ~{remaining}s before posting again.",
                            )
                            asyncio.get_running_loop().call_later(
                                min(remaining, 15),
                                lambda: asyncio.ensure_future(_safe_delete(bot, chat_id, nm.message_id)),
                            )
                        except Exception:
                            pass
            elif action == "mute":
                await _automod_execute(bot, message, group_id, flask_app, "slow_mode", "mute",
                                       mute_minutes=int(slow_cfg.get("mute_duration_minutes", 5) or 5))
            elif action == "warn" and notify:
                lw = _official_slow_warn_tracker.get(skey)
                if lw is None or (now - lw).total_seconds() >= gap:
                    _official_slow_warn_tracker[skey] = now
                    await _automod_execute(bot, message, group_id, flask_app, "slow_mode", "warn")
                else:
                    try:
                        await bot.delete_message(chat_id=chat_id, message_id=message.message_id)
                    except Exception:
                        pass
            else:  # silent delete (default)
                try:
                    await bot.delete_message(chat_id=chat_id, message_id=message.message_id)
                except Exception:
                    pass
            # Do NOT advance the baseline on a rejected message.
            return True

        # Accepted — this becomes the new baseline.
        _official_slow_tracker[skey] = now

    return False


async def _official_ai_moderation(bot, message, text, group_id, sm_cfg, flask_app) -> bool:
    """Optional Smart AI Moderation for official-bot groups. Returns True if the
    message was blocked. No-ops (returns False) unless an AI key resolves for the
    group owner — so the default experience stays rule-based."""
    user_id = message.from_user.id if message.from_user else None
    if not user_id:
        return False
    # Per-user cooldown so we don't spend tokens on every message.
    key = (message.chat_id, user_id)
    rate = sm_cfg.get("ai_rate_limit_seconds", 30)
    now = datetime.utcnow()
    last = _official_ai_cooldown.get(key)
    if last and (now - last).total_seconds() < rate:
        return False
    _official_ai_cooldown[key] = now

    topic = (sm_cfg.get("group_topic") or "").strip()
    key_info = None
    try:
        with flask_app.app_context():
            from .models import TelegramGroup, User
            from .assistant.ai_key_resolver import get_workspace_ai_key
            tg = TelegramGroup.query.filter_by(telegram_group_id=str(group_id)).first()
            owner = User.query.get(tg.owner_user_id) if (tg and tg.owner_user_id) else None
            if not owner:
                return False
            key_info = get_workspace_ai_key(owner)
            if not key_info.get("api_key"):
                return False  # AI not configured → stay rule-based, silently
    except Exception as exc:
        _log.debug("[OfficialBot] Smart AI key resolve failed: %s", exc)
        return False

    try:
        from .bot_features.moderation import ModerationSystem
        import asyncio as _aio
        loop = _aio.get_running_loop()
        reply = getattr(message, "reply_to_message", None)
        reply_text = ((getattr(reply, "text", None) or getattr(reply, "caption", None) or "").strip()
                      if reply is not None else "")
        verdict, reason = await loop.run_in_executor(
            None, ModerationSystem._call_ai_moderation,
            text, topic, (message.chat.title or ""), key_info,
            ({"reply_to": reply_text} if reply_text else None),
        )
    except Exception as exc:
        _log.debug("[OfficialBot] Smart AI moderation call failed: %s", exc)
        return False

    # The model call can take seconds: re-read the group's CURRENT smart_mod config
    # (and admin status) before any action. Same rules as the custom-bot lineage.
    from .bot_features.moderation import revalidate_ai_decision
    fresh = None
    try:
        with flask_app.app_context():
            from .models import TelegramGroup, db as _db
            _tg = TelegramGroup.query.filter_by(telegram_group_id=str(group_id)).first()
            if _tg is not None:
                _db.session.refresh(_tg)
                fresh = dict((((_tg.settings or {}).get("automod", {}) or {}).get("smart_mod", {})) or {})
    except Exception as exc:
        _log.debug("[OfficialBot] fresh smart_mod re-read failed: %s", exc)
    decision, live = revalidate_ai_decision(fresh, user_id, verdict)
    action_now = live.get("action", "delete") if live else sm_cfg.get("action", "delete")
    observe = decision == "observe"

    if verdict in ("promotional", "irrelevant") and decision == "apply":
        try:
            member = await bot.get_chat_member(message.chat_id, user_id)
            if member.status in ("creator", "administrator"):
                decision = "skip:admin_since"
        except Exception:
            pass

    def _log_decision(label, status, code, executed):
        try:
            with flask_app.app_context():
                from .ai_activity import log_ai_activity
                uname = message.from_user.username if message.from_user else None
                log_ai_activity(
                    "official", str(group_id), "moderation", label,
                    detail=(reason or text or "")[:300],
                    target=("@" + uname) if uname else (str(user_id) if user_id else None),
                    status=status, source="ai_automod",
                    meta={"layer": "L3", "rule": f"ai_{verdict}", "reason_code": code,
                          "confidence_source": "model self-reported high/low label; not a calibrated probability",
                          "message": (text or "")[:1000], "reason": (reason or "")[:500],
                          "prompt_version": ModerationSystem.AI_MOD_PROMPT_VERSION,
                          "intended_action": action_now if verdict in ("promotional", "irrelevant") else "none",
                          "executed_action": executed},
                )
        except Exception:
            pass

    if verdict in ("uncertain", "unavailable", "ok") or decision != "apply":
        # Insufficient evidence, no decision, and confirmed-acceptable are distinct
        # reason codes. Confirmed-acceptable is only recorded in review mode.
        if verdict == "ok":
            if observe:
                _log_decision("Reviewed: message is acceptable", "ok", "acceptable", "none")
        elif verdict == "uncertain":
            _log_decision("Flagged for review: insufficient evidence (no action taken)", "skipped", "uncertain", "none")
        elif verdict == "unavailable":
            _log_decision("AI could not decide (no action taken)", "failed", "unavailable", "none")
        elif observe:
            _log_decision("Would remove (review mode, no action taken)", "skipped", verdict, "none")
        else:
            _log_decision("Not removed: settings changed while the AI was deciding", "skipped",
                          f"{verdict}:{decision}", "none")
        return False

    await _automod_execute(bot, message, group_id, flask_app, "smart_ai", action_now)
    _log_decision("Promotional content removed" if verdict == "promotional" else "Off-topic content removed",
                  "ok", verdict, action_now)
    return True


# ─── Shared helpers for moderation ───────────────────────────────────────────

def _log_xp_event(db, member, amount, reason):
    """Append an official-scope row to the XP ledger (source of truth for period XP).

    Flushes first so a brand-new member has an id. Never raises — the ledger is a
    reporting aid and must not break an XP award. Caller commits.
    """
    try:
        from .models import XpEvent
        if getattr(member, "id", None) is None:
            db.session.flush()
        if member.id and amount:
            db.session.add(XpEvent(
                scope="official", member_id=member.id, amount=int(amount), reason=reason,
            ))
    except Exception:
        pass


async def _apply_xp_penalty(flask_app, group_id: str, user_id: int, action: str):
    """Deduct XP per the group's levels.xp_penalty_<action> setting."""
    penalty_key = f"xp_penalty_{action}"
    try:
        with flask_app.app_context():
            from .models import TelegramGroup, OfficialMember, db
            tg = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
            if not tg:
                return
            penalty = (tg.settings or {}).get("levels", {}).get(penalty_key, 0)
            if not penalty:
                return
            m = OfficialMember.query.filter_by(
                telegram_group_id=group_id,
                telegram_user_id=str(user_id),
            ).first()
            if m:
                m.xp = max(0, (m.xp or 0) + penalty)  # penalty values are negative
                m.xp_1d  = max(0, (m.xp_1d  or 0) + penalty)
                m.xp_7d  = max(0, (m.xp_7d  or 0) + penalty)
                m.xp_30d = max(0, (m.xp_30d or 0) + penalty)
                m.level = _level_from_xp(m.xp)  # level (and level-derived role) must follow XP down
                m.role = _role_for_level((tg.settings or {}).get("levels", {}).get("roles", []), m.level)
                _log_xp_event(db, m, penalty, "penalty")
                db.session.commit()
    except Exception as exc:
        _log.debug("[OfficialBot] XP penalty (%s) failed: %s", action, exc)


async def _check_warn_escalation(bot, chat_id: int, group_id: str,
                                  target_id: int, target_name: str,
                                  warn_count: int, flask_app):
    """Apply the group's warning escalation after a new warning.

    One policy (warning_policy.effective_steps): the ladder if enabled, else the
    older single-threshold or max-warnings setting. Never more than one action
    per warning."""
    from . import warning_policy
    step, count = None, 0
    try:
        with flask_app.app_context():
            from .models import TelegramGroup, OfficialWarning
            tg = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
            if not tg:
                return
            _src, steps = warning_policy.effective_steps(tg.settings or {})

            def _count(hours):
                if not hours:
                    return warn_count
                return OfficialWarning.query.filter(
                    OfficialWarning.telegram_group_id == str(group_id),
                    OfficialWarning.target_user_id == str(target_id),
                    OfficialWarning.active.is_(True),
                    OfficialWarning.created_at >= datetime.utcnow() - timedelta(hours=int(hours)),
                ).count()

            step, count = warning_policy.pick_step(steps, _count)
    except Exception as exc:
        _log.debug("[OfficialBot] Warn escalation settings load failed: %s", exc)
        return
    if not step:
        return

    action = step["action"]
    try:
        if action == "mute":
            await bot.restrict_chat_member(
                chat_id=chat_id, user_id=target_id,
                permissions=ChatPermissions(can_send_messages=False),
                until_date=datetime.utcnow() + timedelta(minutes=step["duration_minutes"]),
            )
        elif action == "tempban":
            await bot.ban_chat_member(
                chat_id=chat_id, user_id=target_id,
                until_date=datetime.utcnow() + timedelta(hours=step["duration_hours"]),
            )
        elif action in ("ban", "kick"):
            await bot.ban_chat_member(chat_id=chat_id, user_id=target_id)
            if action == "kick":
                await bot.unban_chat_member(chat_id=chat_id, user_id=target_id)
            else:
                from .shared_bans import share_from_bot
                await share_from_bot(flask_app, "official", group_id, target_id, target_name,
                                     f"Reached {count} warnings")
        else:
            return
        icon = {"mute": "🔇", "kick": "👢"}.get(action, "🚫")
        notif = await bot.send_message(
            chat_id=chat_id,
            text=f"{icon} {target_name} {warning_policy.describe(step)} (reached {count} warnings).",
        )
        asyncio.get_running_loop().call_later(
            15, lambda: asyncio.ensure_future(_safe_delete(bot, chat_id, notif.message_id))
        )
        _log_event(flask_app, group_id, f"mod_{'tempmute' if action == 'mute' else action}",
                   f"{target_name} {warning_policy.describe(step)} by warning escalation",
                   {"target_user_id": str(target_id), "moderator_username": "AutoMod",
                    "reason": f"Warning escalation: {count} warnings", "action": action})
    except Exception as exc:
        _log.warning("[OfficialBot] Warn escalation action %s failed: %s", action, exc)


# ─── Moderation commands ─────────────────────────────────────────────────────

def _is_group_chat(update: Update) -> bool:
    return update.effective_chat and update.effective_chat.type in (ChatType.GROUP, ChatType.SUPERGROUP)


# ── Command routing helpers (official bot) ────────────────────────────────────

def _routing_allowed(tg_group, command: str, thread_id) -> bool:
    """Check command_routing config. Returns True if command is allowed in this thread."""
    settings = (tg_group.settings or {}) if tg_group else {}
    from .command_cleanup import is_command_enabled
    if not is_command_enabled(settings, command):
        return False  # Status switched off in the command table
    routing = settings.get("command_routing")
    if not routing:
        return True
    commands_cfg = routing.get("commands") or {}
    cmd_rule = commands_cfg.get(command) or commands_cfg.get(command.lstrip("/"))
    if not cmd_rule:
        return True
    scope = cmd_rule.get("scope", "all_group")
    if scope == "all_group":
        return True
    if scope == "disabled":
        return False
    allowed_ids = [str(t) for t in (cmd_rule.get("topic_ids") or [])]
    if not allowed_ids:
        return False
    return str(thread_id) in allowed_ids if thread_id is not None else False


async def _routing_reject(update, tg_group, command: str):
    """Send rejection reply or stay silent based on restricted_reply setting."""
    settings = (tg_group.settings or {}) if tg_group else {}
    routing = settings.get("command_routing") or {}
    if routing.get("restricted_reply", "silent") != "message":
        return
    msg_tpl = routing.get(
        "restricted_message",
        "⚠️ This command is only available in the {topic} topic.",
    )
    commands_cfg = routing.get("commands") or {}
    cmd_rule = commands_cfg.get(command) or commands_cfg.get(command.lstrip("/")) or {}
    topic_ids = cmd_rule.get("topic_ids") or []
    topics = routing.get("topics") or []
    topic_names = [
        t["name"] for t in topics if str(t.get("thread_id")) in [str(x) for x in topic_ids]
    ]
    topic_label = ", ".join(topic_names) if topic_names else "a specific topic"
    try:
        await update.message.reply_text(msg_tpl.format(topic=topic_label))
    except Exception:
        pass


def _capture_topic_official(tg_group, thread_id, topic_name=None) -> bool:
    """Upsert a known forum topic into tg_group.settings['command_routing']['topics']
    and into the group_forum_topics DB table.

    Returns True if settings was mutated (caller must flag_modified + commit).
    The DB upsert is best-effort and does not affect the return value.
    """
    if not tg_group or thread_id is None:
        return False
    settings = tg_group.settings or {}
    routing = settings.setdefault("command_routing", {
        "topics": [], "commands": {}, "restricted_reply": "silent",
        "restricted_message": "⚠️ This command is only available in the {topic} topic.",
    })
    topics = routing.setdefault("topics", [])
    tid = str(thread_id)
    name = topic_name or f"Topic {tid}"
    settings_mutated = False
    for t in topics:
        if str(t.get("thread_id")) == tid:
            if topic_name and t.get("name") != topic_name:
                t["name"] = topic_name
                settings_mutated = True
            break
    else:
        topics.append({"thread_id": tid, "name": name})
        settings_mutated = True

    # Persist to group_forum_topics table (best-effort)
    try:
        from .models import db as _db, GroupForumTopic
        from datetime import datetime as _dt
        tg_id = str(tg_group.telegram_group_id)
        existing = GroupForumTopic.query.filter_by(
            telegram_group_id=tg_id, thread_id=int(thread_id)
        ).first()
        if existing:
            existing.last_seen_at = _dt.utcnow()
            if topic_name and existing.name != topic_name:
                existing.name = topic_name
        else:
            _db.session.add(GroupForumTopic(
                telegram_group_id=tg_id,
                thread_id=int(thread_id),
                name=name,
            ))
    except Exception:
        pass

    return settings_mutated


async def _resolve_target(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Return (user_id, username, display_name) for the moderation target.
    Priority: replied-to message > first @mention arg.
    Returns (None, None, None) if no target found.
    """
    msg = update.message
    if msg and msg.reply_to_message and msg.reply_to_message.from_user:
        u = msg.reply_to_message.from_user
        return u.id, u.username or "", u.first_name or str(u.id)

    for entity in (msg.entities or []):
        if str(entity.type) in ("MessageEntityType.MENTION", "mention"):
            text = msg.text or ""
            mention = text[entity.offset: entity.offset + entity.length].lstrip("@")
            try:
                chat = await context.bot.get_chat(f"@{mention}")
                return chat.id, mention, chat.first_name or mention
            except Exception:
                pass
        elif str(entity.type) in ("MessageEntityType.TEXT_MENTION", "text_mention"):
            u = entity.user
            if u:
                return u.id, u.username or "", u.first_name or str(u.id)

    return None, None, None


async def _require_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Return True if the command sender is a group admin or creator.

    Uses a 5-minute DB cache on OfficialMember.is_admin to avoid a Telegram
    API call on every moderation command.
    """
    flask_app = context.bot_data.get("flask_app")
    chat_id = str(update.effective_chat.id)
    user_id = str(update.effective_user.id)
    _CACHE_TTL = 300  # seconds

    if flask_app:
        try:
            with flask_app.app_context():
                from .models import OfficialMember
                member = OfficialMember.query.filter_by(
                    telegram_group_id=chat_id,
                    telegram_user_id=user_id,
                ).first()
                if member and member.is_admin_cached_at:
                    age = (datetime.utcnow() - member.is_admin_cached_at).total_seconds()
                    if age < _CACHE_TTL:
                        return member.is_admin
        except Exception:
            pass

    # Cache miss or stale — fetch from Telegram API
    try:
        me = await context.bot.get_chat_member(
            update.effective_chat.id, update.effective_user.id
        )
        is_admin = me.status in ("creator", "administrator")
    except Exception:
        return False

    # Update DB cache asynchronously (best-effort)
    if flask_app:
        try:
            with flask_app.app_context():
                from .models import db, OfficialMember
                member = OfficialMember.query.filter_by(
                    telegram_group_id=chat_id,
                    telegram_user_id=user_id,
                ).first()
                if member:
                    member.is_admin = is_admin
                    member.is_admin_cached_at = datetime.utcnow()
                    db.session.commit()
        except Exception:
            pass

    return is_admin


def _parse_duration(args: list, default_minutes: int = 60) -> int:
    """Parse an optional duration like '30m', '2h', '1d' from command args. Returns minutes."""
    for arg in args:
        arg = arg.lower()
        try:
            if arg.endswith("d"):
                return int(arg[:-1]) * 1440
            elif arg.endswith("h"):
                return int(arg[:-1]) * 60
            elif arg.endswith("m"):
                return int(arg[:-1])
            elif arg.isdigit():
                return int(arg)
        except ValueError:
            pass
    return default_minutes


def _parse_reason(args: list) -> str:
    reason_parts = [a for a in args if not any(a.lower().endswith(s) for s in ("m", "h", "d")) and not a.isdigit() and not a.startswith("@")]
    return " ".join(reason_parts) if reason_parts else "No reason given"


async def _deny_admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE, command: str):
    """#7 — handle a non-admin using an admin-only command WITHOUT spamming the group.

    - delete the offending command message (if the group setting is on and the bot can delete)
    - log the attempt silently to the audit/event log
    - DM the user a short notice ONLY if they have already started the bot (never DM otherwise)
    """
    flask_app = context.bot_data.get("flask_app")
    group_id = str(update.effective_chat.id)
    user = update.effective_user
    msg = update.message

    delete_unauth = True
    started = False
    if flask_app and user:
        try:
            with flask_app.app_context():
                from .models import TelegramGroup, TelegramBotStarted
                tg = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
                if tg:
                    delete_unauth = (tg.settings or {}).get("automod", {}).get(
                        "delete_unauthorized_commands", True
                    )
                started = TelegramBotStarted.query.filter_by(
                    telegram_user_id=str(user.id)
                ).first() is not None
        except Exception:
            pass

    if delete_unauth and msg:
        try:
            await msg.delete()
        except Exception:
            pass

    _log_event(
        flask_app, group_id, "unauthorized_command",
        f"/{command} by {user.id if user else '?'}",
        {"command": command, "user_id": str(user.id) if user else "",
         "username": (user.username or "") if user else ""},
    )

    if started and user:
        try:
            await context.bot.send_message(
                user.id, f"⛔ /{command} is an admins-only command in that group."
            )
        except Exception:
            pass


async def cmd_warn(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_group_chat(update):
        return
    if not await _require_admin(update, context):
        await _deny_admin_command(update, context, "warn")
        return

    flask_app = context.bot_data.get("flask_app")
    group_id = str(update.effective_chat.id)
    target_id, target_username, target_name = await _resolve_target(update, context)
    if not target_id:
        await update.message.reply_text("❌ Reply to a user or mention them to warn.")
        return

    args = context.args or []
    reason = _parse_reason(args)

    warn_count = 1
    if flask_app:
        try:
            with flask_app.app_context():
                from .models import db, OfficialMember, OfficialWarning
                replied_text = None
                if update.message and update.message.reply_to_message:
                    rt = update.message.reply_to_message
                    replied_text = (rt.text or rt.caption or "")[:500] or None
                w = OfficialWarning(
                    telegram_group_id=group_id,
                    target_user_id=str(target_id),
                    target_username=target_username or "",
                    moderator_user_id=str(update.effective_user.id),
                    moderator_username=update.effective_user.username or "",
                    reason=reason,
                    message_text=replied_text,
                )
                db.session.add(w)
                db.session.commit()
                warn_count = OfficialWarning.query.filter_by(
                    telegram_group_id=group_id,
                    target_user_id=str(target_id),
                    active=True,
                ).count()
                m = OfficialMember.query.filter_by(
                    telegram_group_id=group_id,
                    telegram_user_id=str(target_id),
                ).first()
                if m:
                    m.warnings = warn_count
                    db.session.commit()
        except Exception as _e:
            _log.warning("[OfficialBot] Failed to save warning: %s", _e)

    _log_event(flask_app, group_id, "mod_warn",
               f"{target_name} warned by {update.effective_user.first_name}: {reason}",
               {"target_user_id": str(target_id),
                "moderator_id": str(update.effective_user.id), "reason": reason})

    warn_msg = await update.message.reply_text(
        f"⚠️ {target_name} has been warned.\n"
        f"Reason: {reason}\n"
        f"Warning #{warn_count}"
    )
    asyncio.get_running_loop().call_later(
        30, lambda: asyncio.ensure_future(_safe_delete(context.bot, update.effective_chat.id, warn_msg.message_id))
    )
    if flask_app:
        await _apply_xp_penalty(flask_app, group_id, target_id, "warn")
        await _check_warn_escalation(
            context.bot, update.effective_chat.id, group_id,
            target_id, target_name, warn_count, flask_app,
        )


async def cmd_ban(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_group_chat(update):
        return
    if not await _require_admin(update, context):
        await _deny_admin_command(update, context, "ban")
        return

    flask_app = context.bot_data.get("flask_app")
    group_id = str(update.effective_chat.id)
    chat_id = update.effective_chat.id
    target_id, target_username, target_name = await _resolve_target(update, context)
    if not target_id:
        await update.message.reply_text("❌ Reply to a user or mention them to ban.")
        return

    args = context.args or []
    reason = _parse_reason(args)

    try:
        await context.bot.ban_chat_member(chat_id=chat_id, user_id=target_id)
        _log_event(flask_app, group_id, "mod_ban",
                   f"{target_name} banned by {update.effective_user.first_name}: {reason}",
                   {"target_user_id": str(target_id), "moderator_id": str(update.effective_user.id), "reason": reason})
        ban_msg = await update.message.reply_text(f"🚫 {target_name} has been banned.\nReason: {reason}")
        asyncio.get_running_loop().call_later(
            15, lambda: asyncio.ensure_future(_safe_delete(context.bot, chat_id, ban_msg.message_id))
        )
        from .shared_bans import share_from_bot
        await share_from_bot(flask_app, "official", group_id, target_id, target_name, reason)
        if flask_app:
            await _apply_xp_penalty(flask_app, group_id, target_id, "ban")
    except Exception as exc:
        await update.message.reply_text(f"❌ Failed to ban: {exc}")


async def cmd_kick(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_group_chat(update):
        return
    if not await _require_admin(update, context):
        await _deny_admin_command(update, context, "kick")
        return

    flask_app = context.bot_data.get("flask_app")
    group_id = str(update.effective_chat.id)
    chat_id = update.effective_chat.id
    target_id, target_username, target_name = await _resolve_target(update, context)
    if not target_id:
        await update.message.reply_text("❌ Reply to a user or mention them to kick.")
        return

    args = context.args or []
    reason = _parse_reason(args)

    try:
        await context.bot.ban_chat_member(chat_id=chat_id, user_id=target_id)
        await context.bot.unban_chat_member(chat_id=chat_id, user_id=target_id)
        _log_event(flask_app, group_id, "mod_kick",
                   f"{target_name} kicked by {update.effective_user.first_name}: {reason}",
                   {"target_user_id": str(target_id), "moderator_id": str(update.effective_user.id), "reason": reason})
        kick_msg = await update.message.reply_text(f"👢 {target_name} has been kicked.\nReason: {reason}")
        asyncio.get_running_loop().call_later(
            15, lambda: asyncio.ensure_future(_safe_delete(context.bot, chat_id, kick_msg.message_id))
        )
        if flask_app:
            await _apply_xp_penalty(flask_app, group_id, target_id, "kick")
    except Exception as exc:
        await update.message.reply_text(f"❌ Failed to kick: {exc}")


async def cmd_mute(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_group_chat(update):
        return
    if not await _require_admin(update, context):
        await _deny_admin_command(update, context, "mute")
        return

    flask_app = context.bot_data.get("flask_app")
    group_id = str(update.effective_chat.id)
    chat_id = update.effective_chat.id
    target_id, target_username, target_name = await _resolve_target(update, context)
    if not target_id:
        await update.message.reply_text("❌ Reply to a user or mention them to mute.")
        return

    args = context.args or []
    duration_min = _parse_duration(args, default_minutes=60)
    reason = _parse_reason(args)
    until = datetime.utcnow() + timedelta(minutes=duration_min)

    try:
        await context.bot.restrict_chat_member(
            chat_id=chat_id, user_id=target_id,
            permissions=ChatPermissions(can_send_messages=False),
            until_date=until,
        )
        _log_event(flask_app, group_id, "mod_mute",
                   f"{target_name} muted {duration_min}min by {update.effective_user.first_name}: {reason}",
                   {"target_user_id": str(target_id), "moderator_id": str(update.effective_user.id),
                    "duration_minutes": duration_min, "reason": reason})
        if flask_app:
            try:
                with flask_app.app_context():
                    from .models import db, OfficialMember
                    m = OfficialMember.query.filter_by(
                        telegram_group_id=group_id,
                        telegram_user_id=str(target_id),
                    ).first()
                    if m:
                        m.is_muted = True
                        m.mute_until = until
                        db.session.commit()
            except Exception as _e:
                _log.debug("[OfficialBot] Failed to set mute on member: %s", _e)
        mute_msg = await update.message.reply_text(
            f"🔇 {target_name} muted for {duration_min} min.\nReason: {reason}"
        )
        asyncio.get_running_loop().call_later(
            15, lambda: asyncio.ensure_future(_safe_delete(context.bot, chat_id, mute_msg.message_id))
        )
        if flask_app:
            await _apply_xp_penalty(flask_app, group_id, target_id, "mute")
    except Exception as exc:
        await update.message.reply_text(f"❌ Failed to mute: {exc}")


async def cmd_unmute(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_group_chat(update):
        return
    if not await _require_admin(update, context):
        await _deny_admin_command(update, context, "unmute")
        return

    flask_app = context.bot_data.get("flask_app")
    group_id = str(update.effective_chat.id)
    chat_id = update.effective_chat.id
    target_id, target_username, target_name = await _resolve_target(update, context)
    if not target_id:
        await update.message.reply_text("❌ Reply to a user or mention them to unmute.")
        return

    try:
        from .telegram_permissions import full_member_permissions
        await context.bot.restrict_chat_member(
            chat_id=chat_id, user_id=target_id,
            permissions=full_member_permissions(),
        )
        _log_event(flask_app, group_id, "mod_unmute",
                   f"{target_name} unmuted by {update.effective_user.first_name}",
                   {"target_user_id": str(target_id), "moderator_id": str(update.effective_user.id)})
        if flask_app:
            try:
                with flask_app.app_context():
                    from .models import db, OfficialMember
                    m = OfficialMember.query.filter_by(
                        telegram_group_id=group_id,
                        telegram_user_id=str(target_id),
                    ).first()
                    if m:
                        m.is_muted = False
                        m.mute_until = None
                        db.session.commit()
            except Exception as _e:
                _log.debug("[OfficialBot] Failed to clear mute on member: %s", _e)
        await update.message.reply_text(f"🔊 {target_name} has been unmuted.")
    except Exception as exc:
        await update.message.reply_text(f"❌ Failed to unmute: {exc}")


async def cmd_tempban(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_group_chat(update):
        return
    if not await _require_admin(update, context):
        await _deny_admin_command(update, context, "tempban")
        return

    flask_app = context.bot_data.get("flask_app")
    group_id = str(update.effective_chat.id)
    chat_id = update.effective_chat.id
    target_id, target_username, target_name = await _resolve_target(update, context)
    if not target_id:
        await update.message.reply_text("❌ Reply to a user or mention them to temp-ban.")
        return

    args = context.args or []
    duration_min = _parse_duration(args, default_minutes=1440)
    reason = _parse_reason(args)
    until = datetime.utcnow() + timedelta(minutes=duration_min)

    try:
        await context.bot.ban_chat_member(chat_id=chat_id, user_id=target_id, until_date=until)
        hours = duration_min // 60
        label = f"{hours}h" if hours else f"{duration_min}m"
        _log_event(flask_app, group_id, "mod_tempban",
                   f"{target_name} temp-banned {label} by {update.effective_user.first_name}: {reason}",
                   {"target_user_id": str(target_id), "moderator_id": str(update.effective_user.id),
                    "duration_minutes": duration_min, "reason": reason})
        tb_msg = await update.message.reply_text(
            f"⛔ {target_name} temp-banned for {label}.\nReason: {reason}"
        )
        asyncio.get_running_loop().call_later(
            15, lambda: asyncio.ensure_future(_safe_delete(context.bot, chat_id, tb_msg.message_id))
        )
    except Exception as exc:
        await update.message.reply_text(f"❌ Failed to temp-ban: {exc}")


async def cmd_purge(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Delete the last N messages in the group (max 100). Usage: /purge [N]"""
    if not _is_group_chat(update):
        return
    if not await _require_admin(update, context):
        await _deny_admin_command(update, context, "purge")
        return

    flask_app = context.bot_data.get("flask_app")
    group_id = str(update.effective_chat.id)
    chat_id = update.effective_chat.id
    args = context.args or []
    try:
        n = min(int(args[0]), 100) if args else 10
    except ValueError:
        n = 10

    # Delete the /purge command message itself
    trigger_msg_id = update.message.message_id
    try:
        await context.bot.delete_message(chat_id=chat_id, message_id=trigger_msg_id)
    except Exception:
        pass

    # Delete the N messages before the purge command
    deleted = 0
    for mid in range(trigger_msg_id - 1, max(trigger_msg_id - n - 1, 0), -1):
        try:
            await context.bot.delete_message(chat_id=chat_id, message_id=mid)
            deleted += 1
        except Exception:
            pass

    _log_event(flask_app, group_id, "mod_purge",
               f"{deleted} messages purged by {update.effective_user.first_name}",
               {"moderator_id": str(update.effective_user.id), "count": deleted})

    try:
        notif = await context.bot.send_message(chat_id=chat_id, text=f"🗑️ Purged {deleted} messages.")
        asyncio.get_running_loop().call_later(
            5, lambda: asyncio.ensure_future(_safe_delete(context.bot, chat_id, notif.message_id))
        )
    except Exception:
        pass


async def _award_xp(flask_app, group_id: str, user, xp_gain: int = None):
    """Award XP to a user and update their level. Silently fails."""
    try:
        with flask_app.app_context():
            from .models import db, OfficialMember, TelegramGroup
            tg = TelegramGroup.query.filter_by(
                telegram_group_id=group_id, is_disabled=False
            ).first()
            if not tg:
                return
            lvl_settings = (tg.settings or {}).get("levels", {})
            if not lvl_settings.get("enabled", False):
                return

            # Use per-group xp_per_message setting; fall back to 10.
            if xp_gain is None:
                xp_gain = int(lvl_settings.get("xp_per_message", 10))

            m = OfficialMember.query.filter_by(
                telegram_group_id=group_id,
                telegram_user_id=str(user.id),
            ).first()
            if not m:
                m = OfficialMember(
                    telegram_group_id=group_id,
                    telegram_user_id=str(user.id),
                    username=user.username,
                    first_name=user.first_name,
                )
                db.session.add(m)

            now = datetime.utcnow()
            cooldown = int(lvl_settings.get("xp_cooldown_seconds", 60))
            if m.last_xp_at and (now - m.last_xp_at).total_seconds() < cooldown:
                # Still in cooldown — count message but skip XP
                m.message_count = (m.message_count or 0) + 1
                m.last_message_at = now
                db.session.commit()
                return

            old_level = m.level
            m.xp = (m.xp or 0) + xp_gain
            m.xp_1d  = (m.xp_1d  or 0) + xp_gain
            m.xp_7d  = (m.xp_7d  or 0) + xp_gain
            m.xp_30d = (m.xp_30d or 0) + xp_gain
            m.message_count = (m.message_count or 0) + 1
            m.last_message_at = now
            m.last_xp_at = now
            m.level = _level_from_xp(m.xp)
            m.role = _role_for_level(lvl_settings.get("roles", []), m.level)
            _log_xp_event(db, m, xp_gain, "message")
            db.session.commit()

            # Level-up notification
            if m.level > old_level:
                try:
                    from telegram import Bot as _Bot
                    pass  # bot is not available here; notification handled in on_message
                except Exception:
                    pass
    except Exception as exc:
        _log.debug("[OfficialBot] XP award failed: %s", exc)


def _handle_invite_join(flask_app, group_id: str, user, invite_link_obj) -> None:
    """Record a join made through a stored invite link and pay the inviter's referral XP.

    The rules (personal links only, one reward per person per group, no self-invites or bots, 0 = off,
    kill switch INVITE_XP_ENABLED=0) live in invite_referrals.py. XP also needs the group's XP system on,
    exactly like message XP. Never raises: a join must never fail because of this.
    """
    url = getattr(invite_link_obj, "invite_link", None) if invite_link_obj else None
    if not flask_app or not url:
        return
    try:
        with flask_app.app_context():
            from . import invite_referrals as _ref
            from .models import db, OfficialMember, TelegramGroup
            tg = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
            settings = (tg.settings if tg else {}) or {}
            res = _ref.record_join(
                {"telegram_group_id": group_id}, url, user.id, user.username,
                bool(getattr(user, "is_bot", False)), settings,
            )
            if not res or not res.xp:
                return
            lvl = settings.get("levels", {})
            if not lvl.get("enabled", False):
                return                                  # XP system is off in this group
            m = OfficialMember.query.filter_by(
                telegram_group_id=group_id, telegram_user_id=str(res.inviter_id),
            ).first()
            if not m:
                m = OfficialMember(
                    telegram_group_id=group_id, telegram_user_id=str(res.inviter_id),
                    username=res.inviter_username,
                )
                db.session.add(m)
            m.xp = (m.xp or 0) + res.xp
            m.xp_1d = (m.xp_1d or 0) + res.xp
            m.xp_7d = (m.xp_7d or 0) + res.xp
            m.xp_30d = (m.xp_30d or 0) + res.xp
            m.level = _level_from_xp(m.xp)
            m.role = _role_for_level(lvl.get("roles", []), m.level)
            _log_xp_event(db, m, res.xp, "referral")
            db.session.commit()
    except Exception as exc:
        _log.warning("[OfficialBot] invite join handling failed group=%s: %s", group_id, exc)


async def cmd_xp(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show XP and level for self or a mentioned user."""
    if not _is_group_chat(update):
        return

    flask_app = context.bot_data.get("flask_app")
    group_id = str(update.effective_chat.id)
    thread_id = getattr(update.message, "message_thread_id", None)

    tg_group = None
    if flask_app:
        try:
            with flask_app.app_context():
                from .models import TelegramGroup
                tg_group = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
        except Exception:
            pass
    if not _routing_allowed(tg_group, "/xp", thread_id):
        await _routing_reject(update, tg_group, "/xp")
        return

    target_id, _, target_name = await _resolve_target(update, context)
    if not target_id:
        target_id = update.effective_user.id
        target_name = update.effective_user.first_name or "You"

    xp = 0
    level = 1
    rank = None
    if flask_app:
        try:
            with flask_app.app_context():
                from .models import OfficialMember
                m = OfficialMember.query.filter_by(
                    telegram_group_id=group_id,
                    telegram_user_id=str(target_id),
                ).first()
                if m:
                    xp = m.xp
                    level = m.level
                    # Rank = position by XP desc
                    rank = OfficialMember.query.filter_by(
                        telegram_group_id=group_id,
                    ).filter(OfficialMember.xp > xp).count() + 1
        except Exception:
            pass

    next_level_xp = _xp_for_level(level + 1)
    bar_filled = min(int((xp % 100) / 10), 10)
    bar = "█" * bar_filled + "░" * (10 - bar_filled)

    text = (
        f"⭐ *{target_name}*\n"
        f"Level: {level}  |  XP: {xp}\n"
        f"[{bar}]\n"
        f"Next level: {next_level_xp} XP"
    )
    if rank:
        text += f"\nRank: #{rank} in this group"

    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)


async def cmd_leaderboard(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show top 10 members by XP in the group."""
    if not _is_group_chat(update):
        return

    flask_app = context.bot_data.get("flask_app")
    group_id = str(update.effective_chat.id)
    thread_id = getattr(update.message, "message_thread_id", None)

    tg_group = None
    if flask_app:
        try:
            with flask_app.app_context():
                from .models import TelegramGroup
                tg_group = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
        except Exception:
            pass
    if not _routing_allowed(tg_group, "/leaderboard", thread_id):
        await _routing_reject(update, tg_group, "/leaderboard")
        return

    leaders = []
    if flask_app:
        try:
            with flask_app.app_context():
                from .models import OfficialMember
                leaders = OfficialMember.query.filter_by(
                    telegram_group_id=group_id,
                ).filter(OfficialMember.xp > 0).order_by(OfficialMember.xp.desc()).limit(10).all()
        except Exception:
            pass

    if not leaders:
        await update.message.reply_text("📊 No XP data yet — levels must be enabled in group settings.")
        return

    medals = ["🥇", "🥈", "🥉"] + ["🏅"] * 7
    lines = ["*📊 Group Leaderboard*\n"]
    for i, m in enumerate(leaders):
        name = m.first_name or m.username or f"User {m.telegram_user_id}"
        lines.append(f"{medals[i]} {name} — Lv.{m.level} ({m.xp} XP)")

    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.MARKDOWN)


async def cmd_warnings(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show warning count for a user."""
    if not _is_group_chat(update):
        return
    flask_app = context.bot_data.get("flask_app")
    group_id = str(update.effective_chat.id)
    target_id, _, target_name = await _resolve_target(update, context)
    if not target_id:
        await update.message.reply_text("❌ Reply to a user or mention them.")
        return

    count = 0
    if flask_app:
        try:
            with flask_app.app_context():
                from .models import OfficialWarning
                count = OfficialWarning.query.filter_by(
                    telegram_group_id=group_id,
                    target_user_id=str(target_id),
                    active=True,
                ).count()
        except Exception:
            pass

    await update.message.reply_text(f"⚠️ {target_name} has {count} active warning(s) in this group.")


# ─── Additional commands (Phase 2) ───────────────────────────────────────────

async def cmd_tempmute(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Mute a user for a specified duration. Usage: /tempmute [@user] [30m|2h] [reason]"""
    if not _is_group_chat(update):
        return
    if not await _require_admin(update, context):
        await _deny_admin_command(update, context, "tempmute")
        return
    flask_app = context.bot_data.get("flask_app")
    group_id = str(update.effective_chat.id)
    chat_id = update.effective_chat.id
    target_id, target_username, target_name = await _resolve_target(update, context)
    if not target_id:
        await update.message.reply_text("❌ Reply to or mention a user.")
        return
    args = context.args or []
    duration_min = _parse_duration(args, default_minutes=30)
    reason = _parse_reason(args)
    until = datetime.utcnow() + timedelta(minutes=duration_min)
    try:
        await context.bot.restrict_chat_member(
            chat_id=chat_id, user_id=target_id,
            permissions=ChatPermissions(can_send_messages=False),
            until_date=until,
        )
        _log_event(flask_app, group_id, "mod_tempmute",
                   f"{target_name} temp-muted {duration_min}min: {reason}",
                   {"target_user_id": str(target_id), "duration_minutes": duration_min})
        msg = await update.message.reply_text(
            f"🔇 {target_name} muted for {duration_min} min.\nReason: {reason}"
        )
        asyncio.get_running_loop().call_later(
            15, lambda: asyncio.ensure_future(_safe_delete(context.bot, chat_id, msg.message_id))
        )
        if flask_app:
            await _apply_xp_penalty(flask_app, group_id, target_id, "mute")
    except Exception as exc:
        await update.message.reply_text(f"❌ Failed to mute: {exc}")


async def cmd_admins(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """List all current group admins."""
    if not _is_group_chat(update):
        return
    try:
        from .admin_list import format_admins
        admins = await context.bot.get_chat_administrators(update.effective_chat.id)
        await update.message.reply_text(
            format_admins(admins, update.effective_chat.title), parse_mode=ParseMode.HTML)
    except Exception as exc:
        _log.debug("[OfficialBot] /admins failed: %s", exc)
        await update.message.reply_text("❌ Could not fetch admins. Make sure the bot is an admin.")


async def cmd_roles(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show configured level-based roles for this group."""
    if not _is_group_chat(update):
        return
    flask_app = context.bot_data.get("flask_app")
    group_id = str(update.effective_chat.id)
    roles = []
    if flask_app:
        try:
            with flask_app.app_context():
                from .models import TelegramGroup
                tg = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
                if tg:
                    roles = (tg.settings or {}).get("levels", {}).get("roles", [])
        except Exception:
            pass
    if not roles:
        await update.message.reply_text("No level roles configured for this group.")
        return
    lines = ["🎖 *Level Roles*\n"]
    for r in sorted(roles, key=lambda x: x.get("level", 0)):
        lines.append(f"Level {r['level']}+ → {r['name']}")
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.MARKDOWN)


async def _show_rank(update: Update, context: ContextTypes.DEFAULT_TYPE, target_id=None):
    """Shared logic for /rank and /me."""
    flask_app = context.bot_data.get("flask_app")
    group_id = str(update.effective_chat.id)
    target_name = update.effective_user.first_name or "You"
    target_username = update.effective_user.username or ""
    if target_id is None:
        tgt_id, tgt_username, tgt_name = await _resolve_target(update, context)
        if not tgt_id:
            tgt_id = update.effective_user.id
            tgt_name = target_name
            tgt_username = target_username
        target_id, target_name, target_username = tgt_id, tgt_name, tgt_username or ""
    if target_id == update.effective_user.id:
        # self: use the full display name (first + last) for the card
        _eu = update.effective_user
        target_name = " ".join(x for x in ((_eu.first_name or "").strip(), (_eu.last_name or "").strip()) if x) or target_name
    xp, level, rank, total_members = 0, 1, None, 0
    role_name = ""
    group_settings = {}
    if flask_app:
        try:
            with flask_app.app_context():
                from .models import OfficialMember, TelegramGroup
                m = OfficialMember.query.filter_by(
                    telegram_group_id=group_id,
                    telegram_user_id=str(target_id),
                ).first()
                total_members = OfficialMember.query.filter_by(
                    telegram_group_id=group_id,
                ).count()
                if m:
                    xp = m.xp
                    level = _level_from_xp(xp)  # from XP, not the stored column (can lag after penalties)
                    role_name = getattr(m, "role", "") or ""
                    rank = OfficialMember.query.filter_by(
                        telegram_group_id=group_id,
                    ).filter(OfficialMember.xp > xp).count() + 1
                tg = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
                if tg:
                    group_settings = dict(tg.settings or {})
                    for r in sorted(
                        (tg.settings or {}).get("levels", {}).get("roles", []),
                        key=lambda x: x.get("level", 0),
                        reverse=True,
                    ):
                        if level >= r.get("level", 0):
                            role_name = r.get("name", role_name)
                            break
        except Exception:
            pass
    # Image card (shared renderer with custom bots). Same rank/level rules as the text
    # below; any failure falls through to the text reply. RANK_CARD_IMAGE=off disables it.
    import os as _os
    if rank and _os.environ.get("RANK_CARD_IMAGE", "on").lower() != "off":
        try:
            from types import SimpleNamespace
            from .bot_features import rank_card as _rc
            av_key, av_bytes = await _rc.fetch_avatar(context.bot, target_id)
            snap = _rc.build_snapshot(
                SimpleNamespace(xp=xp, level=level), rank, total_members, target_name,
                accent=_rc.accent_from_settings(group_settings),  # "Rank card style" colours, as on custom bots
                bg=_rc.bg_from_settings(group_settings),
                avatar_key=av_key if av_bytes else "", username=target_username,
                threshold=_xp_for_level, level_fn=_level_from_xp,
            )
            png = await asyncio.to_thread(_rc.render_cached, snap, av_bytes)
            await update.message.reply_photo(photo=png, caption=snap.caption)
            return
        except Exception as exc:
            _log.error("official /rank card failed, using text: %s", exc, exc_info=True)

    # Progress within the current level (level = every 100 XP), shown as a 10-cell
    # bar plus the exact XP remaining so the next milestone is obvious at a glance.
    xp_into_level = xp % 100
    next_xp = max(xp + 1, ((xp // 100) + 1) * 100)
    to_next = next_xp - xp
    bar_filled = min(int(xp_into_level / 10), 10)
    bar = "█" * bar_filled + "░" * (10 - bar_filled)
    pct = int(xp_into_level)  # 0–99 → percent through the level

    rank_line = (
        f"🥇 *Rank #{rank}*" + (f" of {total_members}" if total_members else "")
        if rank else "🥇 *Unranked* — send a message to start earning XP"
    )
    role_line = f"\n🎖 Role: *{role_name}*" if role_name else ""
    text = (
        f"🏅 *{target_name}*  ·  Level *{level}*\n"
        f"{rank_line}{role_line}\n\n"
        f"⭐ XP: *{xp:,}*\n"
        f"`[{bar}]` {pct}%\n"
        f"⏭ *{to_next:,} XP* to Level {level + 1} (at {next_xp:,} XP)"
    )
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)


async def cmd_rank(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show rank and level for self or a mentioned user."""
    if not _is_group_chat(update):
        return

    flask_app = context.bot_data.get("flask_app")
    group_id = str(update.effective_chat.id)
    thread_id = getattr(update.message, "message_thread_id", None)
    tg_group = None
    if flask_app:
        try:
            with flask_app.app_context():
                from .models import TelegramGroup
                tg_group = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
        except Exception:
            pass
    if not _routing_allowed(tg_group, "/rank", thread_id):
        await _routing_reject(update, tg_group, "/rank")
        return

    await _show_rank(update, context)


async def cmd_me(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show your own rank and level."""
    if not _is_group_chat(update):
        return
    await _show_rank(update, context, target_id=update.effective_user.id)


async def cmd_whois(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show detailed info about a user (admins only)."""
    if not _is_group_chat(update):
        return
    if not await _require_admin(update, context):
        await _deny_admin_command(update, context, "whois")
        return
    flask_app = context.bot_data.get("flask_app")
    group_id = str(update.effective_chat.id)
    target_id, _, target_name = await _resolve_target(update, context)
    if not target_id:
        await update.message.reply_text("❌ Reply to a user or mention them.")
        return
    xp, level, warnings_count, first_name = 0, 1, 0, target_name
    role, is_muted, mute_until, is_verified, wallet = "member", False, None, False, None
    if flask_app:
        try:
            with flask_app.app_context():
                from .models import OfficialMember, OfficialWarning
                m = OfficialMember.query.filter_by(
                    telegram_group_id=group_id,
                    telegram_user_id=str(target_id),
                ).first()
                if m:
                    xp, level = m.xp, m.level
                    first_name = m.first_name or target_name
                    role = getattr(m, "role", "member") or "member"
                    is_muted = getattr(m, "is_muted", False)
                    mute_until = getattr(m, "mute_until", None)
                    is_verified = getattr(m, "is_verified", False)
                    wallet = getattr(m, "wallet_address", None)
                warnings_count = OfficialWarning.query.filter_by(
                    telegram_group_id=group_id,
                    target_user_id=str(target_id),
                    active=True,
                ).count()
        except Exception:
            pass
    mute_str = ""
    if is_muted:
        mute_str = f"\nMuted: ✅" + (f" until {mute_until.strftime('%Y-%m-%d %H:%M')} UTC" if mute_until else "")
    wallet_str = f"\nWallet: `{wallet}`" if wallet else ""
    await update.message.reply_text(
        f"🔍 *{first_name}*\n"
        f"ID: `{target_id}`\n"
        f"Role: {role} | Level: {level} | XP: {xp:,}\n"
        f"Active warnings: {warnings_count}\n"
        f"Verified: {'✅' if is_verified else '❌'}"
        f"{mute_str}{wallet_str}",
        parse_mode=ParseMode.MARKDOWN,
    )


async def cmd_wallet(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Set or view your wallet address. Usage: /wallet <address>"""
    flask_app = context.bot_data.get("flask_app")
    user = update.effective_user
    args = context.args or []

    if not flask_app:
        await update.message.reply_text("❌ Service unavailable.")
        return

    if args:
        # Set wallet
        address = args[0].strip()
        if len(address) > 500:
            await update.message.reply_text("❌ Address too long (max 500 chars).")
            return
        group_id = str(update.effective_chat.id) if _is_group_chat(update) else None
        try:
            with flask_app.app_context():
                from .models import db, OfficialMember
                if group_id:
                    m = OfficialMember.query.filter_by(
                        telegram_group_id=group_id,
                        telegram_user_id=str(user.id),
                    ).first()
                else:
                    m = OfficialMember.query.filter_by(
                        telegram_user_id=str(user.id),
                    ).first()
                if m:
                    m.wallet_address = address
                    m.wallet_submitted_at = datetime.utcnow()
                    db.session.commit()
                    await update.message.reply_text("✅ Wallet address saved.")
                else:
                    await update.message.reply_text("❌ No membership record found. Send a message in the group first.")
        except Exception as _e:
            _log.error("[OfficialBot] wallet save error: %s", _e)
            await update.message.reply_text("❌ Failed to save wallet.")
    else:
        # View wallet
        group_id = str(update.effective_chat.id) if _is_group_chat(update) else None
        wallet = None
        try:
            with flask_app.app_context():
                from .models import OfficialMember
                if group_id:
                    m = OfficialMember.query.filter_by(
                        telegram_group_id=group_id,
                        telegram_user_id=str(user.id),
                    ).first()
                else:
                    m = OfficialMember.query.filter_by(
                        telegram_user_id=str(user.id),
                    ).first()
                if m:
                    wallet = getattr(m, "wallet_address", None)
        except Exception:
            pass
        if wallet:
            await update.message.reply_text(
                f"💳 Your wallet address:\n`{wallet}`",
                parse_mode=ParseMode.MARKDOWN,
            )
        else:
            await update.message.reply_text("No wallet address set. Use /wallet <address> to set one.")


async def cmd_report(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Report a user to group admins."""
    if not _is_group_chat(update):
        return
    flask_app = context.bot_data.get("flask_app")
    group_id = str(update.effective_chat.id)
    chat_id = update.effective_chat.id
    reporter = update.effective_user
    target_id, _, target_name = await _resolve_target(update, context)
    if not target_id:
        await update.message.reply_text("❌ Reply to a message to report the user.")
        return
    reason = " ".join(context.args) if context.args else "No reason given"
    report_text = (
        f"🚨 *User Reported*\n"
        f"Reported: {target_name} (`{target_id}`)\n"
        f"By: {reporter.first_name} (`{reporter.id}`)\n"
        f"Reason: {reason}"
    )
    try:
        notif = await update.message.reply_text(report_text, parse_mode=ParseMode.MARKDOWN)
        asyncio.get_running_loop().call_later(
            60, lambda: asyncio.ensure_future(_safe_delete(context.bot, chat_id, notif.message_id))
        )
    except Exception as exc:
        _log.debug("[OfficialBot] Report send failed: %s", exc)
    _log_event(flask_app, group_id, "user_reported",
               f"{target_name} reported by {reporter.first_name}: {reason}",
               {"target_user_id": str(target_id), "reporter_id": str(reporter.id)})
    if flask_app:
        try:
            with flask_app.app_context():
                from . import report_review
                from .models import db, OfficialReportedMessage
                _reported = update.message.reply_to_message
                rpt = OfficialReportedMessage(
                    telegram_group_id=group_id,
                    reporter_user_id=str(reporter.id),
                    reporter_username=reporter.username,
                    reported_user_id=str(target_id) if target_id else None,
                    reported_username=target_name,
                    reported_message_id=_reported.message_id if _reported else None,
                    reason=reason[:500],
                    status="open",
                    details=report_review.snapshot(update.effective_chat, target_id, _reported),
                )
                db.session.add(rpt)
                db.session.commit()
                # Dashboard alert for the group owner (in-app bell + web push).
                try:
                    from .models import TelegramGroup
                    from .routes.notifications import create_notification
                    tg = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
                    if tg and tg.owner_user_id:
                        from .dashboard_links import official_group, REPORTS
                        create_notification(
                            tg.owner_user_id, "report",
                            f"🚩 New report in {tg.title or 'your group'}",
                            f"{target_name} was reported. Reason: {reason[:120]}. Open Moderation → Reports to act on it.",
                            # Chat id, not the row id: /groups/<chat id> is the page.
                            {"url": official_group(tg.telegram_group_id, REPORTS),
                             "group_id": str(tg.telegram_group_id), "platform": "telegram"},
                        )
                except Exception:
                    pass
        except Exception as exc:
            _log.debug("[OfficialBot] OfficialReportedMessage save failed: %s", exc)

    # DM the admins chosen under Moderation > Reports (all, or the selected ones).
    # This step was missing on the official bot, so nobody got a report DM.
    rep_settings = {}
    if flask_app:
        try:
            with flask_app.app_context():
                from .models import TelegramGroup
                tg = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
                rep_settings = dict(((tg.settings or {}).get("reports") or {}) if tg else {})
        except Exception as exc:
            _log.debug("[OfficialBot] report settings load failed: %s", exc)
    if rep_settings.get("enabled", True) is False:
        return
    try:
        from html import escape as _esc
        from .report_notify import dm_report_admins
        chat = update.effective_chat
        replied = update.message.reply_to_message
        link = ""
        if replied:
            if chat.username:
                link = f"https://t.me/{chat.username}/{replied.message_id}"
            elif str(chat_id).startswith("-100"):
                link = f"https://t.me/c/{str(chat_id)[4:]}/{replied.message_id}"
        dm = (
            f"🚨 <b>New report in {_esc(chat.title or 'your group')}</b>\n"
            f"Reported: {_esc(str(target_name))} (<code>{target_id}</code>)\n"
            f"By: {_esc(reporter.first_name or '')} (<code>{reporter.id}</code>)\n"
            f"Reason: {_esc(reason)}"
        )
        if replied and (replied.text or replied.caption):
            dm += f"\n\n<i>{_esc((replied.text or replied.caption)[:400])}</i>"
        if link:
            dm += f'\n\n<a href="{link}">Open the message</a>'
        await dm_report_admins(context.bot, chat_id, rep_settings, dm, parse_mode=ParseMode.HTML,
                               reporter_id=getattr(update.effective_user, "id", None))
    except Exception as exc:
        _log.warning("[OfficialBot] report admin DMs failed: %s", exc)


async def cmd_removewarning(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Remove the most recent warning from a user."""
    if not _is_group_chat(update):
        return
    if not await _require_admin(update, context):
        await _deny_admin_command(update, context, "removewarning")
        return
    flask_app = context.bot_data.get("flask_app")
    group_id = str(update.effective_chat.id)
    target_id, _, target_name = await _resolve_target(update, context)
    if not target_id:
        await update.message.reply_text("❌ Reply to a user or mention them.")
        return
    removed = False
    if flask_app:
        try:
            with flask_app.app_context():
                from .models import db, OfficialWarning
                last_warn = (
                    OfficialWarning.query
                    .filter_by(telegram_group_id=group_id,
                               target_user_id=str(target_id), active=True)
                    .order_by(OfficialWarning.created_at.desc())
                    .first()
                )
                if last_warn:
                    last_warn.active = False
                    db.session.commit()
                    removed = True
                    # Sync warnings counter on OfficialMember
                    from .models import OfficialMember
                    m = OfficialMember.query.filter_by(
                        telegram_group_id=group_id,
                        telegram_user_id=str(target_id),
                    ).first()
                    if m:
                        remaining = OfficialWarning.query.filter_by(
                            telegram_group_id=group_id,
                            target_user_id=str(target_id),
                            active=True,
                        ).count()
                        m.warnings = remaining
                        db.session.commit()
        except Exception as _e:
            _log.warning("[OfficialBot] removewarning error: %s", _e)
    if removed:
        await update.message.reply_text(f"✅ Removed last warning from {target_name}.")
    else:
        await update.message.reply_text(f"ℹ️ {target_name} has no active warnings.")


async def cmd_rules(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """The group's rules, from Members → Welcome (same as custom bots)."""
    if not _is_group_chat(update):
        return
    flask_app = context.bot_data.get("flask_app")
    rules = ""
    if flask_app:
        try:
            with flask_app.app_context():
                from .models import TelegramGroup
                tg = TelegramGroup.query.filter_by(telegram_group_id=str(update.effective_chat.id)).first()
                rules = (((tg.settings or {}).get("welcome") or {}).get("rules_text") or "").strip() if tg else ""
        except Exception:
            rules = ""
    await update.message.reply_text(f"📜 Rules\n\n{rules}" if rules else "This group hasn't set its rules yet.")


async def cmd_support(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Where to get help (same as custom bots)."""
    frontend = os.environ.get("FRONTEND_URL", "https://telegizer.com").rstrip("/")
    await update.message.reply_text(
        "💬 Need help?\n\n"
        f"• Open your dashboard: {frontend}/dashboard\n"
        f"• Help center: {frontend}/support",
        disable_web_page_preview=True,
    )


async def cmd_groupinfo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show group statistics."""
    if not _is_group_chat(update):
        return
    flask_app = context.bot_data.get("flask_app")
    group_id = str(update.effective_chat.id)
    chat = update.effective_chat
    member_count, total_xp, warning_count = 0, 0, 0
    if flask_app:
        try:
            with flask_app.app_context():
                from .models import OfficialMember, OfficialWarning, db
                from sqlalchemy import func
                member_count = OfficialMember.query.filter_by(telegram_group_id=group_id).count()
                total_xp = (
                    db.session.query(func.sum(OfficialMember.xp))
                    .filter(OfficialMember.telegram_group_id == group_id)
                    .scalar() or 0
                )
                warning_count = OfficialWarning.query.filter_by(
                    telegram_group_id=group_id, active=True
                ).count()
        except Exception:
            pass
    try:
        tg_count = await context.bot.get_chat_member_count(chat.id)
    except Exception:
        tg_count = member_count
    await update.message.reply_text(
        f"ℹ️ *{chat.title}*\n"
        f"Members: {tg_count:,}\n"
        f"Tracked XP members: {member_count:,}\n"
        f"Total XP awarded: {total_xp:,}\n"
        f"Active warnings: {warning_count}\n"
        f"Type: {chat.type}",
        parse_mode=ParseMode.MARKDOWN,
    )


async def cmd_auditlog(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show recent moderation events (admins only)."""
    if not _is_group_chat(update):
        return
    if not await _require_admin(update, context):
        await _deny_admin_command(update, context, "auditlog")
        return
    flask_app = context.bot_data.get("flask_app")
    group_id = str(update.effective_chat.id)
    entries = []
    if flask_app:
        try:
            with flask_app.app_context():
                from .models import BotEvent
                rows = (
                    BotEvent.query
                    .filter(
                        BotEvent.telegram_group_id == group_id,
                        BotEvent.event_type.in_([
                            "mod_ban", "mod_kick", "mod_mute", "mod_tempmute",
                            "mod_warn", "mod_tempban", "automod_action",
                            "user_reported",
                        ]),
                    )
                    .order_by(BotEvent.created_at.desc())
                    .limit(10)
                    .all()
                )
                entries = [
                    {
                        "ts": r.created_at.strftime("%m/%d %H:%M"),
                        "type": r.event_type.replace("mod_", "").upper(),
                        "msg": (r.message or "")[:80],
                    }
                    for r in rows
                ]
        except Exception:
            pass
    if not entries:
        await update.message.reply_text("📋 No recent moderation events.")
        return
    lines = ["📋 *Recent Moderation Log*\n"]
    for e in entries:
        lines.append(f"[{e['ts']}] {e['type']}: {e['msg']}")
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.MARKDOWN)


# ─── /ask — Knowledge Base Q&A ────────────────────────────────────────────────

async def _maybe_escalate_kb(bot, flask_app, group_id, question, message, confidence):
    """Escalate a low-confidence / no-answer KB question to the group's admins.

    Returns the escalation id (truthy) when one was recorded, else a falsy value. Honors the group's
    Escalation settings (enabled + ai_kb type + admin_ids); silently no-ops
    otherwise so we never spam.
    """
    if not flask_app:
        return False
    try:
        sender = message.from_user if message else None
        # Anti-ban: throttle so a user spamming /ask can't flood admin DMs.
        cd_key = f"{group_id}:{getattr(sender, 'id', '')}"
        now = datetime.utcnow()
        last = _kb_escalation_cooldown.get(cd_key)
        if last and (now - last).total_seconds() < 60:
            return False
        _kb_escalation_cooldown[cd_key] = now

        with flask_app.app_context():
            from .models import TelegramGroup
            tg = TelegramGroup.query.filter_by(telegram_group_id=str(group_id)).first()
            if not tg:
                return False
            settings = tg.settings or {}
            group_name = tg.title or getattr(tg, "name", None) or "this community"
        from .bot_features.escalation import trigger_escalation
        event_id = await trigger_escalation(
            bot=bot,
            group_settings=settings,
            issue_type="ai_kb",
            original_content=question,
            context_data={
                "confidence": confidence,
                "group_name": group_name,
                "user_id": getattr(sender, "id", None),
                "username": getattr(sender, "username", None) or "",
                "thread_id": getattr(message, "message_thread_id", None),
            },
            app=flask_app,
            telegram_group_id=str(group_id),
            original_message=message,
        )
        return event_id
    except Exception as exc:
        _log.debug("KB escalation failed: %s", exc)
        return None


async def cmd_ask(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Answer a question from the group's knowledge base."""
    if not _is_group_chat(update):
        await update.message.reply_text("Use /ask in a group where the bot is active.")
        return
    flask_app = context.bot_data.get("flask_app")
    group_id = str(update.effective_chat.id)
    question = " ".join(context.args).strip() if context.args else ""
    if not question:
        await update.message.reply_text("Usage: /ask <your question>")
        return

    thinking_msg = await update.message.reply_text("🔍 Searching knowledge base…")
    try:
        from .bot_features.knowledge_base import KnowledgeBaseSystem
        kb = KnowledgeBaseSystem(flask_app)
        # Load AI-knowledge auto-replies (incl. escalation-learned answers) so a
        # previously-resolved question gets answered directly next time.
        kb_settings = {}
        auto_reply_triggers = []
        try:
            with flask_app.app_context():
                from .models import TelegramGroup, AutoResponse
                tg = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
                kb_settings = (tg.settings or {}).get("knowledge_base", {}) if tg else {}
                if kb_settings.get("use_auto_replies_as_knowledge", False):
                    trs = AutoResponse.query.filter_by(
                        telegram_group_id=group_id, is_enabled=True,
                        use_as_ai_knowledge=True, response_type="auto_response",
                    ).all()
                    auto_reply_triggers = [
                        {"trigger": t.trigger_text, "response": t.response_text} for t in trs
                    ]
        except Exception:
            pass
        answer, confidence = await kb.answer_question(
            question=question,
            group_id=None,
            telegram_group_id=group_id,
            kb_settings=kb_settings or None,
            auto_reply_triggers=auto_reply_triggers or None,
        )
    except Exception as exc:
        _log.error("cmd_ask error: %s", exc)
        answer, confidence = None, 0.0

    try:
        await thinking_msg.delete()
    except Exception:
        pass

    if not answer:
        # The model signalled the KB has no answer (NO_ANSWER sentinel).
        # Don't just give up — flag it to the group admins (if escalation is on),
        # so they can answer and teach the bot for next time.
        escalated = await _maybe_escalate_kb(
            context.bot, flask_app, group_id, question, update.message, confidence
        )
        if escalated:
            ack = await update.message.reply_text(
                "✅ I've forwarded your question to the group admins — "
                "you'll get an answer shortly."
            )
            # An admin may answer by replying to this message instead of the question.
            from .bot_features.escalation import remember_ack
            remember_ack(flask_app, escalated, getattr(ack, "message_id", None))
        else:
            await update.message.reply_text(
                "I don't have that in the knowledge base yet — an admin can help with this one."
            )
        return

    from .bot_utils import reply_ai_answer
    await reply_ai_answer(update.message, answer, prefix="💡 *Answer:*\n")


# ─── Auto KB reply (official bot) ────────────────────────────────────────────
# The dashboard and Quick Settings expose knowledge_base.auto_reply_enabled, but
# the official bot historically only answered via /ask — the toggle did nothing.
# This implements it: qualifying member questions get answered from the group's
# knowledge base; unanswered ones are escalated to the configured admins' DMs
# instead of a public "I don't know".
# Kill switch: set OFFICIAL_KB_AUTO_REPLY=0 to disable globally without a deploy.

_KB_CASUAL_RE = re.compile(
    r"^(hi|hello|hey|hiya|howdy|sup|yo|ok|okay|lol|lmao|haha|thanks|thank you|thx"
    r"|np|yw|brb|gtg|bye|cya|gm|gn|gg)[\s!?.]*$",
    re.IGNORECASE,
)


def _looks_like_kb_question(text: str, kb_cfg: dict) -> bool:
    """Heuristic: is this message worth an AI knowledge-base lookup?"""
    if not text or not text.strip() or text.startswith("/"):
        return False
    if len(text.split()) < int(kb_cfg.get("min_message_words", 5) or 0):
        return False
    if not re.sub(r"[^\w\s]", "", text, flags=re.UNICODE).strip():
        return False
    return not _KB_CASUAL_RE.match(text.lower().strip())


async def _maybe_auto_kb_reply(context, message, group_id, settings, flask_app):
    """Answer a group message from the KB when AI Auto-Reply is enabled."""
    import os
    if os.environ.get("OFFICIAL_KB_AUTO_REPLY", "1") == "0":
        return
    kb_cfg = (settings or {}).get("knowledge_base", {})
    if not (kb_cfg.get("enabled", True) and kb_cfg.get("auto_reply_enabled", False)):
        return
    if not kb_cfg.get("auto_reply_in_groups", True):
        return

    text = message.text or ""
    bot_username = (context.bot.username or "").lower()

    # Detect an explicit interaction: @mention of the bot or a reply to the bot.
    mentioned = bool(bot_username) and f"@{bot_username}" in text.lower()
    rt = message.reply_to_message
    replied_to_bot = bool(
        rt and rt.from_user and (rt.from_user.username or "").lower() == bot_username
    )
    explicit = mentioned or replied_to_bot
    if kb_cfg.get("auto_reply_mention_only", True) and not explicit:
        return
    if mentioned:
        text = re.sub(rf"@{re.escape(bot_username)}", "", text, flags=re.IGNORECASE).strip()

    # Explicit interactions skip the length/casual heuristics — the member is
    # deliberately talking to the bot.
    if explicit:
        if not text.strip():
            return
    elif not _looks_like_kb_question(text, kb_cfg):
        return

    # Load AI-knowledge auto-replies (incl. escalation-learned answers) so a
    # previously-resolved question gets answered directly next time.
    auto_reply_triggers = []
    group_name = "this community"
    try:
        with flask_app.app_context():
            from .models import TelegramGroup, AutoResponse
            tg = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
            if tg:
                group_name = tg.name or tg.title or group_name
            if kb_cfg.get("use_auto_replies_as_knowledge", False):
                trs = AutoResponse.query.filter_by(
                    telegram_group_id=group_id, is_enabled=True,
                    use_as_ai_knowledge=True, response_type="auto_response",
                ).all()
                auto_reply_triggers = [
                    {"trigger": t.trigger_text, "response": t.response_text} for t in trs
                ]
    except Exception:
        pass

    try:
        from .bot_features.knowledge_base import KnowledgeBaseSystem
        kb = KnowledgeBaseSystem(flask_app)
        answer, confidence = await kb.answer_question(
            question=text,
            group_id=None,
            telegram_group_id=group_id,
            group_name=group_name,
            kb_settings=kb_cfg,
            auto_reply_triggers=auto_reply_triggers or None,
        )
    except Exception as exc:
        _log.debug("auto KB reply failed: %s", exc)
        return

    if answer:
        try:
            from .bot_utils import reply_ai_answer
            await reply_ai_answer(message, answer)
        except Exception:
            pass
        return

    # No answer in the KB — ping the configured admins privately (60s/user
    # cooldown inside _maybe_escalate_kb), with an optional professional ack.
    escalated = await _maybe_escalate_kb(
        context.bot, flask_app, group_id, text, message, confidence
    )
    if escalated and (settings or {}).get("escalation", {}).get("public_ack", False):
        try:
            ack = await message.reply_text(
                "✅ I've passed your question along to the group admins — "
                "you'll get an answer shortly."
            )
            from .bot_features.escalation import remember_ack
            remember_ack(flask_app, escalated, getattr(ack, "message_id", None))
        except Exception:
            pass


# ─── /invitelink — Create a Telegram invite link ──────────────────────────────

async def cmd_remind(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    /remind <time> <text>
    time: 30m | 2h | 1d | tomorrow
    Example: /remind 2h Follow up with Alice about the proposal
    """
    chat = update.effective_chat
    message = update.message
    flask_app = context.bot_data.get("flask_app")
    if not message or not flask_app:
        return

    user = message.from_user
    if not user:
        return

    args = (message.text or "").split(None, 2)  # ['/remind', <time>, <text>]
    if len(args) < 3:
        await message.reply_text(
            "Usage: `/remind <time> <text>`\n"
            "Time examples: `30m`, `2h`, `1d`, `tomorrow`\n"
            "Example: `/remind 2h Follow up with Alice`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    time_str = args[1].lower()
    reminder_text = args[2].strip()

    # Parse time offset
    delta = None
    if time_str == "tomorrow":
        delta = timedelta(hours=24)
    elif time_str.endswith("m"):
        try:
            delta = timedelta(minutes=int(time_str[:-1]))
        except ValueError:
            pass
    elif time_str.endswith("h"):
        try:
            delta = timedelta(hours=int(time_str[:-1]))
        except ValueError:
            pass
    elif time_str.endswith("d"):
        try:
            delta = timedelta(days=int(time_str[:-1]))
        except ValueError:
            pass

    if delta is None or delta.total_seconds() < 60:
        await message.reply_text("Invalid time. Use `30m`, `2h`, `1d`, or `tomorrow`.", parse_mode=ParseMode.MARKDOWN)
        return

    if delta.total_seconds() > 30 * 86400:
        await message.reply_text("Maximum reminder time is 30 days.")
        return

    remind_at = datetime.utcnow() + delta

    try:
        with flask_app.app_context():
            from .models import db, TelegramGroup, User as DBUser
            group_id = str(chat.id) if chat and chat.type != "private" else None

            # Find the group owner (must be linked)
            owner = None
            if group_id:
                tg = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
                if tg and tg.owner_user_id:
                    owner = DBUser.query.get(tg.owner_user_id)

            # Fallback: find user by telegram_user_id
            if not owner:
                owner = _user_by_tg_id(user.id)

            if not owner:
                await message.reply_text("⚠️ Reminders only work for linked accounts. Connect your Telegram at telegizer.com/settings")
                return

            from .models import WorkspaceReminder
            reminder = WorkspaceReminder(
                owner_user_id=owner.id,
                telegram_group_id=group_id,
                original_message=message.text,
                reminder_text=reminder_text[:500],
                remind_at=remind_at,
            )
            db.session.add(reminder)
            db.session.commit()

        time_label = (
            "tomorrow" if time_str == "tomorrow"
            else f"in {time_str}"
        )
        await message.reply_text(
            f"⏰ Got it! I'll remind you {time_label}:\n_{reminder_text}_",
            parse_mode=ParseMode.MARKDOWN,
        )
    except Exception as exc:
        _log.warning("cmd_remind failed: %s", exc)
        await message.reply_text("Sorry, couldn't save the reminder. Try again.")


async def cmd_assist(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    /assist [template_name] — dispatch a Hub template into the current group.

    Looks up the template by name for the bot identity connected to this group.
    If found: sends template content and increments use_count.
    If not found: replies with a helpful error.
    If no name given: lists available template names.
    """
    # When Echo is configured it owns /assist — Telegizer silently steps back
    # to avoid double-responses in groups that have both bots.
    if Config.ECHO_BOT_TOKEN:
        return

    if not _is_group_chat(update):
        return

    message = update.message
    chat = update.effective_chat
    flask_app = context.bot_data.get("flask_app")
    if not flask_app or not message:
        return

    # Extract template name from command args
    args = (message.text or "").split(maxsplit=1)
    template_name = args[1].strip() if len(args) > 1 else ""

    group_id = str(chat.id)

    try:
        with flask_app.app_context():
            from .assistant.hub_models import HubConnectedGroup, HubTemplate
            from .models import db

            # Find the connected group record for this Telegram group
            connected = HubConnectedGroup.query.filter_by(
                telegram_group_id=chat.id,
                is_active=True,
            ).filter(
                HubConnectedGroup.consent_confirmed_at.isnot(None)
            ).first()

            if not connected:
                return  # group not in Hub — silently ignore

            if not template_name:
                # List available template names
                templates = HubTemplate.query.filter_by(
                    bot_id=connected.bot_id, user_id=connected.user_id
                ).order_by(HubTemplate.name.asc()).all()
                if not templates:
                    await message.reply_text(
                        "No templates yet. Create some at your Telegizer dashboard."
                    )
                else:
                    names = "\n".join(f"• /assist {t.name}" for t in templates)
                    await message.reply_text(f"Available templates:\n{names}")
                return

            # Look up the template by name (case-insensitive)
            template = HubTemplate.query.filter(
                HubTemplate.bot_id == connected.bot_id,
                HubTemplate.user_id == connected.user_id,
                db.func.lower(HubTemplate.name) == template_name.lower(),
            ).first()

            if not template:
                await message.reply_text(
                    f"Template '{template_name}' not found. Check your dashboard."
                )
                return

            # Send template content
            await message.reply_text(template.content)

            # Increment use_count
            template.use_count = (template.use_count or 0) + 1
            template.last_used_at = datetime.utcnow()
            db.session.commit()

    except Exception as exc:
        _log.debug("cmd_assist error group=%s: %s", group_id, exc)


async def cmd_invitelink(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Generate a Telegram invite link for this group (admins only)."""
    if not _is_group_chat(update):
        return
    if not await _require_admin(update, context):
        await _deny_admin_command(update, context, "invitelink")
        return

    flask_app = context.bot_data.get("flask_app")
    group_id = str(update.effective_chat.id)
    name = " ".join(context.args).strip()[:32] if context.args else "Bot invite"

    try:
        tg_link_obj = await context.bot.create_chat_invite_link(
            chat_id=update.effective_chat.id,
            name=name,
        )
        link_url = tg_link_obj.invite_link
    except Exception as exc:
        await update.message.reply_text(f"❌ Could not create invite link: {exc}")
        return

    # Persist to DB
    if flask_app:
        try:
            with flask_app.app_context():
                from .models import db, InviteLink
                lnk = InviteLink(
                    telegram_group_id=group_id,
                    name=name,
                    telegram_invite_link=link_url,
                )
                db.session.add(lnk)
                db.session.commit()
        except Exception as exc:
            _log.warning("invitelink db persist failed: %s", exc)

    await update.message.reply_text(
        f"🔗 *Invite Link Created*\n\nName: _{name}_\nLink: {link_url}",
        parse_mode=ParseMode.MARKDOWN,
    )


async def cmd_myinvite(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Give a member their own invite link for this group; joins through it are credited to them."""
    if not _is_group_chat(update):
        return
    from html import escape as _esc
    flask_app = context.bot_data.get("flask_app")
    chat = update.effective_chat
    user = update.effective_user
    group_id = str(chat.id)
    thread_id = getattr(update.message, "message_thread_id", None)

    tg_group = None
    settings = {}
    if flask_app:
        try:
            with flask_app.app_context():
                from .models import TelegramGroup
                tg_group = TelegramGroup.query.filter_by(telegram_group_id=group_id).first()
                settings = (tg_group.settings if tg_group else {}) or {}
        except Exception:
            pass
    if not _routing_allowed(tg_group, "/myinvite", thread_id):
        await _routing_reject(update, tg_group, "/myinvite")
        return
    if not flask_app:
        return

    from . import invite_referrals as _ref
    group_filter = {"telegram_group_id": group_id}
    url, joined = None, 0
    try:
        with flask_app.app_context():
            link = _ref.get_personal_link(group_filter, user.id)
            if link:
                url, joined = link.telegram_invite_link, (link.uses_count or 0)
    except Exception as exc:
        _log.warning("myinvite lookup failed group=%s: %s", group_id, exc)

    if not url:
        name = _ref.personal_link_name(user.first_name or user.username or "member")
        try:
            tg_link = await context.bot.create_chat_invite_link(chat_id=chat.id, name=name)
            url = tg_link.invite_link
        except Exception:
            await update.message.reply_text(
                "❌ I couldn't create your link. Ask an admin to give me the 'Invite Users via Link' permission."
            )
            return
        try:
            with flask_app.app_context():
                _ref.save_personal_link(group_filter, user.id, user.username, name, url)
        except Exception as exc:
            _log.warning("myinvite persist failed group=%s: %s", group_id, exc)

    xp = _ref.xp_per_invite(settings) if (_ref.enabled() and settings.get("levels", {}).get("enabled", False)) else 0
    lines = ["🔗 <b>Your invite link</b>", _esc(url), f"Joined with it so far: <b>{joined}</b>"]
    if xp:
        lines.append(f"You earn <b>{xp} XP</b> for each new member who joins with it.")
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML, disable_web_page_preview=True)


# ─── Service-message auto-clean ───────────────────────────────────────────────

async def on_service_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Delete Telegram service messages (joins, leaves, etc.) per auto_clean settings."""
    message = update.message
    if not message:
        return
    flask_app = context.bot_data.get("flask_app")
    if not flask_app:
        return
    chat = update.effective_chat
    if not chat or chat.type == ChatType.PRIVATE:
        return
    group_id = str(chat.id)

    auto_clean = {}
    tg_svc = None
    try:
        with flask_app.app_context():
            from .models import db, TelegramGroup
            from sqlalchemy.orm.attributes import flag_modified
            tg_svc = TelegramGroup.query.filter_by(
                telegram_group_id=group_id, is_disabled=False
            ).first()
            if tg_svc:
                auto_clean = (tg_svc.settings or {}).get("auto_clean", {})
                # Capture/update forum topics for dashboard topic selectors.
                if message.forum_topic_created and message.message_thread_id:
                    topic_name = getattr(message.forum_topic_created, "name", None)
                    if _capture_topic_official(tg_svc, message.message_thread_id, topic_name):
                        flag_modified(tg_svc, "settings")
                        db.session.commit()
                elif (message.forum_topic_closed or message.forum_topic_reopened) and message.message_thread_id:
                    is_closed = bool(message.forum_topic_closed)
                    from .models import GroupForumTopic
                    row = GroupForumTopic.query.filter_by(
                        telegram_group_id=group_id,
                        thread_id=int(message.message_thread_id),
                    ).first()
                    if row and row.is_closed != is_closed:
                        row.is_closed = is_closed
                        db.session.commit()
                elif message.forum_topic_edited and message.message_thread_id:
                    new_name = getattr(message.forum_topic_edited, "name", None)
                    if new_name and _capture_topic_official(tg_svc, message.message_thread_id, new_name):
                        flag_modified(tg_svc, "settings")
                        db.session.commit()
    except Exception:
        return

    # Record joins/leaves for the dashboard "Removed/Left" badge (before the
    # auto-clean early return, so it works with auto-clean off).
    if tg_svc and (message.left_chat_member or message.new_chat_members):
        try:
            with flask_app.app_context():
                from .member_presence import record_service_message
                record_service_message("official", group_id, message)
        except Exception:
            pass

    # Leave message (farewell.py): only for someone who left on their own.
    if message.left_chat_member and flask_app:
        try:
            from . import farewell
            with flask_app.app_context():
                from .models import TelegramGroup
                _tgl = TelegramGroup.query.filter_by(telegram_group_id=group_id, is_disabled=False).first()
                note = farewell.note_for(_tgl.settings if _tgl else {}, message)
            if note:
                await farewell.send(context.bot, chat.id, None, note)
        except Exception as _fe:
            _log.debug("leave note failed in %s: %s", group_id, _fe)

    if not auto_clean.get("enabled", False):
        return

    should_delete = False
    if auto_clean.get("delete_joins") and message.new_chat_members:
        should_delete = True
    elif auto_clean.get("delete_leaves") and message.left_chat_member:
        should_delete = True
    elif auto_clean.get("delete_photo_changes") and message.new_chat_photo:
        should_delete = True
    elif auto_clean.get("delete_pinned_messages") and message.pinned_message:
        should_delete = True
    elif auto_clean.get("delete_game_scores") and message.game_short_name:
        should_delete = True
    elif auto_clean.get("delete_voice_chat_events") and (
        message.video_chat_started or message.video_chat_ended
        or message.video_chat_scheduled or message.video_chat_participants_invited
    ):
        should_delete = True
    elif auto_clean.get("delete_forum_events") and (
        message.forum_topic_created or message.forum_topic_closed
        or message.forum_topic_reopened or message.forum_topic_edited
    ):
        should_delete = True

    if should_delete:
        try:
            await context.bot.delete_message(
                chat_id=chat.id, message_id=message.message_id
            )
        except Exception:
            pass


# ─── Reaction XP handler ─────────────────────────────────────────────────────

async def on_reaction(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Award XP when a member adds a reaction to a message."""
    reaction = update.message_reaction
    if not reaction or not reaction.new_reaction:
        return
    user = reaction.user
    if not user or user.is_bot:
        return
    flask_app = context.bot_data.get("flask_app")
    if not flask_app:
        return
    group_id = str(reaction.chat.id)
    try:
        with flask_app.app_context():
            from .models import TelegramGroup, OfficialMember, db
            tg = TelegramGroup.query.filter_by(
                telegram_group_id=group_id, is_disabled=False
            ).first()
            if not tg:
                return
            lvl = (tg.settings or {}).get("levels", {})
            if not lvl.get("enabled", False):
                return
            xp_amount = int(lvl.get("xp_per_reaction", 10))
            if xp_amount <= 0:
                return
            m = OfficialMember.query.filter_by(
                telegram_group_id=group_id,
                telegram_user_id=str(user.id),
            ).first()
            if not m:
                m = OfficialMember(
                    telegram_group_id=group_id,
                    telegram_user_id=str(user.id),
                    username=user.username,
                    first_name=user.first_name,
                )
                db.session.add(m)
            m.xp = (m.xp or 0) + xp_amount
            m.xp_1d  = (m.xp_1d  or 0) + xp_amount
            m.xp_7d  = (m.xp_7d  or 0) + xp_amount
            m.xp_30d = (m.xp_30d or 0) + xp_amount
            m.level = _level_from_xp(m.xp)
            m.role = _role_for_level(lvl.get("roles", []), m.level)
            _log_xp_event(db, m, xp_amount, "reaction")
            db.session.commit()
    except Exception as exc:
        _log.debug("[OfficialBot] Reaction XP failed: %s", exc)


async def on_channel_post(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Capture channel posts and view-count updates for analytics.

    Handles both channel_post (new post) and edited_channel_post (view/reaction updates).
    Telegram re-sends edited_channel_post as view counts grow — without this we would
    always store the initial view count (often 1).
    """
    # edited_channel_post carries updated view/reaction counts; treat identically
    msg = update.channel_post or update.edited_channel_post
    if not msg:
        return
    flask_app = context.bot_data.get("flask_app")
    if not flask_app:
        return
    channel_tg_id = str(msg.chat.id)
    is_edit = update.edited_channel_post is not None
    try:
        with flask_app.app_context():
            from .models import db, Channel, ChannelPost
            ch = Channel.query.filter_by(telegram_channel_id=channel_tg_id).first()
            if not ch:
                # Channel post arrived but this channel is not tracked — ignore silently
                return

            # Determine media type (only meaningful for new posts, but harmless to compute)
            has_media = False
            media_type = None
            if msg.photo:
                has_media, media_type = True, "photo"
            elif msg.video:
                has_media, media_type = True, "video"
            elif msg.document:
                has_media, media_type = True, "document"
            elif msg.poll:
                has_media, media_type = True, "poll"
            elif msg.sticker:
                has_media, media_type = True, "sticker"
            elif msg.animation:
                has_media, media_type = True, "gif"

            text = msg.text or msg.caption or ""
            preview = text[:297] + "…" if len(text) > 300 else text

            existing = ChannelPost.query.filter_by(
                channel_id=ch.id, message_id=msg.message_id
            ).first()
            if existing:
                # Always take the higher value — Telegram sends increasing counts
                existing.views = max(existing.views, msg.views or 0)
                existing.forwards = max(existing.forwards, msg.forward_count or 0)
                existing.last_updated = datetime.utcnow()
            else:
                post = ChannelPost(
                    channel_id=ch.id,
                    message_id=msg.message_id,
                    text_preview=preview or None,
                    views=msg.views or 0,
                    forwards=msg.forward_count or 0,
                    has_media=has_media,
                    media_type=media_type,
                    posted_at=msg.date or datetime.utcnow(),
                )
                db.session.add(post)

            ch.bot_status = "active"
            db.session.commit()
            _log.info(
                "[OfficialBot] channel_post %s: channel=%s msg_id=%d views=%d",
                "updated" if existing else "captured",
                channel_tg_id, msg.message_id, msg.views or 0,
            )
    except Exception as exc:
        _log.warning("[OfficialBot] channel_post capture failed: %s", exc)

    # Channel-as-source forwarding (Phase 2): a NEW channel post can be a
    # forwarding source. Edits are view-count updates — never re-forward them.
    if not is_edit:
        try:
            from .automation.forwarding_runtime import run_forwarding
            await run_forwarding(flask_app, context.bot, channel_tg_id, msg, bot_type="official")
        except Exception as exc:
            _log.debug("[OfficialBot] channel forward failed: %s", exc)


# ─── OfficialBotRunner ────────────────────────────────────────────────────────

class OfficialBotRunner:
    def __init__(self):
        self.application = None
        self._app = None  # PTB Application — used by the webhook route
        self.loop = None
        self._thread = None
        self._running = False
        self._stop_event = threading.Event()
        self._lock = threading.Lock()

    def start(self, flask_app):
        token = Config.TELEGRAM_BOT_TOKEN
        if not token:
            _log.warning(
                "[OfficialBot] TELEGRAM_BOT_TOKEN not set — official bot disabled. "
                "Set TELEGRAM_BOT_TOKEN in Railway → Variables."
            )
            return
        with self._lock:
            if self._running:
                _log.info("[OfficialBot] Already running, skipping duplicate start.")
                return
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._run_loop, args=(flask_app,),
                daemon=True, name="telegizer-official-bot",
            )
            self._thread.start()
            self._running = True
            _log.info(
                "[OfficialBot] Thread started. token_prefix=%s… username=%s",
                token[:12], Config.TELEGRAM_BOT_USERNAME,
            )

    def stop(self, timeout: float = 8.0):
        """Signal the loop to stop and wait briefly for the thread to exit.

        Called on process shutdown (SIGTERM/atexit) so the event loop unwinds
        cleanly before interpreter teardown — prevents the "cannot schedule new
        futures after interpreter shutdown" race and releases Telegram promptly.
        Best-effort; never raises.
        """
        self._stop_event.set()
        try:
            if self.loop and self.loop.is_running():
                self.loop.call_soon_threadsafe(lambda: None)  # wake an idle loop
        except Exception:
            pass
        t = self._thread
        if t and t.is_alive():
            try:
                t.join(timeout=timeout)
            except Exception:
                pass
        with self._lock:
            self._running = False

    def _run_loop(self, flask_app):
        """Webhook bot loop with exponential-backoff auto-restart on crash."""
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)

        base_delay = 5
        max_delay = 300
        attempt = 0

        while not self._stop_event.is_set():
            try:
                _log.info("[OfficialBot] Starting webhook mode (attempt %d)…", attempt)
                self.loop.run_until_complete(self._poll(flask_app))
                _log.info("[OfficialBot] Bot finished cleanly — exiting restart loop.")
                break
            except Exception as exc:
                _log.error(
                    "[OfficialBot] Crash on attempt %d: %s",
                    attempt, exc, exc_info=True,
                )

            if self._stop_event.is_set():
                break

            delay = min(base_delay * (2 ** attempt), max_delay)
            _log.info("[OfficialBot] Restarting in %ds…", delay)
            if self._stop_event.wait(timeout=delay):
                break
            attempt += 1

        with self._lock:
            self._running = False
        _log.info("[OfficialBot] Thread exited")

    async def _poll(self, flask_app):
        _load_pending_verifications_from_db(flask_app)
        from .bot_ratelimit import make_rate_limiter
        self.application = (
            Application.builder()
            .token(Config.TELEGRAM_BOT_TOKEN)
            .rate_limiter(make_rate_limiter())
            .build()
        )
        # Re-register timeout handlers for verifications restored from DB
        loop = asyncio.get_event_loop()
        for _vkey, _vpending in list(_pending_verifications.items()):
            _vc, _vu = _vkey.split(":", 1)
            _vremaining = max(1.0, (_vpending["expires_at"] - datetime.utcnow()).total_seconds())
            loop.call_later(
                _vremaining,
                lambda _c=int(_vc), _u=int(_vu): asyncio.ensure_future(
                    _verification_timeout(self.application.bot, _c, _u, flask_app)
                ),
            )
        self.application.bot_data["flask_app"] = flask_app
        try:
            from . import command_cleanup
            command_cleanup.install(flask_app)
            command_cleanup.start_sweeper(self.application.bot, flask_app)  # restart recovery
        except Exception:
            _log.exception("command cleanup not installed")
        # Expose the PTB Application so the webhook route can forward updates
        self._app = self.application
        flask_app.official_bot_instance = self

        a = self.application

        # ── Engagement Campaigns (Phase 4) — additive, isolated in group -1 ──────
        # The /start deep-link is handled INSIDE cmd_start (single handler) so the
        # menu is never shadowed. Only the proof-collection DM router and the
        # campaign callbacks live here, and they no-op (pass through) unless a
        # campaign flow is active / the callback is an eng_ one.
        from telegram.ext import ApplicationHandlerStop as _EngStop
        from . import engagement_bot as _engbot

        async def _eng_priv(update, context):
            if await _engbot.on_private(update, context, flask_app=flask_app, lineage="official"):
                raise _EngStop

        async def _eng_cb(update, context):
            if await _engbot.on_callback(update, context, flask_app=flask_app, lineage="official"):
                raise _EngStop

        a.add_handler(
            MessageHandler(
                filters.ChatType.PRIVATE & (filters.TEXT | filters.PHOTO) & ~filters.COMMAND,
                _eng_priv,
            ),
            group=-1,
        )
        # Matches every engagement callback: eng_, engtask_, engv_, engh_, englock_.
        a.add_handler(CallbackQueryHandler(_eng_cb, pattern=r"^eng"), group=-1)
        from . import appeals
        appeals.register(a, flask_app, "official")     # before the catch-all callback handler
        from . import birthdays, giveaways, quizzes, rewards, suggestions, tickets
        tickets.register(a, flask_app, "official")   # handler group -3: its /start and texts are seen before appeals (-2)
        from . import boosts as _boosts, starboard as _starboard
        _starboard.register(a, flask_app, "official")
        _boosts.register(a, flask_app, "official")
        giveaways.register(a, flask_app)
        quizzes.register(a, flask_app)
        rewards.register(a, flask_app, "official")
        suggestions.register(a, flask_app, "official")
        birthdays.register(a, flask_app, "official")

        a.add_handler(CommandHandler("start", cmd_start))
        a.add_handler(CommandHandler("help", cmd_help))
        a.add_handler(CommandHandler("linkgroup", cmd_linkgroup))
        a.add_handler(CommandHandler("status", cmd_status))
        # Moderation commands
        a.add_handler(CommandHandler("warn",     cmd_warn))
        a.add_handler(CommandHandler("ban",      cmd_ban))
        a.add_handler(CommandHandler("kick",     cmd_kick))
        a.add_handler(CommandHandler("mute",     cmd_mute))
        a.add_handler(CommandHandler("unmute",   cmd_unmute))
        a.add_handler(CommandHandler("tempban",  cmd_tempban))
        a.add_handler(CommandHandler("purge",    cmd_purge))
        a.add_handler(CommandHandler("warnings",       cmd_warnings))
        a.add_handler(CommandHandler("xp",             cmd_xp))
        a.add_handler(CommandHandler("leaderboard",    cmd_leaderboard))
        # Phase 2 commands
        a.add_handler(CommandHandler("tempmute",       cmd_tempmute))
        a.add_handler(CommandHandler("admins",         cmd_admins))
        a.add_handler(CommandHandler("roles",          cmd_roles))
        a.add_handler(CommandHandler("rank",           cmd_rank))
        a.add_handler(CommandHandler("me",             cmd_me))
        a.add_handler(CommandHandler("whois",          cmd_whois))
        a.add_handler(CommandHandler("report",         cmd_report))
        a.add_handler(CommandHandler("removewarning",  cmd_removewarning))
        a.add_handler(CommandHandler("unwarn",         cmd_removewarning))
        a.add_handler(CommandHandler("groupinfo",      cmd_groupinfo))
        # Same command set as custom bots: /stats and /level are the names the command table lists.
        a.add_handler(CommandHandler("stats",          cmd_groupinfo))
        a.add_handler(CommandHandler("level",          cmd_xp))
        a.add_handler(CommandHandler("rules",          cmd_rules))
        a.add_handler(CommandHandler("support",        cmd_support))
        a.add_handler(CommandHandler("userinfo",       cmd_me))
        a.add_handler(CommandHandler("auditlog",       cmd_auditlog))
        a.add_handler(CommandHandler("wallet",         cmd_wallet))
        a.add_handler(CommandHandler("mywallet",       cmd_wallet))
        a.add_handler(CommandHandler("ask",            cmd_ask))
        a.add_handler(CommandHandler("invitelink",     cmd_invitelink))
        a.add_handler(CommandHandler("myinvite",       cmd_myinvite))
        a.add_handler(CommandHandler("remind",         cmd_remind))
        a.add_handler(CommandHandler("assist",         cmd_assist))
        a.add_handler(CallbackQueryHandler(on_assistant_pick, pattern=r"^assist_"))
        a.add_handler(CallbackQueryHandler(on_bot_guard_action, pattern=r"^botguard:"))
        a.add_handler(CallbackQueryHandler(on_group_invite_action, pattern=r"^gti:"))
        a.add_handler(CallbackQueryHandler(on_web_login_action, pattern=r"^tglogin:"))
        a.add_handler(CallbackQueryHandler(on_join_request_answer, pattern=r"^jr:"))
        a.add_handler(CallbackQueryHandler(callback_handler))
        a.add_handler(ChatJoinRequestHandler(on_join_request))
        # Bot's own membership changes (added/removed from groups)
        a.add_handler(ChatMemberHandler(on_my_chat_member, ChatMemberHandler.MY_CHAT_MEMBER))
        # Any member's status changes — used for new-member join events
        a.add_handler(ChatMemberHandler(on_chat_member, ChatMemberHandler.CHAT_MEMBER))
        # Service messages (joins/leaves/pins etc.) for auto-clean
        a.add_handler(
            MessageHandler(
                (filters.ChatType.GROUP | filters.ChatType.SUPERGROUP) & filters.StatusUpdate.ALL,
                on_service_message,
            )
        )
        # Reaction XP
        if _REACTION_HANDLER_AVAILABLE:
            a.add_handler(_MsgReactionHandler(on_reaction))
        # Private text: bot token submission (must come before group message handler)
        a.add_handler(
            MessageHandler(
                filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND,
                on_private_text,
            )
        )
        a.add_handler(
            MessageHandler(
                (filters.ChatType.GROUP | filters.ChatType.SUPERGROUP) & filters.ALL,
                on_message,
            )
        )
        # Edited group messages: own handler group, so it also sees edits that the
        # command handlers above would otherwise claim.
        a.add_handler(
            MessageHandler(
                filters.UpdateType.EDITED_MESSAGE
                & (filters.ChatType.GROUP | filters.ChatType.SUPERGROUP),
                on_edited_message,
            ),
            group=5,
        )
        # Own handler group: commands with a handler above are checked too.
        a.add_handler(
            MessageHandler(
                filters.COMMAND & filters.UpdateType.MESSAGE
                & (filters.ChatType.GROUP | filters.ChatType.SUPERGROUP),
                on_command_links,
            ),
            group=6,
        )
        # Channel post analytics capture
        a.add_handler(
            MessageHandler(
                filters.ChatType.CHANNEL & filters.ALL,
                on_channel_post,
            )
        )

        # Rate-limit / flood error handler — respects Telegram RetryAfter
        async def _error_handler(update, context):
            import asyncio
            from telegram.error import RetryAfter, TimedOut, NetworkError
            exc = context.error
            if isinstance(exc, RetryAfter):
                _log.warning("[OfficialBot] Flood control: retry after %ss", exc.retry_after)
                await asyncio.sleep(exc.retry_after)
            elif isinstance(exc, (TimedOut, NetworkError)):
                _log.warning("[OfficialBot] Network error (transient): %s", exc)
            else:
                _log.error("[OfficialBot] Unhandled update error: %s", exc, exc_info=exc)
                try:
                    chat_id = None
                    if update is not None and getattr(update, "effective_chat", None):
                        chat_id = str(update.effective_chat.id)
                    from .health import record_bot_error
                    with flask_app.app_context():
                        record_bot_error("official", chat_id or "official", "handler", str(exc))
                except Exception:
                    pass

        a.add_error_handler(_error_handler)

        _log.info("[OfficialBot] Initializing application...")
        await a.initialize()
        await a.start()
        try:
            # Role-scoped commands: members see XP/info, admins additionally see
            # moderation commands. Shared scoping pattern with custom bots.
            from .bot_features.bot_ui import apply_scoped_commands
            await apply_scoped_commands(a.bot)
        except Exception as exc:
            _log.warning("[OfficialBot] set_my_commands: %s", exc)
        # Chat menu button. A hand-set BotFather "Open Dashboard" button pointed at
        # an address the app couldn't sign in from ("Can't reach Telegizer"); own it
        # here so it always matches the working Mini App. OFFICIAL_MENU_BUTTON:
        # app (default) = "Open App" · commands = plain "/" menu · off = leave as is.
        try:
            import os as _os
            from .bot_features.bot_ui import apply_menu_button
            await apply_menu_button(a.bot, _frontend(), _os.environ.get("OFFICIAL_MENU_BUTTON", "app"))
        except Exception as exc:
            _log.warning("[OfficialBot] menu button: %s", exc)
        # 1-E-02: Set bot description/branding
        try:
            await a.bot.set_my_description(
                "Telegizer — the all-in-one Telegram community platform. "
                "Moderation, welcome messages, AI digests, XP levels and more. "
                "Visit telegizer.com to connect your group."
            )
            await a.bot.set_my_short_description("All-in-one Telegram community manager")
        except Exception as exc:
            _log.warning("[OfficialBot] set_my_description: %s", exc)
        # Register the webhook with Telegram so updates are POSTed to our endpoint
        # rather than using long-polling (more efficient, scales to any concurrency).
        webhook_url = f"{Config.BACKEND_URL}/api/official-bot-update"
        secret_token = getattr(Config, "TELEGRAM_WEBHOOK_SECRET", None) or Config.SECRET_KEY[:32]
        allowed_updates = [
            "message", "edited_message",
            "channel_post", "edited_channel_post",
            "callback_query",
            "my_chat_member", "chat_member", "chat_join_request",
            "message_reaction", "message_reaction_count",
            "chat_boost",
        ]
        try:
            await a.bot.set_webhook(
                url=webhook_url,
                secret_token=secret_token,
                allowed_updates=allowed_updates,
                drop_pending_updates=True,
            )
            _log.info("[OfficialBot] Webhook registered at %s", webhook_url)
        except Exception as exc:
            _log.error("[OfficialBot] Failed to register webhook: %s", exc)
            raise

        _log.info("[OfficialBot] Webhook mode active — bot is live.")
        # Wait until stop is requested; updates arrive via HTTP webhook.
        try:
            while not self._stop_event.is_set():
                await asyncio.sleep(60)
        except asyncio.CancelledError:
            pass
        finally:
            _log.info("[OfficialBot] Shutting down webhook bot...")
            try:
                await a.bot.delete_webhook()
            except Exception:
                pass
            for _coro in (a.stop(), a.shutdown()):
                try:
                    await _coro
                except Exception:
                    pass


def _build_official_digest_text(tg, days: int = 7, include_ai: bool = True) -> str:
    """Build the scheduled-digest text for an official group. Read-only: nothing is sent.

    Shared by the scheduler (via _send_official_digest) and the dashboard preview, so the
    preview shows exactly what the scheduled Telegram report contains. Needs an active app
    context. include_ai=False skips the AI summary (a billable provider call): the preview
    must never trigger one.
    """
    group_id = tg.telegram_group_id
    since = datetime.utcnow() - timedelta(days=days)

    from .models import BotEvent, OfficialWarning, OfficialMember, OfficialScheduledMessage, OfficialPoll, User, TelegramBotStarted

    joins = BotEvent.query.filter(
        BotEvent.telegram_group_id == group_id,
        BotEvent.event_type == "member_joined",
        BotEvent.created_at >= since,
    ).count()

    automod = BotEvent.query.filter(
        BotEvent.telegram_group_id == group_id,
        BotEvent.event_type == "automod_action",
        BotEvent.created_at >= since,
    ).count()

    warns = OfficialWarning.query.filter(
        OfficialWarning.telegram_group_id == group_id,
        OfficialWarning.created_at >= since,
    ).count()

    bans = BotEvent.query.filter(
        BotEvent.telegram_group_id == group_id,
        BotEvent.event_type.in_(["mod_ban", "mod_tempban"]),
        BotEvent.created_at >= since,
    ).count()

    commands = BotEvent.query.filter(
        BotEvent.telegram_group_id == group_id,
        BotEvent.event_type == "command_triggered",
        BotEvent.created_at >= since,
    ).count()

    scheduled_sent = OfficialScheduledMessage.query.filter(
        OfficialScheduledMessage.telegram_group_id == group_id,
        OfficialScheduledMessage.is_sent == True,
        OfficialScheduledMessage.send_at >= since,
    ).count()

    polls_sent = OfficialPoll.query.filter(
        OfficialPoll.telegram_group_id == group_id,
        OfficialPoll.is_sent == True,
        OfficialPoll.scheduled_at >= since,
    ).count()

    top_members = OfficialMember.query.filter_by(
        telegram_group_id=group_id,
    ).order_by(OfficialMember.xp.desc()).limit(3).all()

    member_count = OfficialMember.query.filter_by(telegram_group_id=group_id).count()

    lines = [
        f"📊 *{tg.title} — {days}-Day Digest*\n",
        f"👥 Members tracked: {member_count} (+{joins} new)",
        f"🛡️ AutoMod actions: {automod}",
        f"⚠️ Warnings issued: {warns}",
        f"🚫 Bans: {bans}",
        f"💬 Commands used: {commands}",
    ]

    if scheduled_sent or polls_sent:
        lines.append(f"📅 Scheduled posts sent: {scheduled_sent}")
        lines.append(f"📊 Polls sent: {polls_sent}")

    if top_members:
        lines.append("\n🏆 *Top Members*")
        medals = ["🥇", "🥈", "🥉"]
        for i, m in enumerate(top_members):
            name = m.first_name or m.username or f"User {m.telegram_user_id}"
            lines.append(f"{medals[i]} {name} — Lv.{m.level} ({m.xp} XP)")

    # Highlights: streaks, quiz winners, rewards bought (streaks.py). Empty when none of them ran.
    try:
        from . import streaks as _streaks
        extra = _streaks.highlights(group_id, "official", tg.timezone, days)
        if extra:
            lines.append("\n✨ *Highlights*")
            lines.extend(extra)
    except Exception as hl_exc:
        _log.debug("digest highlights failed for group %s: %s", group_id, hl_exc)

    lines.append(f"\n_Generated {datetime.utcnow().strftime('%Y-%m-%d %H:%M')} UTC_")

    # AI summary — only if admin enabled it and has an API key configured
    try:
        if include_ai and (tg.settings or {}).get("assistant", {}).get("ai_digest_enabled"):
            from .assistant.digest_ai import get_group_ai_summary
            ai_summary = get_group_ai_summary(group_id)
            if ai_summary:
                lines.append(f"\n🤖 *AI Summary*\n{ai_summary}")
    except Exception as ai_exc:
        _log.debug("AI digest summary failed for group %s: %s", group_id, ai_exc)

    text = "\n".join(lines)
    return text


async def _send_official_digest(bot, tg, days: int = 7):
    """Send a stats digest respecting recipient settings. Must be called with an active app context."""
    group_id = tg.telegram_group_id

    try:
        from .models import User, TelegramBotStarted
        text = _build_official_digest_text(tg, days)

        # Read recipients config — fall back to group delivery if not configured
        recipients = (tg.settings or {}).get("digest", {}).get("recipients", {})
        send_to_group = recipients.get("send_to_group", True)
        topic_id = recipients.get("group_topic_id")
        owner_dm = recipients.get("owner_dm", False)

        async def _send_msg(chat_id, thread_id=None):
            kwargs: dict = {"chat_id": chat_id, "text": text, "parse_mode": ParseMode.MARKDOWN}
            if thread_id:
                kwargs["message_thread_id"] = int(thread_id)
            await bot.send_message(**kwargs)
            delivered.append(chat_id)

        delivered: list = []
        group_error = None
        if send_to_group:
            try:
                is_forum = getattr(tg, "is_forum", False)
                resolved_topic = topic_id or ((tg.settings or {}).get("default_topic_id") or 1 if is_forum else None)
                await _send_msg(int(group_id), resolved_topic)
            except Exception as exc:
                group_error = exc
                _log.error("[OfficialBot] Digest group send failed for group %s: %s", group_id, exc)

        owner = User.query.get(tg.owner_user_id) if (owner_dm and tg.owner_user_id) else None
        # The owner is also a group admin: don't DM them a second copy.
        from .routes.digest import admin_dm_ids
        admin_ids = admin_dm_ids(
            recipients.get("selected_admin_ids"),
            exclude=owner.telegram_user_id if owner else None,
        )

        if owner_dm and tg.owner_user_id:
            if owner and owner.telegram_user_id and TelegramBotStarted.has_started(str(owner.telegram_user_id)):
                try:
                    await _send_msg(int(owner.telegram_user_id))
                except Exception as exc:
                    _log.error("[OfficialBot] Digest owner DM failed for group %s: %s", group_id, exc)
            else:
                _log.info("[OfficialBot] Owner has not started bot or no telegram_user_id — skipping DM for group %s", group_id)

        for admin_id in admin_ids:
            if TelegramBotStarted.has_started(str(admin_id)):
                try:
                    await _send_msg(int(admin_id))
                except Exception as exc:
                    _log.error("[OfficialBot] Digest admin DM failed admin=%s group=%s: %s", admin_id, group_id, exc)
            else:
                _log.info("[OfficialBot] Admin %s has not started bot — skipping DM for group %s", admin_id, group_id)

        # Nobody got it: raise so the scheduler counts a failed try (retry cap).
        # If anyone got it, don't raise — a retry would DM them a second copy.
        if group_error is not None and not delivered:
            raise group_error

    except Exception as exc:
        _log.error("[OfficialBot] Digest send failed for group %s: %s", group_id, exc)
        raise


_runner = OfficialBotRunner()


def start_official_bot(flask_app):
    _runner.start(flask_app)


def stop_official_bot(timeout: float = 8.0):
    """Stop the official bot thread on process shutdown. Best-effort."""
    _runner.stop(timeout=timeout)


def get_official_bot_loop():
    """Return (bot, loop) for use by the scheduler. Returns (None, None) if not running."""
    if _runner.application and _runner.loop and _runner.loop.is_running():
        return _runner.application.bot, _runner.loop
    return None, None


def _get_bot(flask_app=None):
    """Return the live bot object, or None if not running."""
    bot, _ = get_official_bot_loop()
    return bot
