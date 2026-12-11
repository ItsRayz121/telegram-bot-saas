"""Giveaways: a message with an Enter button, a timer, a fair draw and a reroll.
Works for official and custom bots (group_ref). The Discord board has its own copy of
the same rules (discord-board/backend/giveaways.py).

Winners are picked with the system's random source from everyone who entered; people who
have left the group are skipped. The result is saved before it is announced, so a restart
can never draw twice. run_due() is called by the scheduler loop about once a minute.

Kill switch: GIVEAWAYS_ENABLED=0 stops entries and draws. Giveaways that end meanwhile
are drawn when it's switched back on.
"""
import asyncio
import html
import logging
import os
import random
from datetime import datetime, timedelta

from . import group_ref, retry_policy

log = logging.getLogger(__name__)

LIMITS = {"free": 1, "pro": 10, "enterprise": 25}      # running at once, per group
ACTIVE, ENDED, CANCELLED = "active", "ended", "cancelled"
PRIZE_MAX, DETAILS_MAX, WINNERS_MAX = 200, 500, 20
MIN_MINUTES, MAX_MINUTES = 5, 60 * 24 * 60
MAX_TRIES = 5
NO_WINNER = "There's no winner: nobody entered, or everyone who did has left."
MAX_CHECKS = 200                # membership lookups per draw
REFRESH_PER_RUN = 20
_rng = random.SystemRandom()


class GiveawayError(Exception):
    def __init__(self, message, status=400, code="invalid"):
        super().__init__(message)
        self.message, self.status, self.code = message, status, code


def enabled():
    return os.environ.get("GIVEAWAYS_ENABLED", "1").strip().lower() not in ("0", "false", "off", "no")


def limit_for(owner_id):
    from .engagement import _is_paid
    from .models import db, User
    user = db.session.get(User, owner_id) if owner_id else None
    return LIMITS.get(user.subscription_tier, LIMITS["pro"]) if _is_paid(user) else LIMITS["free"]


def _rows(ref):
    from .models import Giveaway
    return Giveaway.query.filter_by(chat_id=ref.chat_id, bot_key=ref.bot_key)


def _entries(g):
    from .models import GiveawayEntry
    return GiveawayEntry.query.filter_by(giveaway_id=g.id)


def overview(ref):
    from .models import Giveaway
    rows = (_rows(ref).filter_by(status=ACTIVE).order_by(Giveaway.ends_at).all()
            + _rows(ref).filter(Giveaway.status != ACTIVE).order_by(Giveaway.id.desc()).limit(20).all())
    return {"giveaways": [{**g.to_dict(), "entries": _entries(g).count()} for g in rows],
            "limit": limit_for(ref.owner_id), "kill_switch": not enabled()}


def get(ref, giveaway_id):
    g = _rows(ref).filter_by(id=giveaway_id).first()
    if g is None:
        raise GiveawayError("That giveaway doesn't exist.", 404, "not_found")
    return g


def number(value, lo, hi, what):
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = None
    if n is None or not lo <= n <= hi:
        raise GiveawayError(f"{what} must be between {lo} and {hi}.")
    return n


# ── What the group sees ──────────────────────────────────────────────────────

def _ends(g, tz):
    from zoneinfo import ZoneInfo
    try:
        local = g.ends_at.replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo(tz))
    except Exception:  # noqa: BLE001 - an unknown timezone name
        local, tz = g.ends_at, "UTC"
    return f"{local:%d %B %Y, %H:%M} ({tz})"


def mention(winner):
    name = html.escape(winner["name"] or "Member")
    return name if name.startswith("@") else f'<a href="tg://user?id={winner["id"]}">{name}</a>'


def text(g, entries, tz="UTC"):
    lines = [f"🎁 <b>Giveaway: {html.escape(g.prize)}</b>"]
    if g.details:
        lines.append(html.escape(g.details))
    lines.append("")
    if g.status == ACTIVE:
        lines += [f"Winners: {g.winner_count}", f"Ends: {_ends(g, tz)}"]
        if g.min_level:
            lines.append(f"Open to members at level {g.min_level} or higher")
        lines.append(f"Entries: {entries}")
    elif g.status == CANCELLED:
        lines.append("This giveaway was cancelled.")
    else:
        names = ", ".join(mention(w) for w in g.winners or [])
        lines += [f"Ended. Entries: {entries}", f"Won by {names}" if names else "Nobody won."]
    return "\n".join(lines)


def _keyboard(g):
    return {"inline_keyboard": [[{"text": "Enter giveaway", "callback_data": f"gw:{g.id}"}]] if g.status == ACTIVE else []}


def _refresh(ref, g):
    """Bring the group's message up to date. Best effort: an admin may have deleted it."""
    from .models import db
    n = _entries(g).count()
    if g.message_id:
        ok, err = group_ref.telegram_call(
            ref.token(), "editMessageText", timeout=8, chat_id=g.chat_id, message_id=g.message_id,
            text=text(g, n, ref.timezone), parse_mode="HTML", reply_markup=_keyboard(g))
        if not ok:
            log.info("[giveaways] %s not refreshed: %s", g.id, err)
    g.shown_entries = n
    db.session.commit()


# ── Dashboard actions ────────────────────────────────────────────────────────

def create(ref, user_id, body):
    from .models import db, Giveaway
    prize = str(body.get("prize") or "").strip()[:PRIZE_MAX]
    if not prize:
        raise GiveawayError("Say what people can win.")
    topic = body.get("topic_id") or None
    if topic is not None and not str(topic).isdigit():
        raise GiveawayError("That topic isn't valid.")
    winners = number(body.get("winner_count", 1), 1, WINNERS_MAX, "Winners")
    minutes = number(body.get("minutes"), MIN_MINUTES, MAX_MINUTES, "The length in minutes")
    level = number(body.get("min_level") or 0, 0, 500, "The level")
    if not enabled():
        raise GiveawayError("Giveaways are paused for maintenance.", 503, "paused")
    cap = limit_for(ref.owner_id)
    if _rows(ref).filter_by(status=ACTIVE).count() >= cap:
        raise GiveawayError(f"Your plan allows {cap} running giveaway{'' if cap == 1 else 's'} in this group. "
                            "End one first or upgrade.", 403, "PLAN_LIMIT_REACHED")
    g = Giveaway(chat_id=ref.chat_id, bot_key=ref.bot_key, owner_user_id=ref.owner_id, created_by=user_id,
                 prize=prize, details=str(body.get("details") or "").strip()[:DETAILS_MAX] or None,
                 winner_count=winners, min_level=level, topic_id=int(topic) if topic else None, status=ACTIVE,
                 ends_at=datetime.utcnow() + timedelta(minutes=minutes))
    db.session.add(g)
    db.session.commit()                 # the button carries the id, so the row comes first
    params = {"message_thread_id": g.topic_id} if g.topic_id else {}
    ok, res = group_ref.telegram_call(ref.token(), "sendMessage", chat_id=g.chat_id, text=text(g, 0, ref.timezone),
                                      parse_mode="HTML", reply_markup=_keyboard(g), **params)
    if not ok:
        db.session.delete(g)
        db.session.commit()
        raise GiveawayError(retry_policy.friendly(res), 502, "telegram")
    g.message_id = res.get("message_id")
    ref.log("giveaway_started", f"Giveaway started: {prize}")
    db.session.commit()
    return g


def cancel(ref, g):
    from .models import db, Giveaway
    if not Giveaway.query.filter_by(id=g.id, status=ACTIVE).update({"status": CANCELLED}, synchronize_session=False):
        db.session.rollback()
        raise GiveawayError("That giveaway is already over.", 409, "over")
    ref.log("giveaway_cancelled", f"Giveaway cancelled: {g.prize}")
    db.session.commit()
    _refresh(ref, g)


def end_now(ref, g):
    if not enabled():
        raise GiveawayError("Giveaways are paused for maintenance.", 503, "paused")
    if not draw(ref, g):
        raise GiveawayError("That giveaway is already over.", 409, "over")


def reroll(ref, g, user_id):
    """Swap one winner for somebody new. A person who was swapped out is never picked again."""
    from .models import db
    if g.status != ENDED:
        raise GiveawayError("That giveaway hasn't ended.", 409, "not_over")
    winners = list(g.winners or [])
    spot = next((i for i, w in enumerate(winners) if str(w["id"]) == str(user_id)), None)
    if spot is None:
        raise GiveawayError("That person isn't a winner any more.", 409, "not_winner")
    gone = [str(i) for i in g.passed or []] + [str(w["id"]) for w in winners]
    new = _pick(ref, g, 1, skip=gone)
    if not new:
        raise GiveawayError("Nobody else entered, so there's no one left to pick.", 409, "nobody_left")
    g.passed = list(g.passed or []) + [str(user_id)]
    winners[spot] = new[0]
    g.winners = winners
    ref.log("giveaway_reroll", f"New winner for {g.prize}: {new[0]['name']}", new[0]["id"])
    db.session.commit()
    ok, err = _say(ref, g, f"New winner of <b>{html.escape(g.prize)}</b>: {mention(new[0])}. Congratulations!")
    _refresh(ref, g)
    return None if ok else retry_policy.friendly(err)


# ── Entering ─────────────────────────────────────────────────────────────────

def _level(g, user_id):
    from .models import Group, Member, OfficialMember
    if g.bot_key == "official":
        m = OfficialMember.query.filter_by(telegram_group_id=g.chat_id, telegram_user_id=str(user_id)).first()
    else:
        m = (Member.query.join(Group, Group.id == Member.group_id)
             .filter(Group.telegram_group_id == g.chat_id, Group.bot_id == int(g.bot_key.split(":")[1]),
                     Member.telegram_user_id == str(user_id)).first())
    return (m.level or 1) if m else 1


def enter(giveaway_id, chat_id, user_id, name):
    """Returns the text for the person who pressed the button. Needs an app context."""
    from sqlalchemy.exc import IntegrityError
    from .models import db, Giveaway, GiveawayEntry
    g = db.session.get(Giveaway, giveaway_id)
    if g is None or g.chat_id != str(chat_id):
        return "This giveaway doesn't exist any more."
    if not enabled():
        return "Giveaways are paused right now. Try again later."
    if g.status != ACTIVE or g.ends_at <= datetime.utcnow():
        return "This giveaway is over."
    if _entries(g).filter_by(user_id=user_id).first():
        return "You're already in. Good luck!"
    if g.min_level:
        level = _level(g, user_id)
        if level < g.min_level:
            return f"You need level {g.min_level} to enter. You're at level {level}."
    db.session.add(GiveawayEntry(giveaway_id=g.id, user_id=user_id, name=(name or "")[:120]))
    try:
        db.session.commit()
    except IntegrityError:              # pressed twice at once
        db.session.rollback()
    return f"You're in! Winners are picked on {g.ends_at:%d %B} at {g.ends_at:%H:%M} UTC."


def register(application, app):
    """Add the Enter button to a bot. Must be registered before its catch-all button handler."""
    from telegram.ext import CallbackQueryHandler

    async def press(update, context):
        query = update.callback_query
        user, chat = query.from_user, query.message.chat if query.message else None

        def work():
            with app.app_context():
                return enter(int(query.data[3:]), chat.id, user.id,
                             f"@{user.username}" if user.username else user.full_name)
        answer = await asyncio.to_thread(work) if chat else "Open the giveaway in its group."
        await query.answer(answer, show_alert=True)
    application.add_handler(CallbackQueryHandler(press, pattern=r"^gw:\d+$"))


# ── The draw ─────────────────────────────────────────────────────────────────

def _still_here(ref, user_id):
    ok, res = group_ref.telegram_call(ref.token(), "getChatMember", timeout=6, chat_id=ref.chat_id, user_id=user_id)
    if ok:
        return res.get("status") not in ("left", "kicked") and res.get("is_member") is not False
    return not any(m in str(res).lower() for m in ("user not found", "participant_id_invalid", "user_id_invalid"))


def _pick(ref, g, count, skip=()):
    from .models import GiveawayEntry
    skip = set(skip)
    pool = [(u, n) for u, n in _entries(g).with_entities(GiveawayEntry.user_id, GiveawayEntry.name) if str(u) not in skip]
    _rng.shuffle(pool)
    chosen = []
    for user_id, name in pool[:MAX_CHECKS]:
        if len(chosen) == count:
            break
        if _still_here(ref, user_id):
            chosen.append({"id": str(user_id), "name": name or "Member"})
    return chosen


def draw(ref, g):
    """Pick the winners and close the giveaway. False when someone else already did."""
    from .models import db, Giveaway
    winners = _pick(ref, g, g.winner_count)
    now = datetime.utcnow()
    won = (Giveaway.query.filter_by(id=g.id, status=ACTIVE)
           .update({"status": ENDED, "winners": winners, "ended_at": now, "announce_at": now}, synchronize_session=False))
    if not won:
        db.session.rollback()
        return False
    ref.log("giveaway_ended", f"Giveaway ended: {g.prize}. Winners: {', '.join(w['name'] for w in winners) or 'nobody'}")
    db.session.commit()
    _announce(ref, g, now)
    return True


def _say(ref, g, message):
    params = {"message_thread_id": g.topic_id} if g.topic_id else {}
    if g.message_id:
        params["reply_parameters"] = {"message_id": g.message_id, "allow_sending_without_reply": True}
    return group_ref.telegram_call(ref.token(), "sendMessage", chat_id=g.chat_id, text=message, parse_mode="HTML", **params)


def _announce(ref, g, now):
    """Post the result. Up to 5 tries, then the owner is told once; the winners are in the dashboard."""
    from .models import db
    names = ", ".join(mention(w) for w in g.winners or [])
    prize = html.escape(g.prize)
    g.announce_at = None                # cleared first: a crash here loses the post, never doubles it
    db.session.commit()
    ok, err = _say(ref, g, f"🎁 The giveaway for <b>{prize}</b> is over.\n"
                           + (f"Congratulations {names}!" if names else NO_WINNER))
    if not ok:
        g.announce_tries = (g.announce_tries or 0) + 1
        if g.announce_tries < MAX_TRIES and not retry_policy.is_permanent(err):
            g.announce_at = now + timedelta(minutes=(1, 5, 15, 60)[g.announce_tries - 1])
        db.session.commit()
        if g.announce_at is None:
            retry_policy.notify_owner(g.owner_user_id, "giveaway", "Giveaway winners weren't announced",
                                      f"The giveaway for {g.prize} in {ref.title} has ended, but the bot couldn't post the "
                                      f"result: {retry_policy.friendly(err)} You'll find the winners in the dashboard.",
                                      group_id=g.chat_id, ref=f"giveaway:{g.id}")
        return
    _refresh(ref, g)


def run_due(now=None):
    """Draw what has ended, retry announcements, and refresh the entry counts in the groups."""
    from sqlalchemy import func
    from .models import db, Giveaway, GiveawayEntry
    stats = {"drawn": 0, "announced": 0, "refreshed": 0}
    if not enabled():
        return stats
    now = now or datetime.utcnow()

    def each(rows, key, act):
        for giveaway_id in [g.id for g in rows]:
            try:
                g = db.session.get(Giveaway, giveaway_id)
                ref = group_ref.get(g.chat_id, g.bot_key)
                if ref is None:         # the bot was removed: nothing can be posted there
                    if g.status == ACTIVE and g.ends_at <= now:
                        g.status = CANCELLED
                    g.announce_at = None
                    db.session.commit()
                    continue
                if act(ref, g) is not False:
                    stats[key] += 1
            except Exception:  # noqa: BLE001
                db.session.rollback()
                log.exception("giveaway %s failed", giveaway_id)

    each(Giveaway.query.filter(Giveaway.status == ENDED, Giveaway.announce_at <= now).limit(20).all(),
         "announced", lambda ref, g: _announce(ref, g, now))
    each(Giveaway.query.filter(Giveaway.status == ACTIVE, Giveaway.ends_at <= now).order_by(Giveaway.ends_at).limit(20).all(),
         "drawn", draw)
    counts = (db.session.query(GiveawayEntry.giveaway_id, func.count()).join(Giveaway, Giveaway.id == GiveawayEntry.giveaway_id)
              .filter(Giveaway.status == ACTIVE).group_by(GiveawayEntry.giveaway_id).subquery())
    each(db.session.query(Giveaway).join(counts, counts.c[0] == Giveaway.id)
         .filter(counts.c[1] != Giveaway.shown_entries).limit(REFRESH_PER_RUN).all(), "refreshed", _refresh)
    return stats
