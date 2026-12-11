"""Suggestions: members send /suggest <idea>, the bot posts it with vote buttons, and staff
approve or decline it in the dashboard. Official and custom bots; off by default.

The Discord board has its own copy of the rules (discord-board/backend/suggestions.py).
Kill switch: SUGGESTIONS_ENABLED=0 (nothing is deleted).
"""
import asyncio
import html
import logging
import os
import re
from datetime import datetime, timedelta

from . import group_ref

log = logging.getLogger(__name__)

KEY = "suggestions"
OPEN, APPROVED, DECLINED = "open", "approved", "declined"
TEXT_MIN, TEXT_MAX = 10, 1000
PER_DAY = 5                     # per person and group
# The bot reposts what people write, and slash commands skip AutoMod, so no links at all.
LINK = re.compile(r"(?i)https?://|www\.|\b(?:t|telegram)\.me/|discord\.(?:gg|com)|"
                  r"\b[\w-]{2,}\.(?:com|net|org|io|xyz|me|gg|ru|app|co|info|link|site|online|top|shop|club|finance)\b")


class SuggestionError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message, self.status = message, status


def enabled():
    return os.environ.get("SUGGESTIONS_ENABLED", "1").strip().lower() not in ("0", "false", "off", "no")


def config(ref):
    raw = ref.section(KEY)
    return {"enabled": bool(raw.get("enabled")), "topic_id": raw.get("topic_id") or None}


def problem_with(text):
    """Why this text can't be posted, or None."""
    if len(text) < TEXT_MIN:
        return "Write your idea after the command, for example: /suggest A weekly quiz night"
    if len(text) > TEXT_MAX:
        return f"Keep it under {TEXT_MAX} characters."
    if LINK.search(text):
        return "Suggestions can't contain links."
    return None


def votes(suggestion_id):
    from sqlalchemy import func
    from .models import db, SuggestionVote
    rows = dict(db.session.query(SuggestionVote.value, func.count()).filter_by(suggestion_id=suggestion_id)
                .group_by(SuggestionVote.value).all())
    return rows.get(1, 0), rows.get(-1, 0)


def text_of(s, up=0, down=0):
    head = f"💡 <b>Suggestion from {html.escape(s.name or 'a member')}</b>\n\n{html.escape(s.text)}"
    if s.status == OPEN:
        return head
    out = f"{head}\n\n<b>{'Approved' if s.status == APPROVED else 'Declined'}</b> (👍 {up}  👎 {down})"
    return out + (f"\n{html.escape(s.reply)}" if s.reply else "")


def keyboard(s, up, down):
    if s.status != OPEN:
        return {"inline_keyboard": []}
    return {"inline_keyboard": [[{"text": f"👍 {up}", "callback_data": f"sg:{s.id}:1"},
                                 {"text": f"👎 {down}", "callback_data": f"sg:{s.id}:-1"}]]}


def submit(ref, user_id, name, text):
    """Post one suggestion. Returns a text for the person when it couldn't be, else None."""
    from .models import db, Suggestion
    text = text.strip()
    no = problem_with(text)
    if no:
        return no
    mine = Suggestion.query.filter(Suggestion.chat_id == ref.chat_id, Suggestion.user_id == user_id,
                                   Suggestion.created_at > datetime.utcnow() - timedelta(days=1)).count()
    if mine >= PER_DAY:
        return f"You can send {PER_DAY} suggestions a day. Try again tomorrow."
    s = Suggestion(chat_id=ref.chat_id, bot_key=ref.bot_key, user_id=user_id, name=(name or "")[:120], text=text, status=OPEN)
    db.session.add(s)
    db.session.commit()                 # the buttons carry the id, so the row comes first
    topic = config(ref)["topic_id"]
    ok, res = group_ref.telegram_call(ref.token(), "sendMessage", chat_id=ref.chat_id, text=text_of(s), parse_mode="HTML",
                                      reply_markup=keyboard(s, 0, 0), **({"message_thread_id": topic} if topic else {}))
    if not ok:
        db.session.delete(s)
        db.session.commit()
        log.info("[suggestions] not posted in %s: %s", ref.chat_id, res)
        return "The bot couldn't post your suggestion. Tell an admin."
    s.message_id = res.get("message_id")
    db.session.commit()
    return None


def vote(suggestion_id, chat_id, user_id, value):
    """Add, switch or take back a vote. Returns (text for the person, changed)."""
    from sqlalchemy.exc import IntegrityError
    from .models import db, Suggestion, SuggestionVote
    s = db.session.get(Suggestion, suggestion_id)
    if s is None or s.chat_id != str(chat_id):
        return "That suggestion doesn't exist any more.", False
    if s.status != OPEN:
        return "Voting on this is closed.", False
    mine = SuggestionVote.query.filter_by(suggestion_id=s.id, user_id=user_id).first()
    if mine and mine.value == value:
        db.session.delete(mine)
        said = "Vote removed."
    elif mine:
        mine.value = value
        said = "Vote changed."
    else:
        db.session.add(SuggestionVote(suggestion_id=s.id, user_id=user_id, value=value))
        said = "Vote counted."
    try:
        db.session.commit()
    except IntegrityError:              # pressed twice at once
        db.session.rollback()
    return said, True


def overview(ref):
    from .models import Suggestion
    q = Suggestion.query.filter_by(chat_id=ref.chat_id, bot_key=ref.bot_key)
    rows = (q.filter_by(status=OPEN).order_by(Suggestion.id.desc()).limit(100).all()
            + q.filter(Suggestion.status != OPEN).order_by(Suggestion.decided_at.desc()).limit(20).all())
    out = []
    for s in rows:
        up, down = votes(s.id)
        out.append({**s.to_dict(), "up": up, "down": down})
    return {"settings": config(ref), "suggestions": out, "kill_switch": not enabled()}


def save_settings(ref, body):
    topic = body.get("topic_id") or None
    if topic is not None and not str(topic).isdigit():
        raise SuggestionError("That topic isn't valid.")
    ref.save_section(KEY, {"enabled": bool(body.get("enabled")), "topic_id": int(topic) if topic else None})
    return config(ref)


def decide(ref, suggestion_id, approve, reply=""):
    from .models import db, Suggestion
    reply = (reply or "").strip()[:300]
    s = Suggestion.query.filter_by(id=suggestion_id, chat_id=ref.chat_id, bot_key=ref.bot_key).first()
    if s is None:
        raise SuggestionError("That suggestion doesn't exist any more.", 404)
    if not (Suggestion.query.filter_by(id=s.id, status=OPEN)
            .update({"status": APPROVED if approve else DECLINED, "reply": reply or None, "decided_at": datetime.utcnow()},
                    synchronize_session=False)):
        db.session.rollback()
        raise SuggestionError("Somebody already answered this suggestion.", 409)
    ref.log("suggestion_approved" if approve else "suggestion_declined", f"Suggestion from {s.name}: {s.text[:120]}", s.user_id, reply)
    db.session.commit()
    up, down = votes(s.id)
    if s.message_id:
        group_ref.telegram_call(ref.token(), "editMessageText", timeout=8, chat_id=s.chat_id, message_id=s.message_id,
                                text=text_of(s, up, down), parse_mode="HTML", reply_markup=keyboard(s, up, down))


def register(application, app, bot_key):
    """Add /suggest and the vote buttons to a bot. Before its catch-all button handler."""
    from telegram.ext import CallbackQueryHandler, CommandHandler, filters
    refreshing = set()

    async def suggest(update, context):
        message, user, chat = update.message, update.effective_user, update.effective_chat
        if not message or not user or not enabled():
            return

        def work():
            from .appeals import _ref
            from .bot_manager import _is_command_allowed
            with app.app_context():
                ref = _ref(chat.id, bot_key, context.bot.id)
                if not ref or not config(ref)["enabled"]:
                    return "off"
                if not _is_command_allowed(ref.settings, "/suggest", message.message_thread_id):
                    return "off"
                return submit(ref, user.id, f"@{user.username}" if user.username else user.full_name,
                              (message.text or "").partition(" ")[2])
        problem = await asyncio.to_thread(work)
        if problem == "off":
            return
        if problem:
            await message.reply_text(problem)
            return
        try:
            await message.delete()      # the bot's own post replaces it
        except Exception:  # noqa: BLE001 - needs a permission the bot may not have
            pass

    async def redraw(bot, suggestion_id, chat_id, message_id):
        """One edit for all the votes of the last moments, so a busy vote can't hit Telegram's limit."""
        try:
            await asyncio.sleep(1.5)
            refreshing.discard(suggestion_id)

            def load():
                from .models import db, Suggestion
                with app.app_context():
                    s = db.session.get(Suggestion, suggestion_id)
                    return keyboard(s, *votes(s.id)) if s and s.status == OPEN else None
            markup = await asyncio.to_thread(load)
            if markup:
                await bot.edit_message_reply_markup(chat_id=chat_id, message_id=message_id, reply_markup=markup)
        except Exception as exc:  # noqa: BLE001 - the vote itself is saved
            log.info("[suggestions] votes not redrawn: %s", exc)
        finally:
            refreshing.discard(suggestion_id)

    async def press(update, context):
        query = update.callback_query
        _, sid, value = query.data.split(":")
        sid = int(sid)
        if not query.message or not enabled():
            await query.answer("Voting is paused right now.")
            return

        def work():
            with app.app_context():
                return vote(sid, query.message.chat.id, query.from_user.id, int(value))
        said, changed = await asyncio.to_thread(work)
        await query.answer(said)
        if changed and sid not in refreshing:
            refreshing.add(sid)
            asyncio.create_task(redraw(context.bot, sid, query.message.chat.id, query.message.message_id))

    application.add_handler(CommandHandler("suggest", suggest, filters=filters.ChatType.GROUPS))
    application.add_handler(CallbackQueryHandler(press, pattern=r"^sg:\d+:-?1$"))
