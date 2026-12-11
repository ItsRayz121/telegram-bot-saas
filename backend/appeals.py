"""Ban appeals for Telegram groups (official + custom bots).

With settings["appeals"]["enabled"] (off by default) a banned person can explain
themselves to the bot in private, and the group's admins accept or decline it in the
dashboard. Two ways in, both in the bot's private chat:
- after a permanent ban the bot messages the person with an "Appeal this ban" button.
  Telegram only allows that if they have used this bot before;
- the appeal link (t.me/<bot>?start=appeal_<chat id>), which the owner can share.

One open appeal per person and group; after a decline they wait `wait_days`.
Accepting lifts the ban, and the shared ban if there is one.

Kill switch: BAN_APPEALS_ENABLED=0.
"""
import asyncio
import logging
import os
import threading
import time
from collections import deque
from datetime import datetime, timedelta

from . import group_ref

log = logging.getLogger(__name__)

OPEN, ACCEPTED, DECLINED = "open", "accepted", "declined"
TEXT_MIN, TEXT_MAX = 10, 1000
MAX_OPEN = 200                # per group
WRITE_SECONDS = 1800          # how long the bot waits for the text
DM_PER_MINUTE = 10            # per bot
NOTICE_REPEAT = 600           # one ban can reach us twice (our action + Telegram's update)
WAITING = "ban_appeal"        # key in context.user_data
DEFAULT_QUESTION = "Why should the ban be lifted?"
_dms, _noticed = {}, {}


def enabled() -> bool:
    return os.environ.get("BAN_APPEALS_ENABLED", "1").strip().lower() not in ("0", "off", "false", "no")


def config(settings) -> dict:
    raw = (settings or {}).get("appeals")
    raw = raw if isinstance(raw, dict) else {}
    try:
        days = min(365, max(0, int(raw.get("wait_days", 30))))
    except (TypeError, ValueError):
        days = 30
    return {"enabled": bool(raw.get("enabled")), "dm_on_ban": raw.get("dm_on_ban", True) is not False,
            "question": str(raw.get("question") or "").strip()[:300] or DEFAULT_QUESTION, "wait_days": days}


def _last(ref, user_id):
    from .models import BanAppeal
    return (BanAppeal.query.filter_by(chat_id=ref.chat_id, bot_key=ref.bot_key, user_id=user_id)
            .order_by(BanAppeal.id.desc()).first())


def refusal(ref, user_id, banned) -> str | None:
    """Why this person can't appeal now, as the text to send them. None = go ahead."""
    if not ref or not enabled() or not config(ref.settings)["enabled"]:
        return "This group doesn't take ban appeals."
    last = _last(ref, user_id)
    if last and last.status == OPEN:
        return f"Your appeal to {ref.title} was sent. Its admins will look at it, and I'll tell you what they decide."
    if not banned:
        return f"You aren't banned from {ref.title}."
    if last and last.status == DECLINED:
        until = (last.decided_at or last.created_at) + timedelta(days=config(ref.settings)["wait_days"])
        if until > datetime.utcnow():
            return f"Your last appeal to {ref.title} was declined. You can send another one after {until:%d %B %Y}."
    return None


def submit(ref, user_id, name, text) -> bool:
    from .models import db, BanAppeal
    from .retry_policy import notify_owner
    if BanAppeal.query.filter_by(chat_id=ref.chat_id, bot_key=ref.bot_key, status=OPEN).count() >= MAX_OPEN:
        return False
    db.session.add(BanAppeal(chat_id=ref.chat_id, bot_key=ref.bot_key, user_id=user_id, name=(name or "")[:255],
                             text=text[:TEXT_MAX], status=OPEN))
    ref.log("appeal_received", f"{name} appealed their ban", user_id)
    db.session.commit()
    page = (f"/groups/{ref.chat_id}" if ref.bot_key == "official"
            else f"/bot/{ref.bot_key.split(':')[1]}/group/{ref.row.id}")
    notify_owner(ref.owner_id, "ban_appeal", f"Ban appeal in {ref.title}", f"{name}: {text[:200]}",
                 url=f"{page}?tab=moderation&sub=Reports", group_id=ref.chat_id)
    return True


def decide(ref, appeal_id, accept, by, reply="") -> str | None:
    """Accept (unban) or decline, and tell the person. Returns an error text, or None when done."""
    from . import shared_bans
    from .models import db, BanAppeal
    reply = (reply or "").strip()[:300]
    row = BanAppeal.query.filter_by(id=appeal_id, chat_id=ref.chat_id, bot_key=ref.bot_key).first()
    if not row:
        return "Appeal not found."
    claimed = (BanAppeal.query.filter_by(id=row.id, status=OPEN)
               .update({"status": ACCEPTED if accept else DECLINED, "reply": reply or None,
                        "decided_at": datetime.utcnow(), "decided_by": by}, synchronize_session=False))
    if not claimed:
        db.session.rollback()
        return "Someone already answered this appeal."
    token, user_id, name = ref.token(), row.user_id, row.name
    if accept:
        ok, err = group_ref.telegram_call(token, "unbanChatMember", chat_id=ref.chat_id, user_id=user_id,
                                          only_if_banned=True)
        if not ok:
            db.session.rollback()
            return f"Telegram refused to lift the ban: {err}"
    ref.log("appeal_accepted" if accept else "appeal_declined",
            f"{name}'s ban appeal was {'accepted, ban lifted' if accept else 'declined'}", user_id, reply)
    db.session.commit()
    if accept:
        shared_bans.on_unban(ref.bot_key, ref.chat_id, user_id)
    note = f"\n\nThe admins wrote: {reply}" if reply else ""
    group_ref.telegram_call(token, "sendMessage", timeout=8, chat_id=user_id, text=(
        f"Good news: {ref.title} accepted your appeal. You can join again.{note}" if accept
        else f"{ref.title} declined your ban appeal.{note}"))
    return None


def on_ban(bot_key, chat_id, user_id, reason=""):
    """Offer the appeal in private after a permanent ban. Needs an app context. Never raises."""
    if not enabled():
        return
    try:
        ref = group_ref.get(chat_id, bot_key)
        cfg = config(ref.settings) if ref else None
        if not cfg or not cfg["enabled"] or not cfg["dm_on_ban"]:
            return
        now, key = time.monotonic(), (bot_key, str(chat_id), str(user_id))
        for k in [k for k, t in _noticed.items() if now - t > NOTICE_REPEAT]:
            _noticed.pop(k, None)
        sent = _dms.setdefault(bot_key, deque())
        while sent and now - sent[0] > 60:
            sent.popleft()
        if key in _noticed or len(sent) >= DM_PER_MINUTE:
            return
        _noticed[key] = now
        sent.append(now)
        token = ref.token()
        text = f"You were banned from {ref.title}." + (f"\nReason: {reason[:300]}" if reason else "")
        markup = {"inline_keyboard": [[{"text": "Appeal this ban", "callback_data": f"ap:{ref.chat_id}"}]]}
        threading.Thread(target=group_ref.telegram_call, args=(token, "sendMessage"), daemon=True,
                         kwargs={"timeout": 8, "chat_id": user_id, "text": text, "reply_markup": markup}).start()
    except Exception as exc:  # noqa: BLE001 - the ban itself must never depend on this
        log.warning("[appeals] ban notice failed in %s: %s", chat_id, exc)


# ── The private chat ─────────────────────────────────────────────────────────

def _ref(chat_id, bot_key, bot_id):
    """The group as this bot knows it. An official-page group can be run by a linked
    custom bot, whose own key doesn't find it: match that one by its token."""
    ref = group_ref.get(chat_id, bot_key)
    if ref is None and bot_key != "official":
        other = group_ref.get(chat_id, "official")
        if other and str(other.token() or "").split(":")[0] == str(bot_id):
            ref = other
    return ref


async def _begin(app, bot, bot_key, user, chat_id, context, say):
    """Ask for the text, or say why not."""
    with app.app_context():
        ref = _ref(chat_id, bot_key, bot.id)
        on = bool(ref and enabled() and config(ref.settings)["enabled"])
    banned = False
    if on:
        try:
            member = await bot.get_chat_member(chat_id=chat_id, user_id=user.id)
            banned = member.status in ("kicked", "banned")
        except Exception as exc:  # noqa: BLE001
            log.info("[appeals] ban lookup failed in %s: %s", chat_id, exc)
            await say("Telegram didn't answer. Try again in a minute.")
            return
    with app.app_context():
        ref = _ref(chat_id, bot_key, bot.id)
        no = refusal(ref, user.id, banned)
        text = no or (f"Appeal your ban from {ref.title}\n\n{config(ref.settings)['question']}\n\n"
                      "Answer in one message. The group's admins will read it.")
    if not no:
        context.user_data[WAITING] = {"chat": str(chat_id), "until": time.time() + WRITE_SECONDS}
    await say(text)


def register(application, app, bot_key):
    """Add the appeal handlers to a bot. They run before every other private handler and
    step aside unless the person is in an appeal."""
    from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, CommandHandler, MessageHandler, filters

    async def start(update, context):
        arg = (context.args or [""])[0]
        if not arg.startswith("appeal_"):
            context.user_data.pop(WAITING, None)
            return
        await _begin(app, context.bot, bot_key, update.effective_user, arg[7:], context, update.message.reply_text)
        raise ApplicationHandlerStop

    async def button(update, context):
        query = update.callback_query
        await query.answer()

        async def say(text):
            await context.bot.send_message(chat_id=query.from_user.id, text=text)
        await _begin(app, context.bot, bot_key, query.from_user, query.data[3:], context, say)

    async def text(update, context):
        wait = context.user_data.get(WAITING)
        if not wait:
            return
        if time.time() > wait["until"]:
            context.user_data.pop(WAITING, None)
            return
        message, user = update.message, update.effective_user
        body = (message.text or "").strip()
        if len(body) < TEXT_MIN:
            await message.reply_text("Write a little more, in one message.")
            raise ApplicationHandlerStop
        context.user_data.pop(WAITING, None)
        name = f"@{user.username}" if user.username else (user.full_name or str(user.id))

        def save():
            with app.app_context():
                ref = _ref(wait["chat"], bot_key, context.bot.id)
                return refusal(ref, user.id, True) or (
                    None if submit(ref, user.id, name, body)
                    else "This group has too many open appeals right now. Try again later.")
        problem = await asyncio.to_thread(save)
        await message.reply_text(problem or "Your appeal was sent. I'll tell you here what the admins decide.")
        raise ApplicationHandlerStop

    private = filters.ChatType.PRIVATE
    application.add_handler(CommandHandler("start", start, filters=private), group=-2)
    application.add_handler(CallbackQueryHandler(button, pattern=r"^ap:-?\d+$"))
    application.add_handler(MessageHandler(private & filters.TEXT & ~filters.COMMAND, text), group=-2)


def overview(ref) -> dict:
    from .models import BanAppeal
    q = BanAppeal.query.filter_by(chat_id=ref.chat_id, bot_key=ref.bot_key)
    waiting = q.filter_by(status=OPEN).order_by(BanAppeal.id).limit(100).all()
    decided = q.filter(BanAppeal.status != OPEN).order_by(BanAppeal.decided_at.desc()).limit(20).all()
    return {"open": [a.to_dict() for a in waiting], "decided": [a.to_dict() for a in decided],
            "link": link(ref), "kill_switch": not enabled()}


def link(ref) -> str | None:
    name = None
    if ref.bot_key == "official" and (ref.row.linked_via_bot_type or "official") != "custom":
        from .config import Config
        name = getattr(Config, "TELEGRAM_BOT_USERNAME", None)
    elif ref.bot_key != "official":
        from .models import Bot
        name = Bot.query.get(int(ref.bot_key.split(":")[1])).bot_username
    if not name:
        ok, me = group_ref.telegram_call(ref.token(), "getMe", timeout=6)
        name = me.get("username") if ok else None
    name = (name or "").strip().lstrip("@").split("/")[-1]
    return f"https://t.me/{name}?start=appeal_{ref.chat_id}" if name else None
