"""Support tickets for Telegram groups (official + custom bots): a member writes to the group's
admins through the bot's private chat, and the admins answer from the dashboard.

Off by default (settings["tickets"]["enabled"]). Ways in, all in the bot's private chat:
- the ticket link t.me/<bot>?start=tk_<chat id>, which the owner shares;
- a "Contact the admins" message the owner posts in the group (a link button to the same place);
- the Reply button under every admin answer.

One open ticket per member and group: writing again adds to it. Admins see the thread in
Engagement → Tickets, answer (the bot sends the answer privately, with Reply and Close
buttons) and close it. Telegram lets a bot write to a person only after that person wrote to
it, which is always true here: tickets start in the private chat.

Kill switch: TICKETS_ENABLED=0 (no new tickets or messages; the dashboard still reads them).
"""
import asyncio
import logging
import os
import time
from datetime import datetime

from . import group_ref, retry_policy

log = logging.getLogger(__name__)

KEY = "tickets"
OPEN, CLOSED = "open", "closed"
TEXT_MAX = 2000
INTRO_MAX = 300
MAX_OPEN = 300                  # per group
MAX_MESSAGES = 200              # per ticket
WRITE_SECONDS = 1800            # how long the bot waits for the message after a button or link
MEMBER_PER_MINUTE = 6           # messages a member can add to tickets per minute
DEFAULT_INTRO = "Write your message to the admins. They answer here."
WAITING = "ticket"              # key in context.user_data
_recent: dict = {}              # user_id -> [times]


class TicketError(Exception):
    def __init__(self, message, status=400, code="invalid"):
        super().__init__(message)
        self.message, self.status, self.code = message, status, code


def enabled() -> bool:
    return os.environ.get("TICKETS_ENABLED", "1").strip().lower() not in ("0", "off", "false", "no")


def config(section) -> dict:
    raw = section if isinstance(section, dict) else {}
    return {"enabled": bool(raw.get("enabled")),
            "intro": str(raw.get("intro") or "").strip()[:INTRO_MAX],
            "topic_id": raw.get("topic_id") or None}


def save_settings(ref, body) -> dict:
    topic = body.get("topic_id")
    if topic not in (None, "") and not str(topic).lstrip("-").isdigit():
        raise TicketError("That topic isn't valid.")
    cfg = config({"enabled": body.get("enabled"), "intro": body.get("intro"), "topic_id": topic})
    ref.save_section(KEY, cfg)
    return cfg


def _scope(model, ref):
    return model.query.filter_by(chat_id=ref.chat_id, bot_key=ref.bot_key)


def _name(user) -> str:
    return (f"@{user.username}" if getattr(user, "username", None) else (getattr(user, "full_name", "") or str(user.id)))[:120]


# ── Member side ──────────────────────────────────────────────────────────────

def refusal(ref) -> str | None:
    if not ref or not enabled() or not config(ref.section(KEY))["enabled"]:
        return "This group doesn't take messages to its admins here."
    return None


def add_member_message(ref, user_id, name, text) -> str:
    """Save a member's message (opening a ticket when none is open). Returns the reply for them."""
    from .models import db, Ticket, TicketMessage
    no = refusal(ref)
    if no:
        return no
    text = (text or "").strip()[:TEXT_MAX]
    if not text:
        return "Send your message as text."
    t = _scope(Ticket, ref).filter_by(user_id=user_id, status=OPEN).order_by(Ticket.id.desc()).first()
    first = t is None
    if first:
        if _scope(Ticket, ref).filter_by(status=OPEN).count() >= MAX_OPEN:
            return "The admins have too many open messages right now. Try again later."
        t = Ticket(chat_id=ref.chat_id, bot_key=ref.bot_key, user_id=user_id, name=name, status=OPEN,
                   subject=text.split("\n", 1)[0][:80], unread=True)
        db.session.add(t)
        db.session.flush()
    elif TicketMessage.query.filter_by(ticket_id=t.id).count() >= MAX_MESSAGES:
        return "This conversation is very long. Wait for the admins to close it, then start a new one."
    db.session.add(TicketMessage(ticket_id=t.id, chat_id=ref.chat_id, bot_key=ref.bot_key, from_staff=False,
                                 author=name, text=text))
    t.unread, t.last_at, t.name = True, datetime.utcnow(), name
    db.session.commit()
    if first and ref.owner_id:
        retry_policy.notify_owner(ref.owner_id, "ticket", "New message for the admins",
                                  f"{name} wrote to the admins of {ref.title}. Answer it in Engagement → Tickets.",
                                  group_id=ref.chat_id, ref=f"ticket:{t.id}")
    return ("Sent. The admins of {title} will answer here." if first else "Added to your conversation with the admins of {title}.").format(title=ref.title)


def close_by_member(ref, ticket_id, user_id) -> str:
    from .models import db, Ticket
    n = (_scope(Ticket, ref).filter_by(id=ticket_id, user_id=user_id, status=OPEN)
         .update({"status": CLOSED, "closed_at": datetime.utcnow()}, synchronize_session=False))
    db.session.commit()
    return "Closed. Write to the admins again any time." if n else "This conversation is already closed."


# ── Dashboard ────────────────────────────────────────────────────────────────

def get_ticket(ref, ticket_id):
    from .models import Ticket
    t = _scope(Ticket, ref).filter_by(id=ticket_id).first()
    if t is None:
        raise TicketError("That ticket doesn't exist.", 404, "not_found")
    return t


def overview(ref) -> dict:
    from .models import Ticket
    q = _scope(Ticket, ref)
    open_ = q.filter_by(status=OPEN).order_by(Ticket.unread.desc(), Ticket.last_at.desc()).limit(MAX_OPEN).all()
    closed = q.filter_by(status=CLOSED).order_by(Ticket.closed_at.desc()).limit(50).all()
    from .appeals import link as _bot_link
    base = _bot_link(ref)
    return {"settings": config(ref.section(KEY)), "kill_switch": not enabled(),
            "link": base.replace("appeal_", "tk_", 1) if base else None,
            "open": [t.to_dict() for t in open_], "closed": [t.to_dict() for t in closed],
            "unread": sum(1 for t in open_ if t.unread)}


def thread(ref, t) -> dict:
    from .models import db, TicketMessage
    msgs = TicketMessage.query.filter_by(ticket_id=t.id).order_by(TicketMessage.id).limit(MAX_MESSAGES).all()
    if t.unread:
        t.unread = False
        db.session.commit()
    return {"ticket": t.to_dict(), "messages": [m.to_dict() for m in msgs]}


def _buttons(ticket_id):
    return {"inline_keyboard": [[{"text": "↩️ Reply", "callback_data": f"tk:r:{ticket_id}"},
                                 {"text": "✅ Close", "callback_data": f"tk:c:{ticket_id}"}]]}


def reply(ref, t, text, staff_name) -> dict:
    """Send an admin's answer to the member privately, then save it."""
    from .models import db, TicketMessage
    text = (text or "").strip()[:TEXT_MAX]
    if not text:
        raise TicketError("Write an answer.")
    if t.status != OPEN:
        raise TicketError("This ticket is closed. Reopen it to answer.", 409, "closed")
    if not enabled():
        raise TicketError("Tickets are paused for maintenance.", 503, "kill_switch")
    if TicketMessage.query.filter_by(ticket_id=t.id).count() >= MAX_MESSAGES:
        raise TicketError("This conversation is too long. Close it; the member can start a new one.", 409, "full")
    ok, res = group_ref.telegram_call(ref.token(), "sendMessage", chat_id=t.user_id,
                                      text=f"💬 Admins of {ref.title}:\n\n{text}", reply_markup=_buttons(t.id))
    if not ok:
        raise TicketError(f"The bot couldn't reach them: {retry_policy.friendly(res)}", 502, "telegram")
    db.session.add(TicketMessage(ticket_id=t.id, chat_id=ref.chat_id, bot_key=ref.bot_key, from_staff=True,
                                 author=staff_name, text=text))
    t.last_at, t.unread = datetime.utcnow(), False
    db.session.commit()
    return thread(ref, t)


def set_status(ref, t, status) -> dict:
    from .models import db, Ticket
    if status not in (OPEN, CLOSED):
        raise TicketError("Choose open or closed.")
    if status == OPEN and t.status == CLOSED:
        others = _scope(Ticket, ref).filter_by(user_id=t.user_id, status=OPEN).count()
        if others:
            raise TicketError("This member already has an open ticket.", 409, "open_exists")
    t.status = status
    t.closed_at = datetime.utcnow() if status == CLOSED else None
    db.session.commit()
    return t.to_dict()


def post_button(ref, body) -> None:
    """Post a 'Contact the admins' message in the group, with a link button to the private chat."""
    topic = body.get("topic_id")
    if topic not in (None, "") and not str(topic).lstrip("-").isdigit():
        raise TicketError("That topic isn't valid.")
    if not config(ref.section(KEY))["enabled"]:
        raise TicketError("Turn tickets on first.", 409, "off")
    url = overview(ref)["link"]
    if not url:
        raise TicketError("The bot's username couldn't be found. Try again in a minute.", 502, "telegram")
    params = {"message_thread_id": int(topic)} if topic not in (None, "") else {}
    ok, res = group_ref.telegram_call(
        ref.token(), "sendMessage", chat_id=ref.chat_id,
        text="Need the admins? Write to them privately; they answer through the bot.",
        reply_markup={"inline_keyboard": [[{"text": "✉️ Contact the admins", "url": url}]]}, **params)
    if not ok:
        raise TicketError(f"Telegram refused: {retry_policy.friendly(res)}", 502, "telegram")


# ── The private chat ─────────────────────────────────────────────────────────

def _flooding(user_id) -> bool:
    now = time.time()
    times = [t for t in _recent.get(user_id, []) if now - t < 60]
    times.append(now)
    _recent[user_id] = times[-MEMBER_PER_MINUTE - 1:]
    if len(_recent) > 50_000:
        _recent.clear()
    return len(times) > MEMBER_PER_MINUTE


def register(application, app, bot_key):
    """Add the ticket handlers to a bot. They run before other private handlers and step aside
    unless the person opened a ticket link or pressed Reply."""
    from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, CommandHandler, MessageHandler, filters
    from .appeals import _ref

    async def start(update, context):
        arg = (context.args or [""])[0]
        if not arg.startswith("tk_"):
            context.user_data.pop(WAITING, None)
            return
        chat_id = arg[3:]

        def look():
            with app.app_context():
                ref = _ref(chat_id, bot_key, context.bot.id)
                no = refusal(ref)
                return no, (None if no else (config(ref.section(KEY))["intro"] or DEFAULT_INTRO)), ref.title if ref else ""
        no, intro, title = await asyncio.to_thread(look)
        if not no:
            context.user_data[WAITING] = {"chat": chat_id, "until": time.time() + WRITE_SECONDS}
        await update.message.reply_text(no or f"Message the admins of {title}\n\n{intro}")
        raise ApplicationHandlerStop

    async def button(update, context):
        query = update.callback_query
        _, action, tid = query.data.split(":")
        user = query.from_user

        def work():
            from .models import Ticket
            with app.app_context():
                t = Ticket.query.filter_by(id=int(tid), user_id=user.id).first()
                if t is None:
                    return "This conversation doesn't exist any more.", None
                ref = _ref(t.chat_id, t.bot_key, context.bot.id)
                if action == "c":
                    return (close_by_member(ref, t.id, user.id) if ref else "This group isn't available."), None
                return (refusal(ref) if t.status == OPEN else "This conversation is closed. Use the link again to write."), t.chat_id
        text, chat_id = await asyncio.to_thread(work)
        await query.answer()
        if action == "r" and text is None:
            context.user_data[WAITING] = {"chat": chat_id, "until": time.time() + WRITE_SECONDS}
            text = "Write your answer in one message."
        await context.bot.send_message(chat_id=user.id, text=text)

    async def message(update, context):
        wait = context.user_data.get(WAITING)
        if not wait:
            return
        if time.time() > wait["until"]:
            context.user_data.pop(WAITING, None)
            return
        msg, user = update.message, update.effective_user
        if not msg.text:
            await msg.reply_text("Send your message as text.")
            raise ApplicationHandlerStop
        if _flooding(user.id):
            await msg.reply_text("Slow down a little, then send it again.")
            raise ApplicationHandlerStop
        context.user_data.pop(WAITING, None)

        def save():
            with app.app_context():
                ref = _ref(wait["chat"], bot_key, context.bot.id)
                return refusal(ref) or add_member_message(ref, user.id, _name(user), msg.text)
        await msg.reply_text(await asyncio.to_thread(save))
        raise ApplicationHandlerStop

    private = filters.ChatType.PRIVATE
    application.add_handler(CommandHandler("start", start, filters=private), group=-3)
    application.add_handler(CallbackQueryHandler(button, pattern=r"^tk:[rc]:\d+$"))
    application.add_handler(MessageHandler(private & ~filters.COMMAND, message), group=-3)
