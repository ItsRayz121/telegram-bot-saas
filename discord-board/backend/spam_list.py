"""Guildizer-wide spam list: Discord accounts banned for spam by several unrelated server owners.
Same rules as the Telegram board's backend/spam_list.py, on Discord accounts (the two lists
never mix: a Telegram id says nothing about a Discord account).

  * A permanent ban whose reason reads as spam (AutoMod, or an admin's "/ban ... spam") is one
    owner's signal; so is a report from the dashboard. An owner counts once, however many
    servers they run.
  * Signals from SUSPECT_OWNERS separate owners within WINDOW_DAYS make the person "suspected";
    a report alone makes them "reported" (review queue only). Suspected people are only shown:
    in the dashboard of servers they are in, and as a note in the activity log when they join.
  * Only a platform admin makes someone "confirmed" or "cleared". Servers whose owner switched on
    auto-ban then ban a confirmed spammer when they join. An owner can say "not a spammer": that
    server then never auto-bans the person.

Servers take part unless the owner switches it off (GuildSettings.extra["spam_list"]); auto-ban
is off unless switched on. A server that doesn't take part neither sends nor receives anything.
Kill switch: SPAM_LIST_ENABLED=0 (nothing recorded, joins not checked, nothing banned).
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
from datetime import datetime, timedelta

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import discord
from sqlalchemy.exc import IntegrityError

import protection
import settings as settings_mod
from database import SessionLocal
from models import Guild, GuildSettings, Member, SpamListEntry, SpamSignal
from social_alerts import AlertError as SpamListError

log = logging.getLogger(__name__)

KEY = "spam_list"
WINDOW_DAYS = 30
COUNTING = ("automod", "admin", "report")
FLAGGED = ("suspected", "confirmed")
REASON = "Guildizer spam list"
SETTLE_SECONDS = 4
_SPAM = re.compile(
    r"\b(spam\w*|scam\w*|phish\w*|promo\w*|advert\w*|ads?|links?|urls?|invite|crypto|airdrop|"
    r"nsfw|porn\w*|flood\w*|mass mention\w*|raid\w*|fraud\w*)\b", re.I)


def enabled() -> bool:
    return os.environ.get("SPAM_LIST_ENABLED", "1").strip().lower() not in ("0", "off", "false", "no")


def suspect_owners() -> int:
    try:
        return max(2, int(os.environ.get("SPAM_LIST_MIN_OWNERS", "3")))
    except ValueError:
        return 3


def config(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    return {"enabled": raw.get("enabled", True) is not False, "auto_ban": raw.get("auto_ban") is True}


def load(db, guild_id) -> dict:
    row = db.get(GuildSettings, guild_id)
    return config(((row.extra if row else None) or {}).get(KEY))


def save_settings(db, guild, user_id, body) -> dict:
    """Only the server owner decides whether the server takes part (it shares their bans)."""
    if user_id != guild.owner_id:
        raise SpamListError("Only the server owner can change this.", 403, "owner_only")
    return settings_mod.save_extra(db, guild.id, KEY, config(body))


def spam_kind(reason):
    """"automod" or "admin" when a ban reason reads as spam, else None."""
    text = (reason or "").strip()
    if not text or text.startswith(REASON) or not _SPAM.search(text):
        return None
    return "automod" if text.lower().startswith("automod") else "admin"


def find(db, user_id):
    return db.query(SpamListEntry).filter_by(user_id=int(user_id)).first()


def _taking_part(db, guild):
    return bool(guild and guild.owner_id) and load(db, guild.id)["enabled"]


# ── Signals ──────────────────────────────────────────────────────────────────

def _put_signal(db, guild, user_id, kind, reason):
    for _ in (1, 2):
        row = db.query(SpamSignal).filter_by(user_id=int(user_id), owner_id=guild.owner_id).first()
        if row is None:
            row = SpamSignal(user_id=int(user_id), owner_id=guild.owner_id)
            db.add(row)
        row.kind, row.reason, row.guild_id, row.created_at = kind, (reason or "")[:300], guild.id, datetime.utcnow()
        try:
            db.commit()
            return row
        except IntegrityError:          # the same owner's other server, at the same moment
            db.rollback()
    return None


def _signals(db, entry, user_id):
    since = datetime.utcnow() - timedelta(days=WINDOW_DAYS)
    q = db.query(SpamSignal).filter(SpamSignal.user_id == int(user_id), SpamSignal.kind.in_(COUNTING),
                                    SpamSignal.created_at >= since)
    if entry is not None and entry.reviewed_at and entry.status != "confirmed":
        q = q.filter(SpamSignal.created_at >= entry.reviewed_at)       # after a clear, only what came since
    return q.all()


def evaluate(db, user_id, name=""):
    """Work out the person's status from the signals. Returns the entry or None. Commits."""
    entry = find(db, user_id)
    signals = _signals(db, entry, user_id)
    if len(signals) >= suspect_owners():
        status = "suspected"
    elif any(s.kind == "report" for s in signals):
        status = "reported"
    else:
        status = None
    if entry is None:
        if status is None:
            return None
        entry = SpamListEntry(user_id=int(user_id), status=status)
        db.add(entry)
    if name:
        entry.name = name[:120]
    entry.owner_count = len(signals)
    if signals:
        entry.last_signal_at = max(s.created_at for s in signals)
    if entry.status != "confirmed":
        if status:
            entry.status = status
        elif entry.reviewed_at:
            entry.status = "cleared"
        else:
            db.delete(entry)
            db.commit()
            return None
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return evaluate(db, user_id, name)
    return entry


def record_ban(guild_id, user_id, name, reason):
    """After a permanent ban. Counts it when the reason reads as spam. Sync; never raises."""
    kind = spam_kind(reason)
    if not kind or not enabled():
        return None
    db = SessionLocal()
    try:
        guild = db.get(Guild, guild_id)
        if not _taking_part(db, guild):
            return None
        if _put_signal(db, guild, user_id, kind, reason):
            e = evaluate(db, user_id, name)
            return e.status if e else None
    except Exception as exc:  # noqa: BLE001 - must never break the ban itself
        db.rollback()
        log.warning("spam list: ban in %s not recorded: %s", guild_id, exc)
    finally:
        db.close()
        SessionLocal.remove()
    return None


def withdraw(guild_id, user_id):
    """After an unban: the owner no longer stands behind their spam ban. Sync; never raises."""
    if not enabled():
        return
    db = SessionLocal()
    try:
        guild = db.get(Guild, guild_id)
        if not guild or not guild.owner_id:
            return
        row = db.query(SpamSignal).filter_by(user_id=int(user_id), owner_id=guild.owner_id).first()
        if row and row.kind in ("automod", "admin"):
            db.delete(row)
            db.commit()
            evaluate(db, user_id)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        log.warning("spam list: unban in %s not withdrawn: %s", guild_id, exc)
    finally:
        db.close()
        SessionLocal.remove()


async def on_ban(guild: discord.Guild, user) -> None:
    import discord
    if not enabled() or getattr(user, "bot", False):
        return
    await asyncio.sleep(SETTLE_SECONDS)                 # a ban-and-unban to wipe messages is undone by then
    try:
        reason = (await guild.fetch_ban(user)).reason or ""
    except discord.HTTPException:
        return
    if spam_kind(reason):
        await asyncio.to_thread(record_ban, guild.id, user.id, str(user), reason)


def join_verdict(guild_id, user_id, name):
    """("ban" | "note" | None, entry status). Logs the note. Sync; never raises."""
    if not enabled():
        return None, None
    db = SessionLocal()
    try:
        entry = find(db, user_id)
        if entry is None or entry.status not in FLAGGED:
            return None, None
        guild = db.get(Guild, guild_id)
        if not _taking_part(db, guild):
            return None, None
        vouched = (db.query(SpamSignal).filter_by(user_id=int(user_id), owner_id=guild.owner_id, kind="vouch").first()
                   is not None)
        act = "ban" if entry.status == "confirmed" and load(db, guild_id)["auto_ban"] and not vouched else "note"
        detail = (f"On the Guildizer spam list ({entry.status}, {entry.owner_count} owners)."
                  + (" Banned on join." if act == "ban" else ""))
        protection.log_event(db, guild_id, "spam_list", "ban" if act == "ban" else "flag", user_id=int(user_id),
                             username=name, detail=detail)
        db.commit()
        return act, entry.status
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        log.warning("spam list: join check in %s failed: %s", guild_id, exc)
        return None, None
    finally:
        db.close()
        SessionLocal.remove()


async def enforce_join(member: discord.Member) -> bool:
    """Ban a joining member who is confirmed, where auto-ban is on. True = banned."""
    import discord
    act, _ = await asyncio.to_thread(join_verdict, member.guild.id, member.id, str(member))
    if act != "ban":
        return False
    try:
        await member.ban(reason=REASON, delete_message_days=0)
        return True
    except discord.HTTPException as exc:
        log.warning("spam list: ban on join failed in %s: %s", member.guild.id, exc)
        return False


# ── Dashboard ────────────────────────────────────────────────────────────────

def overview(db, guild, user_id=None) -> dict:
    cfg = load(db, guild.id)
    base = {"settings": cfg, "taking_part": cfg["enabled"], "is_owner": user_id is None or user_id == guild.owner_id,
            "kill_switch": not enabled(), "min_owners": suspect_owners(), "window_days": WINDOW_DAYS, "flagged": []}
    if not cfg["enabled"]:
        return base
    known = [m.user_id for m in db.query(Member.user_id).filter(Member.guild_id == guild.id).limit(50_000)]
    flagged = []
    for i in range(0, len(known), 500):
        flagged += (db.query(SpamListEntry).filter(SpamListEntry.user_id.in_(known[i:i + 500]),
                                                   SpamListEntry.status.in_(FLAGGED)).all())
    mine = {s.user_id: s.kind for s in db.query(SpamSignal).filter_by(owner_id=guild.owner_id)
            .filter(SpamSignal.user_id.in_([e.user_id for e in flagged] or [0]))}
    return {**base, "flagged": [{**public(e), "your_mark": mine.get(e.user_id)} for e in flagged[:100]]}


def public(entry) -> dict:
    """What a server's managers see: never the platform team's private review note."""
    d = entry.to_dict()
    d.pop("review_note", None)
    return d


def report(db, guild, user_id, name="", note=""):
    if not str(user_id).isdigit() or not 15 <= len(str(user_id)) <= 20:
        raise SpamListError("Write the person's Discord user id.")
    if not _taking_part(db, guild):
        raise SpamListError("This server doesn't take part in the spam list.", 409, "off")
    _put_signal(db, guild, int(user_id), "report", note or "Reported from the dashboard")
    return evaluate(db, int(user_id), name)


def _flagged(db, guild, entry_id):
    """A flagged entry this server may act on: it takes part, and the person is one of its members.
    Anything else reads as not found, so ids can't be probed."""
    if not _taking_part(db, guild):
        raise SpamListError("This server doesn't take part in the spam list.", 409, "off")
    entry = db.get(SpamListEntry, entry_id)
    if (entry is None or entry.status not in FLAGGED
            or not db.query(Member.user_id).filter_by(guild_id=guild.id, user_id=entry.user_id).first()):
        raise SpamListError("That person isn't on the list any more.", 404, "not_found")
    return entry


def vouch(db, guild, entry_id, note=""):
    entry = _flagged(db, guild, entry_id)
    _put_signal(db, guild, entry.user_id, "vouch", note or "Not a spammer")
    return evaluate(db, entry.user_id)


def ban_here(db, guild, entry_id, admin_name=""):
    """A manager bans a flagged person in this server. It is not a new signal."""
    import discord_api
    import requests
    from team_direct import bot_token_for
    entry = _flagged(db, guild, entry_id)
    try:
        discord_api.ban_member(guild.id, entry.user_id, reason=f"{REASON} ({entry.status})", token=bot_token_for(db, guild))
    except requests.RequestException as exc:
        code = getattr(getattr(exc, "response", None), "status_code", None)
        raise SpamListError("The bot needs Ban Members, and its role must be above theirs." if code == 403
                            else "Discord didn't answer. Try again in a minute.", 502, "discord")
    protection.log_event(db, guild.id, "spam_list", "ban", user_id=entry.user_id, username=entry.name or "",
                         detail=f"Banned from the dashboard{' by ' + admin_name if admin_name else ''} (spam list, {entry.status}).")
    db.commit()
    return public(entry)


# ── Platform admin ───────────────────────────────────────────────────────────

def review_queue(db, status=None) -> list:
    q = db.query(SpamListEntry)
    q = q.filter(SpamListEntry.status == status) if status else q.filter(SpamListEntry.status.in_(("suspected", "reported")))
    return [e.to_dict() for e in q.order_by(SpamListEntry.last_signal_at.desc()).limit(200)]


def decide(db, entry_id, confirm, admin_id, note="") -> dict:
    entry = db.get(SpamListEntry, entry_id)
    if entry is None:
        raise SpamListError("That entry doesn't exist.", 404, "not_found")
    entry.status = "confirmed" if confirm else "cleared"
    entry.reviewed_by, entry.reviewed_at, entry.review_note = admin_id, datetime.utcnow(), (note or "")[:500]
    db.commit()
    return entry.to_dict()
