"""Public platform stats — no auth required. Powers the landing page live counters."""
import time
from datetime import datetime, timedelta
from flask import Blueprint, jsonify
from sqlalchemy import func, or_, and_
from ..models import db, TelegramGroup, OfficialMember, BotEvent, AutoReplyLog, Bot, AuditLog
from ..middleware.rate_limit import rate_limit

platform_stats_bp = Blueprint("platform_stats", __name__)


@platform_stats_bp.route("/api/platform/config", methods=["GET"])
@rate_limit(requests_per_minute=120)
def get_public_platform_config():
    """Public (unauthenticated) platform config: branding, links, localization,
    maintenance status and public feature flags. Never returns secrets."""
    from .. import platform_config as pc
    return jsonify(pc.public_config())

@platform_stats_bp.route("/api/platform/proof", methods=["GET"])
@rate_limit(requests_per_minute=120)
def get_public_proof_metrics():
    """Public (unauthenticated) proof metrics — ONLY the keys an admin has flagged
    safe for the landing page. Never exposes internal/ops metrics unless flagged."""
    from .. import platform_config as pc
    from ..feature_usage import compute_proof_metrics
    public_keys = pc.get_setting("proof_public_metrics", None)
    full = compute_proof_metrics(public_keys)
    public = [{"key": m["key"], "label": m["label"], "value": m["value"]}
              for m in full["metrics"] if m["public"]]
    return jsonify({"metrics": public, "generated_at": full["generated_at"]})


# Enforcement actions only (no unban/unmute/removewarning, no raid-mode notes), using the names the
# bots actually write. The old set ("ban", "spam_removed", ...) matched nothing the official bot logs,
# so the landing page showed 0 moderation actions.
# Official bot -> BotEvent.event_type (same names as analytics_insights.OFFICIAL_MOD_EVENT_TYPES).
OFFICIAL_MOD_EVENTS = (
    "mod_warning", "mod_warn", "mod_ban", "mod_kick", "mod_mute", "mod_tempmute",
    "mod_tempban", "mod_purge", "automod_action",
)
# Custom bots -> AuditLog.action_type (DatabaseManager.log_action); plus any "automod_<action>".
CUSTOM_MOD_ACTIONS = ("warn", "ban", "tempban", "kick", "mute", "auto_ban", "bot_banned")


# Public, unauthenticated and hit on every homepage view: keep the last answer for a minute so the
# counts (several full-table COUNTs, audit_logs unindexed on action_type) run at most once a minute.
_STATS_TTL_SECONDS = 60
_stats_cache = {"at": 0.0, "body": None}


@platform_stats_bp.route("/api/platform-stats", methods=["GET"])
@rate_limit(requests_per_minute=60)
def get_platform_stats():
    """Return aggregate platform stats for the public landing page."""
    now = time.monotonic()
    if _stats_cache["body"] is None or now - _stats_cache["at"] > _STATS_TTL_SECONDS:
        _stats_cache["body"] = _compute_platform_stats()
        _stats_cache["at"] = now
    return jsonify(_stats_cache["body"])


def _compute_platform_stats():
    week_ago = datetime.utcnow() - timedelta(days=7)

    # Official bot groups (Telegizer shared bot)
    active_official = TelegramGroup.query.filter(
        TelegramGroup.bot_status == "active",
        TelegramGroup.is_disabled == False,
    ).all()
    official_count = len(active_official)
    official_members = sum(g.member_count or 0 for g in active_official)

    # Custom bots (user-owned bots via Bot model)
    custom_bot_count = db.session.query(func.count(Bot.id)).scalar() or 0

    # Total groups = official + custom bot groups (via Bot → Group relationships)
    from ..models import Group
    custom_group_count = db.session.query(func.count(Group.id)).scalar() or 0
    custom_member_count = db.session.query(func.coalesce(func.sum(Group.telegram_member_count), 0)).scalar() or 0

    total_groups = official_count + custom_group_count
    total_members = official_members + custom_member_count

    # Moderation actions across ALL event sources
    official_mod = db.session.query(func.count(BotEvent.id)).filter(
        BotEvent.event_type.in_(OFFICIAL_MOD_EVENTS),
    ).scalar() or 0
    # Every AutoMod hit writes one "automod_<action>" row; when it warns it ALSO writes a "warn" row with
    # moderator_id "automod" (DatabaseManager.add_warning). Count the hit once: skip AutoMod's own warn rows.
    custom_mod = db.session.query(func.count(AuditLog.id)).filter(or_(
        and_(AuditLog.action_type.in_(CUSTOM_MOD_ACTIONS),
             or_(AuditLog.moderator_id.is_(None), AuditLog.moderator_id != "automod")),
        AuditLog.action_type.like("automod\\_%", escape="\\"),
    )).scalar() or 0
    mod_actions = official_mod + custom_mod

    # AI replies across all groups
    ai_replies = db.session.query(func.count(AutoReplyLog.id)).scalar() or 0

    # New members tracked in last 7 days (OfficialMember joins)
    new_members_week = db.session.query(func.count(OfficialMember.id)).filter(
        OfficialMember.joined_at >= week_ago,
    ).scalar() or 0

    # New official groups added this week
    new_groups_this_week = TelegramGroup.query.filter(
        TelegramGroup.bot_status == "active",
        TelegramGroup.is_disabled == False,
        TelegramGroup.linked_at >= week_ago,
    ).count()

    # Same definitions as the admin Proof Metrics tab, so the landing page and the
    # admin console always agree: groups managed = active now; ever = any status.
    groups_ever = TelegramGroup.query.count()

    return {
        "groups_managed": official_count,
        "groups_ever": groups_ever,
        "total_groups": total_groups,
        "official_groups": official_count,
        "custom_bots": custom_bot_count,
        "total_members": total_members,
        "total_mod_actions": mod_actions,
        "total_ai_replies": ai_replies,
        "new_members_this_week": new_members_week,
        "new_groups_this_week": new_groups_this_week,
        "updated_at": datetime.utcnow().isoformat() + "Z",
    }
