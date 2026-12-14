"""Telegizer-wide spam list: people banned for spam by several unrelated owners.

How someone gets on it, and what it does:
  * A permanent ban whose reason reads as spam (AutoMod spam rules, or an admin's
    "/ban spam ...") is one owner's signal. So is a report from the dashboard.
    An owner counts once, however many groups they run.
  * Signals from SUSPECT_OWNERS separate owners within WINDOW_DAYS make the person
    "suspected". One report alone makes them "reported" (in the review queue only).
  * Suspected and reported people are only shown: in the dashboard of groups they are
    in, and as a note in the activity log when they join. Nothing is done to them.
  * Only a platform admin makes someone "confirmed" or "cleared". Groups whose owner
    switched on auto-ban then remove a confirmed spammer: now if the bot knows them as
    a member, else when they join. Clearing unbans them wherever the list banned them,
    and only signals after the review count from then on.
  * An owner can say "not a spammer": that group then never auto-bans the person, and
    the admin sees it as a dispute.

Groups take part unless the owner switches it off (settings["spam_list"]["enabled"]);
auto-ban is off unless switched on. A group that doesn't take part neither sends nor
receives anything.

Kill switch: SPAM_LIST_ENABLED=0 (nothing recorded, joins not checked, nothing banned).
"""
import logging
import os
import re
import threading
import time
from collections import deque
from datetime import datetime, timedelta

from . import group_ref

log = logging.getLogger(__name__)

WINDOW_DAYS = 30
PAUSE_SECONDS = 0.1
MAX_SWEEP_GROUPS = 200
GROUP_BURST, GROUP_BURST_MINUTES = 10, 10   # list-made bans per group
COUNTING = ("automod", "admin", "report")
FLAGGED = ("suspected", "confirmed")

_SPAM = re.compile(
    r"\b(spam\w*|scam\w*|phish\w*|promo\w*|advert\w*|ads?|links?|urls?|invite|crypto|airdrop|"
    r"nsfw|porn\w*|flood\w*|forward\w*|bot mentions|inline button\w*|hidden url\w*|smart ai|raid\w*|fraud\w*)\b",
    re.I)
_recent = {}  # chat -> deque of list-made ban times
_recent_lock = threading.Lock()


def enabled() -> bool:
    return os.environ.get("SPAM_LIST_ENABLED", "1").strip().lower() not in ("0", "off", "false", "no")


def suspect_owners() -> int:
    try:
        return max(2, int(os.environ.get("SPAM_LIST_MIN_OWNERS", "3")))
    except ValueError:
        return 3


def taking_part(ref) -> bool:
    return bool(ref and ref.owner_id) and ref.section("spam_list").get("enabled", True) is not False


def auto_ban_on(ref) -> bool:
    return taking_part(ref) and ref.section("spam_list").get("auto_ban") is True


def spam_kind(reason):
    """"automod" or "admin" when a ban reason reads as spam, else None."""
    text = (reason or "").strip()
    if not text or not _SPAM.search(text):
        return None
    return "automod" if text.lower().startswith("automod") else "admin"


def find(user_id):
    from .models import SpamListEntry
    return SpamListEntry.query.filter_by(telegram_user_id=str(user_id)).first()


def _rollback():
    from .models import db
    try:
        db.session.rollback()
    except Exception:  # noqa: BLE001
        pass


# ── Signals from owners ──────────────────────────────────────────────────────

def _put_signal(ref, user_id, kind, reason):
    """Set this owner's one signal on this person. Commits."""
    from sqlalchemy.exc import IntegrityError
    from .models import db, SpamSignal
    for _ in (1, 2):
        row = SpamSignal.query.filter_by(telegram_user_id=str(user_id), owner_user_id=ref.owner_id).first()
        if not row:
            row = SpamSignal(telegram_user_id=str(user_id), owner_user_id=ref.owner_id)
            db.session.add(row)
        row.kind, row.reason = kind, (reason or "")[:300]
        row.chat_id, row.bot_key, row.created_at = ref.chat_id, ref.bot_key, datetime.utcnow()
        try:
            db.session.commit()
            return row
        except IntegrityError:  # the same owner's other group, at the same moment
            db.session.rollback()
    return None


def record_ban(bot_key, chat_id, user_id, name="", reason=""):
    """Call after a permanent ban. Counts it when the reason reads as spam. Never raises."""
    kind = spam_kind(reason)
    if not kind or not enabled():
        return None
    try:
        ref = group_ref.get(chat_id, bot_key)
        if not taking_part(ref):
            return None
        if _put_signal(ref, user_id, kind, reason):
            return evaluate(user_id, name)
    except Exception as exc:  # noqa: BLE001 - must never break the ban itself
        log.warning("[spam_list] could not record a ban from %s: %s", chat_id, exc)
        _rollback()
    return None


def withdraw(bot_key, chat_id, user_id):
    """Call after an unban: the owner no longer stands behind their spam ban. Never raises."""
    if not enabled():
        return
    try:
        from .models import db, SpamSignal
        ref = group_ref.get(chat_id, bot_key)
        if not ref or not ref.owner_id:
            return
        row = SpamSignal.query.filter_by(telegram_user_id=str(user_id), owner_user_id=ref.owner_id).first()
        if row and row.kind in ("automod", "admin"):
            db.session.delete(row)
            db.session.commit()
            evaluate(user_id)
    except Exception as exc:  # noqa: BLE001
        log.warning("[spam_list] could not withdraw a signal from %s: %s", chat_id, exc)
        _rollback()


def report(ref, user_id, name="", note=""):
    """An owner reports someone from the dashboard. Returns the entry."""
    _put_signal(ref, user_id, "report", note or "Reported from the dashboard")
    return evaluate(user_id, name)


def vouch(ref, user_id, note=""):
    """An owner says this person is not a spammer. Replaces their own signal."""
    _put_signal(ref, user_id, "vouch", note or "Not a spammer")
    return evaluate(user_id)


def _signals(entry_or_none, user_id):
    from .models import SpamSignal
    since = datetime.utcnow() - timedelta(days=WINDOW_DAYS)
    q = SpamSignal.query.filter(SpamSignal.telegram_user_id == str(user_id),
                                SpamSignal.kind.in_(COUNTING), SpamSignal.created_at >= since)
    if entry_or_none is not None and entry_or_none.reviewed_at and entry_or_none.status != "confirmed":
        # After a clear, only what came since. >= not >: a report filed in the same clock tick as
        # the review is new (Windows clocks often return the same time for calls ms apart).
        q = q.filter(SpamSignal.created_at >= entry_or_none.reviewed_at)
    return q.all()


def evaluate(user_id, name=""):
    """Work out the person's status from the signals. Returns the entry or None. Commits."""
    from sqlalchemy.exc import IntegrityError
    from .models import db, SpamListEntry
    entry = find(user_id)
    signals = _signals(entry, user_id)
    if len(signals) >= suspect_owners():
        status = "suspected"
    elif any(s.kind == "report" for s in signals):
        status = "reported"
    else:
        status = None  # below the bar with nothing to review
    if entry is None:
        if status is None:
            return None
        entry = SpamListEntry(telegram_user_id=str(user_id), status=status)
        db.session.add(entry)
    if name:
        entry.display_name = name[:255]
    entry.owner_count = len(signals)
    if signals:
        entry.last_signal_at = max(s.created_at for s in signals)
    if entry.status != "confirmed":
        if status:
            entry.status = status
        elif entry.reviewed_at:
            # Reviewed once: keep the row, so its review time keeps older signals from counting again.
            entry.status = "cleared"
        else:
            db.session.delete(entry)
            db.session.commit()
            return None
    try:
        db.session.commit()
    except IntegrityError:  # created by another worker at the same moment
        db.session.rollback()
        return evaluate(user_id, name)
    return entry


# ── Admin decisions ──────────────────────────────────────────────────────────

def confirm(entry, admin_id, note="", run=None):
    from .models import db
    entry.status, entry.reviewed_by, entry.reviewed_at = "confirmed", admin_id, datetime.utcnow()
    entry.review_note = (note or "")[:500]
    db.session.commit()
    if enabled():
        (run or _background)(_ban_known_members, entry.id)
    return entry


def clear(entry, admin_id, note="", run=None):
    from .models import db
    entry.status, entry.reviewed_by, entry.reviewed_at = "cleared", admin_id, datetime.utcnow()
    entry.review_note = (note or "")[:500]
    entry.owner_count = 0
    db.session.commit()
    (run or _background)(_unban_applied, entry.id)
    return entry


def add_confirmed(user_id, name, admin_id, note="", run=None):
    from .models import db, SpamListEntry
    entry = find(user_id)
    if not entry:
        entry = SpamListEntry(telegram_user_id=str(user_id), status="confirmed", owner_count=0)
        db.session.add(entry)
    if name:
        entry.display_name = name[:255]
    return confirm(entry, admin_id, note or "Added by a Telegizer admin", run=run)


def evidence(entry):
    """Every owner's signal on this person, for the admin review. Platform admins only."""
    from .models import SpamSignal, User
    rows = SpamSignal.query.filter_by(telegram_user_id=entry.telegram_user_id) \
        .order_by(SpamSignal.created_at.desc()).limit(100).all()
    counting = {s.id for s in _signals(entry, entry.telegram_user_id)}
    owners = {u.id: u for u in User.query.filter(User.id.in_({r.owner_user_id for r in rows})).all()} if rows else {}
    out = []
    for r in rows:
        ref = group_ref.get(r.chat_id, r.bot_key) if r.chat_id and r.bot_key else None
        owner = owners.get(r.owner_user_id)
        out.append({"kind": r.kind, "reason": r.reason or "", "created_at": r.created_at.isoformat(),
                    "counts": r.id in counting, "group": ref.title if ref else "",
                    "owner_id": r.owner_user_id, "owner": (owner.email if owner else "")})
    return out


# ── In groups ────────────────────────────────────────────────────────────────

def _member_ids(ref):
    from .models import db, Member, OfficialMember
    if ref.bot_key == "official":
        return db.session.query(OfficialMember.telegram_user_id).filter(
            OfficialMember.telegram_group_id == ref.chat_id)
    return db.session.query(Member.telegram_user_id).filter(Member.group_id == ref.row.id)


def flagged_in(ref, limit=100):
    """Flagged people the bot knows as members of this group, with this owner's own word on them.
    Shows counts only: other owners' groups and reasons stay private."""
    from .models import SpamListEntry, SpamSignal
    entries = SpamListEntry.query.filter(SpamListEntry.status.in_(FLAGGED),
                                         SpamListEntry.telegram_user_id.in_(_member_ids(ref))) \
        .order_by(SpamListEntry.last_signal_at.desc()).limit(limit).all()
    mine = {s.telegram_user_id: s.kind for s in SpamSignal.query.filter(
        SpamSignal.owner_user_id == ref.owner_id,
        SpamSignal.telegram_user_id.in_([e.telegram_user_id for e in entries])).all()} if entries else {}
    return [{**e.to_dict(), "your_mark": mine.get(e.telegram_user_id)} for e in entries]


def _vouched(ref, user_id) -> bool:
    from .models import SpamSignal
    return SpamSignal.query.filter_by(telegram_user_id=str(user_id), owner_user_id=ref.owner_id,
                                      kind="vouch").first() is not None


def _group_burst(chat_id) -> bool:
    """True when this group already had GROUP_BURST list-made bans lately: a wrong
    confirmation must not empty a group."""
    now = time.time()
    with _recent_lock:
        q = _recent.setdefault(str(chat_id), deque())
        while q and now - q[0] > GROUP_BURST_MINUTES * 60:
            q.popleft()
        if len(q) >= GROUP_BURST:
            return True
        q.append(now)
        return False


def _mark_applied(entry_id, ref):
    from .models import db, SpamListEntry
    entry = db.session.get(SpamListEntry, entry_id)
    key = f"{ref.bot_key}|{ref.chat_id}"
    if entry and key not in (entry.applied_chats or []):
        entry.applied_chats = [*(entry.applied_chats or []), key]


def _who(entry, user=None):
    if user is not None:
        return user.first_name or str(user.id)
    return entry.display_name or entry.telegram_user_id


async def enforce_join(app, bot, bot_key, chat_id, user) -> bool:
    """A flagged person joins: note it, and ban a confirmed spammer where auto-ban is on.
    True = banned, so skip the welcome."""
    if not enabled() or app is None:
        return False
    try:
        with app.app_context():
            from .models import db
            ref = group_ref.get(chat_id, bot_key)
            entry = find(user.id) if taking_part(ref) else None
            if not entry or entry.status not in FLAGGED:
                return False
            act = (entry.status == "confirmed" and auto_ban_on(ref) and not _vouched(ref, user.id)
                   and not _group_burst(chat_id))
            entry_id, status, owners = entry.id, entry.status, entry.owner_count
            if not act:
                what = "a confirmed spammer" if status == "confirmed" else f"suspected: banned for spam by {owners} other owners"
                ref.log("spam_list_flag", f"{_who(entry, user)} joined. On the Telegizer spam list ({what}). Nothing was done.",
                        user.id, status)
                db.session.commit()
                return False
        await bot.ban_chat_member(chat_id=chat_id, user_id=user.id)
        with app.app_context():
            from .models import db
            ref = group_ref.get(chat_id, bot_key)
            _mark_applied(entry_id, ref)
            ref.log("spam_list_ban", f"{_who(None, user)} banned on join: a confirmed spammer on the Telegizer spam list.",
                    user.id, "confirmed")
            db.session.commit()
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("[spam_list] join check failed in %s: %s", chat_id, exc)
        return False


def ban_here(ref, entry):
    """An admin bans a flagged person in this group by hand. Returns (ok, error)."""
    from .models import db
    ok, err = group_ref.telegram_call(ref.token(), "banChatMember", chat_id=ref.chat_id,
                                      user_id=int(entry.telegram_user_id))
    if ok:
        ref.log("spam_list_manual_ban", f"{_who(entry)} banned from the spam list by an admin.",
                entry.telegram_user_id, entry.status)
        db.session.commit()
    return ok, (None if ok else err)


# ── Background work ──────────────────────────────────────────────────────────

def _background(fn, entry_id):
    from flask import current_app
    app = current_app._get_current_object()

    def work():
        try:
            with app.app_context():
                fn(entry_id)
        except Exception as exc:  # noqa: BLE001
            log.warning("[spam_list] %s failed: %s", fn.__name__, exc)
    threading.Thread(target=work, name="spam-list", daemon=True).start()


def _groups_knowing(user_id):
    """GroupRefs of every group where the bot has this person as a member."""
    from .models import db, Bot, Group, Member, OfficialMember
    refs = []
    for (chat,) in db.session.query(OfficialMember.telegram_group_id).filter(
            OfficialMember.telegram_user_id == str(user_id)).distinct().limit(MAX_SWEEP_GROUPS):
        ref = group_ref.get(chat, "official")
        if ref:
            refs.append(ref)
    rows = (db.session.query(Group.telegram_group_id, Bot.id).join(Member, Member.group_id == Group.id)
            .join(Bot, Bot.id == Group.bot_id)
            .filter(Member.telegram_user_id == str(user_id), Bot.is_active.is_(True))
            .distinct().limit(MAX_SWEEP_GROUPS).all())
    for chat, bot_id in rows:
        ref = group_ref.get(chat, f"bot:{bot_id}")
        if ref:
            refs.append(ref)
    return refs[:MAX_SWEEP_GROUPS]


def _ban_known_members(entry_id):
    from .models import db, SpamListEntry
    entry = db.session.get(SpamListEntry, entry_id)
    if not entry:
        return
    for ref in _groups_knowing(entry.telegram_user_id):
        db.session.refresh(entry)
        if entry.status != "confirmed":  # cleared while we were still going
            return
        if not auto_ban_on(ref) or _vouched(ref, entry.telegram_user_id) or _group_burst(ref.chat_id):
            continue
        ok, err = group_ref.telegram_call(ref.token(), "banChatMember", chat_id=ref.chat_id,
                                          user_id=int(entry.telegram_user_id))
        if ok:
            _mark_applied(entry_id, ref)
            ref.log("spam_list_ban", f"{_who(entry)} banned: a confirmed spammer on the Telegizer spam list.",
                    entry.telegram_user_id, "confirmed")
        else:
            log.info("[spam_list] ban not applied in %s: %s", ref.chat_id, err)
        db.session.commit()
        time.sleep(PAUSE_SECONDS)


def _unban_applied(entry_id):
    from .models import db, SpamListEntry
    entry = db.session.get(SpamListEntry, entry_id)
    if not entry:
        return
    for key in list(entry.applied_chats or []):
        db.session.refresh(entry)
        if entry.status != "cleared":  # confirmed again meanwhile
            return
        bot_key, _, chat = key.partition("|")
        ref = group_ref.get(chat, bot_key)
        if ref:
            ok, err = group_ref.telegram_call(ref.token(), "unbanChatMember", chat_id=ref.chat_id,
                                              user_id=int(entry.telegram_user_id), only_if_banned=True)
            if ok:
                ref.log("spam_list_unban", f"{_who(entry)} unbanned: cleared from the Telegizer spam list.",
                        entry.telegram_user_id, "cleared")
            else:
                log.info("[spam_list] unban not applied in %s: %s", ref.chat_id, err)
        entry.applied_chats = [k for k in (entry.applied_chats or []) if k != key]
        db.session.commit()
        time.sleep(PAUSE_SECONDS)
