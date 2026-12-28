"""Guild/server endpoints for the dashboard (Phase 1).

  GET /api/guilds                 -> the user's manageable servers (+ bot status)
  GET /api/guilds/<id>            -> one server's detail (channels + roles)
  GET /api/guilds/<id>/invite     -> the bot-invite OAuth2 URL for that server
  GET /api/guilds/<id>/pulse      -> live header bits (bot online, counts, latest mod actions)

All endpoints require a logged-in session (login_required sets g.user_id/g.db).
"""
from __future__ import annotations

import logging
from urllib.parse import urlencode

from flask import Blueprint, g, jsonify

import discord_api
import access
import account_link
import guild_pulse
import guild_sync
import plan_limits
import sync_errors
from auth import login_required
from config import Config
from models import Channel, CustomBot, Guild, Role, UserGuild

log = logging.getLogger("guildizer.guilds_api")

guilds_bp = Blueprint("guilds", __name__)


def _build_invite_url(guild_id: int | None = None) -> str:
    """Where every dashboard "Add to server" button goes: the one-click route that signs
    in AND adds the bot, then lands on the server's dashboard (auth.discord_add)."""
    base = Config.DISCORD_REDIRECT_URI.rsplit("/auth/", 1)[0]
    url = f"{base}/auth/discord/add"
    return f"{url}?{urlencode({'guild_id': str(guild_id)})}" if guild_id is not None else url


def _guild_dict(guild: Guild) -> dict:
    """The server with the plan that really applies to it (its own Pro, the owner's Pro,
    or a paid Telegizer plan under its own name), so every page shows the same plan."""
    data = guild.to_dict()
    if guild.is_served:
        data["plan"] = plan_limits.shown_plan(g.db, guild)
        data["is_pro"] = data["plan"] != "free"
    return data


@guilds_bp.get("/api/guilds")
@login_required
def list_guilds():
    """Servers the user can manage, each annotated with whether the bot is in it."""
    # Re-read the list from Discord when it is older than 12 h (stored refresh token),
    # so a linked account stays correct without ever reconnecting. Never raises.
    from auth import _sync_memberships
    account_link.refresh_memberships_if_stale(g.db, g.user_id, _sync_memberships)
    rows = (
        g.db.query(UserGuild, Guild)
        .join(Guild, UserGuild.guild_id == Guild.id)
        .filter(UserGuild.user_id == g.user_id, UserGuild.can_manage.is_(True))
        .all()
    )
    my_bots = {b for (b,) in g.db.query(CustomBot.id).filter(CustomBot.owner_user_id == g.user_id)}
    out = []
    seen = set()
    for membership, guild in rows:
        data = _guild_dict(guild)
        data["is_owner"] = bool(membership.is_owner)
        # Not mine: the dashboard lists the server itself, since it can't list it under the bot.
        data["others_bot"] = guild.custom_bot_id is not None and guild.custom_bot_id not in my_bots
        if not guild.is_served:
            data["invite_url"] = _build_invite_url(guild.id)
        out.append(data)
        seen.add(guild.id)
    # guilds granted via a team seat (Phase 18) or a whole-bot share
    import bot_sharing
    bot_sharing.refresh_sharers(g.db, g.user_id, _sync_memberships)
    for gid in access.team_guild_ids(g.db, g.user_id):
        if gid in seen:
            continue
        guild = g.db.get(Guild, gid)
        if guild is None:
            continue
        data = _guild_dict(guild)
        data["is_owner"] = False
        data["via_team"] = True
        data["your_role"] = access.team_role(g.db, g.user_id, gid)
        out.append(data)
    # bot-present servers first, then alphabetical
    out.sort(key=lambda d: (not d["bot_present"], (d["name"] or "").lower()))
    return jsonify(guilds=out, invite_url=_build_invite_url(),
                   full_access_invite=Config.full_access_invite_enabled())


@guilds_bp.get("/api/guilds/<int:guild_id>")
@login_required
def guild_detail(guild_id: int):
    if not access.can_manage_guild(g.db, g.user_id, guild_id):
        return jsonify(error="forbidden"), 403

    guild = g.db.get(Guild, guild_id)
    if guild is None:
        return jsonify(error="not_found"), 404

    # Team-seat users have no UserGuild row — they're never the owner.
    membership = g.db.get(UserGuild, {"user_id": g.user_id, "guild_id": guild_id})

    channels = (
        g.db.query(Channel)
        .filter(Channel.guild_id == guild_id)
        .order_by(Channel.position)
        .all()
    )
    roles = (
        g.db.query(Role)
        .filter(Role.guild_id == guild_id)
        .order_by(Role.position.desc())
        .all()
    )

    data = _guild_dict(guild)
    data["is_owner"] = bool(membership.is_owner) if membership is not None else False
    data["your_role"] = access.role_for_ui(g.db, g.user_id, guild_id)    # owner | manager | viewer
    data["channels"] = [c.to_dict() for c in channels]
    data["roles"] = [r.to_dict() for r in roles]
    bot = g.db.get(CustomBot, guild.custom_bot_id) if guild.custom_bot_id else None
    data["bot"] = {"name": bot.bot_username, "avatar_url": bot.avatar_url()} if bot else None
    if not guild.is_served:
        data["invite_url"] = _build_invite_url(guild_id)
    data["full_access_invite"] = Config.full_access_invite_enabled()
    return jsonify(data)


@guilds_bp.post("/api/guilds/<int:guild_id>/resync")
@login_required
def resync_guild(guild_id: int):
    """Pull the live channel + role list from Discord (REST) and refresh the DB,
    so roles/channels created in Discord after the last gateway sync appear in
    the dashboard without waiting for the bot to re-sync."""
    if not access.can_manage_guild(g.db, g.user_id, guild_id):
        return jsonify(error="forbidden"), 403
    guild = g.db.get(Guild, guild_id)
    if guild is None:
        return jsonify(error="not_found"), 404
    if not guild.is_served:
        return jsonify(error="bot_not_in_server"), 409
    # A guild served by a customer's white-label bot is invisible to the official
    # bot's token (404/403) — use the serving bot's own token.
    token = None
    if guild.custom_bot_id is not None:
        import crypto
        from models import CustomBot
        cb = g.db.get(CustomBot, guild.custom_bot_id)
        token = crypto.decrypt_token(cb.token_encrypted) if cb is not None else None
        if token is None:
            guild_sync.mark_sync(g.db, guild_id, "failed", "GS-406", "token decrypt failed")
            g.db.commit()
            return _resync_response(guild, 502)

    # Each part is fetched and saved on its own so one failing call doesn't lose the rest.
    failures: list[tuple[str, str]] = []
    for label, fetch, save in (
        ("channels", discord_api.get_guild_channels, guild_sync.sync_channels_rest),
        ("roles", discord_api.get_guild_roles, guild_sync.sync_roles_rest),
    ):
        try:
            save(g.db, guild_id, fetch(guild_id, token))
            g.db.commit()
        except Exception as exc:  # noqa: BLE001
            g.db.rollback()
            code = sync_errors.classify_rest_error(exc)
            if code == "GS-900" and not hasattr(exc, "response"):
                code = "GS-200" if label == "channels" else "GS-300"
            log.warning("[%s] resync %s failed for guild %s: %s", code, label, guild_id, exc)
            failures.append((code, f"{label}: {type(exc).__name__}: {exc}"))
    try:  # best-effort: member count shown on the dashboard header
        info = discord_api.get_guild_counts(guild_id, token)
        count = info.get("approximate_member_count")
        if count:
            guild = g.db.get(Guild, guild_id)
            guild.member_count = int(count)
            g.db.commit()
    except Exception:  # noqa: BLE001
        g.db.rollback()

    if not failures:
        guild_sync.mark_sync(g.db, guild_id, "ok")
    else:
        status = "partial" if len(failures) < 2 else "failed"
        guild_sync.mark_sync(g.db, guild_id, status, failures[0][0],
                             "; ".join(d for _, d in failures))
    g.db.commit()
    guild = g.db.get(Guild, guild_id)
    return _resync_response(guild, 502 if len(failures) >= 2 else 200)


def _resync_response(guild: Guild, status: int):
    channels = (
        g.db.query(Channel).filter(Channel.guild_id == guild.id).order_by(Channel.position).all()
    )
    roles = (
        g.db.query(Role).filter(Role.guild_id == guild.id).order_by(Role.position.desc()).all()
    )
    return jsonify(
        channels=[c.to_dict() for c in channels],
        roles=[r.to_dict() for r in roles],
        member_count=guild.member_count or 0,
        sync=guild.sync_info(),
    ), status


@guilds_bp.get("/api/guilds/<int:guild_id>/invite")
@login_required
def guild_invite(guild_id: int):
    if not access.can_manage_guild(g.db, g.user_id, guild_id):
        return jsonify(error="forbidden"), 403
    return jsonify(invite_url=_build_invite_url(guild_id))


@guilds_bp.get("/api/guilds/<int:guild_id>/pulse")
@login_required
def guild_pulse_route(guild_id: int):
    """Polled about once a minute by an open dashboard (see guild_pulse.py)."""
    if not Config.live_pulse_enabled():
        return jsonify(error="disabled"), 404
    if not access.can_manage_guild(g.db, g.user_id, guild_id):
        return jsonify(error="forbidden"), 403
    guild = g.db.get(Guild, guild_id)
    if guild is None:
        return jsonify(error="not_found"), 404
    return jsonify(guild_pulse.pulse(g.db, guild))


# --- "First five minutes" setup checklist ----------------------------------------
# Shown on a server's page after the bot joins. The role-position step is checked in
# the browser from /bot-access (live from Discord); the rest are read from settings.
def setup_steps(db, guild_id: int) -> dict:
    import protection
    import settings as settings_mod
    mod = protection.get_or_create(db, guild_id)
    extra = protection._merged_extra(mod)
    gs = settings_mod.get_or_create(db, guild_id)
    ml = extra.get("mod_log") or {}
    return {
        "log_channel": bool(ml.get("enabled") and ml.get("channel_id")),
        "moderation": bool(mod.cf_enabled or mod.rg_enabled),
        "welcome": bool(gs.welcome_enabled and gs.welcome_channel_id),
        "dismissed": bool((gs.extra or {}).get("setup_checklist_dismissed")),
    }


@guilds_bp.get("/api/guilds/<int:guild_id>/setup-checklist")
@login_required
def setup_checklist(guild_id: int):
    ok, err = access.manage_or_403(g.db, g.user_id, guild_id)
    if not ok:
        return err
    data = setup_steps(g.db, guild_id)
    g.db.commit()          # get_or_create may have made the rows
    data["read_only"] = access.is_read_only(g.db, g.user_id, guild_id)
    return jsonify(data)


@guilds_bp.post("/api/guilds/<int:guild_id>/setup-checklist/dismiss")
@login_required
def dismiss_setup_checklist(guild_id: int):
    """Hide the checklist for this server (body {"dismissed": false} brings it back)."""
    ok, err = access.manage_or_403(g.db, g.user_id, guild_id)
    if not ok:
        return err
    if access.is_read_only(g.db, g.user_id, guild_id):
        return jsonify(error="read_only"), 403
    import settings as settings_mod
    from flask import request
    from sqlalchemy.orm.attributes import flag_modified
    dismissed = (request.get_json(silent=True) or {}).get("dismissed", True) is not False
    gs = settings_mod.get_or_create(g.db, guild_id)
    extra = dict(gs.extra or {})
    extra["setup_checklist_dismissed"] = dismissed
    gs.extra = extra
    flag_modified(gs, "extra")
    g.db.commit()
    return jsonify(dismissed=dismissed)
