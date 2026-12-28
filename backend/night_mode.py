"""Scheduled group close ("night mode") for official and custom bots.

An admin picks a daily window (e.g. 00:00-06:00 in the group's timezone). At the
start the bot switches the group to read-only with setChatPermissions and posts
an optional notice (text, optionally with a photo). At the end it restores the
group's own permissions exactly as they were and posts an optional "we're open"
notice. Each notice can delete itself after a delay, or when the group opens.

Settings live in group.settings["night_mode"] (edited by the dashboard).
Runtime state lives in GroupCloseState, never in settings: the dashboard saves
the whole settings object and would overwrite anything the bot wrote there.

Kill switch: NIGHT_MODE=off. With it set, the tick never closes a group but
still reopens every group it closed, so turning the feature off can't leave a
group locked.
"""
import logging
import os
import threading
from datetime import datetime, timedelta
from types import SimpleNamespace

log = logging.getLogger(__name__)

PURPOSE = "night_mode"
DELETE_ON_OPEN = -1
ALL_DAYS = [0, 1, 2, 3, 4, 5, 6]  # Monday = 0, as datetime.weekday()
DEFAULT_CLOSE = "🌙 The group is closed for the night and opens again at {open_time}. Stay safe!"
DEFAULT_OPEN = "☀️ Good morning! The group is open again."
CAPTION_LIMIT = 1024          # Telegram photo caption limit
TEXT_LIMIT = 4000
ACTION_TIMEOUT = 20           # seconds per Telegram action batch
RETRY_CLOSE_AFTER = 15 * 60   # after 3 failed closes, retry every 15 min
RETRY_OPEN_AFTER = 5 * 60     # opening is retried more eagerly


def kill_switch_on() -> bool:
    return os.environ.get("NIGHT_MODE", "on").strip().lower() in ("0", "off", "false", "no")


# ── Settings ──────────────────────────────────────────────────────────────────

def _int(v, default):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def config(settings) -> dict:
    """Normalised night_mode settings with defaults filled in."""
    c = (settings or {}).get("night_mode") or {}
    if not isinstance(c, dict):
        c = {}
    days = [d for d in (c.get("days") if isinstance(c.get("days"), list) else ALL_DAYS)
            if isinstance(d, int) and 0 <= d <= 6]
    image_id = c.get("image_id")
    return {
        "enabled": bool(c.get("enabled")),
        "start": str(c.get("start") or "00:00"),
        "end": str(c.get("end") or "06:00"),
        "days": sorted(set(days)),
        "timezone": str(c.get("timezone") or ""),
        "close_message": str(c["close_message"]) if c.get("close_message") is not None else DEFAULT_CLOSE,
        "image_id": image_id if isinstance(image_id, int) else None,
        "close_delete_after": _int(c.get("close_delete_after"), DELETE_ON_OPEN),
        "send_open_message": c.get("send_open_message", True) is not False,
        "open_message": str(c["open_message"]) if c.get("open_message") is not None else DEFAULT_OPEN,
        "open_delete_after": max(0, _int(c.get("open_delete_after"), 3600)),
    }


def _minutes(hhmm):
    try:
        h, m = str(hhmm).strip().split(":")[:2]
        h, m = int(h), int(m)
    except (ValueError, AttributeError):
        return None
    if 0 <= h <= 23 and 0 <= m <= 59:
        return h * 60 + m
    return None


def _zone(name):
    from zoneinfo import ZoneInfo
    try:
        return ZoneInfo(name or "UTC")
    except Exception:
        return ZoneInfo("UTC")


def should_be_closed(cfg: dict, now_utc: datetime, tz_name: str) -> bool:
    """True when now falls inside the closed window. `days` are the days the
    window STARTS on: a Fri 23:00-07:00 window covers Saturday morning too."""
    if not cfg.get("enabled"):
        return False
    start, end = _minutes(cfg.get("start")), _minutes(cfg.get("end"))
    if start is None or end is None or start == end or not cfg.get("days"):
        return False
    from zoneinfo import ZoneInfo
    local = now_utc.replace(tzinfo=ZoneInfo("UTC")).astimezone(_zone(tz_name))
    cur, day = local.hour * 60 + local.minute, local.weekday()
    days = set(cfg["days"])
    if start < end:
        return day in days and start <= cur < end
    # Window crosses midnight.
    return (cur >= start and day in days) or (cur < end and (day - 1) % 7 in days)


def render(text: str, cfg: dict, title: str = "") -> str:
    """Fill {open_time}, {close_time} and {group}. Plain replace: a stray brace
    in the admin's text must never break the message."""
    return (text or "").replace("{open_time}", cfg.get("end", "")) \
        .replace("{close_time}", cfg.get("start", "")).replace("{group}", title or "this group")


# ── Telegram actions (run on the bot's event loop) ───────────────────────────

async def _send(bot, chat_id, text, image_bytes):
    if image_bytes:
        msg = await bot.send_photo(chat_id=chat_id, photo=image_bytes,
                                   caption=(text or None) and text[:CAPTION_LIMIT])
    elif text:
        msg = await bot.send_message(chat_id=chat_id, text=text[:TEXT_LIMIT])
    else:
        return None
    return msg.message_id


async def read_permissions(bot, chat_id):
    chat = await bot.get_chat(chat_id)
    perms = getattr(chat, "permissions", None)
    return perms.to_dict() if perms else None


async def close_chat(bot, chat_id, text, image_bytes):
    """Make the group read-only, then post the notice. Returns the notice id.
    Admins are not affected by default permissions, so they can still post."""
    from telegram import ChatPermissions
    await bot.set_chat_permissions(chat_id=chat_id, permissions=ChatPermissions.no_permissions(),
                                   use_independent_chat_permissions=True)
    try:
        return await _send(bot, chat_id, text, image_bytes)
    except Exception as exc:  # closed is what matters; the notice is best-effort
        log.warning("[night_mode] close notice failed in %s: %s", chat_id, exc)
        return None


async def open_chat(bot, chat_id, saved_permissions, text, delete_ids):
    """Restore the group's own permissions, tidy up, post the notice."""
    from telegram import ChatPermissions
    from .telegram_permissions import full_member_permissions
    perms = ChatPermissions.de_json(saved_permissions, bot) if saved_permissions else None
    if perms is None or not perms.can_send_messages:
        # Unknown, or saved while already read-only (it would never reopen).
        perms = full_member_permissions()
    await bot.set_chat_permissions(chat_id=chat_id, permissions=perms,
                                   use_independent_chat_permissions=True)
    for mid in delete_ids:
        await _safe_delete(bot, chat_id, mid)
    try:
        return await _send(bot, chat_id, text, None)
    except Exception as exc:
        log.warning("[night_mode] open notice failed in %s: %s", chat_id, exc)
        return None


async def _safe_delete(bot, chat_id, message_id):
    if not message_id:
        return
    try:
        await bot.delete_message(chat_id=chat_id, message_id=int(message_id))
    except Exception as exc:
        log.debug("[night_mode] delete %s in %s: %s", message_id, chat_id, exc)


# ── Scheduler tick ────────────────────────────────────────────────────────────

_ROW_FIELDS = ("telegram_group_id", "bot_id", "timezone", "title", "group_name", "is_disabled",
               "bot_status", "linked_via_bot_type", "moved_to_official_at")


def _enabled_rows(Model):
    """Rows whose settings have night_mode.enabled = true. SQL JSON filter, with a
    Python fallback if the database can't evaluate it."""
    from .models import db
    on = Model.settings[("night_mode", "enabled")].as_boolean().is_(True)
    try:
        if os.environ.get("NIGHT_MODE_SCAN_LIGHT", "1").strip() == "0":     # kill switch: whole rows
            return Model.query.filter(on).all()
        # Every minute: read only what the tick uses, not the group's whole settings.
        names = [n for n in _ROW_FIELDS if n in Model.__table__.columns]
        rows = db.session.query(*[getattr(Model, n) for n in names],
                                Model.settings["night_mode"], Model.settings["timezone"]).filter(on).all()
        return [SimpleNamespace(**{**dict.fromkeys(_ROW_FIELDS), **dict(zip(names, r))},
                                settings={"night_mode": r[-2], "timezone": r[-1]}) for r in rows]
    except Exception as exc:
        log.debug("[night_mode] JSON filter unavailable (%s); scanning", exc)
        db.session.rollback()
        return [r for r in Model.query.all() if config(r.settings).get("enabled")]


def _targets():
    """[(chat_id, bot_key, settings, tz, title, bot_ref, can_close)] for every
    group that has night mode on or that this feature currently has closed.

    bot_key names where the settings, image and state live ("official" for the
    /groups/<chat> page, "bot:<id>" for the legacy custom-bot page). bot_ref is
    the custom bot that should act, or None for the official bot: a group on the
    /groups page can be run by a custom bot (linked_via_bot_type='custom')."""
    from .models import GroupCloseState, TelegramGroup, Group
    states = (GroupCloseState.query.with_entities(
        GroupCloseState.chat_id, GroupCloseState.bot_key, GroupCloseState.closed,
        GroupCloseState.close_delete_at, GroupCloseState.open_delete_at,
    ).filter(GroupCloseState.closed.is_(True) | GroupCloseState.close_delete_at.isnot(None)
             | GroupCloseState.open_delete_at.isnot(None)).all())
    open_needed = {(s.chat_id, s.bot_key) for s in states
                   if s.closed or s.close_delete_at or s.open_delete_at}
    out, seen = [], set()

    official = {g.telegram_group_id: g for g in _enabled_rows(TelegramGroup)}
    extra = [c for c, k in open_needed if k == "official" and c not in official]
    if extra:
        for g in TelegramGroup.query.filter(TelegramGroup.telegram_group_id.in_(extra)).all():
            official[g.telegram_group_id] = g
    custom_linked = [c for c, g in official.items() if g.linked_via_bot_type == "custom"]
    runner = {}
    if custom_linked:
        for row in Group.query.with_entities(Group.telegram_group_id, Group.bot_id).filter(
                Group.telegram_group_id.in_(custom_linked)).all():
            runner.setdefault(row.telegram_group_id, row.bot_id)
    for chat_id, g in official.items():
        seen.add((chat_id, "official"))
        usable = not g.is_disabled and g.bot_status != "removed"
        out.append((chat_id, "official", g.settings or {}, g.timezone or (g.settings or {}).get("timezone"),
                    g.title, runner.get(chat_id), usable))

    custom = {(g.telegram_group_id, f"bot:{g.bot_id}"): g for g in _enabled_rows(Group)
              if not g.moved_to_official_at}      # the official bot's row runs it now
    extra_ids = [c for c, k in open_needed if k.startswith("bot:") and (c, k) not in custom]
    if extra_ids:
        for g in Group.query.filter(Group.telegram_group_id.in_(extra_ids)).all():
            custom.setdefault((g.telegram_group_id, f"bot:{g.bot_id}"), g)
    for (chat_id, key), g in custom.items():
        seen.add((chat_id, key))
        out.append((chat_id, key, g.settings or {}, g.timezone or (g.settings or {}).get("timezone"),
                    getattr(g, "group_name", None) or "", g.bot_id, True))

    # A state row whose group is gone (unlinked/deleted): nothing to reopen with
    # settings, but still reopen it so it's never left locked.
    for s in states:
        if s.closed and (s.chat_id, s.bot_key) not in seen:
            ref = int(s.bot_key.split(":", 1)[1]) if s.bot_key.startswith("bot:") else None
            out.append((s.chat_id, s.bot_key, {}, None, "", ref, False))
    return out


def _bot_for(bot_key, bot_ref):
    """(bot, loop) or (None, None) when that bot isn't running in this process."""
    if bot_ref is None:
        from .official_bot import get_official_bot_loop
        return get_official_bot_loop()
    try:
        bot_id = bot_ref
        from .bot_manager import bot_manager
        with bot_manager._lock:
            inst = bot_manager.active_bots.get(int(bot_id))
        if inst and inst.application and inst.loop and inst.loop.is_running():
            return inst.application.bot, inst.loop
    except Exception as exc:
        log.debug("[night_mode] no bot for %s: %s", bot_key, exc)
    return None, None


def _image(chat_id, bot_key, image_id):
    if not image_id:
        return None
    from .models import GroupMedia
    m = GroupMedia.query.filter_by(id=image_id, chat_id=str(chat_id), bot_key=bot_key).first()
    return bytes(m.data) if m else None


REOPEN_RETRY_AFTER_CAP = 3600  # a group must never stay locked: one reopen try an hour


def _backoff_ok(state, now, closing):
    """Shared retry rule (retry_policy): 1 try + 3 retries, 1/5/15 min apart.
    After that a close gives up for the night; a reopen drops to one try an hour,
    because leaving members locked out is worse than one extra request an hour."""
    from . import retry_policy as rp
    if not state or not state.failures:
        return True
    elapsed = (now - (state.updated_at or now)).total_seconds()
    if not rp.enabled():  # kill switch: the old open-ended schedule
        if state.failures < 3:
            return True
        return elapsed >= (RETRY_CLOSE_AFTER if closing else RETRY_OPEN_AFTER)
    if state.failures >= rp.max_attempts():
        return False if closing else elapsed >= REOPEN_RETRY_AFTER_CAP
    return elapsed >= rp.wait_seconds(state.failures)


def _owner_and_url(chat_id, bot_key):
    """(owner user id, dashboard path) for the failure alert. Best-effort."""
    from .models import TelegramGroup, Bot
    from .dashboard_links import official_group, group_by_chat, NIGHT_MODE
    try:
        if bot_key == "official":
            g = TelegramGroup.query.filter_by(telegram_group_id=str(chat_id)).first()
            return (g.owner_user_id if g else None), official_group(chat_id, NIGHT_MODE)
        bot_id = int(bot_key.split(":", 1)[1])
        b = Bot.query.get(bot_id)
        return (b.user_id if b else None), group_by_chat(chat_id, NIGHT_MODE, bot_id=bot_id)
    except Exception:  # noqa: BLE001
        return None, None


def _alert_gave_up(chat_id, bot_key, title, closing, reason):
    from . import retry_policy as rp
    owner, url = _owner_and_url(chat_id, bot_key)
    name = title or str(chat_id)
    if closing:
        head = f"Night mode couldn't close {name}"
        tail = "It will try again at the next scheduled close."
    else:
        head = f"Night mode couldn't reopen {name}"
        tail = "Members may still be muted. It keeps trying once an hour; you can also reopen it from the group's settings."
    rp.notify_owner(owner, "night_mode_failed", head, f"{reason} {tail}", url=url, group_id=chat_id)


def _run(coro, loop):
    import asyncio
    return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=ACTION_TIMEOUT)


_tick_lock = threading.Lock()


def run_tick(now=None, bot_resolver=None):
    """One pass: close, reopen and tidy up. Call inside an app context.
    Returns a small summary dict (for logs and tests).

    The scheduler gives up waiting after 55 s but can't stop the thread, so a
    slow pass could overlap the next one and post a notice twice: skip instead."""
    if not _tick_lock.acquire(blocking=False):
        return {"closed": 0, "opened": 0, "deleted": 0, "failed": 0, "skipped": 1}
    try:
        return _tick(now, bot_resolver)
    finally:
        _tick_lock.release()


def _tick(now, bot_resolver):
    from .models import db, GroupCloseState
    now = now or datetime.utcnow()
    resolve = bot_resolver or _bot_for
    kill = kill_switch_on()
    summary = {"closed": 0, "opened": 0, "deleted": 0, "failed": 0}

    for chat_id, bot_key, settings, tz, title, bot_ref, can_close in _targets():
        cfg = config(settings)
        state = GroupCloseState.query.filter_by(chat_id=str(chat_id), bot_key=bot_key).first()
        # The card's own timezone wins; else the group's default timezone.
        want_closed = (not kill) and can_close and should_be_closed(cfg, now, cfg["timezone"] or tz or "UTC")
        is_closed = bool(state and state.closed)
        due_deletes = []
        if state and state.close_delete_at and state.close_delete_at <= now:
            due_deletes.append("close")
        if state and state.open_delete_at and state.open_delete_at <= now:
            due_deletes.append("open")
        if want_closed == is_closed and not due_deletes:
            # The group is where it should be (e.g. the close window ended while
            # closes kept failing): start the next attempt with a fresh count
            # instead of carrying the give-up forward.
            if state and state.failures:
                state.failures = 0
                db.session.commit()
            continue

        bot, loop = resolve(bot_key, bot_ref)
        if not bot or not loop:
            continue  # bot not running here; next tick
        acted = None  # "close" / "open" when this tick changed the group
        try:
            if want_closed and not is_closed:
                if not _backoff_ok(state, now, closing=True):
                    continue
                if state is None:
                    state = GroupCloseState(chat_id=str(chat_id), bot_key=bot_key)
                    db.session.add(state)
                # Remember the group's permissions BEFORE changing them, and commit
                # first: if we crash after closing, the next run still knows what
                # to restore.
                state.saved_permissions = _run(read_permissions(bot, chat_id), loop)
                if state.close_message_id:  # last night's notice, still waiting to be deleted
                    _run(_safe_delete(bot, chat_id, state.close_message_id), loop)
                state.closed, state.closed_at = True, now
                state.close_message_id, state.close_delete_at = None, None
                db.session.commit()
                text = render(cfg["close_message"], cfg, title)
                try:
                    mid = _run(close_chat(bot, chat_id, text, _image(chat_id, bot_key, cfg["image_id"])), loop)
                except Exception:
                    state.closed, state.closed_at = False, None
                    raise
                state.close_message_id = mid
                state.close_delete_on_open = cfg["close_delete_after"] == DELETE_ON_OPEN
                state.close_delete_at = (now + timedelta(seconds=cfg["close_delete_after"])
                                         if mid and cfg["close_delete_after"] > 0 else None)
                state.failures, state.last_error = 0, None
                summary["closed"] += 1
                acted = "close"
                _log_event(chat_id, bot_key, "night_close", f"Group closed until {cfg['end']}")

            elif is_closed and not want_closed:
                if not _backoff_ok(state, now, closing=False):
                    continue
                to_delete = [state.close_message_id] if (state.close_delete_on_open and state.close_message_id) else []
                if state.open_message_id:  # the previous opening notice, still waiting
                    to_delete.append(state.open_message_id)
                text = render(cfg["open_message"], cfg, title) if (cfg["send_open_message"] and settings) else ""
                mid = _run(open_chat(bot, chat_id, state.saved_permissions, text, to_delete), loop)
                if state.close_delete_on_open and state.close_message_id:
                    state.close_message_id, state.close_delete_at = None, None
                state.closed = False
                state.close_delete_on_open = False
                state.open_message_id = mid
                state.open_delete_at = (now + timedelta(seconds=cfg["open_delete_after"])
                                        if mid and cfg["open_delete_after"] > 0 else None)
                state.failures, state.last_error = 0, None
                summary["opened"] += 1
                acted = "open"
                if settings:  # an unlinked group has no row to attach the event to
                    _log_event(chat_id, bot_key, "night_open", "Group reopened")

            for which in due_deletes:
                mid = state.close_message_id if which == "close" else state.open_message_id
                if which == acted:
                    continue  # the close/open above already removed the old notice
                _run(_safe_delete(bot, chat_id, mid), loop)
                if which == "close":
                    state.close_message_id, state.close_delete_at = None, None
                else:
                    state.open_message_id, state.open_delete_at = None, None
                summary["deleted"] += 1
            db.session.commit()
        except Exception as exc:
            db.session.rollback()
            summary["failed"] += 1
            log.warning("[night_mode] %s %s failed: %s", bot_key, chat_id, exc)
            try:
                st = GroupCloseState.query.filter_by(chat_id=str(chat_id), bot_key=bot_key).first()
                if st is None:  # first attempt failed: keep the error so the card can show it
                    st = GroupCloseState(chat_id=str(chat_id), bot_key=bot_key, closed=False)
                    db.session.add(st)
                closing = want_closed and not is_closed
                if closing:
                    st.closed, st.closed_at = False, None
                from . import retry_policy as rp
                before = st.failures or 0
                # Even "missing rights" gets the 4 tries (~21 min): the owner
                # often fixes the admin rights right after seeing the error.
                st.failures = before + 1
                st.last_error = _friendly(exc)[:300]
                st.updated_at = now
                db.session.commit()
                cap = rp.max_attempts()
                reopening = is_closed and not want_closed  # not a notice-delete hiccup while closed
                if rp.enabled() and before < cap <= st.failures and (closing or reopening):
                    _alert_gave_up(chat_id, bot_key, title, closing, st.last_error)
            except Exception:
                db.session.rollback()
    return summary


def _friendly(exc) -> str:
    msg = str(exc)
    low = msg.lower()
    if "not enough rights" in low or "administrator" in low or "can_restrict" in low:
        return "The bot needs admin rights with 'Ban users' to close the group."
    if "chat not found" in low or "kicked" in low:
        return "The bot is no longer in this group."
    return msg or exc.__class__.__name__


def _log_event(chat_id, bot_key, event_type, text):
    """Best-effort audit trail for official groups (shown in Protection activity)."""
    if bot_key != "official":
        return
    try:
        from .models import db, BotEvent
        db.session.add(BotEvent(telegram_group_id=str(chat_id), event_type=event_type, message=text))
    except Exception as exc:
        log.debug("[night_mode] event log failed: %s", exc)


def status_for(chat_id, bot_key) -> dict:
    from .models import GroupCloseState
    s = GroupCloseState.query.filter_by(chat_id=str(chat_id), bot_key=bot_key).first()
    return s.to_dict() if s else {"closed": False, "closed_at": None, "last_error": None}
