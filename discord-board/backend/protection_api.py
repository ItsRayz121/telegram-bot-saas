"""Moderation/protection dashboard endpoints.

  GET  /api/guilds/<id>/moderation
  PUT  /api/guilds/<id>/moderation
  POST /api/guilds/<id>/moderation/lockdown   {minutes: int}  (0 clears)
  GET  /api/guilds/<id>/protection/events?limit=50

All require a session + can_manage. Updates take effect on the bot within its
next event (settings are read per-event), no resync needed.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from flask import Blueprint, g, jsonify, request

import discord_api
import member_presence
import moderation_runtime
import protection
import raid_review
import report_review
import role_policy
import settings as settings_mod
import access
import ai
from auth import login_required
from config import Config
from models import Guild, KnowledgeDocument, MemberWarning, ModerationSettings, ModReport, ProtectionEvent, UserGuild, with_avatars

_AI_CATEGORIES = ("smart_mod", "smart_promo", "image_ai", "image_nsfw", "ask", "ai", "escalation")

protection_bp = Blueprint("protection", __name__)

_ACTIONS = {"delete", "warn", "timeout", "kick", "ban"}
_LOCKDOWN_ACTIONS = {"timeout", "kick"}


def _manage_or_403(guild_id: int):
    return access.manage_or_403(g.db, g.user_id, guild_id)


def _as_int(value, default, lo, hi):
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


@protection_bp.get("/api/guilds/<int:guild_id>/moderation")
@login_required
def get_moderation(guild_id: int):
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    row = protection.get_or_create(g.db, guild_id)
    g.db.commit()
    return jsonify({**row.to_dict(), **protection._merged_extra(row)})


@protection_bp.put("/api/guilds/<int:guild_id>/moderation")
@login_required
def update_moderation(guild_id: int):
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    body = request.get_json(silent=True) or {}
    row = protection.get_or_create(g.db, guild_id)

    # content filter
    if "cf_enabled" in body:
        row.cf_enabled = bool(body["cf_enabled"])
    if "cf_action" in body and body["cf_action"] in _ACTIONS:
        row.cf_action = body["cf_action"]
    if "cf_nsfw" in body:
        row.cf_nsfw = bool(body["cf_nsfw"])
    if "cf_invites" in body:
        row.cf_invites = bool(body["cf_invites"])
    if "cf_links" in body:
        row.cf_links = bool(body["cf_links"])
    if "cf_custom_words" in body:
        words = body["cf_custom_words"] or []
        row.cf_custom_words = [str(w).strip()[:40] for w in words if str(w).strip()][:50]

    # raid guard
    if "rg_enabled" in body:
        row.rg_enabled = bool(body["rg_enabled"])
    if "rg_window_seconds" in body:
        row.rg_window_seconds = _as_int(body["rg_window_seconds"], 60, 10, 600)
    if "rg_trigger_violators" in body:
        row.rg_trigger_violators = _as_int(body["rg_trigger_violators"], 5, 2, 50)
    if "rg_duplicate_threshold" in body:
        row.rg_duplicate_threshold = _as_int(body["rg_duplicate_threshold"], 5, 2, 50)
    if "rg_lockdown_minutes" in body:
        row.rg_lockdown_minutes = _as_int(body["rg_lockdown_minutes"], 10, 1, 1440)
    if "rg_lockdown_action" in body and body["rg_lockdown_action"] in _LOCKDOWN_ACTIONS:
        row.rg_lockdown_action = body["rg_lockdown_action"]
    if "rg_notify" in body:
        row.rg_notify = bool(body["rg_notify"])
    if "rg_notify_channel_id" in body:
        v = body["rg_notify_channel_id"]
        row.rg_notify_channel_id = int(v) if v and str(v).isdigit() else None

    # join gate
    if "jg_min_account_age_days" in body:
        row.jg_min_account_age_days = _as_int(body["jg_min_account_age_days"], 0, 0, 365)

    # Phase 10: automod matrix + warning ladder + auto-clean (extra JSON column).
    # Only known sections/keys are accepted; merged over defaults on read.
    extra = dict(row.extra or {})
    if isinstance(body.get("automod"), dict):
        am_in = body["automod"]
        am = dict(extra.get("automod") or {})
        for section, defaults in protection.EXTRA_DEFAULTS["automod"].items():
            if section == "slow_mode":
                continue  # validated explicitly below (exempt_min_level must allow 0)
            if not isinstance(am_in.get(section), dict):
                continue
            cur = dict(am.get(section) or {})
            sec_in = am_in[section]
            for key, default_val in defaults.items():
                if key not in sec_in:
                    continue
                val = sec_in[key]
                if key == "action":
                    if val in _ACTIONS:
                        cur[key] = val
                elif key == "ai_mode":
                    # enforce = act on a confident AI verdict; observe = log only
                    cur[key] = str(val).lower() if str(val).lower() in ("enforce", "observe") else "enforce"
                elif key == "group_topic":
                    cur[key] = str(val or "")[:120]
                elif key == "trusted_user_ids":
                    cur[key] = [str(t).strip() for t in (val or [])
                                if str(t).strip().isdigit()][:50]
                elif key == "whitelist":
                    cur[key] = [str(d).strip().lower()[:100] for d in (val or []) if str(d).strip()][:50]
                elif key == "scripts":
                    cur[key] = [str(s).strip().lower() for s in (val or []) if str(s).strip()][:10]
                elif key == "alert_channel_id":
                    cur[key] = str(val) if val and str(val).isdigit() else None
                elif isinstance(default_val, bool):
                    cur[key] = bool(val)
                elif key == "threshold_percent":
                    cur[key] = _as_int(val, default_val, 10, 100)       # a percentage, never > 100
                elif isinstance(default_val, int):
                    cur[key] = _as_int(val, default_val, 1, 1000)
            am[section] = cur
        # Smart slow mode — validated on its own so exempt_min_level can be 0
        # (the generic int handler clamps to >= 1).
        if isinstance(am_in.get("slow_mode"), dict):
            sm_in = am_in["slow_mode"]
            sm = dict(am.get("slow_mode") or {})
            if "enabled" in sm_in:
                sm["enabled"] = bool(sm_in["enabled"])
            if "seconds_between_messages" in sm_in:
                sm["seconds_between_messages"] = _as_int(sm_in["seconds_between_messages"], 60, 5, 3600)
            if sm_in.get("action") in ("delete", "warn", "timeout"):
                sm["action"] = sm_in["action"]
            if "timeout_minutes" in sm_in:
                sm["timeout_minutes"] = _as_int(sm_in["timeout_minutes"], 5, 1, 40320)
            if "exempt_min_level" in sm_in:
                sm["exempt_min_level"] = _as_int(sm_in["exempt_min_level"], 0, 0, 1000)
            if "notify" in sm_in:
                sm["notify"] = bool(sm_in["notify"])
            for key in ("exclude_channel_ids", "exclude_role_ids"):
                if isinstance(sm_in.get(key), list):
                    sm[key] = list(dict.fromkeys(str(x) for x in sm_in[key] if str(x).isdigit()))[:50]
            if "exclude_log_channels" in sm_in:
                sm["exclude_log_channels"] = bool(sm_in["exclude_log_channels"])
            am["slow_mode"] = sm
        extra["automod"] = am
    if isinstance(body.get("warnings"), dict):
        w_in = body["warnings"]
        w = dict(extra.get("warnings") or {})
        if "max_warnings" in w_in:
            w["max_warnings"] = _as_int(w_in["max_warnings"], 3, 1, 20)
        if w_in.get("action") in ("timeout", "kick", "ban", "none"):
            w["action"] = w_in["action"]
        if "timeout_minutes" in w_in:
            w["timeout_minutes"] = _as_int(w_in["timeout_minutes"], 30, 1, 40320)
        if "window_hours" in w_in:
            w["window_hours"] = _as_int(w_in["window_hours"], 0, 0, 720)
        extra["warnings"] = w
    if isinstance(body.get("escalation"), dict):
        e_in = body["escalation"]
        e = dict(extra.get("escalation") or {})
        if "enabled" in e_in:
            e["enabled"] = bool(e_in["enabled"])
        if "keywords" in e_in:
            e["keywords"] = [str(k).strip().lower()[:40] for k in (e_in["keywords"] or [])
                             if str(k).strip()][:30]
        if "alert_channel_id" in e_in:
            ch = e_in["alert_channel_id"]
            e["alert_channel_id"] = str(ch) if ch and str(ch).isdigit() else None
        if "types" in e_in:
            e["types"] = [t for t in (e_in["types"] or [])
                          if t in ("ai_kb", "ai_image", "automation", "command")]
        if "learn_from_replies" in e_in:
            e["learn_from_replies"] = bool(e_in["learn_from_replies"])
        extra["escalation"] = e
    if isinstance(body.get("verification"), dict):
        v_in = body["verification"]
        v = dict(extra.get("verification") or {})
        if "enabled" in v_in:
            v["enabled"] = bool(v_in["enabled"])
        if v_in.get("method") in ("button", "math", "word"):
            v["method"] = v_in["method"]
        if "timeout_seconds" in v_in:
            v["timeout_seconds"] = _as_int(v_in["timeout_seconds"], 300, 60, 3600)
        if "max_attempts" in v_in:
            v["max_attempts"] = _as_int(v_in["max_attempts"], 3, 1, 10)
        if v_in.get("on_timeout") in ("kick", "keep"):
            v["on_timeout"] = v_in["on_timeout"]
        if v_in.get("verify_on") in ("join", "first_message"):
            v["verify_on"] = v_in["verify_on"]
        if "auto_delete_on_timeout" in v_in:
            v["auto_delete_on_timeout"] = bool(v_in["auto_delete_on_timeout"])
        extra["verification"] = v
    if isinstance(body.get("bot_policy"), dict):
        b_in = body["bot_policy"]
        b = dict(extra.get("bot_policy") or {})
        if "enabled" in b_in:
            b["enabled"] = bool(b_in["enabled"])
        if b_in.get("policy") in ("kick_untrusted", "alert_only"):
            b["policy"] = b_in["policy"]
        # trusted_bot_ids is managed ONLY by /trusted-bots (row-locked, one bot at a time); a stale
        # form in another tab must not be able to overwrite it.
        if "alert_channel_id" in b_in:
            ch = b_in["alert_channel_id"]
            b["alert_channel_id"] = str(ch) if ch and str(ch).isdigit() else None
        extra["bot_policy"] = b
    if isinstance(body.get("auto_clean"), dict):
        ac_in = body["auto_clean"]
        ac = dict(extra.get("auto_clean") or {})
        for key in ("join_messages", "boost_messages", "pin_notifications"):
            if key in ac_in:
                ac[key] = bool(ac_in[key])
        if "warn_messages_seconds" in ac_in:
            ac["warn_messages_seconds"] = _as_int(ac_in["warn_messages_seconds"], 0, 0, 86400)
        if "action_messages_seconds" in ac_in:
            ac["action_messages_seconds"] = _as_int(ac_in["action_messages_seconds"], 0, 0, 86400)
        extra["auto_clean"] = ac
    if isinstance(body.get("emoji_reactions"), dict):
        er_in = body["emoji_reactions"]
        er = dict(extra.get("emoji_reactions") or {})
        for key in ("enabled", "admin_thumbs_up", "sentiment_reactions"):
            if key in er_in:
                er[key] = bool(er_in[key])
        if "cooldown_minutes" in er_in:
            er["cooldown_minutes"] = _as_int(er_in["cooldown_minutes"], 10, 1, 1440)
        extra["emoji_reactions"] = er
    if isinstance(body.get("social_replies"), dict):
        sr_in = body["social_replies"]
        sr = dict(extra.get("social_replies") or {})
        for key in ("enabled", "react_to_appreciation", "reply_to_appreciation"):
            if key in sr_in:
                sr[key] = bool(sr_in[key])
        if "cooldown_minutes" in sr_in:
            sr["cooldown_minutes"] = _as_int(sr_in["cooldown_minutes"], 5, 1, 1440)
        if sr_in.get("mode") in ("minimal", "professional", "friendly", "community_manager"):
            sr["mode"] = sr_in["mode"]
        extra["social_replies"] = sr
    if isinstance(body.get("command_permissions"), dict):
        cp = dict(extra.get("command_permissions") or {})
        if "delete_unauthorized" in body["command_permissions"]:
            cp["delete_unauthorized"] = bool(body["command_permissions"]["delete_unauthorized"])
        pc_in = body["command_permissions"].get("per_command")
        if isinstance(pc_in, dict):
            pc = dict(cp.get("per_command") or {})
            for cmd in ("warn", "ban", "mute", "kick"):
                if cmd in pc_in:
                    # "everyone" only makes sense for the light commands; ban/kick stay permission-gated
                    pc[cmd] = "everyone" if pc_in[cmd] == "everyone" and cmd in ("warn", "mute") else "admins_only"
            cp["per_command"] = pc
        extra["command_permissions"] = cp
    if isinstance(body.get("warn_ladder"), dict):
        wl_in = body["warn_ladder"]
        wl = dict(extra.get("warn_ladder") or {})
        if "enabled" in wl_in:
            wl["enabled"] = bool(wl_in["enabled"])
        if isinstance(wl_in.get("steps"), list):
            steps = []
            for s in wl_in["steps"][:5]:
                if not isinstance(s, dict):
                    continue
                action = s.get("action") if s.get("action") in ("timeout", "kick", "ban") else "timeout"
                step = {
                    "at": _as_int(s.get("at"), 2, 1, 20),
                    "action": action,
                    "minutes": _as_int(s.get("minutes"), 30, 1, 40320),
                }
                if s.get("window_hours") is not None:     # absent = inherit the lookback window
                    step["window_hours"] = _as_int(s.get("window_hours"), 0, 0, 720)
                steps.append(step)
            wl["steps"] = sorted(steps, key=lambda s: s["at"])
        extra["warn_ladder"] = wl
    if isinstance(body.get("anti_nuke"), dict):
        an_in = body["anti_nuke"]
        an = dict(extra.get("anti_nuke") or {})
        if "enabled" in an_in:
            an["enabled"] = bool(an_in["enabled"])
        if "window_seconds" in an_in:
            an["window_seconds"] = _as_int(an_in["window_seconds"], 300, 30, 3600)
        for key in (k for k in protection.EXTRA_DEFAULTS["anti_nuke"] if k.startswith("max_")):
            if key in an_in:
                an[key] = _as_int(an_in[key], 0, 0, 100)
        if an_in.get("action") in ("strip_roles", "ban", "alert_only"):
            an["action"] = an_in["action"]
        if "whitelist_user_ids" in an_in:
            an["whitelist_user_ids"] = [str(u).strip() for u in (an_in["whitelist_user_ids"] or [])
                                        if str(u).strip().isdigit()][:50]
        if "alert_channel_id" in an_in:
            ch = an_in["alert_channel_id"]
            an["alert_channel_id"] = str(ch) if ch and str(ch).isdigit() else None
        extra["anti_nuke"] = an
    if isinstance(body.get("shared_bans"), dict) and "enabled" in body["shared_bans"]:
        # It reaches the owner's other servers, so a manager's save leaves it as it was.
        gd = g.db.get(Guild, guild_id)
        if gd is not None and gd.owner_id == g.user_id:
            extra["shared_bans"] = {"enabled": bool(body["shared_bans"]["enabled"])}
    if isinstance(body.get("kb_replies"), dict):
        kb_in = body["kb_replies"]
        kb = dict(extra.get("kb_replies") or {})
        for key in ("enabled", "mention_only", "low_confidence_fallback"):
            if key in kb_in:
                kb[key] = bool(kb_in[key])
        if "min_words" in kb_in:
            kb["min_words"] = _as_int(kb_in["min_words"], 3, 1, 50)
        if kb_in.get("reply_length") in ("short", "medium", "long"):
            kb["reply_length"] = kb_in["reply_length"]
        if kb_in.get("emoji_usage") in ("none", "some", "lots"):
            kb["emoji_usage"] = kb_in["emoji_usage"]
        if kb_in.get("formality") in ("casual", "neutral", "formal"):
            kb["formality"] = kb_in["formality"]
        if kb_in.get("personality") in (
            "professional_support", "friendly", "expert", "concise", "community_manager",
        ):
            kb["personality"] = kb_in["personality"]
        if "custom_instructions" in kb_in:
            kb["custom_instructions"] = str(kb_in["custom_instructions"] or "")[:1200]
        extra["kb_replies"] = kb
    if isinstance(body.get("image_understanding"), dict):
        iu_in = body["image_understanding"]
        iu = dict(extra.get("image_understanding") or {})
        for key in ("enabled", "mention_only", "require_caption", "escalate_low_confidence"):
            if key in iu_in:
                iu[key] = bool(iu_in[key])
        if iu_in.get("cost_mode") in ("aggressive_savings", "balanced", "quality"):
            iu["cost_mode"] = iu_in["cost_mode"]
        if "confidence_threshold" in iu_in:
            try:
                iu["confidence_threshold"] = min(0.9, max(0.3, float(iu_in["confidence_threshold"])))
            except (TypeError, ValueError):
                pass
        if "max_image_size_mb" in iu_in:
            iu["max_image_size_mb"] = _as_int(iu_in["max_image_size_mb"], 5, 1, 10)
        extra["image_understanding"] = iu
    if isinstance(body.get("reports"), dict):
        rp = dict(extra.get("reports") or {})
        if "enabled" in body["reports"]:
            rp["enabled"] = bool(body["reports"]["enabled"])
        if "alert_channel_id" in body["reports"]:
            ch = body["reports"]["alert_channel_id"]
            rp["alert_channel_id"] = str(ch) if ch and str(ch).isdigit() else None
        for key, default in (("reward_xp", 20), ("penalty_xp", 50)):
            if key in body["reports"]:
                rp[key] = _as_int(body["reports"][key], default, 0, report_review.XP_MAX)
        extra["reports"] = rp
    if isinstance(body.get("mod_log"), dict):
        ml_in = body["mod_log"]
        ml = dict(extra.get("mod_log") or {})
        if "enabled" in ml_in:
            ml["enabled"] = bool(ml_in["enabled"])
        if "channel_id" in ml_in:
            ch = ml_in["channel_id"]
            ml["channel_id"] = str(ch) if ch and str(ch).isdigit() else None
        extra["mod_log"] = ml
    if isinstance(body.get("message_log"), dict):
        msl_in = body["message_log"]
        msl = dict(extra.get("message_log") or {})
        for key in ("enabled", "log_deletes", "log_edits"):
            if key in msl_in:
                msl[key] = bool(msl_in[key])
        if "channel_id" in msl_in:
            ch = msl_in["channel_id"]
            msl["channel_id"] = str(ch) if ch and str(ch).isdigit() else None
        if isinstance(msl_in.get("ignore_channel_ids"), list):
            msl["ignore_channel_ids"] = list(dict.fromkeys(
                str(x) for x in msl_in["ignore_channel_ids"] if str(x).isdigit()))[:50]
        extra["message_log"] = msl
    if isinstance(body.get("appeals"), dict):
        ap_in = body["appeals"]
        ap = dict(extra.get("appeals") or {})
        for key in ("enabled", "dm_on_ban"):
            if key in ap_in:
                ap[key] = bool(ap_in[key])
        if "question" in ap_in:
            ap["question"] = str(ap_in["question"] or "").strip()[:45]     # a Discord form label's limit
        if "wait_days" in ap_in:
            ap["wait_days"] = _as_int(ap_in["wait_days"], 30, 0, 365)
        extra["appeals"] = ap
    if isinstance(body.get("admin_alerts"), dict):
        aa_in = body["admin_alerts"]
        aa = dict(extra.get("admin_alerts") or {})
        for key in ("enabled", "on_ban", "on_raid", "on_nuke", "on_report", "on_appeal"):
            if key in aa_in:
                aa[key] = bool(aa_in[key])
        if "channel_id" in aa_in:
            ch = aa_in["channel_id"]
            aa["channel_id"] = str(ch) if ch and str(ch).isdigit() else None
        extra["admin_alerts"] = aa

    # Native AutoMod sync: any change to the blocked words or the sync settings
    # queues a reconcile — the bot's 20s loop pushes the rule to Discord and
    # clears the flag (automod_sync.py).
    am_body = body.get("automod") if isinstance(body.get("automod"), dict) else {}
    if "cf_custom_words" in body or isinstance(am_body.get("native_sync"), dict):
        am = dict(extra.get("automod") or {})
        ns = dict(am.get("native_sync") or {})
        ns["dirty"] = True
        am["native_sync"] = ns
        extra["automod"] = am
    row.extra = extra

    row.updated_at = datetime.utcnow()
    g.db.commit()
    return jsonify({**row.to_dict(), **protection._merged_extra(row)})


@protection_bp.post("/api/guilds/<int:guild_id>/moderation/lockdown")
@login_required
def set_lockdown(guild_id: int):
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    body = request.get_json(silent=True) or {}
    minutes = _as_int(body.get("minutes", 0), 0, 0, 1440)
    row = protection.get_or_create(g.db, guild_id)
    if minutes <= 0:
        row.manual_lockdown_until = None
        protection.log_event(g.db, guild_id, "manual_lockdown", "none", detail="Lockdown lifted")
    else:
        row.manual_lockdown_until = datetime.utcnow() + timedelta(minutes=minutes)
        protection.log_event(g.db, guild_id, "manual_lockdown", "restricted",
                             detail=f"Emergency lockdown for {minutes} min")
    row.updated_at = datetime.utcnow()
    g.db.commit()
    return jsonify(row.to_dict())


# Channel types that carry a native per-user cooldown we manage: text (0) and
# voice-channel chat (2). Announcement/forum/stage channels are left alone.
_SLOWMODE_TYPES = {0, 2}
_SLOWMODE_MAX_BULK = 50


def _live_slowmode_channels(guild: Guild):
    """Read the guild's channels straight from Discord (not our synced shadow
    copy) so cooldowns changed in Discord itself show up. Returns (channels, token)."""
    import discord_api
    import team_direct
    token = team_direct.bot_token_for(g.db, guild)
    raw = discord_api.get_guild_channels(guild.id, token=token)
    chans = [
        {"id": str(c["id"]), "name": c.get("name") or "", "type": c.get("type"),
         "seconds": int(c.get("rate_limit_per_user") or 0),
         "parent_id": str(c["parent_id"]) if c.get("parent_id") else None,
         "position": c.get("position", 0)}
        for c in raw if c.get("type") in _SLOWMODE_TYPES
    ]
    chans.sort(key=lambda c: (c["position"], c["name"]))
    return chans, token


def _served_guild_or_error(guild_id: int):
    guild = g.db.get(Guild, guild_id)
    if guild is None:
        return None, (jsonify(error="not_found"), 404)
    if not guild.is_served:
        return None, (jsonify(error="bot_not_in_server"), 409)
    return guild, None


@protection_bp.get("/api/guilds/<int:guild_id>/native-slowmode")
@login_required
def get_native_slowmode(guild_id: int):
    """Live native cooldown of every text/voice-chat channel, read from Discord."""
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    guild, err = _served_guild_or_error(guild_id)
    if err:
        return err
    try:
        chans, _tok = _live_slowmode_channels(guild)
    except Exception:
        return jsonify(error="discord_unavailable"), 502
    return jsonify(channels=chans)


def _error_code_for(exc) -> str:
    resp = getattr(exc, "response", None)
    status = getattr(resp, "status_code", None)
    if status in (401, 403):
        return "missing_permission"
    if status == 404:
        return "channel_not_found"
    if status == 429:
        return "rate_limited"
    return "discord_error"


@protection_bp.post("/api/guilds/<int:guild_id>/native-slowmode")
@login_required
def set_native_slowmode(guild_id: int):
    """Set native Discord Slowmode on one OR many channels in a single call.

    Body: {channel_ids: [..]  (or legacy channel_id), seconds: 0..21600}.
    Every id must be a channel of THIS server (checked against Discord live), so
    a manager can never touch another server's channels. Returns a per-channel
    outcome list so partial failures are precise and a retry is safe (setting the
    same value twice is idempotent). seconds=0 turns the cooldown off — it never
    deletes a channel."""
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    guild, err = _served_guild_or_error(guild_id)
    if err:
        return err
    body = request.get_json(silent=True) or {}
    ids = body.get("channel_ids")
    if ids is None and body.get("channel_id") is not None:
        ids = [body.get("channel_id")]
    if not isinstance(ids, list) or not ids:
        return jsonify(error="bad_channel_id"), 400
    ids = list(dict.fromkeys(str(i) for i in ids))
    if len(ids) > _SLOWMODE_MAX_BULK or not all(i.isdigit() for i in ids):
        return jsonify(error="bad_channel_id"), 400
    try:
        seconds = int(body.get("seconds", 0))
    except (TypeError, ValueError):
        return jsonify(error="bad_seconds"), 400
    if not 0 <= seconds <= 21600:
        return jsonify(error="bad_seconds"), 400

    import time as _time
    import discord_api
    try:
        live, token = _live_slowmode_channels(guild)
    except Exception:
        return jsonify(error="discord_unavailable"), 502
    by_id = {c["id"]: c for c in live}

    results = []
    budget = _time.monotonic() + 20          # total time we may spend waiting on Discord rate limits
    for cid in ids:
        ch = by_id.get(cid)
        if ch is None:
            results.append({"channel_id": cid, "ok": False, "error": "not_in_server"})
            continue
        if ch["seconds"] == seconds:
            results.append({"channel_id": cid, "name": ch["name"], "ok": True,
                            "seconds": seconds, "unchanged": True})
            continue
        err_code = None
        for attempt in (0, 1):
            try:
                discord_api.set_channel_slowmode(
                    int(cid), seconds, "Guildizer dashboard: native Slowmode", token=token)
                err_code = None
                break
            except Exception as exc:  # noqa: BLE001 - classify, never leak details
                err_code = _error_code_for(exc)
                if err_code == "rate_limited" and attempt == 0 and _time.monotonic() < budget:
                    wait = 1.0
                    try:
                        wait = min(5.0, float(exc.response.headers.get("Retry-After", 1)))
                    except Exception:  # noqa: BLE001
                        pass
                    _time.sleep(min(wait, max(0.0, budget - _time.monotonic())))
                    continue
                break
        if err_code:
            results.append({"channel_id": cid, "name": ch["name"], "ok": False, "error": err_code})
        else:
            results.append({"channel_id": cid, "name": ch["name"], "ok": True, "seconds": seconds})

    done = [r for r in results if r["ok"] and not r.get("unchanged")]
    failed = [r for r in results if not r["ok"]]
    if done or failed:
        names = ", ".join("#" + (r.get("name") or r["channel_id"]) for r in done[:8])
        detail = (f"Native Slowmode {'set to ' + str(seconds) + 's' if seconds else 'turned off'}"
                  f" · {len(done)} channel(s): {names}"
                  + (f" · {len(failed)} failed" if failed else ""))
        g.db.add(ProtectionEvent(
            guild_id=guild_id, category="moderation", action="slowmode", detail=detail[:255]))
        g.db.commit()
    return jsonify(ok=not failed, seconds=seconds, results=results), (200 if not failed else 207)


# ── Trusted bots (identity + one-at-a-time add/remove) ─────────────────────────
# The allowlist is honoured by ONE protection only: Bot Protection's
# "untrusted bot joins" policy (bot_policy.handle_bot_join). It does not exempt a
# bot from anti-nuke, spam, raid or content rules.

def _lock_settings(guild_id: int):
    """Row-lock this server's moderation settings for the rest of the request, so two admins
    editing the trusted list at once serialize (read-modify-write can't lose an update).
    No-op on SQLite (tests); real row lock on Postgres."""
    protection.get_or_create(g.db, guild_id)
    g.db.flush()
    return (g.db.query(ModerationSettings).filter(ModerationSettings.guild_id == guild_id)
            .populate_existing().with_for_update().one())


def _trusted_ids(guild_id: int) -> list[str]:
    row = protection.get_or_create(g.db, guild_id)
    ids = (protection._merged_extra(row).get("bot_policy") or {}).get("trusted_bot_ids") or []
    out: list[str] = []
    for t in ids:                      # legacy data may hold "1,2" strings / ints / dupes
        for part in str(t).replace(";", ",").split(","):
            part = part.strip()
            if part.isdigit() and part not in out:
                out.append(part)
    return out


def _bot_card(u: dict, **extra):
    return {"id": str(u["id"]), "name": u.get("global_name") or u.get("username") or str(u["id"]),
            "username": u.get("username"), "avatar_url": discord_api.avatar_url(u), **extra}


@protection_bp.get("/api/guilds/<int:guild_id>/trusted-bots")
@login_required
def list_trusted_bots(guild_id: int):
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    guild, err = _served_guild_or_error(guild_id)
    if err:
        return err
    import team_direct
    token = team_direct.bot_token_for(g.db, guild)
    trusted = _trusted_ids(guild_id)
    installed, members_ok = {}, True
    try:
        installed = {str(u["id"]): u for u in discord_api.list_guild_bots(guild_id, token)}
    except Exception:
        members_ok = False             # e.g. Server Members intent off — still show saved ids
    rows = []
    for tid in trusted:
        u = installed.get(tid)
        status = "installed" if u else "unresolved"
        if u is None:
            try:
                u = discord_api.get_user(int(tid), token)
                status = "not_in_server" if u and u.get("bot") else ("not_a_bot" if u else "unresolved")
            except Exception:
                u, status = None, "unresolved"
        rows.append(_bot_card(u, status=status) if u else
                    {"id": tid, "name": tid, "username": None, "avatar_url": None, "status": status})
    return jsonify(trusted=rows, members_ok=members_ok,
                   installed=[_bot_card(u, trusted=str(u["id"]) in trusted) for u in installed.values()
                              if str(u["id"]) != str(Config.DISCORD_CLIENT_ID)])


@protection_bp.post("/api/guilds/<int:guild_id>/trusted-bots")
@login_required
def add_trusted_bot(guild_id: int):
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    guild, err = _served_guild_or_error(guild_id)
    if err:
        return err
    raw = str((request.get_json(silent=True) or {}).get("id") or "").strip()
    if not raw.isdigit() or not 15 <= len(raw) <= 21:
        return jsonify(error="bad_id"), 400
    import team_direct
    token = team_direct.bot_token_for(g.db, guild)
    try:
        u = discord_api.get_user(int(raw), token)
    except Exception:
        u = False                       # Discord unreachable: can't verify, allow as unresolved
    if u is None:
        return jsonify(error="unknown_user"), 404
    if u and not u.get("bot"):
        return jsonify(error="not_a_bot"), 400   # a human account is never a trusted bot
    _lock_settings(guild_id)          # held until commit
    ids = _trusted_ids(guild_id)
    if raw not in ids:
        if len(ids) >= 50:
            return jsonify(error="limit_reached"), 400
        ids.append(raw)
        protection.update_extra_section(g.db, guild_id, "bot_policy", {"trusted_bot_ids": ids})
        g.db.add(ProtectionEvent(guild_id=guild_id, category="bot_policy", action="trusted_added",
                                 user_id=int(raw), username=(u or {}).get("username"),
                                 detail="Trusted from the dashboard"))
        g.db.commit()
    return jsonify(ok=True, trusted_bot_ids=ids, resolved=bool(u))


@protection_bp.delete("/api/guilds/<int:guild_id>/trusted-bots/<bot_id>")
@login_required
def remove_trusted_bot(guild_id: int, bot_id: str):
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    if not bot_id.isdigit():
        return jsonify(error="bad_id"), 400
    _lock_settings(guild_id)
    ids = _trusted_ids(guild_id)
    if bot_id in ids:
        ids.remove(bot_id)
        protection.update_extra_section(g.db, guild_id, "bot_policy", {"trusted_bot_ids": ids})
        g.db.add(ProtectionEvent(guild_id=guild_id, category="bot_policy", action="trusted_removed",
                                 user_id=int(bot_id), detail="Removed from the dashboard"))
        g.db.commit()
    return jsonify(ok=True, trusted_bot_ids=ids)


_VIEW_CHANNEL = 1 << 10
_SEND_MESSAGES = 1 << 11


@protection_bp.post("/api/guilds/<int:guild_id>/log-channel/check")
@login_required
def check_log_channel(guild_id: int):
    """Diagnose a staff log / alert channel: is it visible to @everyone (a public
    channel must not receive moderation records), and can the bot post there?
    With {"test": true} it also sends one short message so a permission problem shows
    up now rather than silently when a real event fires."""
    import requests as _rq
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    guild, err = _served_guild_or_error(guild_id)
    if err:
        return err
    body = request.get_json(silent=True) or {}
    cid = str(body.get("channel_id") or "")
    if not cid.isdigit():
        return jsonify(error="bad_channel_id"), 400
    import team_direct
    from models import Role
    token = team_direct.bot_token_for(g.db, guild)
    try:
        raw = discord_api.get_guild_channels(guild_id, token=token)
    except Exception:
        return jsonify(error="discord_unavailable"), 502
    ch = next((c for c in raw if str(c["id"]) == cid), None)
    if ch is None:
        return jsonify(error="not_in_server"), 404
    if ch.get("type") not in (0, 5):
        return jsonify(error="not_a_text_channel"), 400
    everyone = g.db.get(Role, guild_id)
    perms = int(getattr(everyone, "permissions", 0) or 0) if everyone else 0
    for ow in ch.get("permission_overwrites") or []:
        if str(ow.get("id")) == str(guild_id) and ow.get("type") == 0:
            perms = (perms & ~int(ow.get("deny") or 0)) | int(ow.get("allow") or 0)
    public = bool(perms & _VIEW_CHANNEL) or bool(perms & (1 << 3))
    bot, live_public = _bot_channel_access(guild, token, raw, cid)
    if live_public is not None:
        public = live_public           # live roles beat the synced copy of @everyone
    result = {"channel": {"id": cid, "name": ch.get("name")}, "public": public, "test": None, "bot": bot}
    if body.get("test"):
        try:
            r = _rq.post(f"{discord_api.API_BASE}/channels/{cid}/messages",
                         headers=discord_api._bot_headers(token), timeout=10,
                         json={"content": "✅ Guildizer log channel check — this channel will receive staff logs and alerts."})
            result["test"] = {"ok": r.status_code < 300,
                              "error": None if r.status_code < 300 else
                              ("missing_permission" if r.status_code in (401, 403) else "discord_error")}
        except Exception:
            result["test"] = {"ok": False, "error": "discord_unavailable"}
    return jsonify(result)


def _bot_channel_access(guild, token, channels, cid):
    """({"missing": [...], "admin": bool}, everyone_can_view) for one channel, read live.
    (None, None) when Discord is unreachable: the check then answers public/private from
    the synced @everyone role, as before."""
    import channel_access
    try:
        chans, roles, member, bid = channel_access.fetch_live(guild.id, token, channels=channels)
    except Exception:
        return None, None
    ch = next((c for c in chans if str(c["id"]) == str(cid)), None)
    public = channel_access.everyone_can_view(ch, guild.id, roles) if ch else None
    if member is None:
        return None, public
    s = channel_access.summarize(guild.id, chans, roles, member, bid, owner_id=guild.owner_id)
    info = s["channels"].get(str(cid))
    return {"missing": info["missing"] if info else [], "admin": s["admin"]}, public


@protection_bp.get("/api/guilds/<int:guild_id>/bot-access")
@login_required
def get_bot_access(guild_id: int):
    """What the bot can do here: Administrator or not, server-wide permissions that were
    unticked on the add screen, roles above its own (it can't moderate those members) and,
    per text channel, what it lacks to post. Read live from Discord."""
    import channel_access
    import team_direct
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    guild, err = _served_guild_or_error(guild_id)
    if err:
        return err
    token = team_direct.bot_token_for(g.db, guild)
    try:
        chans, roles, member, bid = channel_access.fetch_live(guild_id, token)
    except Exception:
        return jsonify(error="discord_unavailable"), 502
    if member is None:
        return jsonify(error="bot_not_in_server"), 409
    out = channel_access.summarize(guild_id, chans, roles, member, bid, owner_id=guild.owner_id)
    out["private_log_channel"] = Config.private_log_channel_enabled()
    return jsonify(out)


# Sections whose channel the dashboard can create for the owner, and the channel's name.
_PRIVATE_CHANNELS = {
    "mod_log": ("guildizer-mod-log", "Guildizer mod-action log. Staff only."),
    "message_log": ("guildizer-message-log", "Deleted and edited messages. Staff only."),
    "admin_alerts": ("guildizer-alerts", "Guildizer critical alerts. Staff only."),
}


@protection_bp.post("/api/guilds/<int:guild_id>/log-channel/create")
@login_required
def create_private_log_channel(guild_id: int):
    """Create a staff-only text channel for the mod-action log or critical alerts and
    save it as that section's channel. Hidden from @everyone; the bot and the server's
    staff roles (Administrator or Manage Server) can see it. A second click reuses the
    channel instead of making another. Kill switch: GUILDIZER_PRIVATE_LOG_CHANNEL_ENABLED=0."""
    import requests as _rq
    import channel_access as ca
    import team_direct
    from models import Channel
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    if not Config.private_log_channel_enabled():
        return jsonify(error="disabled"), 404
    section = str((request.get_json(silent=True) or {}).get("section") or "")
    if section not in _PRIVATE_CHANNELS:
        return jsonify(error="bad_section"), 400
    guild, err = _served_guild_or_error(guild_id)
    if err:
        return err
    token = team_direct.bot_token_for(g.db, guild)
    # Held until commit: a second click (another tab, a retry) waits here and then finds
    # the channel the first one made, instead of creating a duplicate. No-op on SQLite.
    _lock_settings(guild_id)
    try:
        chans, roles, member, bid = ca.fetch_live(guild_id, token)
    except Exception:
        return jsonify(error="discord_unavailable"), 502
    if member is None:
        return jsonify(error="bot_not_in_server"), 409
    access = ca.summarize(guild_id, chans, roles, member, bid, owner_id=guild.owner_id)
    base = ca.base_permissions(guild_id, roles, member.get("roles") or [],
                               is_owner=str(guild.owner_id) == str(bid))
    # Discord refuses an overwrite that grants a permission the bot doesn't have itself.
    needed = [n for bit, n in ca.POST_NEEDS if not base & bit]
    lacking = [m["name"] for m in access["missing_guild"] if m["name"] in ("Manage Channels", "Manage Roles")]
    if lacking or needed:
        return jsonify(error="missing_permission", missing=lacking + needed), 409

    name, topic = _PRIVATE_CHANNELS[section]
    # Reuse only a channel that is still private and that the bot can post in: a public
    # channel with the same name must never receive moderation records.
    existing = next((c for c in chans if c.get("type") == 0 and c.get("name") == name
                     and not ca.everyone_can_view(c, guild_id, roles)
                     and not access["channels"].get(str(c["id"]), {}).get("missing")), None)
    skipped = []
    if existing is not None:
        ch, created = existing, False
    else:
        post = (ca.VIEW_CHANNEL | ca.SEND_MESSAGES | ca.EMBED_LINKS | ca.ATTACH_FILES | ca.READ_HISTORY) & base
        overwrites = [{"id": str(guild_id), "type": 0, "allow": "0", "deny": str(ca.VIEW_CHANNEL)},
                      {"id": str(bid), "type": 1, "allow": str(post), "deny": "0"}]
        staff_bits = ca.ADMINISTRATOR | discord_api.PERM_MANAGE_GUILD
        staff = sorted((r for r in roles if str(r["id"]) != str(guild_id) and not r.get("managed")
                        and int(r.get("permissions") or 0) & staff_bits),
                       key=lambda r: -int(r.get("position") or 0))[:10]
        for r in staff:
            overwrites.append({"id": str(r["id"]), "type": 0,
                               "allow": str(ca.VIEW_CHANNEL | ca.READ_HISTORY), "deny": "0"})
        reason = "Private log channel, created from the Guildizer dashboard"
        try:
            try:
                ch = discord_api.create_text_channel(guild_id, name, overwrites, topic=topic, reason=reason, token=token)
            except _rq.HTTPError as e:
                # Discord can refuse a staff-role entry. Retry once with only @everyone + the
                # bot, and tell the owner which staff roles still need adding by hand (roles
                # with Administrator see every channel anyway).
                if getattr(e.response, "status_code", 0) != 403 or len(overwrites) == 2:
                    raise
                ch = discord_api.create_text_channel(guild_id, name, overwrites[:2], topic=topic, reason=reason, token=token)
                skipped = [r.get("name") for r in staff if not int(r.get("permissions") or 0) & ca.ADMINISTRATOR]
        except _rq.HTTPError as e:
            code = getattr(e.response, "status_code", 0)
            return jsonify(error="missing_permission" if code in (401, 403) else "discord_error"), 502
        except Exception:
            return jsonify(error="discord_unavailable"), 502
        created = True

    cid = int(ch["id"])
    if g.db.get(Channel, cid) is None:          # show up in the pickers without a resync
        g.db.add(Channel(id=cid, guild_id=guild_id, name=ch.get("name") or name, type=0,
                         position=int(ch.get("position") or 0),
                         parent_id=int(ch["parent_id"]) if ch.get("parent_id") else None))
    protection.update_extra_section(g.db, guild_id, section, {"enabled": True, "channel_id": str(cid)})
    if created:
        g.db.add(ProtectionEvent(guild_id=guild_id, category=section, action="channel_created",
                                 detail=f"Private #{ch.get('name') or name} created from the dashboard"))
    g.db.commit()
    return jsonify(channel={"id": str(cid), "name": ch.get("name") or name, "type": 0},
                   section=section, created=created, staff_roles_skipped=skipped), (201 if created else 200)


@protection_bp.get("/api/guilds/<int:guild_id>/staff-report")
@login_required
def get_staff_report(guild_id: int):
    import staff_report
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    srow = settings_mod.get_or_create(g.db, guild_id)
    g.db.commit()
    return jsonify({**staff_report.DEFAULTS, **((srow.extra or {}).get("staff_report") or {})})


@protection_bp.put("/api/guilds/<int:guild_id>/staff-report")
@login_required
def save_staff_report(guild_id: int):
    import staff_report
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    body = request.get_json(silent=True) or {}
    srow = settings_mod.get_or_create(g.db, guild_id)
    extra = dict(srow.extra or {})
    cfg = {**staff_report.DEFAULTS, **(extra.get("staff_report") or {})}
    if "enabled" in body:
        cfg["enabled"] = bool(body["enabled"])
    if body.get("cadence") in ("weekly", "monthly"):
        cfg["cadence"] = body["cadence"]
    if "weekday" in body:
        cfg["weekday"] = _as_int(body["weekday"], 0, 0, 6)
    if "hour_utc" in body:
        cfg["hour_utc"] = _as_int(body["hour_utc"], 9, 0, 23)
    if isinstance(body.get("sections"), list):
        cfg["sections"] = [x for x in staff_report.SECTIONS if x in body["sections"]]
    extra["staff_report"] = cfg
    srow.extra = extra
    settings_mod.touch(srow)
    g.db.commit()
    return jsonify(cfg)


@protection_bp.get("/api/guilds/<int:guild_id>/protection/events")
@login_required
def list_events(guild_id: int):
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    limit = _as_int(request.args.get("limit", 50), 50, 1, 200)
    offset = _as_int(request.args.get("offset", 0), 0, 0, 1000000)
    q = g.db.query(ProtectionEvent).filter(ProtectionEvent.guild_id == guild_id)
    days = request.args.get("days", "")
    if days.isdigit() and 0 < int(days) <= 365:
        q = q.filter(ProtectionEvent.created_at >= datetime.utcnow() - timedelta(days=int(days)))
    category = (request.args.get("category") or request.args.get("action_type") or "").strip()[:24]
    if category:
        q = q.filter(ProtectionEvent.category == category)
    total = q.count()
    events = (
        q.order_by(ProtectionEvent.created_at.desc(), ProtectionEvent.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return jsonify(events=with_avatars(g.db, guild_id, [e.to_dict() for e in events]), total=total, offset=offset, limit=limit)


@protection_bp.get("/api/guilds/<int:guild_id>/ai-status")
@login_required
def ai_status(guild_id: int):
    """Powers the AI Activity status panel: which AI layers are on + action counts.
    Each block carries a `link` (tab/sub[/focus]) so the dashboard chips can jump
    straight to the relevant setting."""
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    row = protection.get_or_create(g.db, guild_id)
    extra = protection._merged_extra(row)
    smart = (extra.get("automod") or {}).get("smart_mod") or {}
    social = extra.get("social_replies") or {}
    kb = extra.get("kb_replies") or {}
    docs = g.db.query(KnowledgeDocument).filter(KnowledgeDocument.guild_id == guild_id).count()

    now = datetime.utcnow()
    day = now - timedelta(days=1)
    week = now - timedelta(days=7)
    month = now - timedelta(days=30)

    def _count(since=None):
        q = g.db.query(ProtectionEvent).filter(
            ProtectionEvent.guild_id == guild_id,
            ProtectionEvent.category.in_(_AI_CATEGORIES))
        if since is not None:
            q = q.filter(ProtectionEvent.created_at >= since)
        return q.count()

    last = (g.db.query(ProtectionEvent)
            .filter(ProtectionEvent.guild_id == guild_id,
                    ProtectionEvent.category.in_(_AI_CATEGORIES))
            .order_by(ProtectionEvent.created_at.desc()).first())

    return jsonify(
        provider=ai._provider(),
        provider_connected=ai.is_configured(),
        smart_moderation=bool(smart.get("enabled")),
        smart_mod_ai=bool(smart.get("ai_enabled", True)),
        human_like=bool(social.get("enabled")),
        kb_configured=bool(docs > 0 or kb.get("enabled")),
        kb_docs=docs,
        last_action_at=last.created_at.isoformat() + "Z" if last and last.created_at else None,
        counts={"today": _count(day), "week": _count(week),
                "month": _count(month), "total": _count()},
        links={
            "smart_moderation": {"tab": "Moderation", "sub": "Behavior", "focus": "gz.moderation.smart_moderation"},
            "human_like": {"tab": "Moderation", "sub": "Behavior", "focus": "gz.moderation.social_replies"},
            "knowledge_base": {"tab": "AI & Integrations", "sub": "Knowledge Base", "focus": "ai.knowledge_base"},
            "provider": {"tab": "AI & Integrations", "sub": "Knowledge Base", "focus": "ai.platform_ai"},
        },
    )


# --- Phase 10: warnings + reports queues ---------------------------------------
@protection_bp.get("/api/guilds/<int:guild_id>/warnings")
@login_required
def list_warnings(guild_id: int):
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    user_id = request.args.get("user_id")
    uid = int(user_id) if user_id and user_id.isdigit() else None
    limit = _as_int(request.args.get("limit", 50), 50, 1, 200)
    rows = moderation_runtime.list_warnings(g.db, guild_id, uid, limit)
    return jsonify(warnings=with_avatars(g.db, guild_id, [w.to_dict() for w in rows]))


@protection_bp.delete("/api/guilds/<int:guild_id>/warnings/<int:warning_id>")
@login_required
def delete_warning(guild_id: int, warning_id: int):
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    row = g.db.get(MemberWarning, warning_id)
    if row is None or row.guild_id != guild_id:
        return jsonify(error="not_found"), 404
    g.db.delete(row)
    g.db.commit()
    return jsonify(ok=True)


# --- Dashboard moderation actions (Telegizer-parity audit/warnings row menu) ---
# warn / mute (timeout) / kick / tempban / ban, performed via Discord REST so the
# web can act on a member without a gateway. Each is logged to the audit feed.
_MOD_ACTIONS = {"warn", "mute", "kick", "tempban", "ban", "unmute", "unban"}
_EVENT_ACTION = {"warn": "warned", "mute": "timeout", "kick": "kick", "tempban": "ban", "ban": "ban",
                 "unmute": "untimeout", "unban": "unban"}


@protection_bp.post("/api/guilds/<int:guild_id>/moderation/action")
@login_required
def moderation_action(guild_id: int):
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    guild = g.db.get(Guild, guild_id)
    if guild is None:
        return jsonify(error="not_found"), 404
    if not guild.is_served:
        return jsonify(error="bot_not_in_server"), 409

    body = request.get_json(silent=True) or {}
    action = str(body.get("action") or "").lower()
    if action not in _MOD_ACTIONS:
        return jsonify(error="bad_action"), 400
    uid_raw = str(body.get("user_id") or "")
    if not uid_raw.isdigit():
        return jsonify(error="bad_user_id"), 400
    user_id = int(uid_raw)
    username = (body.get("username") or "")[:120] or None
    reason = (body.get("reason") or "Dashboard action")[:300]
    minutes = _as_int(body.get("minutes", 60), 60, 1, 40320)  # mute/tempban window

    import team_direct
    from models import Role
    token = team_direct.bot_token_for(g.db, guild)
    actor = "dashboard user %s" % g.user_id

    # Safeguards (same spirit as the slash commands): never act on the owner, on an
    # administrator, or on anyone at/above the bot's highest role. Lifting a ban/timeout and
    # warning are always allowed. A target who isn't in the server can only be banned.
    if action in ("mute", "kick", "ban", "tempban"):
        if user_id == guild.owner_id:
            return jsonify(error="target_is_owner"), 400
        try:
            member = discord_api.get_member(guild_id, user_id, token)
            if member is None:
                if action in ("mute", "kick"):
                    return jsonify(error="not_in_server"), 404
            else:
                roles = {str(r.id): r for r in g.db.query(Role).filter(Role.guild_id == guild_id).all()}
                theirs = [roles[str(r)] for r in member.get("roles") or [] if str(r) in roles]
                if any(role_policy.dangerous_perms(r.permissions) and int(r.permissions or 0) & (1 << 3) for r in theirs):
                    return jsonify(error="target_is_administrator"), 400
                bot = discord_api.get_member(guild_id, discord_api.get_self_id(token), token) or {}
                bot_top = max([roles[str(r)].position or 0 for r in bot.get("roles") or [] if str(r) in roles] or [0])
                if max([r.position or 0 for r in theirs] or [0]) >= bot_top:
                    return jsonify(error="target_above_bot"), 400
        except Exception:
            return jsonify(error="discord_unavailable"), 502

    try:
        if action == "warn":
            g.db.add(MemberWarning(
                guild_id=guild_id, user_id=user_id, username=username,
                moderator_id=g.user_id, moderator_name="Dashboard", reason=reason,
            ))
        elif action == "mute":
            until = (datetime.utcnow() + timedelta(minutes=minutes)).isoformat() + "Z"
            discord_api.timeout_member(guild_id, user_id, until, reason, token)
        elif action == "kick":
            discord_api.kick_member(guild_id, user_id, reason, token)
            member_presence.mark(g.db, guild_id, user_id, "kicked")
        elif action == "ban":
            import appeals
            appeals.before_ban_rest(g.db, guild, user_id, reason if body.get("reason") else "")
            discord_api.ban_member(guild_id, user_id, reason, token=token)
            member_presence.mark(g.db, guild_id, user_id, "banned")
            moderation_runtime.cancel_unban(g.db, guild_id, user_id)
        elif action == "tempban":
            discord_api.ban_member(guild_id, user_id, reason, token=token)
            member_presence.mark(g.db, guild_id, user_id, "banned")
            moderation_runtime.schedule_unban(g.db, guild_id, user_id, username, minutes * 60, reason)
        elif action == "unmute":
            discord_api.timeout_member(guild_id, user_id, None, reason, token)
        elif action == "unban":
            discord_api.unban_member(guild_id, user_id, reason, token)
            member_presence.clear(g.db, guild_id, user_id)
    except Exception as exc:  # noqa: BLE001
        status = getattr(getattr(exc, "response", None), "status_code", None)
        return jsonify(error="missing_permission" if status in (401, 403)
                       else "member_gone" if status == 404 else "discord_action_failed"), 502

    g.db.add(ProtectionEvent(
        guild_id=guild_id, category="moderation", action=_EVENT_ACTION[action],
        user_id=user_id, username=username, detail=f"{action} · {reason} · by {actor}"[:255],
    ))
    g.db.commit()
    return jsonify(ok=True, action=action)


@protection_bp.get("/api/guilds/<int:guild_id>/reports")
@login_required
def list_reports(guild_id: int):
    """Newest first, without the saved messages (those come with one report)."""
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    base = g.db.query(ModReport).filter(ModReport.guild_id == guild_id)
    status = request.args.get("status", "open")
    q = base if status == "all" else base.filter(ModReport.status == status)
    limit = _as_int(request.args.get("limit", 50), 50, 1, 200)
    offset = _as_int(request.args.get("offset", 0), 0, 0, 1000000)
    rows = q.order_by(ModReport.created_at.desc(), ModReport.id.desc()).offset(offset).limit(limit).all()
    return jsonify(reports=[r.to_dict() for r in rows], total=q.count(),
                   open=base.filter(ModReport.status == "open").count())


@protection_bp.get("/api/guilds/<int:guild_id>/reports/<int:report_id>")
@login_required
def get_report(guild_id: int, report_id: int):
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    base = g.db.query(ModReport).filter(ModReport.guild_id == guild_id)
    row = base.filter(ModReport.id == report_id).first()
    if row is None:
        return jsonify(error="not_found"), 404
    times = base.filter(ModReport.target_id == row.target_id).count() if row.target_id else 0
    ms = g.db.get(ModerationSettings, guild_id)
    reward, penalty = report_review.amounts(protection._merged_extra(ms) if ms else protection.EXTRA_DEFAULTS)
    return jsonify(report={**row.to_dict(), "details": row.details, "times_reported": times},
                   reward_xp=reward, penalty_xp=penalty, xp_on=report_review.xp_on(g.db, guild_id))


@protection_bp.post("/api/guilds/<int:guild_id>/reports/<int:report_id>/review")
@login_required
def review_report(guild_id: int, report_id: int):
    """status: actioned (good report, XP moves) | dismissed (false report)."""
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    status = (request.get_json(silent=True) or {}).get("status")
    if status not in ("actioned", "dismissed"):
        return jsonify(error="invalid_status"), 400
    row = report_review.decide(g.db, guild_id, report_id, status, g.user_id)
    if row is None:
        return jsonify(error="already_reviewed"), 409
    g.db.commit()
    return jsonify(report=row.to_dict())


@protection_bp.post("/api/guilds/<int:guild_id>/raid-events/<int:event_id>/review")
@login_required
def review_raid(guild_id: int, event_id: int):
    """verdict: "real" | "false" | null (undo)."""
    ok, err = _manage_or_403(guild_id)
    if not ok:
        return err
    verdict = (request.get_json(silent=True) or {}).get("verdict")
    if verdict not in ("real", "false", None):
        return jsonify(error="invalid_verdict"), 400
    out = raid_review.review(g.db, guild_id, event_id, verdict)
    if out is None:
        return jsonify(error="not_found"), 404
    g.db.commit()
    return jsonify(out)
