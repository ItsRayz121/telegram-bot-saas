"""Join-request screening (Telegram): a group that approves its members gets a doorman.

With settings["join_requests"]["enabled"] (off by default) the bot answers each request:
it sends the person a private challenge, approves them when they pass, and declines or
leaves the request for an admin when they fail or run out of time. People on the owner's
shared ban list are declined straight away. Nobody who hasn't passed is ever in the group.

Works on the official bot and custom bots. Telegram only sends join requests when the group
has "Approve new members" on (or the invite link asks for approval) and the bot is an admin
with "Invite users via link".

Kill switch: JOIN_REQUESTS_ENABLED=0 (requests wait for an admin, as without the bot).
"""
import asyncio
import logging
import os
import random
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta
from types import SimpleNamespace

from . import group_ref

log = logging.getLogger(__name__)

DEFAULT_TEXT = "Hi {name}! Answer below and you'll be let into {group}."
MAX_TRIES = 2                 # wrong answers before we stop asking
SWEEP_ATTEMPTS = 3            # tries to decline an expired request
DM_PER_MINUTE = 30            # per group; a flood beyond this waits for an admin
OPEN, APPROVED, DECLINED, LEFT = "open", "approved", "declined", "left_for_admin"
_sent = defaultdict(deque)


def enabled() -> bool:
    return os.environ.get("JOIN_REQUESTS_ENABLED", "1").strip().lower() not in ("0", "off", "false", "no")


def config(settings) -> dict:
    raw = (settings or {}).get("join_requests")
    raw = raw if isinstance(raw, dict) else {}
    try:
        minutes = int(raw.get("timeout_minutes", 5))
    except (TypeError, ValueError):
        minutes = 5
    return {
        "enabled": bool(raw.get("enabled")),
        "method": raw.get("method") if raw.get("method") in ("button", "math", "none") else "button",
        "on_fail": raw.get("on_fail") if raw.get("on_fail") in ("decline", "leave") else "decline",
        # Telegram lets a bot message someone who never started it for 5 minutes only,
        # but an answer is accepted for as long as the request is open.
        "timeout_minutes": max(1, min(1440, minutes)),
        "message": str(raw.get("message") or DEFAULT_TEXT)[:1000],
        "require_username": bool(raw.get("require_username")),
    }


def challenge(method):
    """(question line, right answer, [choices]). The button is a one-choice challenge."""
    if method != "math":
        return "", "ok", ["ok"]
    a, b = random.randint(2, 12), random.randint(2, 12)
    right = a + b
    wrong = random.sample([n for n in range(max(1, right - 6), right + 7) if n != right], 3)
    choices = [str(n) for n in [right, *wrong]]
    random.shuffle(choices)
    return f"{a} + {b} = ?", str(right), choices


def _render(text, name, group):
    return text.replace("{name}", name or "there").replace("{group}", group or "the group")


def _room_for_dm(chat_id) -> bool:
    now, q = time.time(), _sent[str(chat_id)]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= DM_PER_MINUTE:
        return False
    q.append(now)
    return True


def refuse_reason(ref, user, cfg):
    """Why this person can't come in, before asking them anything. None = fine."""
    from . import shared_bans
    if shared_bans.enabled() and shared_bans.is_on(ref) and shared_bans.find(ref.owner_id, user.id):
        return "on your shared ban list"
    if cfg["require_username"] and not user.username:
        return "no username"
    return None


def _label(user):
    return f"@{user.username}" if user.username else (user.first_name or str(user.id))


def _store(chat_id, bot_key, user, answer, minutes):
    from .models import db, JoinRequest
    row = JoinRequest.query.filter_by(chat_id=str(chat_id), bot_key=bot_key, user_id=user.id).first()
    if not row:
        row = JoinRequest(chat_id=str(chat_id), bot_key=bot_key, user_id=user.id)
        db.session.add(row)
    row.name = _label(user)[:255]
    row.status, row.answer, row.tries, row.attempts = OPEN, answer, 0, 0
    row.created_at = datetime.utcnow()
    row.expires_at = datetime.utcnow() + timedelta(minutes=minutes)
    db.session.commit()
    return row.id


def _finish(row_id, status, event, message, reason=""):
    from .models import db, JoinRequest
    row = db.session.get(JoinRequest, row_id)
    if not row:
        return
    row.status, row.decided_at = status, datetime.utcnow()
    ref = group_ref.get(row.chat_id, row.bot_key)
    if ref:
        ref.log(event, message, row.user_id, reason)
    db.session.commit()


async def on_request(app, bot, bot_key, request) -> None:
    """A chat_join_request update. Never raises."""
    if app is None or not enabled():
        return
    chat_id, user = request.chat.id, request.from_user
    try:
        with app.app_context():
            ref = group_ref.get(chat_id, bot_key)
            cfg = config(ref.settings) if ref else None
            if not cfg or not cfg["enabled"]:
                return
            settings, title, refuse = ref.settings, ref.title, refuse_reason(ref, user, cfg)
            from .bot_features.raid_guard import is_locked_down
            raid = is_locked_down(chat_id, ref.settings)
            question, answer, choices = challenge(cfg["method"])
            row_id = _store(chat_id, bot_key, user, answer, cfg["timeout_minutes"])

        from . import cas
        if not refuse and cas.is_on(settings) and await asyncio.to_thread(cas.is_listed, user.id):
            refuse = "known spammer on CAS"
        if refuse:
            if refuse == "no username":
                await _tell(bot, request.user_chat_id, f"{title} only accepts people with a Telegram username. "
                                                       "Set one in Telegram's settings, then ask to join again.")
            await bot.decline_chat_join_request(chat_id=chat_id, user_id=user.id)
            with app.app_context():
                _finish(row_id, DECLINED, "join_request_declined", f"{_label(user)} not let in: {refuse}", refuse)
            return
        if raid:
            with app.app_context():
                _finish(row_id, LEFT, "join_request_waiting",
                        f"{_label(user)} asked to join during a raid lockdown. Decide in Telegram.")
            return
        if cfg["method"] == "none":
            await _approve(app, bot, row_id, chat_id, user.id, _label(user))
            return

        from telegram import InlineKeyboardButton, InlineKeyboardMarkup
        if cfg["method"] == "math":
            rows = [[InlineKeyboardButton(c, callback_data=f"jr:{row_id}:{c}") for c in choices]]
        else:
            rows = [[InlineKeyboardButton("I'm human, let me in", callback_data=f"jr:{row_id}:ok")]]
        text = _render(cfg["message"], user.first_name, title) + (f"\n\n{question}" if question else "")
        sent = _room_for_dm(chat_id) and await _tell(bot, request.user_chat_id, text, InlineKeyboardMarkup(rows))
        if not sent:
            with app.app_context():
                _finish(row_id, LEFT, "join_request_waiting",
                        f"{_label(user)} wants to join; the bot couldn't message them. Decide in Telegram.")
    except Exception as exc:  # noqa: BLE001 - the request simply waits for an admin
        log.warning("[join_requests] request in %s not handled: %s", chat_id, exc)


async def _tell(bot, chat_id, text, markup=None) -> bool:
    try:
        await bot.send_message(chat_id=chat_id, text=text, reply_markup=markup)
        return True
    except Exception as exc:  # noqa: BLE001
        log.info("[join_requests] DM failed: %s", exc)
        return False


async def _approve(app, bot, row_id, chat_id, user_id, name):
    # Mark first: the join update can arrive before this call returns, and
    # passed_screening() must already say yes.
    with app.app_context():
        _finish(row_id, APPROVED, "join_request_approved", f"{name} passed the check and was let in")
    try:
        await bot.approve_chat_join_request(chat_id=chat_id, user_id=user_id)
    except Exception:
        with app.app_context():
            from .models import db, JoinRequest
            row = db.session.get(JoinRequest, row_id)
            row.status = LEFT
            db.session.commit()
        raise


async def on_answer(app, bot, query) -> None:
    """A press on a jr:<row>:<answer> button, in the person's private chat."""
    try:
        _, row_id, given = (query.data or "").split(":", 2)
        row_id = int(row_id)
    except ValueError:
        await query.answer()
        return
    with app.app_context():
        from .models import db, JoinRequest
        row = db.session.get(JoinRequest, row_id)
        mine = row is not None and row.user_id == query.from_user.id
        live = mine and row.status == OPEN and row.expires_at > datetime.utcnow()
        if not live:
            state = None
        else:
            right = given == row.answer
            if not right:
                row.tries += 1
                db.session.commit()
            ref = group_ref.get(row.chat_id, row.bot_key)
            cfg = config(ref.settings if ref else {})
            state = SimpleNamespace(chat_id=row.chat_id, user_id=row.user_id, name=row.name, right=right,
                                    out=row.tries >= MAX_TRIES, title=ref.title if ref else "the group",
                                    on_fail=cfg["on_fail"])
    if state is None:
        await query.answer("This check has ended. Ask to join again." if mine else "")
        return
    if state.right:
        await query.answer()
        try:
            await _approve(app, bot, row_id, state.chat_id, state.user_id, state.name)
            await _edit(query, f"You're in. Welcome to {state.title}!")
        except Exception as exc:  # noqa: BLE001
            log.warning("[join_requests] approve failed in %s: %s", state.chat_id, exc)
            await _edit(query, f"You passed. An admin of {state.title} will let you in.")
        return
    if not state.out:
        await query.answer("Not quite. One more try.", show_alert=True)
        return
    await query.answer()
    if state.on_fail == "decline":
        try:
            await bot.decline_chat_join_request(chat_id=state.chat_id, user_id=state.user_id)
        except Exception as exc:  # noqa: BLE001
            log.info("[join_requests] decline failed in %s: %s", state.chat_id, exc)
        await _edit(query, f"That wasn't right, so your request to join {state.title} was declined.")
    else:
        await _edit(query, f"That wasn't right. An admin of {state.title} will look at your request.")
    with app.app_context():
        done = DECLINED if state.on_fail == "decline" else LEFT
        _finish(row_id, done, "join_request_declined" if done == DECLINED else "join_request_waiting",
                f"{state.name} failed the check", "wrong answers")


async def _edit(query, text):
    try:
        await query.edit_message_text(text)
    except Exception:  # noqa: BLE001
        pass


def passed_screening(app, bot_key, chat_id, user_id) -> bool:
    """Did this person just pass the check? Then don't ask them to verify again."""
    if app is None or not enabled():
        return False
    try:
        with app.app_context():
            from .models import JoinRequest
            row = JoinRequest.query.filter_by(chat_id=str(chat_id), bot_key=bot_key, user_id=user_id,
                                              status=APPROVED).first()
            return bool(row and row.decided_at and row.decided_at > datetime.utcnow() - timedelta(minutes=10))
    except Exception as exc:  # noqa: BLE001
        log.debug("[join_requests] passed_screening: %s", exc)
        return False


def sweep(now=None) -> dict:
    """Close requests whose time ran out. At most SWEEP_ATTEMPTS Telegram tries each,
    then the request is left for an admin. Needs an app context."""
    from .models import db, JoinRequest
    now = now or datetime.utcnow()
    done = {"declined": 0, "left": 0}
    if not enabled():
        return done
    for row in (JoinRequest.query.filter(JoinRequest.status == OPEN, JoinRequest.expires_at <= now)
                .order_by(JoinRequest.expires_at).limit(40).all()):
        ref = group_ref.get(row.chat_id, row.bot_key)
        if ref and config(ref.settings)["on_fail"] == "decline":
            ok, err = group_ref.telegram_call(ref.token(), "declineChatJoinRequest", timeout=8,
                                              chat_id=row.chat_id, user_id=row.user_id)
            # Already handled by an admin, or withdrawn: nothing left to decline.
            gone = not ok and any(m in str(err) for m in ("HIDE_REQUESTER_MISSING", "USER_ALREADY_PARTICIPANT"))
            if ok:
                _finish(row.id, DECLINED, "join_request_declined", f"{row.name} didn't answer in time", "no answer")
                done["declined"] += 1
                continue
            row.attempts += 1
            if not gone and row.attempts < SWEEP_ATTEMPTS:
                row.expires_at = now + timedelta(minutes=row.attempts * 2)
                db.session.commit()
                continue
        row.status, row.decided_at = LEFT, now
        done["left"] += 1
        db.session.commit()
    return done


def status(ref) -> dict:
    """What the dashboard shows: is Telegram set up for this, and what happened lately."""
    from sqlalchemy import func
    from .models import db, JoinRequest
    since = datetime.utcnow() - timedelta(days=7)
    counts = dict(db.session.query(JoinRequest.status, func.count()).filter(
        JoinRequest.chat_id == ref.chat_id, JoinRequest.bot_key == ref.bot_key,
        JoinRequest.created_at > since).group_by(JoinRequest.status).all())
    out = {"kill_switch": not enabled(), "approved": counts.get(APPROVED, 0), "declined": counts.get(DECLINED, 0),
           "waiting": counts.get(LEFT, 0), "open": counts.get(OPEN, 0), "approval_on": None, "can_invite": None}
    token = ref.token()
    ok, chat = group_ref.telegram_call(token, "getChat", timeout=6, chat_id=ref.chat_id)
    if ok:
        out["approval_on"] = bool(chat.get("join_by_request"))
        ok, me = group_ref.telegram_call(token, "getMe", timeout=6)
        if ok:
            ok, member = group_ref.telegram_call(token, "getChatMember", timeout=6, chat_id=ref.chat_id, user_id=me["id"])
            if ok:
                out["can_invite"] = member.get("status") == "creator" or bool(member.get("can_invite_users"))
    return out
