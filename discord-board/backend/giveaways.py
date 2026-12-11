"""Giveaways: a message with an Enter button, a timer, a fair draw and a reroll.
Works for the official bot and custom bots: messages go out over REST with the token of
the bot that serves the server. Same rules as the Telegram board's backend/giveaways.py
(a copy, not an import).

Winners are picked with the system's random source from everyone who entered; people who
have left the server or lost the required role are skipped. The result is saved before it
is announced, so a restart can never draw twice. run_due() is called by one loop in the
official bot's process.

Kill switch: GIVEAWAYS_ENABLED=0 stops entries and draws. Giveaways that end meanwhile
are drawn when it's switched back on.
"""
from __future__ import annotations

import asyncio
import calendar
import logging
import os
import random
from datetime import datetime, timedelta

import discord
import requests
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

import discord_api
import plan_limits
from database import SessionLocal
from models import Giveaway, GiveawayEntry, Guild, Member
from social_alerts import AlertError as GiveawayError, _channel
from team_direct import bot_token_for

log = logging.getLogger(__name__)

ACTIVE, ENDED, CANCELLED = "active", "ended", "cancelled"
PRIZE_MAX, DETAILS_MAX, WINNERS_MAX = 200, 500, 20
MIN_MINUTES, MAX_MINUTES = 5, 60 * 24 * 60
MAX_TRIES = 5
MAX_CHECKS = 200                # membership lookups per draw
REFRESH_PER_RUN = 20
NO_WINNER = "There's no winner: nobody entered, or everyone who did has left."
_rng = random.SystemRandom()


def enabled() -> bool:
    return os.environ.get("GIVEAWAYS_ENABLED", "1").strip().lower() not in ("0", "false", "off", "no")


def _rows(db, guild_id):
    return db.query(Giveaway).filter(Giveaway.guild_id == guild_id)


def _count(db, g) -> int:
    return db.query(GiveawayEntry).filter(GiveawayEntry.giveaway_id == g.id).count()


def overview(db, guild) -> dict:
    rows = (_rows(db, guild.id).filter(Giveaway.status == ACTIVE).order_by(Giveaway.ends_at).all()
            + _rows(db, guild.id).filter(Giveaway.status != ACTIVE).order_by(Giveaway.id.desc()).limit(20).all())
    return {"giveaways": [{**g.to_dict(), "entries": _count(db, g)} for g in rows],
            "limit": plan_limits.limit(db, guild.id, "giveaways"), "kill_switch": not enabled()}


def get(db, guild_id, giveaway_id) -> Giveaway:
    g = _rows(db, guild_id).filter(Giveaway.id == giveaway_id).first()
    if g is None:
        raise GiveawayError("That giveaway doesn't exist.", 404, "not_found")
    return g


def number(value, lo, hi, what) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = None
    if n is None or not lo <= n <= hi:
        raise GiveawayError(f"{what} must be between {lo} and {hi}.")
    return n


# ── What the server sees ─────────────────────────────────────────────────────

def _plain(text) -> str:
    return discord.utils.escape_markdown(text or "")


def embed(g, entries) -> dict:
    lines = [_plain(g.details), ""] if g.details else []
    if g.status == ACTIVE:
        ts = calendar.timegm(g.ends_at.timetuple())
        lines += [f"Winners: {g.winner_count}", f"Ends: <t:{ts}:R> (<t:{ts}:f>)"]
        if g.role_id:
            lines.append(f"Open to members with <@&{g.role_id}>")
        if g.min_level:
            lines.append(f"Open to members at level {g.min_level} or higher")
        lines.append(f"Entries: {entries}")
    elif g.status == CANCELLED:
        lines.append("This giveaway was cancelled.")
    else:
        names = ", ".join(f"<@{w['id']}>" for w in g.winners or [])
        lines += [f"Ended. Entries: {entries}", f"Won by {names}" if names else "Nobody won."]
    return {"title": f"🎁 {_plain(g.prize)}"[:256], "description": "\n".join(lines),
            "color": 0x4A9EF5 if g.status == ACTIVE else 0x6B7280}


def _buttons(g) -> list:
    if g.status != ACTIVE:
        return []
    return [{"type": 1, "components": [{"type": 2, "style": 1, "label": "Enter giveaway", "custom_id": f"gz:gw:{g.id}"}]}]


def _problem(exc) -> tuple[str, bool]:
    """(text for the owner, permanent)."""
    code = getattr(getattr(exc, "response", None), "status_code", 0)
    if code == 404:
        return "The channel doesn't exist any more.", True
    if code in (401, 403):
        return "The bot can't post in that channel. Give it View Channel, Send Messages and Embed Links there.", True
    return "Discord didn't answer.", False


def _refresh(db, guild, g):
    """Bring the server's message up to date. Best effort: somebody may have deleted it."""
    n = _count(db, g)
    if g.message_id:
        try:
            discord_api.edit_message(g.channel_id, g.message_id, bot_token_for(db, guild),
                                     {"embeds": [embed(g, n)], "components": _buttons(g)})
        except requests.RequestException as exc:
            log.info("giveaway %s not refreshed: %s", g.id, exc.__class__.__name__)
    g.shown_entries = n
    db.commit()


# ── Dashboard actions ────────────────────────────────────────────────────────

def create(db, guild, user_id, body) -> Giveaway:
    prize = str(body.get("prize") or "").strip()[:PRIZE_MAX]
    if not prize:
        raise GiveawayError("Say what people can win.")
    winners = number(body.get("winner_count", 1), 1, WINNERS_MAX, "Winners")
    minutes = number(body.get("minutes"), MIN_MINUTES, MAX_MINUTES, "The length in minutes")
    level = number(body.get("min_level") or 0, 0, 500, "The level")
    role = str(body.get("role_id") or "")
    if role and not role.isdigit():
        raise GiveawayError("That role isn't valid.")
    if not enabled():
        raise GiveawayError("Giveaways are paused for maintenance.", 503, "paused")
    cap = plan_limits.limit(db, guild.id, "giveaways")
    if _rows(db, guild.id).filter(Giveaway.status == ACTIVE).count() >= cap:
        raise GiveawayError(f"Your plan allows {cap} running giveaway{'' if cap == 1 else 's'} in this server. "
                            "End one first or upgrade.", 402, "plan_limit_reached")
    channel = _channel(db, guild, body.get("channel_id"))
    g = Giveaway(guild_id=guild.id, created_by=user_id, prize=prize, channel_id=channel, winner_count=winners,
                 details=str(body.get("details") or "").strip()[:DETAILS_MAX] or None, min_level=level, status=ACTIVE,
                 # the @everyone role has the server's own id: that means no requirement
                 role_id=int(role) if role and int(role) != guild.id else None,
                 ends_at=datetime.utcnow() + timedelta(minutes=minutes))
    db.add(g)
    db.commit()                         # the button carries the id, so the row comes first
    try:
        sent = discord_api.post_message(channel, bot_token_for(db, guild), "", _buttons(g), embeds=[embed(g, 0)])
    except requests.RequestException as exc:
        db.delete(g)
        db.commit()
        raise GiveawayError(_problem(exc)[0], 502, "discord")
    g.message_id = int(sent["id"])
    db.commit()
    return g


def cancel(db, guild, g):
    if not db.query(Giveaway).filter_by(id=g.id, status=ACTIVE).update({"status": CANCELLED}, synchronize_session=False):
        db.rollback()
        raise GiveawayError("That giveaway is already over.", 409, "over")
    db.commit()
    _refresh(db, guild, g)


def end_now(db, guild, g):
    if not enabled():
        raise GiveawayError("Giveaways are paused for maintenance.", 503, "paused")
    if not draw(db, guild, g):
        raise GiveawayError("That giveaway is already over.", 409, "over")


def reroll(db, guild, g, user_id) -> str | None:
    """Swap one winner for somebody new. A person who was swapped out is never picked again.
    Returns a warning when the new winner couldn't be announced."""
    if g.status != ENDED:
        raise GiveawayError("That giveaway hasn't ended.", 409, "not_over")
    winners = list(g.winners or [])
    spot = next((i for i, w in enumerate(winners) if str(w["id"]) == str(user_id)), None)
    if spot is None:
        raise GiveawayError("That person isn't a winner any more.", 409, "not_winner")
    gone = [str(i) for i in g.passed or []] + [str(w["id"]) for w in winners]
    new = _pick(db, guild, g, 1, skip=gone)
    if not new:
        raise GiveawayError("Nobody else entered, so there's no one left to pick.", 409, "nobody_left")
    g.passed = list(g.passed or []) + [str(user_id)]
    winners[spot] = new[0]
    g.winners = winners
    db.commit()
    warning = None
    try:
        _say(db, guild, g, f"New winner of **{_plain(g.prize)}**: <@{new[0]['id']}>. Congratulations!", new)
    except requests.RequestException as exc:
        warning = _problem(exc)[0]
    _refresh(db, guild, g)
    return warning


# ── Entering ─────────────────────────────────────────────────────────────────

def enter(giveaway_id: int, guild_id: int, user_id: int, name: str, role_ids) -> str:
    """Returns the text for the person who pressed the button. Sync; opens its own session."""
    db = SessionLocal()
    try:
        g = db.get(Giveaway, giveaway_id)
        if g is None or g.guild_id != guild_id:
            return "This giveaway doesn't exist any more."
        if not enabled():
            return "Giveaways are paused right now. Try again later."
        if g.status != ACTIVE or g.ends_at <= datetime.utcnow():
            return "This giveaway is over."
        if db.query(GiveawayEntry).filter_by(giveaway_id=g.id, user_id=user_id).first():
            return "You're already in. Good luck!"
        if g.role_id and g.role_id not in set(role_ids):
            return f"You need the <@&{g.role_id}> role to enter."
        if g.min_level:
            member = db.get(Member, (guild_id, user_id))
            level = (member.level or 1) if member else 1
            if level < g.min_level:
                return f"You need level {g.min_level} to enter. You're at level {level}."
        ts = calendar.timegm(g.ends_at.timetuple())
        db.add(GiveawayEntry(giveaway_id=g.id, user_id=user_id, name=(name or "")[:120]))
        try:
            db.commit()
        except IntegrityError:          # pressed twice at once
            db.rollback()
        return f"You're in! Winners are picked <t:{ts}:R>."
    finally:
        db.close()
        SessionLocal.remove()


class GiveawayButton(discord.ui.DynamicItem[discord.ui.Button], template=r"gz:gw:(?P<gid>\d+)"):
    """The Enter button. Only answers the person who pressed it, so any bot identity may run it."""

    def __init__(self, gid: int) -> None:
        super().__init__(discord.ui.Button(label="Enter giveaway", style=discord.ButtonStyle.primary, custom_id=f"gz:gw:{gid}"))
        self.gid = gid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["gid"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        user = interaction.user
        text = await asyncio.to_thread(enter, self.gid, interaction.guild_id or 0, user.id, user.name,
                                       [r.id for r in getattr(user, "roles", [])])
        await interaction.followup.send(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


# ── The draw ─────────────────────────────────────────────────────────────────

def _still_fits(guild_id, role_id, user_id, token) -> bool:
    try:
        member = discord_api.get_member(guild_id, user_id, token)
    except requests.RequestException:
        return True                     # Discord hiccup: don't punish the person for it
    if member is None:
        return False
    return not role_id or str(role_id) in [str(r) for r in member.get("roles") or []]


def _pick(db, guild, g, count, skip=()) -> list[dict]:
    skip = set(skip)
    pool = [(u, n) for u, n in db.query(GiveawayEntry.user_id, GiveawayEntry.name).filter_by(giveaway_id=g.id)
            if str(u) not in skip]
    _rng.shuffle(pool)
    token, chosen = bot_token_for(db, guild), []
    for user_id, name in pool[:MAX_CHECKS]:
        if len(chosen) == count:
            break
        if _still_fits(g.guild_id, g.role_id, user_id, token):
            chosen.append({"id": str(user_id), "name": name or "Member"})
    return chosen


def draw(db, guild, g) -> bool:
    """Pick the winners and close the giveaway. False when someone else already did."""
    winners = _pick(db, guild, g, g.winner_count)
    now = datetime.utcnow()
    won = (db.query(Giveaway).filter_by(id=g.id, status=ACTIVE)
           .update({"status": ENDED, "winners": winners, "ended_at": now, "announce_at": now}, synchronize_session=False))
    if not won:
        db.rollback()
        return False
    db.commit()
    _announce(db, guild, g, now)
    return True


def _say(db, guild, g, content, winners):
    discord_api.post_message(g.channel_id, bot_token_for(db, guild), content, reply_to=g.message_id,
                             ping_users=[w["id"] for w in winners or []])


def _announce(db, guild, g, now):
    """Post the result. Up to 5 tries, then the owner is told once; the winners are in the dashboard."""
    names = ", ".join(f"<@{w['id']}>" for w in g.winners or [])
    g.announce_at = None                # cleared first: a crash here loses the post, never doubles it
    db.commit()
    try:
        _say(db, guild, g, f"🎁 The giveaway for **{_plain(g.prize)}** is over.\n"
                           + (f"Congratulations {names}!" if names else NO_WINNER), g.winners)
    except requests.RequestException as exc:
        problem, permanent = _problem(exc)
        g.announce_tries = (g.announce_tries or 0) + 1
        if g.announce_tries < MAX_TRIES and not permanent:
            g.announce_at = now + timedelta(minutes=(1, 5, 15, 60)[g.announce_tries - 1])
        elif guild.owner_id:
            import access
            access.notify(db, guild.owner_id, "Giveaway winners weren't announced",
                          f"The giveaway for {g.prize} in {guild.name} has ended, but the bot couldn't post the result: "
                          f"{problem} You'll find the winners in the dashboard.", "warning")
        db.commit()
        return
    _refresh(db, guild, g)


def run_due(now: datetime | None = None) -> dict:
    """Draw what has ended, retry announcements, and refresh the entry counts in the servers."""
    stats = {"drawn": 0, "announced": 0, "refreshed": 0}
    if not enabled():
        return stats
    now = now or datetime.utcnow()
    db = SessionLocal()

    def each(query, key, act):
        for (giveaway_id,) in query.with_entities(Giveaway.id).all():
            try:
                g = db.get(Giveaway, giveaway_id)
                guild = db.get(Guild, g.guild_id)
                if guild is None or not guild.is_served:     # the bot was removed: nothing can be posted there
                    if g.status == ACTIVE and g.ends_at <= now:
                        g.status = CANCELLED
                    g.announce_at = None
                    db.commit()
                    continue
                if act(guild, g) is not False:
                    stats[key] += 1
            except Exception:  # noqa: BLE001
                db.rollback()
                log.exception("giveaway %s failed", giveaway_id)

    try:
        each(db.query(Giveaway).filter(Giveaway.status == ENDED, Giveaway.announce_at <= now).limit(20),
             "announced", lambda guild, g: _announce(db, guild, g, now))
        each(db.query(Giveaway).filter(Giveaway.status == ACTIVE, Giveaway.ends_at <= now).order_by(Giveaway.ends_at).limit(20),
             "drawn", lambda guild, g: draw(db, guild, g))
        counts = (db.query(GiveawayEntry.giveaway_id.label("gid"), func.count().label("n"))
                  .join(Giveaway, Giveaway.id == GiveawayEntry.giveaway_id)
                  .filter(Giveaway.status == ACTIVE).group_by(GiveawayEntry.giveaway_id).subquery())
        each(db.query(Giveaway).join(counts, counts.c.gid == Giveaway.id)
             .filter(counts.c.n != Giveaway.shown_entries).limit(REFRESH_PER_RUN),
             "refreshed", lambda guild, g: _refresh(db, guild, g))
        return stats
    finally:
        db.close()
        SessionLocal.remove()
