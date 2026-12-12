"""Shared ban list: a permanent ban in one of an owner's groups applies in all of them.

Each group opts in with settings["shared_bans"]["enabled"] (off by default). Only groups
of the same owner that opted in take part, on the official bot and custom bots alike.

A ban reaches the other groups at once in a background thread. A group that can't be
reached then (bot offline, missing right) still catches the person when they join, so
nothing is retried. Temporary bans, kicks and failed verifications are never shared.

Kill switch: SHARED_BANS_ENABLED=0 (bans stay in their own group, joins aren't checked).
"""
import logging
import os
import threading
import time
from datetime import datetime

from . import group_ref

log = logging.getLogger(__name__)

PAUSE_SECONDS = 0.1
BURST_LIMIT, BURST_MINUTES = 20, 10
_paused = {}  # chat -> when "sharing paused" was last logged
_BANNED = ("kicked", "banned")


def enabled() -> bool:
    return os.environ.get("SHARED_BANS_ENABLED", "1").strip().lower() not in ("0", "off", "false", "no")


def is_on(ref) -> bool:
    return bool(ref and ref.owner_id and ref.section("shared_bans").get("enabled"))


def members(owner_id) -> list:
    """The owner's opted-in groups, one entry per chat."""
    seen = {}
    for ref in group_ref.owned_by(owner_id):
        if is_on(ref):
            seen.setdefault(ref.chat_id, ref)
    return list(seen.values())


def keep_owner_only(data, user_id, owner_id):
    """Joining the shared list reaches into the owner's other groups, and the Telegizer
    spam list shares the owner's bans, so a shared manager can't switch either. Drops
    those sections from their save."""
    if isinstance(data, dict) and user_id != owner_id:
        data.pop("shared_bans", None)
        data.pop("spam_list", None)
    return data


def find(owner_id, user_id):
    from .models import SharedBan
    return SharedBan.query.filter_by(
        owner_user_id=owner_id, telegram_user_id=str(user_id), lifted_at=None).first()


def add(owner_id, user_id, name="", reason="", source_chat_id=None, run=None):
    """Put someone on the list and ban them in the other opted-in groups.
    Returns (row, is_new). Needs an app context."""
    from sqlalchemy.exc import IntegrityError
    from .models import db, SharedBan
    row = SharedBan.query.filter_by(owner_user_id=owner_id, telegram_user_id=str(user_id)).first()
    if row and row.lifted_at is None:
        return row, False
    if source_chat_id and _past_burst_limit(owner_id, str(source_chat_id)):
        return None, False
    if not row:
        row = SharedBan(owner_user_id=owner_id, telegram_user_id=str(user_id))
        db.session.add(row)
    row.lifted_at = None
    row.created_at = datetime.utcnow()
    row.display_name = (name or "")[:255]
    row.reason = (reason or "")[:500]
    row.source_chat_id = str(source_chat_id) if source_chat_id else None
    row.applied_chats = []
    try:
        db.session.commit()
    except IntegrityError:  # two groups banned the same person at the same moment
        db.session.rollback()
        return find(owner_id, user_id), False
    (run or _background)(_ban_everywhere, row.id)
    return row, True


def _past_burst_limit(owner_id, chat_id) -> bool:
    """A compromised admin banning everyone must not empty the owner's other groups."""
    from datetime import timedelta
    from .models import db, SharedBan
    since = datetime.utcnow() - timedelta(minutes=BURST_MINUTES)
    if SharedBan.query.filter(SharedBan.owner_user_id == owner_id, SharedBan.source_chat_id == chat_id,
                              SharedBan.created_at > since).count() < BURST_LIMIT:
        return False
    if time.time() - _paused.get(chat_id, 0) > BURST_MINUTES * 60:
        _paused[chat_id] = time.time()
        for ref in members(owner_id):
            if ref.chat_id == chat_id:
                ref.log("shared_ban_paused", f"More than {BURST_LIMIT} bans in {BURST_MINUTES} minutes: "
                                             "not shared with your other groups.")
        db.session.commit()
    return True


def on_ban(bot_key, chat_id, user_id, name="", reason="", run=None):
    """Call after a permanent ban in a group. Never raises."""
    from . import appeals
    # Naming the admin who did it would only invite trouble.
    from_app = (reason or "").startswith("Banned by ")  # a ban from Telegram's own menu: no reason given
    appeals.on_ban(bot_key, chat_id, user_id, "" if from_app else reason)
    if not from_app:
        from . import spam_list
        spam_list.record_ban(bot_key, chat_id, user_id, name, reason)
    if not enabled():
        return None
    try:
        ref = group_ref.get(chat_id, bot_key)
        if not is_on(ref):
            return None
        return add(ref.owner_id, user_id, name, reason, ref.chat_id, run=run)[0]
    except Exception as exc:  # noqa: BLE001 - sharing must never break the ban itself
        log.warning("[shared_bans] could not share a ban from %s: %s", chat_id, exc)
        _rollback()
        return None


def on_unban(bot_key, chat_id, user_id, run=None):
    """Call after an unban in a group: lifts the shared ban too. Never raises."""
    from . import spam_list
    spam_list.withdraw(bot_key, chat_id, user_id)
    if not enabled():
        return
    try:
        ref = group_ref.get(chat_id, bot_key)
        row = find(ref.owner_id, user_id) if is_on(ref) else None
        if row:
            lift(row, run=run)
    except Exception as exc:  # noqa: BLE001
        log.warning("[shared_bans] could not lift a ban from %s: %s", chat_id, exc)
        _rollback()


def lift(row, run=None):
    """Take someone off the list and unban them where the list banned them."""
    from .models import db
    row.lifted_at = datetime.utcnow()
    db.session.commit()
    (run or _background)(_unban_everywhere, row.id)


async def enforce_join(app, bot, bot_key, chat_id, user) -> bool:
    """Ban a joining member who is on the list. True = banned, so skip the welcome."""
    if not enabled() or app is None:
        return False
    try:
        with app.app_context():
            ref = group_ref.get(chat_id, bot_key)
            row = find(ref.owner_id, user.id) if is_on(ref) else None
            if not row:
                return False
            row_id, reason = row.id, row.reason
        await bot.ban_chat_member(chat_id=chat_id, user_id=user.id)
        with app.app_context():
            from .models import db
            _mark_applied(row_id, str(chat_id))
            group_ref.get(chat_id, bot_key).log(
                "shared_ban", f"{user.first_name or user.id} banned on join: on your shared ban list. {reason}".strip(),
                user.id, reason)
            db.session.commit()
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("[shared_bans] join check failed in %s: %s", chat_id, exc)
        return False


async def share_from_bot(app, bot_key, chat_id, user_id, name="", reason=""):
    """on_ban for bot handlers: opens its own app context."""
    if app is None:
        return
    with app.app_context():
        on_ban(bot_key, chat_id, user_id, name, reason)


async def on_member_update(app, bot_key, change):
    """A chat_member update: share bans and unbans a person made in the Telegram app
    itself. Changes made by bots are skipped - ours are shared where they happen, and
    another bot's "kick" also arrives as a ban first."""
    if app is None or not change or not change.old_chat_member:
        return
    actor, user = change.from_user, change.new_chat_member.user
    if not actor or actor.is_bot or actor.id == user.id:
        return
    was, now = change.old_chat_member.status in _BANNED, change.new_chat_member.status in _BANNED
    if was == now:
        return
    with app.app_context():
        if now:
            until = getattr(change.new_chat_member, "until_date", None)
            if until and until.year > 1970:  # temporary
                return
            on_ban(bot_key, change.chat.id, user.id, f"@{user.username}" if user.username else user.first_name,
                   f"Banned by {actor.first_name}")
        else:
            on_unban(bot_key, change.chat.id, user.id)


# ── Background work ──────────────────────────────────────────────────────────

def _rollback():
    from .models import db
    try:
        db.session.rollback()
    except Exception:  # noqa: BLE001
        pass


def _background(fn, row_id):
    from flask import current_app
    app = current_app._get_current_object()

    def work():
        try:
            with app.app_context():
                fn(row_id)
        except Exception as exc:  # noqa: BLE001
            log.warning("[shared_bans] %s failed: %s", fn.__name__, exc)
    threading.Thread(target=work, name="shared-bans", daemon=True).start()


def _mark_applied(row_id, chat_id):
    from .models import db, SharedBan
    row = db.session.get(SharedBan, row_id)
    if row and chat_id not in (row.applied_chats or []):
        row.applied_chats = [*(row.applied_chats or []), chat_id]


def _ban_everywhere(row_id):
    from .models import db, SharedBan
    row = db.session.get(SharedBan, row_id)
    if not row:
        return
    for ref in members(row.owner_user_id):
        if ref.chat_id == row.source_chat_id:
            continue
        db.session.refresh(row)
        if row.lifted_at is not None:  # unbanned while we were still going
            return
        ok, err = group_ref.telegram_call(ref.token(), "banChatMember",
                                          chat_id=ref.chat_id, user_id=int(row.telegram_user_id))
        if ok:
            _mark_applied(row_id, ref.chat_id)
            ref.log("shared_ban", f"{row.display_name or row.telegram_user_id} banned: on your shared ban list. {row.reason or ''}".strip(),
                    row.telegram_user_id, row.reason or "")
        else:
            log.info("[shared_bans] ban not applied in %s: %s", ref.chat_id, err)
        db.session.commit()
        time.sleep(PAUSE_SECONDS)


def _unban_everywhere(row_id):
    from .models import db, SharedBan
    row = db.session.get(SharedBan, row_id)
    if not row:
        return
    chats = {*(row.applied_chats or []), row.source_chat_id} - {None}
    for ref in group_ref.owned_by(row.owner_user_id):
        if ref.chat_id not in chats:
            continue
        chats.discard(ref.chat_id)
        db.session.refresh(row)
        if row.lifted_at is None:  # banned again meanwhile
            return
        ok, err = group_ref.telegram_call(ref.token(), "unbanChatMember", chat_id=ref.chat_id,
                                          user_id=int(row.telegram_user_id), only_if_banned=True)
        if not ok:
            log.info("[shared_bans] unban not applied in %s: %s", ref.chat_id, err)
        time.sleep(PAUSE_SECONDS)
