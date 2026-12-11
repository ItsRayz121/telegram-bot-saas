"""Upsert Discord guild/channel/role state into Guildizer's DB.

The bot (bot.py) owns this sync: it has the gateway cache and fires the calls on
ready / guild join / guild remove. The Flask API just reads the resulting rows.
Functions take a live SQLAlchemy session and discord.py objects; the caller
commits. No Telegizer imports.
"""
from __future__ import annotations

import contextlib
import logging
import os
from datetime import datetime

from models import Channel, Guild, Role, User

log = logging.getLogger("guildizer.guild_sync")


def _savepoints_enabled() -> bool:
    # Kill switch: GUILD_SYNC_SAVEPOINTS=0 restores the old all-or-nothing sync.
    return os.getenv("GUILD_SYNC_SAVEPOINTS", "1") != "0"


@contextlib.contextmanager
def _step(db):
    """Run one sync part in its own savepoint so a failure there cannot undo the others."""
    if _savepoints_enabled():
        with db.begin_nested():
            yield
    else:
        yield


# Since 2026-11-16 Discord sends bots a placeholder for every channel they can't view:
# this name, no topic, and a single "@everyone may not view" overwrite. Over REST those
# channels are left out completely. Neither may be stored, or restored, as real data.
HIDDEN_NAME = "___hidden___"


def is_hidden(channel, me) -> bool:
    """Is this gateway channel only a placeholder? The placeholder denies View Channel, so
    the bot's computed permission says it (discord.py 2.4 doesn't expose Discord's flag)."""
    if me is None:
        return getattr(channel, "name", None) == HIDDEN_NAME
    return not channel.permissions_for(me).view_channel


def upsert_guild(db, dguild) -> Guild:
    """Create/update the Guild row from a discord.Guild and mark the bot present."""
    guild = db.get(Guild, dguild.id)
    if guild is None:
        guild = Guild(id=dguild.id)
        db.add(guild)
    guild.name = dguild.name
    guild.icon = dguild.icon.key if dguild.icon else None
    guild.bot_present = True
    guild.bot_removed_at = None          # back in: no "Bot removed" badge
    guild.member_count = getattr(dguild, "member_count", 0) or 0
    # guilds.owner_id is a FK to users — the Discord owner often has never logged
    # in to the dashboard. Setting it blindly aborted the whole sync (no channels,
    # roles or member count). auth.py fills it in when the owner first logs in.
    if dguild.owner_id and guild.owner_id is None and db.get(User, dguild.owner_id) is not None:
        guild.owner_id = dguild.owner_id
    guild.synced_at = datetime.utcnow()
    return guild


def sync_channels(db, dguild) -> None:
    """Replace the guild's channels with the ones the bot can see. Hidden ones are
    skipped, which matches what the REST sync below gets from Discord."""
    current_ids = set()
    me = getattr(dguild, "me", None)
    for ch in dguild.channels:
        if is_hidden(ch, me):
            continue
        current_ids.add(ch.id)
        row = db.get(Channel, ch.id)
        if row is None:
            row = Channel(id=ch.id, guild_id=dguild.id)
            db.add(row)
        row.guild_id = dguild.id
        row.name = getattr(ch, "name", None)
        row.type = int(ch.type.value) if hasattr(ch.type, "value") else int(ch.type)
        row.position = getattr(ch, "position", 0) or 0
        row.parent_id = ch.category_id if getattr(ch, "category_id", None) else None
        row.synced_at = datetime.utcnow()

    _prune(db, Channel, dguild.id, current_ids)


def sync_roles(db, dguild) -> None:
    """Replace the guild's roles with its current gateway role set."""
    current_ids = set()
    for role in dguild.roles:
        current_ids.add(role.id)
        row = db.get(Role, role.id)
        if row is None:
            row = Role(id=role.id, guild_id=dguild.id)
            db.add(row)
        row.guild_id = dguild.id
        row.name = role.name
        row.color = role.color.value if role.color else 0
        row.position = role.position
        row.permissions = str(role.permissions.value)
        row.managed = role.managed
        row.mentionable = role.mentionable
        row.synced_at = datetime.utcnow()

    _prune(db, Role, dguild.id, current_ids)


# --- REST-based sync (used by the Flask API, which has no gateway cache) -------
# The web process can't see discord.py guild objects, so these upsert from the
# raw REST JSON (GET /guilds/{id}/roles and /channels). Same shape as the gateway
# sync above; caller commits.
def sync_channels_rest(db, guild_id: int, channels_json: list[dict]) -> None:
    current_ids = set()
    for ch in channels_json:
        cid = int(ch["id"])
        current_ids.add(cid)
        row = db.get(Channel, cid)
        if row is None:
            row = Channel(id=cid, guild_id=guild_id)
            db.add(row)
        row.guild_id = guild_id
        row.name = ch.get("name")
        row.type = int(ch.get("type", 0))
        row.position = int(ch.get("position", 0) or 0)
        row.parent_id = int(ch["parent_id"]) if ch.get("parent_id") else None
        row.synced_at = datetime.utcnow()
    _prune(db, Channel, guild_id, current_ids)


def sync_roles_rest(db, guild_id: int, roles_json: list[dict]) -> None:
    current_ids = set()
    for role in roles_json:
        rid = int(role["id"])
        current_ids.add(rid)
        row = db.get(Role, rid)
        if row is None:
            row = Role(id=rid, guild_id=guild_id)
            db.add(row)
        row.guild_id = guild_id
        row.name = role.get("name")
        row.color = int(role.get("color", 0) or 0)
        row.position = int(role.get("position", 0) or 0)
        row.permissions = str(role.get("permissions", "0"))
        row.managed = bool(role.get("managed"))
        row.mentionable = bool(role.get("mentionable"))
        row.synced_at = datetime.utcnow()
    _prune(db, Role, guild_id, current_ids)


def _prune(db, model, guild_id: int, keep_ids: set[int]) -> None:
    for row in db.query(model).filter(model.guild_id == guild_id).all():
        if row.id not in keep_ids:
            db.delete(row)


def mark_sync(db, guild_id: int, status: str, code: str | None = None,
              detail: str | None = None) -> None:
    """Record the outcome of the last sync on the guild row (caller commits)."""
    guild = db.get(Guild, guild_id)
    if guild is None:
        return
    guild.sync_status = status
    guild.sync_error_code = code
    guild.sync_error_detail = (detail or "")[:300] or None
    if status == "ok":
        guild.synced_at = datetime.utcnow()


def record_failure(guild_id: int, code: str, detail: str) -> None:
    """Persist a failure in a fresh session (used when the main transaction is unusable)."""
    from database import SessionLocal
    db = SessionLocal()
    try:
        mark_sync(db, guild_id, "failed", code, detail)
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        log.exception("could not record sync failure for guild %s", guild_id)
    finally:
        db.close()
        SessionLocal.remove()


def full_sync(db, dguild) -> tuple[str, str | None]:
    """Sync the guild row + channels + roles. Each part is isolated: if roles fail the
    channels (and member count) are still saved and the guild is marked 'partial'.
    Returns (status, first_error_code). Caller commits."""
    failures: list[tuple[str, str]] = []

    try:
        with _step(db):
            upsert_guild(db, dguild)
    except Exception as exc:  # noqa: BLE001
        log.exception("[GS-100] guild record failed for %s", dguild.id)
        db.rollback()
        record_failure(dguild.id, "GS-100", f"{type(exc).__name__}: {exc}")
        return "failed", "GS-100"

    for code, fn in (("GS-200", sync_channels), ("GS-300", sync_roles)):
        try:
            with _step(db):
                fn(db, dguild)
        except Exception as exc:  # noqa: BLE001
            log.exception("[%s] sync step %s failed for guild %s", code, fn.__name__, dguild.id)
            failures.append((code, f"{type(exc).__name__}: {exc}"))

    if not failures:
        mark_sync(db, dguild.id, "ok")
        return "ok", None
    status = "partial" if len(failures) < 2 else "failed"
    mark_sync(db, dguild.id, status, failures[0][0], "; ".join(d for _, d in failures))
    return status, failures[0][0]


def mark_bot_left(db, guild_id: int) -> None:
    guild = db.get(Guild, guild_id)
    if guild is not None:
        guild.bot_present = False
        guild.synced_at = datetime.utcnow()
