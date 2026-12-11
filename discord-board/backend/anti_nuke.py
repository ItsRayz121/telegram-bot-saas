"""Anti-nuke guard: stop a compromised admin (or rogue bot) from wrecking the
server. Both lineages.

Listens to the live audit-log feed (on_audit_log_entry_create), which names who
did what without an extra API call, and counts destructive actions per executor in
sliding windows: bans, kicks and prunes, channel/role deletions, webhook, channel
and role creation, and handing out admin-level permissions. When one executor
crosses a threshold inside the window, the guard responds (strip elevated roles /
ban / alert only) and alerts admins. The guild owner, this bot itself, and
whitelisted user ids are exempt.

Needs View Audit Log: without it Discord sends no entries and nothing is counted,
so the permission is part of the invite and is reported when missing
(channel_access.GUILD_NEEDS).

Detection state is per-process (same trade-off as raid_guard): a restart
resets the windows, which only means a nuke must re-cross the threshold.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque

import discord

import admin_alerts
import governor
import protection
from database import SessionLocal

log = logging.getLogger("guildizer.antinuke")

# kind -> threshold key in the anti_nuke settings section (0 = not watched)
KINDS = {
    "ban": "max_bans",
    "kick": "max_kicks",
    "channel_delete": "max_channel_deletes",
    "role_delete": "max_role_deletes",
    "webhook_create": "max_webhook_creates",
    "channel_create": "max_channel_creates",
    "role_create": "max_role_creates",
    "admin_grant": "max_admin_grants",
}

_A = discord.AuditLogAction
_DIRECT = {
    _A.ban: "ban", _A.kick: "kick",
    _A.channel_delete: "channel_delete", _A.role_delete: "role_delete",
    _A.webhook_create: "webhook_create", _A.channel_create: "channel_create",
    _A.role_create: "role_create",
}

_TRIP_COOLDOWN_SECONDS = 600   # one response per executor per 10 minutes

_events: dict[tuple[int, int, str], deque] = {}   # (gid, uid, kind) -> deque[monotonic ts]
_tripped: dict[tuple[int, int], float] = {}        # (gid, uid) -> monotonic ts


_ELEVATED_PERMS = (
    "administrator", "manage_guild", "manage_roles", "manage_channels",
    "manage_webhooks", "ban_members", "kick_members", "moderate_members",
)


def _elevated(perms) -> bool:
    return any(getattr(perms, p, False) for p in _ELEVATED_PERMS)


def classify(entry) -> list[tuple[str, int]]:
    """What an audit-log entry counts as: [(kind, how many)]. Empty = not watched."""
    action = entry.action
    out = []
    if action in _DIRECT:
        out.append((_DIRECT[action], 1))
    elif action is _A.member_prune:
        out.append(("kick", max(1, int(getattr(entry.extra, "members_removed", 1) or 1))))
    if action in (_A.role_create, _A.role_update):
        # only permissions that were not there before: renaming an admin role is fine
        new = getattr(entry.after, "permissions", None)
        old = getattr(entry.before, "permissions", None) or discord.Permissions.none()
        if new is not None and _elevated(discord.Permissions(new.value & ~old.value)):
            out.append(("admin_grant", 1))
    elif action is _A.member_role_update:
        added = getattr(entry.after, "roles", None) or []
        if any(_elevated(r.permissions) for r in added if isinstance(r, discord.Role)):
            out.append(("admin_grant", 1))
    return out


def note(guild_id: int, executor_id: int, kind: str, cfg: dict, count: int = 1) -> bool:
    """Record a destructive action (count > 1 for a prune). Returns True only on the
    call that crosses the executor's threshold (so the caller responds exactly once)."""
    configured = int(cfg.get(KINDS[kind]) or 0)
    if configured <= 0:
        return False
    now = time.monotonic()
    trip_at = _tripped.get((guild_id, executor_id))
    if trip_at is not None and now - trip_at < _TRIP_COOLDOWN_SECONDS:
        return False
    window = max(10, int(cfg.get("window_seconds") or 300))
    limit = configured if kind == "admin_grant" else max(2, configured)
    dq = _events.setdefault((guild_id, executor_id, kind), deque())
    dq.extend([now] * min(count, 1000))
    while dq and dq[0] < now - window:
        dq.popleft()
    if len(dq) >= limit:
        _tripped[(guild_id, executor_id)] = now
        dq.clear()
        return True
    return False


def _exempt(client, guild: discord.Guild, executor_id: int, cfg: dict) -> bool:
    if client.user and executor_id == client.user.id:
        return True
    if executor_id == guild.owner_id:
        return True
    return str(executor_id) in [str(u) for u in (cfg.get("whitelist_user_ids") or [])]


def _log_event(guild_id: int, action: str, user_id: int, username, detail: str) -> None:
    db = SessionLocal()
    try:
        protection.log_event(db, guild_id, "anti_nuke", action,
                             user_id=user_id, username=username, detail=detail)
        # Dashboard alert for the server owner (in-app bell + web push). Best-effort.
        try:
            import access
            from models import Guild
            guild_row = db.get(Guild, guild_id)
            if guild_row and guild_row.owner_id:
                access.notify(db, guild_row.owner_id, "🧨 Anti-nuke triggered",
                              (detail or "Destructive admin activity was contained.")[:480],
                              "error")
        except Exception:  # noqa: BLE001
            pass
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        log.exception("anti-nuke event log failed for guild %s", guild_id)
    finally:
        db.close()
        SessionLocal.remove()


_KIND_LABEL = {
    "ban": "mass bans", "kick": "mass kicks",
    "channel_delete": "mass channel deletions", "role_delete": "mass role deletions",
    "webhook_create": "mass webhook creation", "channel_create": "mass channel creation",
    "role_create": "mass role creation", "admin_grant": "handing out admin permissions",
}


async def respond(client, guild: discord.Guild, executor_id: int,
                  kind: str, cfg: dict, full_cfg: dict | None = None) -> None:
    """Threshold crossed: contain the executor per the configured action and
    alert admins."""
    member = guild.get_member(executor_id)
    if member is None:               # not cached (large server, just restarted)
        fetched = await governor.safe(guild.fetch_member(executor_id), what="anti-nuke member lookup")
        member = fetched or None
    name = str(member) if member else str(executor_id)
    action = cfg.get("action") or "strip_roles"
    taken = "alerted" if action == "alert_only" else "failed"

    if action == "ban":
        if await governor.safe(
            guild.ban(discord.Object(id=executor_id),
                      reason=f"Guildizer anti-nuke: {_KIND_LABEL[kind]}",
                      delete_message_days=0),
            what="anti-nuke ban",
        ):
            taken = "banned"
    elif action == "strip_roles" and member is not None:
        # Discord refuses roles above the bot's own and bot-managed ones; asking for
        # them would abort the whole removal, so take every role we can.
        top = guild.me.top_role if guild.me else None
        elevated = [r for r in member.roles if not r.is_default() and _elevated(r.permissions)]
        ours = [r for r in elevated if not r.managed and (top is None or r < top)]
        if ours and await governor.safe(
            member.remove_roles(*ours, reason=f"Guildizer anti-nuke: {_KIND_LABEL[kind]}"),
            what="anti-nuke role strip",
        ):
            taken = "stripped_roles" if len(ours) == len(elevated) else "partly_stripped"

    detail = f"{_KIND_LABEL[kind]} threshold crossed; response: {taken}"
    await asyncio.to_thread(_log_event, guild.id, taken, executor_id,
                            str(member) if member else None, detail)

    await admin_alerts.post(guild, full_cfg or {}, "nuke",
                            f"Anti-nuke triggered by **{name}** (`{executor_id}`) — "
                            f"{_KIND_LABEL[kind]}; response: {taken}.")

    ch_id = cfg.get("alert_channel_id")
    channel = guild.get_channel(int(ch_id)) if ch_id else guild.system_channel
    if channel is None or not hasattr(channel, "send"):
        return
    verb = {
        "banned": "I **banned** them",
        "stripped_roles": "I **removed their elevated roles**",
        "partly_stripped": ("I removed some of their elevated roles, but at least one is above mine "
                            "or belongs to a bot — **remove it yourself now**"),
        "failed": ("I **could not** contain them (their role is above mine, or it belongs to a bot) — "
                   "**remove their access yourself now**"),
        "alerted": "No automatic action is configured — review them now",
    }[taken]
    await governor.safe(channel.send(
        f"🧨 **Anti-nuke triggered** — **{name}** (`{executor_id}`) performed "
        f"{_KIND_LABEL[kind]} within the detection window. {verb}. "
        "Review the audit log and the dashboard's Protection Activity feed."
    ), what="anti-nuke alert")


async def handle_entry(client, entry) -> None:
    """One live audit-log entry: classify it, count it, respond on trip.
    Caller has already checked serves()."""
    found = classify(entry)
    executor_id = entry.user_id
    if not found or executor_id is None:
        return
    guild = entry.guild
    cfg_full = await asyncio.to_thread(_load_cfg, guild.id)
    cfg = (cfg_full or {}).get("anti_nuke") or {}
    if not cfg.get("enabled") or _exempt(client, guild, executor_id, cfg):
        return
    for kind, count in found:
        if note(guild.id, executor_id, kind, cfg, count):
            await respond(client, guild, executor_id, kind, cfg, full_cfg=cfg_full)
            return


def _load_cfg(guild_id: int) -> dict | None:
    db = SessionLocal()
    try:
        return protection.load_snapshot(db, guild_id)
    finally:
        db.close()
        SessionLocal.remove()
