"""Live counters: locked voice channels whose name shows a number, such as "Members: 1,204".
Made from the dashboard, renamed by the official bot's worker with the serving bot's token,
for official and custom-bot servers.

Discord allows about two renames per channel every 10 minutes, so a counter is renamed at
most once per 10 minutes and only when its number changed.

Kill switch: COUNTERS_ENABLED=0 stops new counters and renames.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta

import requests

import discord_api
from channel_access import VIEW_CHANNEL
from database import SessionLocal
from models import Guild, ServerCounter
from social_alerts import AlertError as CounterError
from team_direct import bot_token_for

log = logging.getLogger(__name__)

KINDS = {"members": "Members", "online": "Online", "boosts": "Boosts", "role": "Role"}
MAX_PER_SERVER = 5
EVERY = timedelta(minutes=10)
MAX_TRIES = 4
CONNECT = 1 << 20
LABEL_MAX = 60


def enabled() -> bool:
    return os.environ.get("COUNTERS_ENABLED", "1").strip().lower() not in ("0", "false", "off", "no")


def _rows(db, guild_id):
    return db.query(ServerCounter).filter(ServerCounter.guild_id == guild_id)


def overview(db, guild) -> dict:
    return {"counters": [c.to_dict() for c in _rows(db, guild.id).order_by(ServerCounter.id)],
            "limit": MAX_PER_SERVER, "kill_switch": not enabled()}


def get(db, guild_id, counter_id) -> ServerCounter:
    row = _rows(db, guild_id).filter(ServerCounter.id == counter_id).first()
    if row is None:
        raise CounterError("That counter doesn't exist.", 404, "not_found")
    return row


def title(label, value) -> str:
    return f"{label}: {value:,}"


def _values(guild_id, token, kinds) -> dict:
    """{"members": n, "online": n, "boosts": n, "role": {role_id: n}}, only what is needed."""
    out = {}
    if kinds - {"role"}:
        g = discord_api.get_guild_counts(guild_id, token)
        out.update(members=int(g.get("approximate_member_count") or 0), online=int(g.get("approximate_presence_count") or 0),
                   boosts=int(g.get("premium_subscription_count") or 0))
    if "role" in kinds:
        out["role"] = {str(k): int(v) for k, v in discord_api.get_role_member_counts(guild_id, token).items()}
    return out


def _value(row, values) -> int:
    return values["role"].get(str(row.role_id), 0) if row.kind == "role" else values[row.kind]


def _problem(exc) -> tuple[str, bool]:
    """(text for the owner, permanent)."""
    if getattr(getattr(exc, "response", None), "status_code", 0) in (401, 403):
        return "The bot needs Manage Channels, View Channels and Connect.", True
    return "Discord didn't answer. Try again in a minute.", False


def create(db, guild, body) -> ServerCounter:
    if not enabled():
        raise CounterError("Counters are paused for maintenance.", 503, "paused")
    if not guild.is_served:
        raise CounterError("Add the bot to this server first.", 409, "no_bot")
    kind = body.get("kind")
    if kind not in KINDS:
        raise CounterError("Choose what to count.")
    if _rows(db, guild.id).count() >= MAX_PER_SERVER:
        raise CounterError(f"A server can have {MAX_PER_SERVER} counters.", 409, "limit")
    label, role_id, token = " ".join(str(body.get("label") or "").split()), None, bot_token_for(db, guild)
    try:
        if kind == "role":
            role = next((r for r in discord_api.get_guild_roles(guild.id, token)
                         if str(r["id"]) == str(body.get("role_id") or "") and str(r["id"]) != str(guild.id)), None)
            if role is None:
                raise CounterError("Choose a role.")
            role_id, label = int(role["id"]), label or role["name"]
        row = ServerCounter(guild_id=guild.id, kind=kind, role_id=role_id, label=(label or KINDS[kind])[:LABEL_MAX], tries=0)
        row.value = _value(row, _values(guild.id, token, {kind}))
        bot_id = discord_api.get_self_id(token)
        # Everyone sees it and nobody can join. The bot keeps Connect, which Discord needs
        # before it lets a bot rename a voice channel.
        made = discord_api.create_voice_channel(guild.id, title(row.label, row.value), [
            {"id": str(guild.id), "type": 0, "allow": str(VIEW_CHANNEL), "deny": str(CONNECT)},
            {"id": str(bot_id), "type": 1, "allow": str(VIEW_CHANNEL | CONNECT), "deny": "0"}], token, "Live counter")
    except requests.RequestException as exc:
        raise CounterError(_problem(exc)[0], 502, "discord")
    row.channel_id, row.checked_at = int(made["id"]), datetime.utcnow()
    db.add(row)
    db.commit()
    return row


def remove(db, guild, row) -> None:
    """Delete the counter and the channel the bot made for it."""
    try:
        discord_api.delete_channel(row.channel_id, bot_token_for(db, guild), "Live counter removed")
    except requests.RequestException as exc:
        # Otherwise the dashboard would forget a channel that is still there with an old number.
        if guild.is_served:
            raise CounterError(f"The channel wasn't deleted. {_problem(exc)[0]}", 502, "discord")
    db.delete(row)
    db.commit()


def resume(db, guild, row) -> None:
    """Try again, pressed by staff after fixing the problem."""
    row.problem, row.tries = None, 0
    db.commit()
    _update(db, guild, [row], datetime.utcnow())


def _failed(db, guild, rows, exc):
    text, permanent = _problem(exc)
    stopped = False
    for r in rows:
        r.tries = (r.tries or 0) + 1
        if permanent or r.tries >= MAX_TRIES:
            r.problem, stopped = text, True
    if stopped and guild.owner_id:
        import access
        access.notify(db, guild.owner_id, "A live counter stopped", f"In {guild.name}: {text}", "warning")


def _update(db, guild, rows, now) -> int:
    """Rename the channels whose number changed. Returns how many."""
    token, renamed = bot_token_for(db, guild), 0
    for r in rows:
        r.checked_at = now
    db.commit()                         # saved first, so an error can't make it rename in a tight loop
    try:
        values = _values(guild.id, token, {r.kind for r in rows})
    except requests.RequestException as exc:
        _failed(db, guild, rows, exc)
        db.commit()
        return 0
    for r in rows:
        value = _value(r, values)
        if value != r.value:
            try:
                discord_api.rename_channel(r.channel_id, title(r.label, value), token)
            except requests.RequestException as exc:
                if getattr(getattr(exc, "response", None), "status_code", 0) == 404:
                    db.delete(r)        # staff deleted the channel in Discord
                else:
                    _failed(db, guild, [r], exc)
                continue
            r.value = value
            renamed += 1
        r.tries = 0
    db.commit()
    return renamed


def run_due(now: datetime | None = None) -> int:
    if not enabled():
        return 0
    now = now or datetime.utcnow()
    db, renamed = SessionLocal(), 0
    try:
        servers: dict[int, list[int]] = {}
        for cid, gid in (db.query(ServerCounter.id, ServerCounter.guild_id)
                         .filter(ServerCounter.problem.is_(None), ServerCounter.checked_at <= now - EVERY)
                         .order_by(ServerCounter.checked_at).limit(300)):
            servers.setdefault(gid, []).append(cid)
        for gid, ids in servers.items():
            try:
                guild, rows = db.get(Guild, gid), _rows(db, gid).filter(ServerCounter.id.in_(ids)).all()
                if guild is None or not guild.is_served:
                    for r in rows:
                        r.checked_at = now      # no bot there now: look again in 10 minutes
                    db.commit()
                    continue
                renamed += _update(db, guild, rows, now)
            except Exception:  # noqa: BLE001
                db.rollback()
                log.exception("counters failed in %s", gid)
        return renamed
    finally:
        db.close()
        SessionLocal.remove()
