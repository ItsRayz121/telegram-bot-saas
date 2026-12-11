"""Birthdays: members save a day and month with /birthday, and the bot congratulates them
in the group. Official and custom bots; off by default. No birth year is ever asked for.

The Discord board has its own copy of the rules (discord-board/backend/birthdays.py).
Kill switch: BIRTHDAYS_ENABLED=0 (nothing is deleted).
"""
import asyncio
import calendar
import html
import logging
import os
import re
from datetime import date, datetime, timedelta

from . import group_ref, retry_policy

log = logging.getLogger(__name__)

KEY = "birthdays"
MESSAGE_MAX = 500
DEFAULT_MESSAGE = "🎂 Happy birthday {names}! Have a great day."
MAX_TRIES = 4                   # per birthday, one every 10 minutes
MONTHS = [m.lower() for m in calendar.month_name[1:]]
HELP = "Send your day and month, for example: /birthday 14 March. To remove it: /birthday off"


def enabled():
    return os.environ.get("BIRTHDAYS_ENABLED", "1").strip().lower() not in ("0", "false", "off", "no")


def config(section):
    raw = section if isinstance(section, dict) else {}
    try:
        hour = min(23, max(0, int(raw.get("hour", 9))))
    except (TypeError, ValueError):
        hour = 9
    return {"enabled": bool(raw.get("enabled")), "topic_id": raw.get("topic_id") or None, "hour": hour,
            "message": str(raw.get("message") or "").strip()[:MESSAGE_MAX]}


def parse(text):
    """(day, month) from "14 March", "March 14", "14.03" or "14/3" (day first), else None."""
    text = text.strip().lower()
    word = re.search(r"[a-z]{3,}", text)
    numbers = re.findall(r"\d+", text)
    if word:
        month = next((i + 1 for i, m in enumerate(MONTHS) if m.startswith(word.group(0))), None)
        day = int(numbers[0]) if len(numbers) == 1 else None
    elif len(numbers) == 2:
        day, month = map(int, numbers)
    else:
        return None
    if not day or not month or not 1 <= month <= 12 or not 1 <= day <= calendar.monthrange(2024, month)[1]:
        return None
    return day, month


def spoken(day, month):
    return f"{day} {calendar.month_name[month]}"


def is_today(day, month, today):
    """29 February is celebrated on the 28th in other years."""
    if (day, month) == (29, 2) and not calendar.isleap(today.year):
        day = 28
    return (day, month) == (today.day, today.month)


def days_until(day, month, today):
    for year in (today.year, today.year + 1):
        d = 28 if (day, month) == (29, 2) and not calendar.isleap(year) else day
        left = (date(year, month, d) - today).days
        if left >= 0:
            return left
    return 366


def local_now(tz, now):
    from zoneinfo import ZoneInfo
    try:
        return now.replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo(tz or "UTC")).replace(tzinfo=None)
    except Exception:  # noqa: BLE001 - an unknown timezone name
        return now


def _rows(ref):
    from .models import Birthday
    return Birthday.query.filter_by(chat_id=ref.chat_id, bot_key=ref.bot_key)


def remember(ref, user_id, name, text):
    """Handle what came after /birthday. Returns the answer."""
    from .models import db, Birthday
    row = _rows(ref).filter_by(user_id=user_id).first()
    text = (text or "").strip()
    if not text:
        return f"Your birthday here is {spoken(row.day, row.month)}. To remove it: /birthday off" if row else HELP
    if text.lower() in ("off", "remove", "delete"):
        if row:
            db.session.delete(row)
            db.session.commit()
        return "Your birthday was removed." if row else "You haven't saved a birthday here."
    parsed = parse(text)
    if not parsed:
        return f"I couldn't read that date. {HELP}"
    if row is None:
        row = Birthday(chat_id=ref.chat_id, bot_key=ref.bot_key, user_id=user_id)
        db.session.add(row)
    row.day, row.month = parsed         # greeted_year stays, so changing the date can't earn a second greeting
    row.name = (name or "")[:120]
    today, note = local_now(ref.timezone, datetime.utcnow()).date(), ""
    if is_today(*parsed, today):        # or "off" and saving it again would earn one every time
        row.greeted_year, note = today.year, " Dates saved on the day itself are greeted from next year."
    db.session.commit()
    return f"Saved: {spoken(*parsed)}.{note}"


def overview(ref):
    today = local_now(ref.timezone, datetime.utcnow()).date()
    rows = sorted(_rows(ref).all(), key=lambda b: days_until(b.day, b.month, today))
    return {"settings": config(ref.section(KEY)), "total": len(rows), "kill_switch": not enabled(), "timezone": ref.timezone,
            "default_message": DEFAULT_MESSAGE,
            "upcoming": [{"id": b.id, "name": b.name or "Member", "date": spoken(b.day, b.month),
                          "days": days_until(b.day, b.month, today)} for b in rows[:10]]}


def save_settings(ref, body):
    cfg = config(body)
    cfg["topic_id"] = int(cfg["topic_id"]) if str(cfg["topic_id"] or "").isdigit() else None
    ref.save_section(KEY, cfg)
    return cfg


def _mention(b):
    name = html.escape(b.name or "Member")
    return name if name.startswith("@") else f'<a href="tg://user?id={b.user_id}">{name}</a>'


def _here(ref, user_id):
    ok, res = group_ref.telegram_call(ref.token(), "getChatMember", timeout=6, chat_id=ref.chat_id, user_id=user_id)
    return not ok or res.get("status") not in ("left", "kicked")


def _greet(ref, rows, year):
    """One message for everyone whose birthday it is in this group. Returns how many were greeted."""
    from .models import db
    cfg = config(ref.section(KEY))
    here = [b for b in rows if _here(ref, b.user_id)]
    for b in rows:
        b.tries = (b.tries or 0) + 1 if b in here else 0
        b.greeted_year = year           # saved first: a crash here loses a greeting, never doubles it
    db.session.commit()
    if not here:
        return 0
    names = ", ".join(_mention(b) for b in here)
    text = html.escape(cfg["message"] or DEFAULT_MESSAGE, quote=False)
    text = text.replace("{names}", names) if "{names}" in text else f"{names} {text}"
    ok, err = group_ref.telegram_call(ref.token(), "sendMessage", chat_id=ref.chat_id, text=text, parse_mode="HTML",
                                      **({"message_thread_id": cfg["topic_id"]} if cfg["topic_id"] else {}))
    give_up = not ok and (retry_policy.is_permanent(err) or max(b.tries for b in here) >= MAX_TRIES)
    for b in here:
        if ok or give_up:
            b.tries = 0
        else:
            b.greeted_year = None
    db.session.commit()
    if give_up:
        retry_policy.notify_owner(ref.owner_id, "birthdays", "A birthday message wasn't posted",
                                  f"In {ref.title}: {retry_policy.friendly(err)}", group_id=ref.chat_id)
    return len(here) if ok else 0


def run_due(now=None):
    """Every 10 minutes: greet the people whose birthday it is where they are."""
    from sqlalchemy import or_, and_
    from .models import db, Birthday
    if not enabled():
        return 0
    now = now or datetime.utcnow()
    days = {(d.day, d.month) for d in (now - timedelta(days=1), now, now + timedelta(days=1))}
    if (28, 2) in days:
        days.add((29, 2))
    rows = Birthday.query.filter(or_(*(and_(Birthday.day == d, Birthday.month == m) for d, m in days))).limit(2000).all()
    groups, greeted = {}, 0
    for b in rows:
        groups.setdefault((b.chat_id, b.bot_key), []).append(b.id)
    for (chat_id, bot_key), ids in groups.items():
        try:
            ref = group_ref.get(chat_id, bot_key)
            cfg = config(ref.section(KEY)) if ref else None
            if not cfg or not cfg["enabled"]:
                continue
            local = local_now(ref.timezone, now)
            due = [b for b in Birthday.query.filter(Birthday.id.in_(ids)).all()
                   if is_today(b.day, b.month, local.date()) and local.hour >= cfg["hour"] and b.greeted_year != local.year]
            if due:
                greeted += _greet(ref, due[:30], local.year)
        except Exception:  # noqa: BLE001
            db.session.rollback()
            log.exception("[birthdays] failed in %s", chat_id)
    return greeted


def register(application, app, bot_key):
    from telegram.ext import CommandHandler, filters

    async def birthday(update, context):
        message, user, chat = update.message, update.effective_user, update.effective_chat
        if not message or not user or not enabled():
            return

        def work():
            from .appeals import _ref
            from .bot_manager import _is_command_allowed
            with app.app_context():
                ref = _ref(chat.id, bot_key, context.bot.id)
                if (not ref or not config(ref.section(KEY))["enabled"]
                        or not _is_command_allowed(ref.settings, "/birthday", message.message_thread_id)):
                    return None
                return remember(ref, user.id, f"@{user.username}" if user.username else user.full_name,
                                (message.text or "").partition(" ")[2])
        answer = await asyncio.to_thread(work)
        if answer:
            await message.reply_text(answer)
    application.add_handler(CommandHandler("birthday", birthday, filters=filters.ChatType.GROUPS))
