"""Social alerts: the bot posts in a channel when a YouTube channel, RSS feed, X account or
Twitch channel has something new. Works for the official bot and custom bots: messages go
out over REST with the token of the bot that serves the server.

social_feeds.py reads the sources and holds the rules shared with the Telegram board (a
copy, not an import). run_due() is called by one loop in the official bot's process.

Kill switch: SOCIAL_ALERTS_ENABLED=0 stops checking and posting. Nothing is deleted, and
when it's switched back on only posts from the last 48 hours can be announced.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

import requests

import discord_api
import plan_limits
import social_feeds as feeds
from database import SessionLocal
from models import Guild, SocialAlert
from team_direct import bot_token_for

log = logging.getLogger(__name__)

MAX_SAVED = 50
CHECKS_PER_RUN = 60
TEXT_CHANNELS = (0, 5)          # text, announcement


class AlertError(Exception):
    def __init__(self, message, status=400, code="invalid"):
        super().__init__(message)
        self.message, self.status, self.code = message, status, code


def x_key(guild) -> str:
    """Only the owner's own key: alerts never spend the platform's X credits."""
    from twitter_verify import _owner_key
    return _owner_key(guild.owner_id) if guild else ""


def _rows(db, guild_id):
    return db.query(SocialAlert).filter(SocialAlert.guild_id == guild_id)


def overview(db, guild) -> dict:
    return {"alerts": [a.to_dict() for a in _rows(db, guild.id).order_by(SocialAlert.id)],
            "limit": plan_limits.limit(db, guild.id, "social_alerts"), "kinds": feeds.available_kinds(),
            "has_x_key": bool(x_key(guild)), "kill_switch": not feeds.enabled(),
            "default_templates": feeds.DEFAULT_TEMPLATES}


def _check_limit(db, guild_id, but=None):
    cap = plan_limits.limit(db, guild_id, "social_alerts")
    q = _rows(db, guild_id).filter(SocialAlert.active.is_(True))
    if but is not None:
        q = q.filter(SocialAlert.id != but)
    if q.count() >= cap:
        raise AlertError(f"Your plan allows {cap} active alert{'' if cap == 1 else 's'} in this server. "
                         "Pause another one or upgrade.", 402, "plan_limit_reached")


def _text(value):
    return str(value or "").strip()[:feeds.TEMPLATE_MAX] or None


def _channel(db, guild, value) -> int:
    """The channel must be a text channel of this very server: the bot is in many."""
    if not str(value or "").isdigit():
        raise AlertError("Choose a channel.")
    try:
        channels = discord_api.get_guild_channels(guild.id, bot_token_for(db, guild))
    except requests.RequestException:
        raise AlertError("Discord didn't answer. Try again in a minute.", 502, "discord")
    if not any(str(c.get("id")) == str(value) and c.get("type") in TEXT_CHANNELS for c in channels):
        raise AlertError("Choose a text channel in this server.")
    return int(value)


def _role(guild, value):
    """Who to mention. The @everyone role has the server's own id and is not offered."""
    if value in (None, "", "0"):
        return None
    if not str(value).isdigit() or int(value) == guild.id:
        raise AlertError("That role can't be mentioned.")
    return int(value)


def create(db, guild, user_id, body) -> SocialAlert:
    kind = body.get("kind")
    if kind not in feeds.available_kinds():
        raise AlertError("Choose what to follow.")
    role, template = _role(guild, body.get("role_id")), _text(body.get("template"))
    _check_limit(db, guild.id)
    if _rows(db, guild.id).count() >= MAX_SAVED:
        raise AlertError(f"This server already has {MAX_SAVED} alerts. Delete one first.")
    channel = _channel(db, guild, body.get("channel_id"))
    try:
        key, name = feeds.resolve(kind, str(body.get("source") or ""), x_key(guild) if kind == "x" else "")
    except feeds.FeedError as exc:
        raise AlertError(str(exc))
    if _rows(db, guild.id).filter_by(kind=kind, source_key=key, channel_id=channel).first():
        raise AlertError(f"That channel already follows {name}.", 409, "duplicate")
    row = SocialAlert(guild_id=guild.id, created_by=user_id, kind=kind, source_key=key, name=name[:120],
                      channel_id=channel, role_id=role, template=template, next_check_at=datetime.utcnow())
    db.add(row)
    db.commit()
    return row


def get(db, guild_id, alert_id) -> SocialAlert:
    row = _rows(db, guild_id).filter_by(id=alert_id).first()
    if row is None:
        raise AlertError("That alert doesn't exist any more.", 404, "not_found")
    return row


def update(db, guild, row, body) -> SocialAlert:
    if "role_id" in body:
        row.role_id = _role(guild, body["role_id"])
    if "template" in body:
        row.template = _text(body["template"])
    if "channel_id" in body and str(body["channel_id"]) != str(row.channel_id):
        row.channel_id = _channel(db, guild, body["channel_id"])
    if "active" in body and bool(body["active"]) != row.active:
        if body["active"]:
            _check_limit(db, guild.id, but=row.id)
            row.seen = None                     # start again from now: no backlog
            row.failures, row.last_error, row.next_check_at = 0, None, datetime.utcnow()
        row.active = bool(body["active"])
    db.commit()
    return row


def send(db, guild, row, post):
    """(ok, error for the owner, permanent)."""
    content = feeds.render(row.kind, row.template, row.name, post)
    try:
        discord_api.post_message(row.channel_id, bot_token_for(db, guild),
                                 f"<@&{row.role_id}> {content}" if row.role_id else content,
                                 ping_role=row.role_id)
        return True, "", False
    except requests.HTTPError as exc:
        code = exc.response.status_code if exc.response is not None else 0
        if code == 404:
            return False, "The channel doesn't exist any more.", True
        if code in (401, 403):
            return False, "The bot can't post in that channel. Give it View Channel and Send Messages there.", True
        return False, f"Discord didn't accept the message ({code}).", False
    except requests.RequestException:
        return False, "Discord didn't answer.", False


def send_test(db, guild, row):
    ok, error, _ = send(db, guild, row, feeds.sample_post(row.kind))
    if not ok:
        raise AlertError(error, 502, "discord")


# ── Checking ─────────────────────────────────────────────────────────────────

def _failed(db, row, guild, error, fatal, now):
    """Wait longer after each failure, then pause the alert and tell the owner once."""
    row.failures = (row.failures or 0) + 1
    row.last_error = str(error)[:300]
    if not fatal and row.failures < feeds.MAX_TRIES:
        row.next_check_at = now + timedelta(minutes=feeds.WAITS_MIN[row.failures - 1])
    else:
        row.active = False
        if guild.owner_id:
            import access
            access.notify(db, guild.owner_id, f"Alerts for {row.name} are paused"[:120],
                          f"In {guild.name}: {row.last_error} Switch the alert on again when it's fixed.", "warning")
    db.commit()


def _apply(db, row, result, now) -> int:
    """Announce what's new for one alert. Returns the number of messages sent."""
    guild = db.get(Guild, row.guild_id)
    if guild is None or not guild.is_served:
        row.active, row.last_error = False, "The bot is no longer in this server."
        db.commit()
        return 0
    if isinstance(result, feeds.FeedError):
        _failed(db, row, guild, result, result.fatal, now)
        return 0
    new, skipped = feeds.pick_new(row.kind, result, row.seen, now, row.last_posted_at)
    row.seen = feeds.remember(row.seen, skipped)
    sent = 0
    for post in new:
        # Marked before sending: if this process dies here one post is missed, never doubled.
        before = list(row.seen)
        row.seen = feeds.remember(before, [post.id])
        db.commit()
        ok, error, permanent = send(db, guild, row, post)
        if not ok:
            row.seen = before
            _failed(db, row, guild, error, permanent, now)
            return sent
        sent += 1
        row.last_posted_at = now
    row.failures, row.last_error = 0, None
    db.commit()
    return sent


def run_due(now: datetime | None = None) -> dict:
    """Check every alert whose time has come. Each source is read once for everyone following it."""
    stats = {"checked": 0, "sent": 0}
    if not feeds.enabled():
        return stats
    now = now or datetime.utcnow()
    db = SessionLocal()
    try:
        due = (db.query(SocialAlert.id, SocialAlert.kind)
               .filter(SocialAlert.active.is_(True), SocialAlert.next_check_at <= now)
               .order_by(SocialAlert.next_check_at).limit(CHECKS_PER_RUN).all())
        claimed = []
        for alert_id, kind in due:
            # The claim: only one process gets to move this row's time forward.
            if (db.query(SocialAlert)
                    .filter(SocialAlert.id == alert_id, SocialAlert.active.is_(True), SocialAlert.next_check_at <= now)
                    .update({"next_check_at": now + timedelta(minutes=feeds.EVERY_MIN[kind])}, synchronize_session=False)):
                claimed.append(alert_id)
            db.commit()
        if not claimed:
            return stats
        keys = {r.id: (r.kind, r.source_key, x_key(db.get(Guild, r.guild_id)) if r.kind == "x" else "")
                for r in db.query(SocialAlert).filter(SocialAlert.id.in_(claimed)).all()}
        db.commit()                             # no transaction stays open while we wait for websites
        found = feeds.fetch_many(keys.values())
        for alert_id, source in keys.items():
            try:
                row = db.get(SocialAlert, alert_id, populate_existing=True)
                if row is None or not row.active:
                    continue
                stats["checked"] += 1
                stats["sent"] += _apply(db, row, found[source], now)
            except Exception:  # noqa: BLE001
                db.rollback()
                log.exception("social alert %s failed", alert_id)
        return stats
    finally:
        db.close()
        SessionLocal.remove()
