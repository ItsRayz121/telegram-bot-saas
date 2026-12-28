"""Move a custom bot's groups to the shared official bot, keeping their setup.

Telegram does not let one bot add another to a group, so a person has to tap "add" once per
group. Everything else is automatic:

  1. The owner asks for the move (``request_move``). Each group gets ``move_requested_at`` and an
     add link that opens Telegram with the admin rights already ticked.
  2. When the official bot becomes admin there (its my_chat_member event, or the owner's page
     checking again), ``finish_group`` copies the setup and hands the group over.
  3. The old bot goes quiet in that group at once, and is paused when its last group has moved.

An owner can also swap the bots by hand in Telegram: remove their own bot, add the official one,
in either order. ``adopt_if_replaced`` notices that and does the same hand-over; without it the
startup repair kept calling the group "custom" and the official bot ran without its settings.

Nothing is deleted: the old records stay, marked ``moved_to_official_at``, and ``move_back``
returns the groups when the owner reactivates their own bot. ``takes_back`` returns one group when
their bot is made admin there again. ``bot_links.reconcile_custom_bots``
and ``app._fix_custom_bot_group_types`` skip marked groups; without that they would label the
group "custom" again on the next start.

Kill switch: CUSTOM_BOT_MOVE_ENABLED=0 hides the button and stops new moves.
"""
from __future__ import annotations

import copy
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from .models import (AutoResponse, Bot, BotEvent, CustomBot, Group, KnowledgeDocument, Member, OfficialMember,
                     OfficialScheduledMessage, ScheduledMessage, TelegramGroup, User, db)

log = logging.getLogger("official_move")

# (bots.id, chat id) pairs the custom bot must ignore. Read for every update, so it lives in memory.
MOVED: set[tuple[int, str]] = set()
_LOCK = threading.Lock()              # a starting bot must not read the list halfway through move_back

REQUEST_TTL = timedelta(days=30)
JUST_LEFT = timedelta(days=7)         # a bot that left longer ago does not overwrite the group's settings
ADMIN_RIGHTS = "change_info+delete_messages+restrict_members+invite_users+pin_messages+manage_topics"
# Same Telegram group before and after, so topic and admin ids stay valid and are copied too.
_EXTRA_SECTIONS = ("topics", "default_topic_id", "xp", "invites")
_MEMBER_FIELDS = ("username", "first_name", "role", "warnings", "is_verified", "is_muted", "mute_until",
                  "joined_at", "last_message_at", "last_xp_at", "wallet_address", "wallet_submitted_at",
                  "crm_tags", "crm_notes", "removed_at", "removed_reason")
_MAX_FIELDS = ("xp", "level", "xp_1d", "xp_7d", "xp_30d")
_SCHEDULE_FIELDS = ("title", "message_text", "media_url", "buttons", "send_at", "repeat_interval", "stop_date",
                    "pin_message", "auto_delete_after", "link_preview_enabled", "topic_id", "timezone")


def enabled() -> bool:
    return os.environ.get("CUSTOM_BOT_MOVE_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")


def official_username() -> str:
    from .config import Config
    return (Config.TELEGRAM_BOT_USERNAME or "telegizer_bot").strip().lstrip("@").split("/")[-1]


def add_link() -> str:
    return f"https://t.me/{official_username()}?startgroup=setup&admin={ADMIN_RIGHTS}"


def load_moved(bot_id: int) -> None:
    """Called when a custom bot starts."""
    with _LOCK:
        rows = (db.session.query(Group.telegram_group_id)
                .filter(Group.bot_id == bot_id, Group.moved_to_official_at.isnot(None)).all())
        MOVED.difference_update({k for k in MOVED if k[0] == bot_id})
        MOVED.update((bot_id, str(r[0])) for r in rows)


def twin_of(custom_bot: CustomBot) -> Bot | None:
    return Bot.query.filter_by(user_id=custom_bot.owner_user_id, bot_username=custom_bot.bot_username).first()


def groups_of(custom_bot: CustomBot) -> list[Group]:
    twin = twin_of(custom_bot)
    if not twin:
        return []
    return [g for g in Group.query.filter_by(bot_id=twin.id).order_by(Group.id).all()
            if (g.chat_type or "group") != "private"]


# ── Copying ──────────────────────────────────────────────────────────────────

def _untouched(incoming: dict, tg: TelegramGroup) -> dict:
    """The incoming sections the owner has not set up on the official bot (still empty or default)."""
    from .group_defaults import fill_missing_defaults, get_group_default_settings
    fill_missing_defaults(tg)
    now, defaults = tg.settings or {}, get_group_default_settings()
    return {k: v for k, v in incoming.items()
            if now.get(k) == defaults.get(k) or (k not in defaults and not now.get(k))}


def _copy_settings(src: Group, tg: TelegramGroup, owner: User, keep: bool = False) -> None:
    from sqlalchemy.orm.attributes import flag_modified
    from .group_defaults import fill_missing_defaults
    from .routes.settings import _deep_merge, partition_gated_settings
    from .settings_transfer import EXPORTABLE_SECTIONS
    keys = set(EXPORTABLE_SECTIONS) | set(_EXTRA_SECTIONS)
    incoming = copy.deepcopy({k: v for k, v in (src.settings or {}).items() if k in keys})
    if keep:
        incoming = _untouched(incoming, tg)
    # Features outside the owner's plan are kept but switched off, like a settings import.
    allowed, _ = partition_gated_settings(owner, incoming, tg.settings or {})
    merged = copy.deepcopy(dict(tg.settings or {}))
    _deep_merge(merged, allowed)
    tg.settings = merged
    fill_missing_defaults(tg)
    flag_modified(tg, "settings")
    if src.timezone and not (keep and tg.timezone not in (None, "", "UTC")):
        tg.timezone = src.timezone


def _merge_member(src, dst) -> None:
    for f in _MAX_FIELDS:
        setattr(dst, f, max(getattr(dst, f) or 0, getattr(src, f) or 0))
    for f in _MEMBER_FIELDS:
        if not getattr(dst, f) or (f == "role" and dst.role == "member"):
            value = getattr(src, f)
            if value is not None:
                setattr(dst, f, value)


def _copy_members(src_rows, dst_rows, new_row) -> None:
    have = {str(m.telegram_user_id): m for m in dst_rows}
    for m in src_rows:
        dst = have.get(str(m.telegram_user_id))
        if dst is None:
            dst = new_row(str(m.telegram_user_id))
            db.session.add(dst)
        _merge_member(m, dst)


def _copy_content(src: Group, chat: str, now: datetime, keep: bool = False) -> None:
    """`keep`: a kind of content the official group already has stays exactly as it is."""
    have = {a.trigger_text for a in AutoResponse.query.filter_by(telegram_group_id=chat).all()}
    for a in [] if keep and have else AutoResponse.query.filter_by(group_id=src.id).all():
        if a.telegram_group_id is None and a.trigger_text not in have:
            db.session.add(_clone(a, group_id=None, telegram_group_id=chat))
    have = {k.filename for k in KnowledgeDocument.query.filter_by(telegram_group_id=chat).all()}
    for k in [] if keep and have else KnowledgeDocument.query.filter_by(group_id=src.id).all():
        # source_id points at the old group's synced source: a copy must not be replaced by its sync.
        if k.telegram_group_id is None and k.filename not in have:
            db.session.add(_clone(k, group_id=None, telegram_group_id=chat, source_id=None))
    have = {(s.title, s.message_text) for s in
            OfficialScheduledMessage.query.filter_by(telegram_group_id=chat, is_sent=False).all()}
    for s in [] if keep and have else ScheduledMessage.query.filter_by(group_id=src.id, is_sent=False).all():
        send_at = s.send_at
        if send_at <= now:
            if not s.repeat_interval:
                continue                    # its time passed while the bot was off: don't post it late
            step = timedelta(minutes=s.repeat_interval)
            send_at += step * ((now - send_at) // step + 1)
        if (s.stop_date and s.stop_date <= send_at) or (s.title, s.message_text) in have:
            continue
        values = {f: getattr(s, f) for f in _SCHEDULE_FIELDS}
        values["send_at"] = send_at
        db.session.add(OfficialScheduledMessage(telegram_group_id=chat, **values))


def _clone(row, **overrides):
    cls = type(row)
    values = {c.key: getattr(row, c.key) for c in cls.__mapper__.column_attrs if c.key != "id"}
    values.update(overrides)
    return cls(**values)


# ── Moving ───────────────────────────────────────────────────────────────────

def _hand_over(src: Group, tg: TelegramGroup, custom_bot: CustomBot, owner: User, keep: bool = False) -> None:
    now = datetime.utcnow()
    chat = str(src.telegram_group_id)
    _copy_settings(src, tg, owner, keep)
    _copy_members(Member.query.filter_by(group_id=src.id).all(),
                  OfficialMember.query.filter_by(telegram_group_id=chat).all(),
                  lambda uid: OfficialMember(telegram_group_id=chat, telegram_user_id=uid))
    _copy_content(src, chat, now, keep)
    tg.owner_user_id = owner.id
    tg.linked_via_bot_type = "official"
    tg.linked_bot_id = None
    tg.bot_status = "active"
    tg.is_disabled = False
    tg.group_context = "group_management"
    tg.linked_at = now
    if not tg.member_count:
        tg.member_count = src.telegram_member_count or 0
    src.moved_to_official_at = now
    src.move_requested_at = None
    db.session.add(BotEvent(telegram_group_id=chat, event_type="group_moved_to_official",
                            message=f"Moved from @{custom_bot.bot_username} to the official bot"))
    db.session.commit()
    MOVED.add((src.bot_id, chat))
    log.info("[official_move] group=%s moved from bot=%s", chat, custom_bot.id)


def _pause_if_empty(custom_bot: CustomBot) -> bool:
    """Every group has moved: the old bot has nothing left to do."""
    groups = groups_of(custom_bot)
    if not groups or any(g.moved_to_official_at is None for g in groups):
        return False
    if custom_bot.status != "paused":
        from .custom_bot_lifecycle import pause_custom_bot
        custom_bot.pause_reason = custom_bot.pause_reason or "moved"
        pause_custom_bot(custom_bot)
    return True


def finish_group(chat_id, owner_user_id: int, pause: bool = True, keep: bool = False) -> bool:
    """The official bot is admin in this chat and the chat belongs to this owner: complete a move
    they asked for. `keep`: what the owner already set up on the official bot wins.
    Returns False when there is nothing to complete. Never raises."""
    if not enabled():
        return False
    try:
        chat = str(chat_id)
        tg = TelegramGroup.query.filter_by(telegram_group_id=chat).first()
        if not tg or tg.owner_user_id != owner_user_id:
            return False
        row = (db.session.query(Group, Bot).join(Bot, Bot.id == Group.bot_id)
               .filter(Group.telegram_group_id == chat, Bot.user_id == owner_user_id,
                       Group.moved_to_official_at.is_(None),
                       Group.move_requested_at > datetime.utcnow() - REQUEST_TTL)
               .order_by(Bot.is_active.desc(), Group.id.desc()).first())
        if not row:
            return False
        src, twin = row
        custom_bot = CustomBot.query.filter_by(owner_user_id=owner_user_id, bot_username=twin.bot_username).first()
        owner = db.session.get(User, owner_user_id)
        if not custom_bot or not owner:
            return False
        _hand_over(src, tg, custom_bot, owner, keep)
    except Exception:
        db.session.rollback()
        log.error("[official_move] move failed chat=%s", chat_id, exc_info=True)
        return False
    if not pause:
        return True
    try:
        _pause_if_empty(custom_bot)
    except Exception:
        db.session.rollback()
        log.error("[official_move] could not pause bot=%s after its last group moved", custom_bot.id, exc_info=True)
    return True


def _member_status(chat: str, user_id) -> str | None:
    """Status in the chat as the official bot sees it, or None (not in the chat, or no answer)."""
    import requests
    from .config import Config
    token = Config.TELEGRAM_BOT_TOKEN
    if not token:
        return None
    try:
        body = requests.get(f"https://api.telegram.org/bot{token}/getChatMember",
                            params={"chat_id": chat, "user_id": user_id}, timeout=6).json()
        return (body.get("result") or {}).get("status") if body.get("ok") else None
    except Exception:
        return None                          # the exception text would contain the token


def _official_id() -> str:
    from .config import Config
    return (Config.TELEGRAM_BOT_TOKEN or "").split(":")[0]


def _telegram_ids(user: User) -> list[str]:
    from .models import UserTelegramAccount
    ids = [str(a.telegram_user_id) for a in UserTelegramAccount.query.filter_by(user_id=user.id).all()]
    if user.telegram_user_id:
        ids.append(str(user.telegram_user_id))
    return sorted(set(ids))


def _gone(chat: str, twin: Bot) -> bool:
    """True only when the custom bot certainly no longer serves this chat. One that is merely stopped
    still does: Start would bring it back to a group it no longer has. A paused one may let go,
    because Reactivate returns its groups."""
    if not twin.is_active and CustomBot.query.filter_by(
            owner_user_id=twin.user_id, bot_username=twin.bot_username, status="paused").first():
        return True
    try:
        bot_id = twin.get_token().split(":")[0]
    except Exception:
        return False
    return _member_status(chat, bot_id) in ("left", "kicked")


def note_left(chat_id, bot_id: int) -> None:
    """The custom bot left and the official bot is not admin there yet. Remember when, so a swap
    finished later knows whose settings are the current ones."""
    chat = str(chat_id)
    if (TelegramGroup.query.filter_by(telegram_group_id=chat).first()
            and Group.query.filter_by(bot_id=bot_id, telegram_group_id=chat, moved_to_official_at=None).first()):
        db.session.add(BotEvent(telegram_group_id=chat, event_type="custom_bot_left",
                                message="The custom bot left the group", metadata_={"bot_id": bot_id}))
        db.session.commit()


def _left_recently(chat: str) -> bool:
    return BotEvent.query.filter(BotEvent.telegram_group_id == chat, BotEvent.event_type == "custom_bot_left",
                                 BotEvent.created_at > datetime.utcnow() - JUST_LEFT).first() is not None


def adopt_if_replaced(chat_id, owner_user_id: int, just_left: bool = False) -> bool:
    """The owner took their own bot out of the group and the official bot is admin there: hand the
    group over with its setup, as if they had pressed Move. While both bots are in the group
    nothing changes. Unless their bot left just now, its settings may be months old: then they only
    fill in what the owner has not set up on the official bot. Their own bot is not paused. Never raises."""
    if not enabled():
        return False
    try:
        chat = str(chat_id)
        rows = (db.session.query(Group, Bot).join(Bot, Bot.id == Group.bot_id)
                .filter(Group.telegram_group_id == chat, Bot.user_id == owner_user_id,
                        Group.moved_to_official_at.is_(None)).all())
        if not rows or not all(_gone(chat, twin) for _, twin in rows):
            return False
        if _member_status(chat, _official_id()) != "administrator":
            return False
        owner = db.session.get(User, owner_user_id)
        tg = TelegramGroup.query.filter_by(telegram_group_id=chat).first()
        if not owner or not tg or _claim_problem(tg, chat, owner):
            return False
        tg.owner_user_id = owner.id
        for g, _ in rows:
            g.move_requested_at = datetime.utcnow()
        db.session.commit()
        if not finish_group(chat, owner.id, pause=False, keep=not (just_left or _left_recently(chat))):
            # Nobody asked for a move, so do not leave the group marked as waiting for one.
            for g, _ in rows:
                g.move_requested_at = None
            db.session.commit()
            return False
        # The setup of the newest bot was copied; older bots that knew the group let go of it too.
        for g, _ in rows:
            if g.moved_to_official_at is None:
                g.moved_to_official_at, g.move_requested_at = datetime.utcnow(), None
                MOVED.add((g.bot_id, chat))
        db.session.commit()
        return True
    except Exception:
        db.session.rollback()
        log.error("[official_move] hand-over after a swap failed chat=%s", chat_id, exc_info=True)
        return False


def _claim_problem(tg: TelegramGroup | None, chat: str, user: User) -> str | None:
    """None when this chat is the user's: linked to them through the official bot, or Telegram
    says they are an admin there. Owning a bot that sits in the group proves nothing (any member
    can add a bot), and neither does a "custom" row, which the startup repair fills in by itself."""
    if tg and tg.owner_user_id is not None:
        if tg.owner_user_id != user.id:
            return "other_account"
        if tg.linked_via_bot_type == "official":
            return None
    if any(_member_status(chat, i) in ("creator", "administrator") for i in _telegram_ids(user)):
        return None
    return "needs_telegram"


def request_move(custom_bot: CustomBot, user: User) -> dict:
    """Ask for the move and complete every group where the official bot is already an admin.
    Safe to repeat: the page calls it again when the owner comes back from Telegram."""
    now = datetime.utcnow()
    pending = [g for g in groups_of(custom_bot) if g.moved_to_official_at is None]
    for g in pending:
        g.move_requested_at = now
    db.session.commit()

    chats = [str(g.telegram_group_id) for g in pending]
    me = _official_id()
    with ThreadPoolExecutor(max_workers=5) as pool:
        status = dict(zip(chats, pool.map(lambda c: _member_status(c, me), chats)))
    titles = {str(g.telegram_group_id): g.group_name for g in pending}
    states = {}
    for chat in chats:
        if status[chat] != "administrator":
            states[chat] = "needs_admin" if status[chat] == "member" else "add_bot"
            continue
        tg = TelegramGroup.query.filter_by(telegram_group_id=chat).first()
        problem = _claim_problem(tg, chat, user)
        if problem:
            states[chat] = problem
            continue
        if tg is None:
            tg = TelegramGroup(telegram_group_id=chat, title=titles[chat] or "Untitled Group", settings={})
            db.session.add(tg)
        tg.owner_user_id = user.id
        db.session.commit()
        states[chat] = "moved" if finish_group(chat, user.id) else "add_bot"
    return overview(custom_bot, states)


def overview(custom_bot: CustomBot, states: dict | None = None) -> dict:
    rows = []
    for g in groups_of(custom_bot):
        chat = str(g.telegram_group_id)
        state = "moved" if g.moved_to_official_at else (states or {}).get(chat, "add_bot")
        rows.append({"telegram_group_id": chat, "title": g.group_name or "Untitled Group", "state": state})
    return {"enabled": enabled(), "groups": rows, "add_url": add_link(), "official_username": official_username(),
            "all_moved": bool(rows) and all(r["state"] == "moved" for r in rows)}


def takes_back(bot_id: int, chat_id, by_command_of=None, addressed: bool = False) -> bool:
    """The custom bot got an update from a group it handed over that says the owner wants it there
    again: it was made admin, or the owner sent it /linkgroup (`by_command_of`: the sender). A plain
    /linkgroup counts only when the official bot does not run the group any more, since both bots
    see it. Returns the group. Never raises."""
    try:
        chat = str(chat_id)
        g = Group.query.filter_by(bot_id=bot_id, telegram_group_id=chat).first()
        twin = db.session.get(Bot, bot_id)
        custom_bot = twin and CustomBot.query.filter_by(owner_user_id=twin.user_id,
                                                        bot_username=twin.bot_username).first()
        if not g or not custom_bot:
            return False
        if by_command_of is not None:
            owner = db.session.get(User, twin.user_id)
            if not owner or str(by_command_of) not in _telegram_ids(owner):
                return False
            if not addressed and _member_status(chat, _official_id()) == "administrator":
                return False
        move_back(custom_bot, [g])
        return (bot_id, chat) not in MOVED
    except Exception:
        db.session.rollback()
        log.error("[official_move] could not return chat=%s to bot=%s", chat_id, bot_id, exc_info=True)
        return False


def move_back(custom_bot: CustomBot, groups: list[Group] | None = None) -> int:
    """The owner's own bot is running again: return its groups (all, or only `groups`). XP earned
    meanwhile comes along."""
    returned = []
    for g in groups_of(custom_bot) if groups is None else groups:
        if g.moved_to_official_at is None:
            g.move_requested_at = None
            continue
        chat = str(g.telegram_group_id)
        tg = TelegramGroup.query.filter_by(telegram_group_id=chat).first()
        if tg and tg.owner_user_id not in (None, custom_bot.owner_user_id):
            continue                         # someone else runs this group with the official bot now
        _copy_members(OfficialMember.query.filter_by(telegram_group_id=chat).all(),
                      Member.query.filter_by(group_id=g.id).all(),
                      lambda uid, gid=g.id: Member(group_id=gid, telegram_user_id=uid))
        if tg:
            tg.linked_via_bot_type = "custom"
            tg.linked_bot_id = custom_bot.id
            tg.bot_status = "active"
        # The own bot posts its schedule again; the official copies must not post it twice.
        own = {(s.title, s.message_text) for s in ScheduledMessage.query.filter_by(group_id=g.id).all()}
        for s in OfficialScheduledMessage.query.filter_by(telegram_group_id=chat, is_sent=False).all():
            if (s.title, s.message_text) in own:
                s.is_sent = True
        g.moved_to_official_at = None
        g.move_requested_at = None
        returned.append((g.bot_id, chat))
    with _LOCK:
        db.session.commit()
        MOVED.difference_update(returned)
    return len(returned)
