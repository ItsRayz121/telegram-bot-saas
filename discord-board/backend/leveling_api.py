"""Leveling/XP dashboard endpoints.

  GET /api/guilds/<id>/leveling      -> level settings
  PUT /api/guilds/<id>/leveling      -> update level settings
  GET /api/guilds/<id>/leaderboard   -> top members by XP (free; XP leaderboard)
"""
from __future__ import annotations

from datetime import datetime

from flask import Blueprint, g, jsonify, request

import leveling
import role_policy
import member_stats
import settings as settings_mod
import access
from auth import login_required
from models import Guild, Member, UserGuild

leveling_bp = Blueprint("leveling", __name__)


def _manage_or_403(guild_id: int):
    if not access.can_manage_guild(g.db, g.user_id, guild_id):
        return False, (jsonify(error="forbidden"), 403)
    if g.db.get(Guild, guild_id) is None:
        return False, (jsonify(error="not_found"), 404)
    return True, None


def _as_int(value, default, lo, hi):
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


def _leveling2(row) -> dict:
    """leveling2 extras deep-merged over defaults (welcome2 pattern)."""
    return {**settings_mod.LEVELING2_DEFAULTS,
            **((row.extra or {}).get("leveling2") or {})}


def _voice(row) -> dict:
    return {**settings_mod.VOICE_DEFAULTS,
            **((row.extra or {}).get("voice") or {})}


@leveling_bp.get("/api/guilds/<int:guild_id>/leveling")
@login_required
def get_leveling(guild_id: int):
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    row = settings_mod.get_or_create(g.db, guild_id)
    g.db.commit()
    return jsonify({**row.levels_to_dict(), "leveling2": _leveling2(row),
                    "voice": _voice(row)})


@leveling_bp.put("/api/guilds/<int:guild_id>/leveling")
@login_required
def update_leveling(guild_id: int):
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    body = request.get_json(silent=True) or {}
    row = settings_mod.get_or_create(g.db, guild_id)

    if "levels_enabled" in body:
        row.levels_enabled = bool(body["levels_enabled"])
    if "xp_per_message" in body:
        row.xp_per_message = _as_int(body["xp_per_message"], 10, 0, 1000)
    if "xp_cooldown_seconds" in body:
        row.xp_cooldown_seconds = _as_int(body["xp_cooldown_seconds"], 60, 0, 3600)
    if "announce_level_up" in body:
        row.announce_level_up = bool(body["announce_level_up"])
    if "levelup_channel_id" in body:
        v = body["levelup_channel_id"]
        row.levelup_channel_id = int(v) if v and str(v).isdigit() else None
    if "levelup_message" in body:
        row.levelup_message = str(body["levelup_message"] or "")[:1000]

    # Dashboard-parity extras (extra JSON, merged over LEVELING2_DEFAULTS on read)
    if isinstance(body.get("leveling2"), dict):
        l_in = body["leveling2"]
        extra = dict(row.extra or {})
        l2 = dict(extra.get("leveling2") or {})
        for key, hi in (("xp_per_reaction", 1000), ("reaction_cooldown_seconds", 3600),
                        ("levelup_delete_after_seconds", 86400),
                        ("leaderboard_delete_after_seconds", 3600),
                        ("command_reply_delete_after_seconds", 900),
                        ("penalty_warn", 10000), ("penalty_timeout", 10000),
                        ("penalty_kick", 10000), ("penalty_ban", 10000)):
            if key in l_in:
                l2[key] = _as_int(l_in[key], 0, 0, hi)
        for kind in ("warn", "timeout", "kick", "ban"):
            mk = f"penalty_{kind}_mode"
            if l_in.get(mk) in ("none", "fixed", "percent", "reset"):
                # "reset XP to zero" is severe: switching a row TO reset needs an explicit
                # confirm flag (the dashboard sends it after its confirmation prompt), so a
                # stray API call or stale form cannot arm it.
                if l_in[mk] == "reset" and l2.get(mk) != "reset" and not (body.get("confirm_reset") or l_in.get("confirm_reset")):
                    return jsonify(error="confirm_reset_required"), 400
                l2[mk] = l_in[mk]
            if l2.get(mk) == "percent" and f"penalty_{kind}" in l_in:
                l2[f"penalty_{kind}"] = _as_int(l_in[f"penalty_{kind}"], 0, 0, 100)
        if l_in.get("role_reward_mode") in ("stack", "replace"):
            l2["role_reward_mode"] = l_in["role_reward_mode"]
        if "ai_levelup" in l_in:
            l2["ai_levelup"] = bool(l_in["ai_levelup"])
        if isinstance(l_in.get("rank_card"), dict):
            rc_in = l_in["rank_card"]
            rc = dict(l2.get("rank_card") or settings_mod.LEVELING2_DEFAULTS["rank_card"])
            for key in ("bg_color_start", "bg_color_end", "accent_color"):
                val = str(rc_in.get(key) or "").strip()
                if val and len(val) <= 9 and val.startswith("#"):
                    rc[key] = val
            l2["rank_card"] = rc
        if isinstance(l_in.get("role_rewards"), list):
            rewards = []
            for r in l_in["role_rewards"][:20]:
                if not isinstance(r, dict) or not str(r.get("role_id", "")).isdigit():
                    continue
                rewards.append({"level": _as_int(r.get("level"), 1, 1, 1000),
                                "role_id": str(r["role_id"])})
            bad = role_policy.check_roles(g.db, guild_id, [r["role_id"] for r in rewards])
            # Only NEW privileged rewards are refused, so an old saved ladder can still be saved.
            old_ids = {str(r.get("role_id")) for r in (l2.get("role_rewards") or [])}
            bad = {k: v for k, v in bad.items() if k not in old_ids}
            if bad:
                return jsonify(error="role_not_assignable", roles=bad), 400
            new_ladder = sorted(rewards, key=lambda r: r["level"])
            if new_ladder != (l2.get("role_rewards") or []):
                # Ladder changed: ask the bot to check every member once, so roles
                # for levels members ALREADY have are granted (not only at level-up).
                l2["roles_resync_at"] = datetime.utcnow().isoformat()
            l2["role_rewards"] = new_ladder
        if isinstance(l_in.get("command_channel_ids"), list):
            # Channels where /rank and /leaderboard may be used (empty = everywhere).
            seen = []
            for c in l_in["command_channel_ids"][:25]:
                cid = str(c).strip()
                if cid.isdigit() and cid not in seen:
                    seen.append(cid)
            l2["command_channel_ids"] = seen
        extra["leveling2"] = l2
        row.extra = extra

    # Voice features (extra JSON, merged over VOICE_DEFAULTS on read)
    if isinstance(body.get("voice"), dict):
        v_in = body["voice"]
        extra = dict(row.extra or {})
        v = dict(extra.get("voice") or {})
        if "xp_per_minute" in v_in:
            v["xp_per_minute"] = _as_int(v_in["xp_per_minute"], 0, 0, 100)
        if "min_humans" in v_in:
            v["min_humans"] = _as_int(v_in["min_humans"], 2, 1, 20)
        if "j2c_enabled" in v_in:
            v["j2c_enabled"] = bool(v_in["j2c_enabled"])
        if "j2c_lobby_channel_id" in v_in:
            ch = v_in["j2c_lobby_channel_id"]
            v["j2c_lobby_channel_id"] = str(ch) if ch and str(ch).isdigit() else None
        if "j2c_name_template" in v_in:
            v["j2c_name_template"] = str(v_in["j2c_name_template"] or "")[:100]
        if "j2c_user_limit" in v_in:
            v["j2c_user_limit"] = _as_int(v_in["j2c_user_limit"], 0, 0, 99)
        extra["voice"] = v
        row.extra = extra

    row.updated_at = datetime.utcnow()
    g.db.commit()
    return jsonify({**row.levels_to_dict(), "leveling2": _leveling2(row),
                    "voice": _voice(row)})


@leveling_bp.post("/api/guilds/<int:guild_id>/leveling/resync-roles")
@login_required
def resync_roles(guild_id: int):
    """Ask the bot to check every member against the role ladder once. Grants only
    the roles members have already earned; never removes a role."""
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    row = settings_mod.get_or_create(g.db, guild_id)
    extra = dict(row.extra or {})
    l2 = dict(extra.get("leveling2") or {})
    if not l2.get("role_rewards"):
        return jsonify(error="no_ladder", message="Add at least one level reward first."), 400
    l2["roles_resync_at"] = datetime.utcnow().isoformat()
    extra["leveling2"] = l2
    row.extra = extra
    g.db.commit()
    return jsonify(ok=True)


@leveling_bp.get("/api/guilds/<int:guild_id>/leaderboard")
@login_required
def leaderboard(guild_id: int):
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    # export=1: the CSV wants every ranked member, not one page (cap 20,000).
    if (request.args.get("export") or "").lower() in ("1", "true", "yes"):
        limit = _as_int(request.args.get("limit", 20000), 20000, 1, 20000)
    else:
        limit = _as_int(request.args.get("limit", 10), 10, 1, 100)
    period = request.args.get("period")  # 1d|today|7d|30d|all
    q = (request.args.get("q") or "").strip()
    has_wallet = (request.args.get("has_wallet") or "").lower() in ("1", "true", "yes")

    query = g.db.query(Member).filter(Member.guild_id == guild_id)
    if q:
        if q.isdigit():
            query = query.filter(Member.user_id == int(q))
        else:
            like = f"%{q}%"
            query = query.filter((Member.username.ilike(like)) | (Member.wallet.ilike(like)))
    if has_wallet:
        query = query.filter(Member.wallet.isnot(None), Member.wallet != "")

    since = member_stats.period_since(period)
    xp_period = member_stats.xp_by_user(g.db, guild_id, since) if period and period != "all" else None
    if xp_period is not None:
        members = query.all()
        members.sort(key=lambda m: (-xp_period.get(m.user_id, 0), m.user_id))
        members = [m for m in members if xp_period.get(m.user_id, 0) > 0]
        total_ranked = len(members)
        members = members[:limit]
    else:
        total_ranked = query.count()
        # user_id breaks ties only; it never reorders members with different XP.
        members = query.order_by(Member.xp.desc().nullslast(), Member.user_id.asc()).limit(limit).all()

    settings_row = settings_mod.get_or_create(g.db, guild_id)
    role_rewards = ((settings_row.extra or {}).get("leveling2") or {}).get("role_rewards") or []
    roles_by_level = member_stats.role_label_map(g.db, guild_id, role_rewards)

    rows = []
    for i, m in enumerate(members, start=1):
        d = m.to_dict()
        d["rank"] = i
        d["role"] = roles_by_level.get(m.level or 1)
        d["has_wallet"] = bool(m.wallet)
        if xp_period is not None:
            d["xp_period"] = xp_period.get(m.user_id, 0)
        rows.append(d)
    return jsonify(leaderboard=rows, period=period or "all", total_ranked=total_ranked)
