import copy
import logging
import os
from datetime import datetime, timedelta
import requests as _http
from flask import Blueprint, request, jsonify, Response
from flask_jwt_extended import jwt_required, get_jwt_identity
from ..models import db, User, Bot, Group, Member, AuditLog, ScheduledMessage, Raid, AutoResponse, ReportedMessage, TelegramBotStarted, UserTelegramAccount, EscalationEvent
from ..middleware.rate_limit import rate_limit
from .. import engagement as eng
from .. import settings_transfer as st

_PAID_TIERS = {"pro", "enterprise"}

# Settings sections a client is allowed to write. Shared by the official board's
# PUT, and by import on both boards, so a section can never be importable but
# not saveable.
_ALLOWED_SETTING_KEYS = {
    "verification", "welcome", "levels", "automod", "moderation",
    "auto_clean", "reports", "knowledge_base", "auto_responses",
    "digest", "xp", "timezone",
    # features added post-launch
    "social_replies", "image_ai", "raids", "admin_alerts",
    # sections missing from original list — added to fix silent save failures
    "escalation", "reactions", "invites",
    # bot-spam protection (Phase 1 bot_policy, Phase 3 raid_guard)
    "bot_policy", "raid_guard",
    # shared blocks edited by the unified frontend — were rejecting the
    # whole save on the official board (custom board has no allow-list)
    "assistant", "command_routing", "warning_escalation",
    # bans shared between the owner's groups (shared_bans.py)
    "shared_bans",
    # Telegizer-wide spam list: take part / auto-ban (spam_list.py)
    "spam_list",
    # screening of join requests (join_requests.py)
    "join_requests",
    # edited-message log (edit_log.py)
    "edit_log",
    # ban appeals (appeals.py)
    "appeals",
    # scheduled group close (night_mode.py)
    "night_mode",
}

# Sections that have their own endpoint (PUT .../command-table, .../suggestions, .../birthdays). The page loads
# the whole settings object and sends it all back on Save, so these come along
# as a stale copy. Drop them: a stale copy must never undo the dedicated save,
# and on the official board it used to fail the whole save as an unknown key.
_SERVER_MANAGED_KEYS = {"command_table", "suggestions", "birthdays", "streaks", "tickets", "starboard", "boosts", "leave", "games"}

LEADERBOARD_EXPORT_MAX = 20000


def clean_settings_payload(data, current):
    """Remove server-managed sections and unknown sections the client is only
    echoing back unchanged. Returns (cleaned, unknown_changed_keys)."""
    cleaned = {k: v for k, v in (data or {}).items() if k not in _SERVER_MANAGED_KEYS}
    unknown = set(cleaned) - _ALLOWED_SETTING_KEYS
    echoed = {k for k in unknown if (current or {}).get(k) == cleaned[k]}
    for k in echoed:
        cleaned.pop(k)
    return cleaned, unknown - echoed


def _require_paid(user, feature="This feature"):
    """Return a 403 response tuple if user lacks a valid paid subscription, else None."""
    if user.subscription_tier not in _PAID_TIERS:
        return (
            jsonify({
                "error": f"{feature} requires a Pro or Enterprise subscription.",
                "code": "FEATURE_REQUIRES_PRO",
                "feature": feature,
                "upgrade_url": "/pricing",
            }),
            403,
        )
    if not user.subscription_active:
        return (
            jsonify({
                "error": "Your subscription has expired. Please renew to continue using this feature.",
                "code": "SUBSCRIPTION_EXPIRED",
                "upgrade_url": "/pricing",
            }),
            403,
        )
    return None


# Top-level section keys where {"enabled": true} inside triggers the gate.
# These are the actual key names used in TelegramGroup.settings JSON.
_GATED_SECTIONS = {
    "knowledge_base",      # AI knowledge base + /ask command
    "webhooks",            # incoming webhook integrations
    "assistant",           # AI digest
}

# Free-plan core features opened on 2026-11-04 (raids added same day) (they cost us nothing to run).
# Kill switch: set FREE_CORE_FEATURES_OPEN=0 to gate them behind Pro again
# without a deploy.
_FREE_CORE_SECTIONS = {"verification", "levels", "scheduled_messages", "raids"}
_FREE_CORE_KEYS = {"scheduled_messages_enabled", "verification_enabled", "raids_enabled"}
if os.getenv("FREE_CORE_FEATURES_OPEN", "1") == "0":
    _GATED_SECTIONS = _GATED_SECTIONS | _FREE_CORE_SECTIONS

# Direct boolean/flag keys — any truthy value means enabling.
_GATED_KEYS = {
    "advanced_automod", "extended_automod", "analytics_enabled",
    "ai_enabled", "knowledge_base_enabled",
    "digest_enabled",
    "ai_moderation", "smart_spam_detection", "link_analysis",
    "content_classification", "advanced_filters",
}

if os.getenv("FREE_CORE_FEATURES_OPEN", "1") == "0":
    _GATED_KEYS = _GATED_KEYS | _FREE_CORE_KEYS

# Enterprise-only feature keys
_ENTERPRISE_ONLY_KEYS = {
    "white_label", "custom_branding", "api_access", "priority_support",
}

# Human-readable labels for gated feature names shown in upgrade prompts
_FEATURE_LABELS = {
    "verification": "Member Verification",
    "levels": "XP & Levels System",
    "raids": "Raid Coordinator",
    "knowledge_base": "AI Knowledge Base",
    "webhooks": "Webhook Integrations",
    "scheduled_messages": "Scheduled Messages",
    "assistant": "AI Assistant / Digest",
}


def partition_gated_settings(user, incoming_data: dict, current: dict = None, _depth: int = 0):
    """Split a settings payload by what `user`'s plan allows.

    Returns (allowed, skipped). `allowed` is a copy of the payload with every
    out-of-plan feature turned off rather than removed — the configuration stays
    put, so upgrading later is a single toggle instead of a re-entry. `skipped`
    lists {"key", "label", "requires"} for each one, which drives both the PUT
    403 and the import screen's "needs Pro" list.

    `current` is the group's existing settings, if any. A gated feature that is
    ALREADY on is left alone and not reported — otherwise importing a stock
    config would warn about levels/raids/knowledge_base, which ship enabled by
    default, and would flip flags the user never set. Callers that have no
    "current" (a direct save) pass None, which gates every enable.

    Depth-limited to 10 to prevent DoS via deeply nested payloads.

    Two gate types:
    - _GATED_SECTIONS: section keys; gated when nested 'enabled' is True.
    - _GATED_KEYS: flat boolean keys; gated when the value is truthy.
    """
    if _depth > 10:
        return incoming_data, []

    is_paid = user.subscription_tier in _PAID_TIERS
    is_expired = is_paid and not user.subscription_active
    is_enterprise = user.subscription_tier == "enterprise" and not is_expired

    if is_paid and not is_expired and is_enterprise:
        return incoming_data, []

    current = current if isinstance(current, dict) else {}
    allowed, skipped = {}, []

    def _note(key, requires):
        skipped.append({
            "key": key,
            "label": _FEATURE_LABELS.get(key, key),
            "requires": requires,
        })

    def _recurse(key, value):
        sub_allowed, sub_skipped = partition_gated_settings(
            user, value, current.get(key), _depth + 1
        )
        skipped.extend(sub_skipped)
        return sub_allowed

    for key, value in incoming_data.items():
        if key in _ENTERPRISE_ONLY_KEYS and value and not current.get(key):
            _note(key, "enterprise")
            allowed[key] = False
            continue

        # Active paid (non-enterprise): everything but enterprise keys is fine.
        if is_paid and not is_expired:
            allowed[key] = _recurse(key, value) if isinstance(value, dict) else value
            continue

        # Free or expired.
        if key in _GATED_KEYS and value and not current.get(key):
            _note(key, "pro")
            allowed[key] = False
            continue

        if key in _GATED_SECTIONS and isinstance(value, dict):
            sub_allowed = _recurse(key, value)
            existing = current.get(key)
            already_on = isinstance(existing, dict) and bool(existing.get("enabled"))
            if value.get("enabled") and not already_on:
                _note(key, "pro")
                sub_allowed = {**sub_allowed, "enabled": False}
            allowed[key] = sub_allowed
            continue

        allowed[key] = _recurse(key, value) if isinstance(value, dict) else value

    return allowed, skipped


def _check_gated_settings(user, incoming_data: dict, _depth: int = 0):
    """Return a 403 response tuple if the payload enables anything out of plan.

    Direct saves gate every enable (current=None), so this keeps rejecting a
    free user who flips a Pro toggle. Import instead passes the group's current
    settings, filters the payload, and reports what it turned off.
    """
    _, skipped = partition_gated_settings(user, incoming_data, None, _depth)
    if not skipped:
        return None

    first = skipped[0]
    label, key = first["label"], first["key"]
    if first["requires"] == "enterprise":
        return (
            jsonify({
                "error": f"{label} requires an Enterprise subscription.",
                "code": "FEATURE_REQUIRES_ENTERPRISE",
                "feature": key,
                "feature_label": label,
                "upgrade_url": "/pricing",
            }),
            403,
        )
    return (
        jsonify({
            "error": f"{label} requires a Pro or Enterprise subscription.",
            "code": "FEATURE_REQUIRES_PRO",
            "feature": key,
            "feature_label": label,
            "upgrade_url": "/pricing",
        }),
        403,
    )

logger = logging.getLogger(__name__)
settings_bp = Blueprint("settings", __name__, url_prefix="/api")


def _deep_merge(base: dict, override: dict):
    """Recursively merge override into base in-place, preserving nested dicts."""
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = value


# A settings export is a few dozen KB. Anything larger is not one of ours.
MAX_IMPORT_BYTES = 512 * 1024


def plan_import(user, current_settings: dict, raw_file):
    """Shared export/import brain for both the official and custom-bot boards.

    Returns (result, error_response). `result` describes exactly what an apply
    would do — the caller decides whether to write it, so preview and apply can
    never disagree.
    """
    if (request.content_length or 0) > MAX_IMPORT_BYTES:
        return None, (jsonify({
            "error": "That file is too large to be a settings export.",
            "code": "INVALID_EXPORT_FILE",
        }), 413)

    incoming, parse_err = st.parse_export(raw_file)
    if parse_err:
        return None, (jsonify({"error": parse_err, "code": "INVALID_EXPORT_FILE"}), 400)

    unknown = set(incoming) - _ALLOWED_SETTING_KEYS
    if unknown:
        return None, (jsonify({
            "error": f"That file has settings this bot doesn't support: {', '.join(sorted(unknown))}",
            "code": "INVALID_EXPORT_FILE",
        }), 400)

    allowed, skipped = partition_gated_settings(user, incoming, current_settings or {})

    merged = copy.deepcopy(dict(current_settings or {}))
    _deep_merge(merged, allowed)

    return {
        "merged": merged,
        "changes": st.diff_settings(current_settings or {}, allowed),
        "skipped": skipped,
        "bindings_excluded": (raw_file.get("telegizer_settings_export") or {}).get("bindings_excluded", []),
        "source_group": (raw_file.get("telegizer_settings_export") or {}).get("source_group", ""),
    }, None


def _get_current_user():
    user_id = get_jwt_identity()
    return User.query.get(int(user_id))


def _get_bot_and_group(user, bot_id, group_id):
    from ..group_access import get_legacy_bot_group
    bot, group = get_legacy_bot_group(user.id, bot_id, group_id)
    if not bot:
        return None, None, (jsonify({"error": "Bot not found"}), 404)
    if not group:
        return bot, None, (jsonify({"error": "Group not found"}), 404)
    return bot, group, None


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/settings", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def get_group_settings(bot_id, group_id):
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        # Annotate escalation admin DM eligibility (has the admin started the bot?)
        escalation_dm_status = {}
        try:
            admin_ids = (group.settings or {}).get("escalation", {}).get("admin_ids", [])
            for admin_id in admin_ids:
                if admin_id:
                    started = TelegramBotStarted.query.filter_by(
                        telegram_user_id=str(admin_id).lstrip("@")
                    ).first()
                    escalation_dm_status[str(admin_id)] = started is not None
        except Exception:
            pass
        from ..group_access import role_for_ui, plan_tier_for_ui
        return jsonify({"settings": group.settings, "group": group.to_dict(),
                        "escalation_dm_status": escalation_dm_status,
                        "access_role": role_for_ui(user.id, group.telegram_group_id, bot.user_id),
                        "owner_plan": plan_tier_for_ui(user, bot.user_id)})
    except Exception as e:
        logger.error(f"get_group_settings error: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/settings/export", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=10)
def export_group_settings(bot_id, group_id):
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        envelope = st.build_export(
            group.settings or {}, group_title=group.group_name or "", scope="custom"
        )
        return jsonify(envelope)
    except st.SecretLeakError as e:
        logger.error(f"export_group_settings blocked: {e}")
        return jsonify({"error": "Export is temporarily unavailable for this group."}), 500
    except Exception as e:
        logger.error(f"export_group_settings error: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/settings/import", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=10)
def import_group_settings(bot_id, group_id):
    """dry_run=true returns the preview; dry_run=false applies the same merge."""
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err

        body = request.get_json() or {}
        raw_file = body.get("file")
        if not isinstance(raw_file, dict):
            return jsonify({"error": "No settings file provided."}), 400
        dry_run = bool(body.get("dry_run", True))

        from ..group_access import plan_user
        result, plan_err = plan_import(plan_user(user, bot.user_id), group.settings or {}, raw_file)
        if plan_err:
            return plan_err

        if dry_run:
            return jsonify({
                "applied": False,
                "changes": result["changes"],
                "skipped": result["skipped"],
                "bindings_excluded": result["bindings_excluded"],
                "source_group": result["source_group"],
            })

        from sqlalchemy.orm.attributes import flag_modified
        group.settings = result["merged"]
        flag_modified(group, "settings")
        tz = result["merged"].get("timezone")
        if isinstance(tz, str) and tz.strip():
            group.timezone = tz.strip()
        db.session.commit()

        logger.info(
            f"settings import applied bot={bot_id} group={group_id} user={user.id} "
            f"changes={len(result['changes'])} skipped={len(result['skipped'])}"
        )
        return jsonify({
            "applied": True,
            "changes": result["changes"],
            "skipped": result["skipped"],
            "bindings_excluded": result["bindings_excluded"],
            "settings": group.settings,
            "message": f"Imported {len(result['changes'])} setting(s).",
        })
    except Exception as e:
        logger.error(f"import_group_settings error: {e}", exc_info=True)
        try:
            db.session.rollback()
        except Exception:
            pass
        return jsonify({"error": str(e)}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/settings", methods=["PUT"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def update_group_settings(bot_id, group_id):
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        data = request.get_json()
        if not data:
            return jsonify({"error": "No data provided"}), 400
        data = {k: v for k, v in data.items() if k not in _SERVER_MANAGED_KEYS}
        from ..shared_bans import keep_owner_only
        keep_owner_only(data, user.id, bot.user_id)
        from ..group_access import plan_user
        gated_err = _check_gated_settings(plan_user(user, bot.user_id), data)
        if gated_err:
            return gated_err
        current = dict(group.settings or {})
        _deep_merge(current, data)
        group.settings = current
        from sqlalchemy.orm.attributes import flag_modified
        flag_modified(group, "settings")
        # Keep the dedicated timezone column in sync so it's queryable directly.
        if "timezone" in data and isinstance(data.get("timezone"), str):
            group.timezone = data["timezone"].strip() or "UTC"
        if isinstance(data.get("levels"), dict) and "roles" in data["levels"]:
            # Role ladder edited: re-derive every member's role from their level.
            from ..bot_features.levels import resync_roles
            resync_roles(Member, Member.group_id == group.id,
                         (group.settings or {}).get("levels", {}).get("roles", []))
        db.session.commit()
        # Record real "configured" usage per module saved (Phase 7) — custom scope.
        try:
            from ..feature_usage import log_settings_saved
            log_settings_saved(
                "custom", list(data.keys()),
                group_ref=str(group.id), bot_ref=str(bot.id),
                user_ref=str(user.id), db=db,
            )
        except Exception:
            pass
        return jsonify({"settings": group.settings, "timezone": group.timezone or "UTC", "message": "Settings updated"})
    except Exception as e:
        logger.error(f"update_group_settings error: {e}", exc_info=True)
        try:
            db.session.rollback()
        except Exception:
            pass
        return jsonify({"error": str(e)}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/admins", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=20)
def get_group_admins(bot_id, group_id):
    """Fetch current Telegram admins and annotate with @telegizer_bot DM ability."""
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err

        try:
            token = bot.get_token()
        except Exception:
            return jsonify({"error": "Could not decrypt bot token"}), 500

        resp = _http.get(
            f"https://api.telegram.org/bot{token}/getChatAdministrators",
            params={"chat_id": group.telegram_group_id},
            timeout=10,
        ).json()

        if not resp.get("ok"):
            return jsonify({"error": resp.get("description", "Telegram API error"), "admins": []}), 200

        admins = []
        for member in resp.get("result", []):
            u = member.get("user", {})
            uid = str(u.get("id", ""))
            if u.get("is_bot"):
                continue
            admins.append({
                "user_id": uid,
                "username": u.get("username"),
                "first_name": u.get("first_name", ""),
                "status": member.get("status"),
                "can_dm": TelegramBotStarted.has_started(uid) if uid else False,
            })
        return jsonify({"admins": admins})
    except Exception as e:
        logger.error(f"get_group_admins error: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/members", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def get_members(bot_id, group_id):
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        page = request.args.get("page", 1, type=int)
        per_page = min(request.args.get("per_page", 50, type=int), 100)
        search = request.args.get("q", "") or request.args.get("search", "")
        role_filter = request.args.get("role", "")
        is_verified = request.args.get("is_verified", "")
        has_wallet = request.args.get("has_wallet", "")
        has_warnings = request.args.get("has_warnings", "")
        is_muted = request.args.get("is_muted", "")
        sort_by = request.args.get("sort_by", "xp")
        sort_dir = request.args.get("sort_dir", "desc")
        period = request.args.get("period", "all")
        period_is_window = period in ("1d", "7d", "30d")

        query = Member.query.filter_by(group_id=group.id)

        # Role shown is derived from level + the group's current role ladder (never stale).
        from ..bot_features.levels import role_for_level
        _roles = (group.settings or {}).get("levels", {}).get("roles", [])

        def _member_view(m):
            d = m.to_dict()
            d["role"] = role_for_level(_roles, m.level or 1)
            return d

        if search:
            query = query.filter(
                (Member.username.ilike(f"%{search}%")) |
                (Member.first_name.ilike(f"%{search}%"))
            )
        if role_filter:
            query = query.filter(Member.role == role_filter)
        if is_verified:
            query = query.filter(Member.is_verified == (is_verified.lower() == "true"))
        if has_wallet:
            if has_wallet.lower() == "true":
                query = query.filter(Member.wallet_address.isnot(None), Member.wallet_address != "")
            else:
                query = query.filter(
                    (Member.wallet_address.is_(None)) | (Member.wallet_address == "")
                )
        if has_warnings:
            if has_warnings.lower() == "true":
                query = query.filter(Member.warnings > 0)
        if is_muted:
            query = query.filter(Member.is_muted == (is_muted.lower() == "true"))
        # Records-based filter: members holding >=1 warning record (same definition
        # the Warnings tab and the Members summary use).
        from ..analytics_insights import GroupScope as _GS, warned_user_ids_query, active_warning_counts
        _sc = _GS("custom", group)
        if (request.args.get("has_active_warnings") or "").lower() == "true":
            query = query.filter(Member.telegram_user_id.in_(warned_user_ids_query(_sc).scalar_subquery()))
        # Members stat tiles (Active / New / Left / Banned) filter the list too.
        from ..analytics_insights import filter_members_by_status
        query = filter_members_by_status(_sc, query, (request.args.get("status") or "").lower(), period)

        _sort_map = {
            "xp": Member.xp, "level": Member.level, "first_name": Member.first_name,
            "joined_at": Member.joined_at, "warnings": Member.warnings, "role": Member.role,
            "is_verified": Member.is_verified, "wallet_address": Member.wallet_address,
            "xp_1d": Member.xp_1d, "xp_7d": Member.xp_7d, "xp_30d": Member.xp_30d,
        }
        # Period (1d/7d/30d): outer-join the XP ledger so displayed window XP and
        # XP-sort ordering reflect the true rolling window, not stale snapshots.
        if period_is_window:
            from ..database import xp_period_subquery
            from sqlalchemy import func
            sums_sq = xp_period_subquery("custom", period)
            psum = func.coalesce(sums_sq.c.psum, 0)
            total = query.count()
            jq = query.outerjoin(sums_sq, sums_sq.c.mid == Member.id).add_columns(psum.label("psum"))
            order_expr = psum if sort_by == "xp" else _sort_map.get(sort_by, Member.xp)
            jq = jq.order_by(order_expr.desc() if sort_dir == "desc" else order_expr.asc())
            rows = jq.offset((page - 1) * per_page).limit(per_page).all()
            col = {"1d": "xp_1d", "7d": "xp_7d", "30d": "xp_30d"}[period]
            members_out = []
            for m, psum_val in rows:
                setattr(m, col, int(psum_val or 0))
                members_out.append(_member_view(m))
            from ..analytics_insights import annotate_removed
            annotate_removed(_sc, [m for m, _ in rows], members_out)
            _wc = active_warning_counts(_sc, [d["telegram_user_id"] for d in members_out])
            for d in members_out:
                d["active_warnings"] = _wc.get(d["telegram_user_id"], 0)
            return jsonify({
                "members": members_out,
                "total": total,
                "pages": max(1, (total + per_page - 1) // per_page),
                "page": page,
                "per_page": per_page,
            })

        sort_col = _sort_map.get(sort_by, Member.xp)
        query = query.order_by(sort_col.desc() if sort_dir == "desc" else sort_col.asc())
        paginated = query.paginate(page=page, per_page=per_page, error_out=False)
        _out = [_member_view(m) for m in paginated.items]
        from ..analytics_insights import annotate_removed
        annotate_removed(_sc, paginated.items, _out)
        _wc = active_warning_counts(_sc, [d["telegram_user_id"] for d in _out])
        for d in _out:
            d["active_warnings"] = _wc.get(d["telegram_user_id"], 0)
        return jsonify({
            "members": _out,
            "total": paginated.total,
            "pages": paginated.pages,
            "page": page,
            "per_page": per_page,
        })
    except Exception as e:
        logger.error(f"get_members error: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/audit-logs", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def get_audit_logs(bot_id, group_id):
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        page = request.args.get("page", 1, type=int)
        per_page = min(request.args.get("per_page", 50, type=int), 100)
        action_type = request.args.get("action_type", "")
        search = (request.args.get("q") or request.args.get("search") or "").strip()
        query = AuditLog.query.filter_by(group_id=group.id)
        if action_type:
            query = query.filter_by(action_type=action_type)
        # Same period filter the grouped Audit Log view uses ("all"/omitted = everything).
        _days_raw = (request.args.get("days") or "").lower().rstrip("d")
        if _days_raw.isdigit() and int(_days_raw) > 0:
            query = query.filter(AuditLog.timestamp >= datetime.utcnow() - timedelta(days=int(_days_raw)))
        if search:
            like = f"%{search}%"
            query = query.filter(db.or_(
                AuditLog.target_username.ilike(like),
                AuditLog.target_user_id.ilike(like),
                AuditLog.moderator_username.ilike(like),
                AuditLog.reason.ilike(like),
                AuditLog.action_type.ilike(like),
            ))
        query = query.order_by(AuditLog.timestamp.desc())
        paginated = query.paginate(page=page, per_page=per_page, error_out=False)
        return jsonify({
            "logs": [log.to_dict() for log in paginated.items],
            "total": paginated.total,
            "pages": paginated.pages,
            "page": page,
            "per_page": per_page,
        })
    except Exception as e:
        logger.error(f"get_audit_logs error: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/ai-activity", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def get_custom_ai_activity(bot_id, group_id):
    """AI Activity metrics + timeline for a custom-bot group."""
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        from ..ai_activity import activity_summary, parse_days as parse_activity_days
        page = request.args.get("page", 1, type=int)
        category = request.args.get("category") or None
        status = request.args.get("status") or None
        return jsonify(activity_summary("custom", group.id, page=page, category=category, status=status,
                                    days=parse_activity_days(request.args.get("days"))))
    except Exception as e:
        logger.error(f"get_custom_ai_activity error: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/ai-activity/<int:activity_id>/feedback", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def custom_ai_activity_feedback(bot_id, group_id, activity_id):
    """Record admin feedback on an AI action (custom lineage) and optionally save
    a corrected knowledge answer back as an AI-knowledge auto-reply."""
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err

        from ..models import AIActivity
        from sqlalchemy.orm.attributes import flag_modified
        act = AIActivity.query.filter_by(
            id=activity_id, scope="custom", group_ref=str(group.id)
        ).first()
        if not act:
            return jsonify({"error": "Activity not found"}), 404

        data = request.get_json() or {}
        rating = (data.get("rating") or "").strip().lower()
        note = (data.get("note") or "").strip()
        corrected = (data.get("corrected_answer") or "").strip()
        save_to_kb = bool(data.get("save_to_kb"))

        meta = dict(act.meta or {})
        meta["feedback"] = {
            "rating": rating if rating in ("good", "bad") else None,
            "note": note or None,
            "corrected_answer": corrected or None,
            "reviewed_by": user.full_name or user.email,
            "reviewed_at": datetime.utcnow().isoformat(),
        }
        if corrected:
            meta["answer"] = corrected[:1000]
        act.meta = meta
        flag_modified(act, "meta")

        saved_to_kb = False
        if save_to_kb and corrected and act.category == "knowledge" and act.detail:
            db.session.add(AutoResponse(
                group_id=group.id,
                trigger_text=act.detail[:500],
                response_text=corrected,
                match_type="contains",
                use_as_ai_knowledge=True,
                is_enabled=True,
            ))
            saved_to_kb = True

        db.session.commit()
        return jsonify({"ok": True, "saved_to_kb": saved_to_kb})
    except Exception as e:
        logger.error(f"custom_ai_activity_feedback error: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/ai-status", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def get_custom_ai_status(bot_id, group_id):
    """AI Status panel for a custom-bot group."""
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        from ..ai_activity import ai_status
        from ..models import KnowledgeDocument, WebhookIntegration, UserApiKey
        from ..config import Config

        s = group.settings or {}
        # Smart Moderation lives at automod.smart_mod.enabled (legacy top-level kept as fallback).
        smart = (s.get("automod", {}) or {}).get("smart_mod", {}) or {}
        legacy_smart = s.get("smart_mod", {}) or {}
        moderation_enabled = bool(
            smart.get("enabled") or legacy_smart.get("enabled")
            or s.get("ai_moderation") or s.get("smart_spam_detection")
        )
        integrations_connected = WebhookIntegration.query.filter_by(
            group_id=group.id, is_active=True
        ).first() is not None
        kb_configured = KnowledgeDocument.query.filter_by(group_id=group.id).first() is not None
        provider_connected = bool(Config.OPENAI_API_KEY) or UserApiKey.query.filter_by(
            user_id=user.id, is_active=True
        ).first() is not None
        return jsonify(ai_status(
            "custom", group.id,
            moderation_enabled=moderation_enabled,
            integrations_connected=integrations_connected,
            kb_configured=kb_configured,
            provider_connected=provider_connected,
        ))
    except Exception as e:
        logger.error(f"get_custom_ai_status error: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/forum-topics", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def get_custom_bot_forum_topics(bot_id, group_id):
    """Return cached forum topics for a custom-bot group."""
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        from ..forum_topics import topics_for
        try:
            token = (bot.get_token() or "").strip()
        except Exception:
            token = ""
        return jsonify({"topics": topics_for(db, group, group.telegram_group_id, token)})
    except Exception as e:
        logger.error(f"get_custom_bot_forum_topics error: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/leaderboard", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def get_custom_bot_leaderboard(bot_id, group_id):
    """XP leaderboard for custom-bot groups (reads from Member table, not OfficialMember)."""
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        # export=1 (CSV download) returns every ranked member, not just the top 100.
        limit = min(request.args.get("limit", 20, type=int),
                    LEADERBOARD_EXPORT_MAX if request.args.get("export") == "1" else 100)
        period = request.args.get("period", "all")
        has_wallet_filter = request.args.get("has_wallet")
        search = (request.args.get("q") or "").strip().lower()

        def _apply_search(qry):
            if not search:
                return qry
            like = f"%{search}%"
            return qry.filter(db.or_(
                Member.username.ilike(like),
                Member.first_name.ilike(like),
                Member.telegram_user_id.ilike(like),
                Member.wallet_address.ilike(like),
            ))

        # Period (1d/7d/30d): true rolling window straight from the XP ledger.
        if period in ("1d", "7d", "30d"):
            from ..database import xp_period_subquery
            sums_sq = xp_period_subquery("custom", period)
            q = (
                db.session.query(Member, sums_sq.c.psum)
                .join(sums_sq, sums_sq.c.mid == Member.id)
                .filter(Member.group_id == group.id, sums_sq.c.psum > 0)
            )
            if has_wallet_filter == "true":
                q = q.filter(Member.wallet_address.isnot(None), Member.wallet_address != "")
            q = _apply_search(q)
            total_ranked = q.count()
            # id ASC: deterministic tie-break only (never reorders different XP).
            rows = q.order_by(sums_sq.c.psum.desc(), Member.id.asc()).limit(limit).all()
            col = {"1d": "xp_1d", "7d": "xp_7d", "30d": "xp_30d"}[period]
            out = []
            for m, psum in rows:
                setattr(m, col, int(psum or 0))
                out.append(m.to_dict())
            from ..analytics_insights import GroupScope as _GS, annotate_removed
            annotate_removed(_GS("custom", group), [m for m, _ in rows], out)
            return jsonify({"members": out, "total_ranked": total_ranked, "period": period})

        members_q = Member.query.filter_by(group_id=group.id)
        if has_wallet_filter == "true":
            members_q = members_q.filter(
                Member.wallet_address.isnot(None),
                Member.wallet_address != "",
            )
        members_q = _apply_search(members_q)
        total_ranked = members_q.count()
        members = members_q.order_by(Member.xp.desc(), Member.id.asc()).limit(limit).all()
        from ..analytics_insights import GroupScope, week_xp_for
        week = week_xp_for(GroupScope("custom", group), [m.id for m in members])
        out = []
        for m in members:
            d = m.to_dict()
            d["xp_week_ledger"] = week.get(m.id, 0)   # true 7-day XP (lifetime view only)
            out.append(d)
        from ..analytics_insights import annotate_removed
        annotate_removed(GroupScope("custom", group), members, out)
        return jsonify({"members": out, "total_ranked": total_ranked, "period": "all"})
    except Exception as e:
        logger.error(f"get_custom_bot_leaderboard error: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/members/<user_id>/moderate", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=20)
def moderate_custom_member(bot_id, group_id, user_id):
    """Run a moderation action on one member from a custom-bot dashboard.

    Supported actions: warn / mute / kick / ban / tempban. Performs the Telegram
    call through the running custom bot, records an AuditLog row (so it shows in
    the Audit Log) and updates the member. Single owner-chosen target only, per
    the anti-ban rule.
    """
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err

        data = request.get_json() or {}
        action = (data.get("action") or "").strip().lower()
        if action not in {"warn", "mute", "kick", "ban", "tempban", "unmute", "unban"}:
            return jsonify({"error": f"Invalid action '{action}'"}), 400
        reason = (data.get("reason") or "").strip() or "Action taken from dashboard"
        try:
            duration_minutes = int(data.get("duration_minutes") or 0)
        except (TypeError, ValueError):
            duration_minutes = 0

        member = Member.query.filter_by(group_id=group.id, telegram_user_id=str(user_id)).first()
        target_username = member.username if member else None
        target_name = (member.first_name if member and member.first_name else None) \
            or (f"@{target_username}" if target_username else f"User {user_id}")
        moderator_name = user.full_name or user.email or "Dashboard admin"

        def _audit(at):
            db.session.add(AuditLog(
                group_id=group.id, action_type=at,
                target_user_id=str(user_id), target_username=target_username,
                moderator_username=moderator_name, reason=reason,
                extra_data={"source": "dashboard", "duration_minutes": duration_minutes or None},
            ))

        if action == "warn":
            _audit("warn")
            if member:
                member.warnings = (member.warnings or 0) + 1
            db.session.commit()
            return jsonify({"ok": True, "action": action})

        from ..bot_manager import bot_manager
        from telegram import ChatPermissions
        chat_id = int(group.telegram_group_id)

        async def _do(_bot):
            if action == "ban":
                await _bot.ban_chat_member(chat_id=chat_id, user_id=int(user_id))
            elif action == "tempban":
                until = datetime.utcnow() + timedelta(minutes=(duration_minutes or 1440))
                await _bot.ban_chat_member(chat_id=chat_id, user_id=int(user_id), until_date=until)
            elif action == "kick":
                await _bot.ban_chat_member(chat_id=chat_id, user_id=int(user_id))
                await _bot.unban_chat_member(chat_id=chat_id, user_id=int(user_id))
            elif action == "mute":
                until = datetime.utcnow() + timedelta(minutes=(duration_minutes or 60))
                await _bot.restrict_chat_member(
                    chat_id=chat_id, user_id=int(user_id),
                    permissions=ChatPermissions(can_send_messages=False), until_date=until,
                )
            elif action == "unmute":
                # Restore the group's DEFAULT member permissions (proper unmute),
                # falling back to a permissive set if they can't be read.
                try:
                    default_perms = (await _bot.get_chat(chat_id)).permissions
                except Exception:
                    default_perms = None
                from ..telegram_permissions import full_member_permissions
                await _bot.restrict_chat_member(
                    chat_id=chat_id, user_id=int(user_id),
                    permissions=default_perms or full_member_permissions(),
                )
            elif action == "unban":
                await _bot.unban_chat_member(chat_id=chat_id, user_id=int(user_id), only_if_banned=True)

        # Prefer the in-process runtime; on web instances the bot runs in a
        # separate worker, so fall back to a standalone Bot using this custom
        # bot's stored token (the action is a single REST call).
        import asyncio
        tg_bot, loop = bot_manager.get_bot_runtime(bot.id)
        try:
            if tg_bot and loop:
                asyncio.run_coroutine_threadsafe(_do(tg_bot), loop).result(timeout=15)
            else:
                token = (bot.get_token() or "").strip()
                if not token:
                    return jsonify({"error": "Bot token unavailable — cannot run the action."}), 503
                import telegram
                asyncio.run(_do(telegram.Bot(token=token)))
        except Exception as exc:
            return jsonify({"error": f"Telegram refused the action: {exc}"}), 502

        if action == "mute" and member:
            member.is_muted = True
            member.mute_until = datetime.utcnow() + timedelta(minutes=(duration_minutes or 60))
        if action == "unmute" and member:
            member.is_muted = False
            member.mute_until = None
        if action in ("ban", "tempban") and member and hasattr(member, "is_banned"):
            member.is_banned = (action == "ban")
        if action == "unban" and member and hasattr(member, "is_banned"):
            member.is_banned = False
        from ..member_presence import mark_removed, clear_removed
        if action in ("kick", "ban"):
            mark_removed(member, "kicked" if action == "kick" else "banned")
        elif action == "unban":
            clear_removed(member)
        _audit(action)
        db.session.commit()
        from .. import shared_bans
        if action == "ban":
            shared_bans.on_ban(f"bot:{bot.id}", group.telegram_group_id, user_id, target_name, reason)
        elif action == "unban":
            shared_bans.on_unban(f"bot:{bot.id}", group.telegram_group_id, user_id)
        return jsonify({"ok": True, "action": action})
    except Exception as e:
        logger.error(f"moderate_custom_member error: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/warnings", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def get_custom_bot_warnings(bot_id, group_id):
    """Warnings for custom-bot groups (warn entries from AuditLog).

    Mirrors the official endpoint: real total + pagination + server-side search +
    member identity enrichment (not just the raw target_user_id).
    """
    try:
        from sqlalchemy import or_ as _or
        from ..models import Member

        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err

        q = AuditLog.query.filter_by(group_id=group.id, action_type="warn")
        target_user_id = request.args.get("user_id")
        if target_user_id:
            q = q.filter_by(target_user_id=str(target_user_id))

        search = (request.args.get("search") or "").strip()
        if search:
            like = f"%{search}%"
            q = q.filter(_or(
                AuditLog.target_user_id.ilike(like),
                AuditLog.target_username.ilike(like),
                AuditLog.moderator_username.ilike(like),
                AuditLog.reason.ilike(like),
            ))

        total = q.count()
        try:
            page = max(1, int(request.args.get("page", 1)))
        except (TypeError, ValueError):
            page = 1
        try:
            per_page = min(200, max(1, int(request.args.get("per_page", 50))))
        except (TypeError, ValueError):
            per_page = 50

        logs = (
            q.order_by(AuditLog.timestamp.desc())
            .offset((page - 1) * per_page).limit(per_page).all()
        )

        # Identity enrichment from the custom-bot Member table (one lookup map).
        uid_set = {log.target_user_id for log in logs if log.target_user_id}
        members = {}
        if uid_set:
            for m in Member.query.filter(
                Member.group_id == group.id, Member.telegram_user_id.in_(uid_set)
            ).all():
                members[m.telegram_user_id] = m

        warnings = []
        for log in logs:
            m = members.get(log.target_user_id)
            full_name = None
            if m:
                full_name = (" ".join(p for p in [m.first_name, m.last_name] if p) or None)
            warnings.append({
                "id": log.id,
                "telegram_group_id": str(group.telegram_group_id),
                "target_user_id": log.target_user_id,
                "target_username": log.target_username,
                "moderator_user_id": log.moderator_id,
                "moderator_username": log.moderator_username,
                "reason": log.reason,
                "message_text": (log.extra_data or {}).get("message_text"),
                "active": True,
                "created_at": log.timestamp.isoformat(),
                "total_warnings": (log.extra_data or {}).get("total_warnings"),
                "full_name": full_name,
                "resolved_username": log.target_username or (m.username if m else None),
            })

        return jsonify({
            "warnings": warnings,
            "total": total,
            "active_total": total,
            "page": page,
            "per_page": per_page,
            "pages": (total + per_page - 1) // per_page if per_page else 1,
        })
    except Exception as e:
        logger.error(f"get_custom_bot_warnings error: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/warnings/<int:warning_id>", methods=["DELETE"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def delete_custom_bot_warning(bot_id, group_id, warning_id):
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        log = AuditLog.query.filter_by(id=warning_id, group_id=group.id, action_type="warn").first_or_404()
        member = Member.query.filter_by(
            group_id=group.id,
            telegram_user_id=str(log.target_user_id),
        ).first()
        if member and (member.warnings or 0) > 0:
            member.warnings -= 1
        db.session.delete(log)
        db.session.commit()
        return jsonify({"message": "Warning removed"}), 200
    except Exception as e:
        logger.error(f"delete_custom_bot_warning error: {e}", exc_info=True)
        db.session.rollback()
        return jsonify({"error": str(e)}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/scheduled-messages", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def get_scheduled_messages(bot_id, group_id):
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        messages = ScheduledMessage.query.filter_by(group_id=group.id).order_by(ScheduledMessage.send_at).all()
        return jsonify({"scheduled_messages": [m.to_dict() for m in messages]})
    except Exception as e:
        logger.error(f"get_scheduled_messages error for group {group_id}: {e}", exc_info=True)
        return jsonify({"error": f"Failed to load scheduled messages: {str(e)}"}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/scheduled-messages", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=10)
def create_scheduled_message(bot_id, group_id):
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        from ..group_access import plan_user
        sub_err = _require_paid(plan_user(user, bot.user_id), "Scheduled messages")
        if sub_err:
            return sub_err
        data = request.get_json()
        if not data:
            return jsonify({"error": "No data provided"}), 400
        required = ["title", "message_text", "send_at"]
        for field in required:
            if not data.get(field):
                return jsonify({"error": f"{field} is required"}), 400
        # Authoritative source: groups.timezone column, then settings JSON fallback.
        group_default_tz = (
            group.timezone
            or (group.settings or {}).get("timezone", "UTC")
            or "UTC"
        )
        tz_name = (data.get("timezone") or group_default_tz).strip() or "UTC"

        def _parse_dt_tz(s, tz=tz_name):
            """Convert a datetime string to a naive UTC datetime.

            If the string already carries a UTC offset (ISO 8601 with Z or +HH:MM)
            it is converted directly to UTC.  Otherwise the string is treated as
            local time in *tz* and converted accordingly.
            """
            from zoneinfo import ZoneInfo
            s = str(s).strip()
            has_tz_info = s.endswith("Z") or (
                "T" in s and ("+" in s[10:] or s.count("-") > 2)
            )
            if has_tz_info:
                s = s.replace("Z", "+00:00")
                if len(s) == 16:
                    s += ":00"
                dt = datetime.fromisoformat(s)
                if dt.tzinfo is not None:
                    from datetime import timezone as _stdtz
                    dt = dt.astimezone(_stdtz.utc).replace(tzinfo=None)
                return dt
            # Plain local datetime — apply given timezone
            if len(s) == 16:
                s += ":00"
            try:
                zone = ZoneInfo(tz)
            except Exception:
                zone = ZoneInfo("UTC")
            local_dt = datetime.fromisoformat(s).replace(tzinfo=zone)
            return local_dt.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)

        try:
            send_at = _parse_dt_tz(data["send_at"])
        except ValueError:
            return jsonify({"error": "Invalid send_at format"}), 400
        stop_date = None
        if data.get("stop_date"):
            try:
                stop_date = _parse_dt_tz(data["stop_date"])
            except ValueError:
                return jsonify({"error": "Invalid stop_date format"}), 400
        _repeat = data.get("repeat_interval")
        if _repeat is not None:
            try:
                _repeat = int(_repeat)
                if _repeat < 60:
                    return jsonify({"error": "repeat_interval must be at least 60 minutes"}), 400
                if _repeat > 525600:
                    return jsonify({"error": "repeat_interval must be at most 525600 minutes (1 year)"}), 400
            except (TypeError, ValueError):
                return jsonify({"error": "repeat_interval must be an integer (minutes)"}), 400
        msg = ScheduledMessage(
            group_id=group.id,
            title=data["title"],
            message_text=data["message_text"],
            media_url=data.get("media_url"),
            buttons=data.get("buttons"),
            send_at=send_at,
            repeat_interval=_repeat,
            stop_date=stop_date,
            pin_message=data.get("pin_message", False),
            auto_delete_after=data.get("auto_delete_after"),
            link_preview_enabled=data.get("link_preview_enabled", True),
            topic_id=data.get("topic_id"),
            timezone=tz_name,
        )
        db.session.add(msg)
        db.session.commit()
        try:
            from ..feature_usage import log_feature_usage
            log_feature_usage("custom", "scheduler", group_ref=str(group.id),
                              bot_ref=str(bot.id), user_ref=str(user.id), action="created")
        except Exception:
            pass
        return jsonify({"scheduled_message": msg.to_dict(), "message": "Scheduled message created"}), 201
    except Exception as e:
        logger.error(f"create_scheduled_message error for group {group_id}: {e}", exc_info=True)
        try:
            db.session.rollback()
        except Exception:
            pass
        return jsonify({"error": str(e)}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/ai-reply-sample", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=6, per="user")
def ai_reply_sample_custom(bot_id, group_id):
    """AI reply sample for a legacy custom-bot group. Preview only; see backend/ai_preview.py."""
    from .. import ai_preview as prev
    from ..group_access import plan_user
    user = _get_current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404
    bot, group, err = _get_bot_and_group(user, bot_id, group_id)  # viewers get 403 here (POST)
    if err:
        return err
    payload, status = prev.generate_group_sample(
        plan_owner=plan_user(user, bot.user_id), owner_user_id=bot.user_id,
        telegram_group_id=group.telegram_group_id,  # key lookup by chat id: Group.id is not telegram_groups.id
        group_name=getattr(group, "group_name", None), lock_key=f"cg:{user.id}:{group.id}",
        data=request.get_json(silent=True) or {})
    return jsonify(payload), status


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/scheduled-messages/<int:msg_id>", methods=["PUT"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def update_scheduled_message(bot_id, group_id, msg_id):
    from ..utils.schedule_edit import apply_edit, ScheduleEditError
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        from ..group_access import plan_user
        sub_err = _require_paid(plan_user(user, bot.user_id), "Scheduled messages")
        if sub_err:
            return sub_err
        # Row lock: the delivery poll updates the same row (see the official update route).
        msg = ScheduledMessage.query.filter_by(id=msg_id, group_id=group.id).with_for_update().first()
        if not msg:
            return jsonify({"error": "Scheduled message not found"}), 404
        try:
            apply_edit(msg, request.get_json(silent=True) or {})
        except ScheduleEditError as e:
            db.session.rollback()
            return jsonify({"error": e.message, **({"code": e.code} if e.code else {})}), e.status
        db.session.commit()
        return jsonify({"scheduled_message": msg.to_dict(), "message": "Scheduled message updated"})
    except Exception as e:
        logger.error(f"update_scheduled_message error: {e}", exc_info=True)
        try:
            db.session.rollback()
        except Exception:
            pass
        return jsonify({"error": str(e)}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/scheduled-messages/<int:msg_id>", methods=["DELETE"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def delete_scheduled_message(bot_id, group_id, msg_id):
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        msg = ScheduledMessage.query.filter_by(id=msg_id, group_id=group.id).first()
        if not msg:
            return jsonify({"error": "Scheduled message not found"}), 404
        db.session.delete(msg)
        db.session.commit()
        return jsonify({"success": True})
    except Exception as e:
        logger.error(f"delete_scheduled_message error: {e}", exc_info=True)
        try:
            db.session.rollback()
        except Exception:
            pass
        return jsonify({"error": str(e)}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/raids", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=5)
def create_raid(bot_id, group_id):
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        from ..group_access import plan_user
        if plan_user(user, bot.user_id).subscription_tier == "free":
            return jsonify({"error": "Raids require a Pro or Enterprise subscription"}), 403
        data = request.get_json()
        if not data:
            return jsonify({"error": "No data provided"}), 400
        if not data.get("tweet_url"):
            return jsonify({"error": "tweet_url is required"}), 400
        duration_hours = data.get("duration_hours", 24)
        from datetime import timedelta
        ends_at = datetime.utcnow().replace(microsecond=0) + timedelta(hours=duration_hours)
        raid = Raid(
            group_id=group.id,
            tweet_url=data["tweet_url"],
            goals=data.get("goals", {}),
            duration_hours=duration_hours,
            xp_reward=data.get("xp_reward", 100),
            pin_message=data.get("pin_message", True),
            reminders_enabled=data.get("reminders_enabled", True),
            is_active=True,
            ends_at=ends_at,
            participants={},
        )
        db.session.add(raid)
        db.session.commit()
        return jsonify({"raid": raid.to_dict(), "message": "Raid created"}), 201
    except Exception as e:
        logger.error(f"create_raid error: {e}", exc_info=True)
        try:
            db.session.rollback()
        except Exception:
            pass
        return jsonify({"error": str(e)}), 500


# ── Engagement Campaigns (custom-bot lineage) ────────────────────────────────
# Thin wrappers — all logic lives in backend/engagement.py so the official-bot
# lineage (routes/telegram_groups.py) shares identical behavior.

def _eng_err(e: "eng.EngagementError"):
    body, status = e.to_response()
    return jsonify(body), status


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/campaigns", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def list_engagement_campaigns(bot_id, group_id):
    user = _get_current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404
    _, group, err = _get_bot_and_group(user, bot_id, group_id)
    if err:
        return err
    campaigns = eng.list_campaigns("custom", group_id=group.id, status=request.args.get("status"))
    x_autoverify_available = False
    x_autoverify_status = "disabled"
    try:
        from .. import twitter_verify
        x_autoverify_available = bool(twitter_verify.enabled(user.id))
        # Owner-aware 3-state for the builder chip: live | rejected | disabled.
        x_autoverify_status = twitter_verify.autoverify_status(user.id)
    except Exception:
        pass
    return jsonify({
        "campaigns": campaigns,
        "x_autoverify_available": x_autoverify_available,
        "x_autoverify_status": x_autoverify_status,
    })


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/campaigns", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=15)
def create_engagement_campaign(bot_id, group_id):
    user = _get_current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404
    _, group, err = _get_bot_and_group(user, bot_id, group_id)
    if err:
        return err
    try:
        campaign = eng.create_campaign(
            user, request.get_json() or {},
            scope="custom", owner_user_id=user.id, group_id=group.id,
        )
        return jsonify({"campaign": campaign.to_dict(include_analytics=True)}), 201
    except eng.EngagementError as e:
        db.session.rollback()
        return _eng_err(e)
    except Exception as e:
        logger.error(f"create_engagement_campaign error: {e}", exc_info=True)
        db.session.rollback()
        return jsonify({"error": "Failed to create campaign"}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/campaigns/<int:campaign_id>", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def get_engagement_campaign(bot_id, group_id, campaign_id):
    user = _get_current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404
    _, group, err = _get_bot_and_group(user, bot_id, group_id)
    if err:
        return err
    try:
        c = eng.get_campaign(campaign_id, "custom", group_id=group.id)
        return jsonify({"campaign": c.to_dict(include_analytics=True)})
    except eng.EngagementError as e:
        return _eng_err(e)


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/campaigns/<int:campaign_id>", methods=["PATCH"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def update_engagement_campaign(bot_id, group_id, campaign_id):
    user = _get_current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404
    _, group, err = _get_bot_and_group(user, bot_id, group_id)
    if err:
        return err
    try:
        c = eng.get_campaign(campaign_id, "custom", group_id=group.id)
        c = eng.update_campaign(c, request.get_json() or {}, user=user)
        return jsonify({"campaign": c.to_dict(include_analytics=True)})
    except eng.EngagementError as e:
        db.session.rollback()
        return _eng_err(e)
    except Exception as e:
        logger.error(f"update_engagement_campaign error: {e}", exc_info=True)
        db.session.rollback()
        return jsonify({"error": "Failed to update campaign"}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/campaigns/<int:campaign_id>/post", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=15)
def post_engagement_campaign(bot_id, group_id, campaign_id):
    """Manually (re)post the campaign announcement to the group (retry action)."""
    user = _get_current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404
    _, group, err = _get_bot_and_group(user, bot_id, group_id)
    if err:
        return err
    try:
        c = eng.get_campaign(campaign_id, "custom", group_id=group.id)
        c = eng.repost_campaign(c)
        return jsonify({"campaign": c.to_dict(include_analytics=True)})
    except eng.EngagementError as e:
        db.session.rollback()
        return _eng_err(e)
    except Exception as e:
        logger.error(f"post_engagement_campaign error: {e}", exc_info=True)
        db.session.rollback()
        return jsonify({"error": "Failed to post campaign"}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/campaigns/<int:campaign_id>/post", methods=["DELETE"])
@jwt_required()
@rate_limit(requests_per_minute=15)
def delete_engagement_campaign_post(bot_id, group_id, campaign_id):
    """Delete the published group announcement from Telegram (admin action)."""
    user = _get_current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404
    _, group, err = _get_bot_and_group(user, bot_id, group_id)
    if err:
        return err
    try:
        c = eng.get_campaign(campaign_id, "custom", group_id=group.id)
        c = eng.delete_campaign_post(c)
        return jsonify({"campaign": c.to_dict(include_analytics=True)})
    except eng.EngagementError as e:
        db.session.rollback()
        return _eng_err(e)
    except Exception as e:
        logger.error(f"delete_engagement_campaign_post error: {e}", exc_info=True)
        db.session.rollback()
        return jsonify({"error": "Failed to delete campaign post"}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/campaigns/<int:campaign_id>/submissions", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def list_engagement_submissions(bot_id, group_id, campaign_id):
    user = _get_current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404
    _, group, err = _get_bot_and_group(user, bot_id, group_id)
    if err:
        return err
    try:
        c = eng.get_campaign(campaign_id, "custom", group_id=group.id)
        return jsonify({"submissions": eng.list_submissions(c, status=request.args.get("status"))})
    except eng.EngagementError as e:
        return _eng_err(e)


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/campaigns/<int:campaign_id>/submissions/<int:submission_id>/review", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def review_engagement_submission(bot_id, group_id, campaign_id, submission_id):
    user = _get_current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404
    _, group, err = _get_bot_and_group(user, bot_id, group_id)
    if err:
        return err
    data = request.get_json() or {}
    try:
        c = eng.get_campaign(campaign_id, "custom", group_id=group.id)
        sub = eng.review_submission(
            c, submission_id, data.get("action"),
            reviewed_by=user.id, reason=data.get("reason"),
            expected_status=data.get("expected_status"),
        )
        return jsonify({"submission": sub.to_dict()})
    except eng.EngagementError as e:
        db.session.rollback()
        return _eng_err(e)


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/member-submissions/<tg_user_id>", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def member_submission_history_custom(bot_id, group_id, tg_user_id):
    """All campaign submissions by one member in this group (submission history)."""
    user = _get_current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404
    _, group, err = _get_bot_and_group(user, bot_id, group_id)
    if err:
        return err
    subs = eng.list_user_submissions("custom", tg_user_id, group_id=group.id)
    return jsonify({"submissions": subs})


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/campaigns/<int:campaign_id>/leaderboard", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def engagement_campaign_leaderboard(bot_id, group_id, campaign_id):
    """Ranked participant board for a campaign (premium — gated on owner plan)."""
    user = _get_current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404
    _, group, err = _get_bot_and_group(user, bot_id, group_id)
    if err:
        return err
    try:
        c = eng.get_campaign(campaign_id, "custom", group_id=group.id)
        return jsonify(eng.campaign_leaderboard(
            c,
            limit=request.args.get("limit", eng.LEADERBOARD_DEFAULT_LIMIT),
            offset=request.args.get("offset", 0),
        ))
    except eng.EngagementError as e:
        return _eng_err(e)


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/campaigns/<int:campaign_id>/submissions/export", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=10)
def export_engagement_submissions(bot_id, group_id, campaign_id):
    user = _get_current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404
    _, group, err = _get_bot_and_group(user, bot_id, group_id)
    if err:
        return err
    try:
        c = eng.get_campaign(campaign_id, "custom", group_id=group.id)
        csv_text, fname = eng.submissions_export(c, request.args, group.group_name)
        return Response(
            csv_text, mimetype="text/csv; charset=utf-8",
            headers={"Content-Disposition": f"attachment; filename={fname}"},
        )
    except eng.EngagementError as e:
        return _eng_err(e)


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/campaigns/<int:campaign_id>/submissions/<int:submission_id>/file", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=120)
def engagement_submission_file(bot_id, group_id, campaign_id, submission_id):
    """Stream a submission's uploaded screenshot/photo so the admin can review it.
    The proof lives on Telegram's servers; we download it via the custom bot."""
    user = _get_current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404
    _, group, err = _get_bot_and_group(user, bot_id, group_id)
    if err:
        return err
    try:
        c = eng.get_campaign(campaign_id, "custom", group_id=group.id)
        result = eng.get_submission_file(c, submission_id)
        if not result:
            return jsonify({"error": "No file for this submission, or it could not be fetched"}), 404
        data, ctype = result
        return Response(data, mimetype=ctype, headers={"Cache-Control": "private, max-age=300"})
    except eng.EngagementError as e:
        return _eng_err(e)


# ── Auto-Responses ──────────────────────────────────────────────────────────

@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/auto-responses", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def get_auto_responses(bot_id, group_id):
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        responses = AutoResponse.query.filter_by(group_id=group.id).order_by(AutoResponse.created_at).all()
        return jsonify({"auto_responses": [r.to_dict() for r in responses]})
    except Exception as e:
        logger.error(f"get_auto_responses error: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/auto-responses", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=20)
def create_auto_response(bot_id, group_id):
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        data = request.get_json()
        if not data or not data.get("trigger_text") or not data.get("response_text"):
            return jsonify({"error": "trigger_text and response_text are required"}), 400
        ar = AutoResponse(
            group_id=group.id,
            trigger_text=data["trigger_text"],
            response_text=data["response_text"],
            match_type=data.get("match_type", "contains"),
            is_case_sensitive=data.get("is_case_sensitive", False),
            is_enabled=data.get("is_enabled", True),
        )
        db.session.add(ar)
        db.session.commit()
        return jsonify({"auto_response": ar.to_dict(), "message": "Auto-response created"}), 201
    except Exception as e:
        logger.error(f"create_auto_response error: {e}", exc_info=True)
        try:
            db.session.rollback()
        except Exception:
            pass
        return jsonify({"error": str(e)}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/auto-responses/<int:ar_id>", methods=["PUT"])
@jwt_required()
@rate_limit(requests_per_minute=20)
def update_auto_response(bot_id, group_id, ar_id):
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        ar = AutoResponse.query.filter_by(id=ar_id, group_id=group.id).first()
        if not ar:
            return jsonify({"error": "Auto-response not found"}), 404
        data = request.get_json() or {}
        if "trigger_text" in data:
            ar.trigger_text = data["trigger_text"]
        if "response_text" in data:
            ar.response_text = data["response_text"]
        if "match_type" in data:
            ar.match_type = data["match_type"]
        if "is_case_sensitive" in data:
            ar.is_case_sensitive = data["is_case_sensitive"]
        if "is_enabled" in data:
            ar.is_enabled = data["is_enabled"]
        if "use_as_ai_knowledge" in data:
            ar.use_as_ai_knowledge = bool(data["use_as_ai_knowledge"])
        db.session.commit()
        return jsonify({"auto_response": ar.to_dict(), "message": "Updated"})
    except Exception as e:
        logger.error(f"update_auto_response error: {e}", exc_info=True)
        try:
            db.session.rollback()
        except Exception:
            pass
        return jsonify({"error": str(e)}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/auto-responses/<int:ar_id>", methods=["DELETE"])
@jwt_required()
@rate_limit(requests_per_minute=20)
def delete_auto_response(bot_id, group_id, ar_id):
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        ar = AutoResponse.query.filter_by(id=ar_id, group_id=group.id).first()
        if not ar:
            return jsonify({"error": "Auto-response not found"}), 404
        db.session.delete(ar)
        db.session.commit()
        return jsonify({"message": "Deleted"})
    except Exception as e:
        logger.error(f"delete_auto_response error: {e}", exc_info=True)
        try:
            db.session.rollback()
        except Exception:
            pass
        return jsonify({"error": str(e)}), 500


# ── Reports ─────────────────────────────────────────────────────────────────

@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/reports", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def get_reports(bot_id, group_id):
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        status_filter = request.args.get("status", "")
        query = ReportedMessage.query.filter_by(group_id=group.id)
        if status_filter:
            query = query.filter_by(status=status_filter)
        reports = query.order_by(ReportedMessage.created_at.desc()).all()
        return jsonify({"reports": [r.to_dict() for r in reports]})
    except Exception as e:
        logger.error(f"get_reports error: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/reports/<int:report_id>/resolve", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=20)
def resolve_report(bot_id, group_id, report_id):
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        report = ReportedMessage.query.filter_by(id=report_id, group_id=group.id).first()
        if not report:
            return jsonify({"error": "Report not found"}), 404
        report.status = "resolved"
        db.session.commit()
        return jsonify({"report": report.to_dict(), "message": "Report resolved"})
    except Exception as e:
        logger.error(f"resolve_report error: {e}", exc_info=True)
        try:
            db.session.rollback()
        except Exception:
            pass
        return jsonify({"error": str(e)}), 500


# ── Linked Telegram Accounts ─────────────────────────────────────────────────

logger = logging.getLogger(__name__)


@settings_bp.route("/account/telegram-accounts", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def list_telegram_accounts():
    """List all Telegram accounts linked to the current user."""
    user_id = get_jwt_identity()
    user = User.query.get(user_id)
    if not user:
        return jsonify({"error": "User not found"}), 404
    accounts = UserTelegramAccount.query.filter_by(user_id=user_id).order_by(
        UserTelegramAccount.is_primary.desc(), UserTelegramAccount.linked_at
    ).all()
    # Also surface the legacy primary account stored directly on the User model
    # if it hasn't been migrated to the junction table yet.
    primary_ids = {a.telegram_user_id for a in accounts}
    legacy = []
    if user.telegram_user_id and user.telegram_user_id not in primary_ids:
        legacy = [{
            "id": None,
            "telegram_user_id": user.telegram_user_id,
            "telegram_username": user.telegram_username,
            "telegram_first_name": user.telegram_first_name,
            "is_primary": True,
            "linked_at": user.telegram_connected_at.isoformat() if user.telegram_connected_at else None,
        }]
    rows = legacy + [a.to_dict() for a in accounts]
    groups_by_tg, other = _groups_by_adder(user.id, {str(r["telegram_user_id"]) for r in rows})
    for r in rows:
        r["groups"] = groups_by_tg.get(str(r["telegram_user_id"]), [])
    return jsonify({"accounts": rows, "other_groups": other})


def _groups_by_adder(user_id, tg_ids, limit=50):
    """The account's groups, split by which of its Telegram accounts added the bot
    (newest "bot_added" event per group). Groups added another way (custom bot,
    someone else, before this was logged) come back in `other`."""
    from ..models import BotEvent, TelegramGroup
    groups = TelegramGroup.query.filter_by(owner_user_id=user_id).order_by(TelegramGroup.title).all()
    if not groups:
        return {}, []
    adder = {}
    events = BotEvent.query.filter(
        BotEvent.telegram_group_id.in_([g.telegram_group_id for g in groups]),
        BotEvent.event_type == "bot_added",
    ).order_by(BotEvent.created_at.asc()).all()
    for ev in events:
        added_by = (ev.metadata_ or {}).get("added_by_telegram_id")
        if added_by is not None:
            adder[ev.telegram_group_id] = str(added_by)
    by_tg, other = {}, []
    for g in groups:
        item = {"id": g.id, "title": g.title, "bot": g.linked_via_bot_type or "official"}
        who = adder.get(g.telegram_group_id)
        bucket = by_tg.setdefault(who, []) if who in tg_ids else other
        if len(bucket) < limit:
            bucket.append(item)
    return by_tg, other


@settings_bp.route("/account/telegram-accounts", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=10)
def add_telegram_account():
    """Link an additional Telegram account.

    The official bot sends a /connect command that POSTs the Telegram user ID
    here after verifying the user's one-time token. The frontend also calls this
    directly when the bot confirms the link via the deep-link flow.
    """
    user_id = get_jwt_identity()
    user = User.query.get(user_id)
    if not user:
        return jsonify({"error": "User not found"}), 404

    data = request.get_json(silent=True) or {}
    tg_id = str(data.get("telegram_user_id", "")).strip()
    tg_username = data.get("telegram_username", "")
    tg_first_name = data.get("telegram_first_name", "")

    if not tg_id:
        return jsonify({"error": "telegram_user_id is required"}), 400

    # Check if this Telegram ID is already linked to another user account
    existing_user = User.query.filter_by(telegram_user_id=tg_id).first()
    if existing_user and existing_user.id != user_id:
        return jsonify({"error": "This Telegram account is already linked to a different user"}), 409

    existing_linked = UserTelegramAccount.query.filter_by(telegram_user_id=tg_id).first()
    if existing_linked and existing_linked.user_id != user_id:
        return jsonify({"error": "This Telegram account is already linked to a different user"}), 409
    if existing_linked and existing_linked.user_id == user_id:
        return jsonify({"account": existing_linked.to_dict(), "message": "Already linked"}), 200

    # Count existing linked accounts — cap at reasonable limit to prevent abuse
    count = UserTelegramAccount.query.filter_by(user_id=user_id).count()
    if user.telegram_user_id:
        count += 1  # include legacy primary
    if count >= 10:
        return jsonify({"error": "Maximum 10 Telegram accounts per user"}), 400

    is_primary = not bool(user.telegram_user_id) and count == 0
    account = UserTelegramAccount(
        user_id=user_id,
        telegram_user_id=tg_id,
        telegram_username=tg_username,
        telegram_first_name=tg_first_name,
        is_primary=is_primary,
    )
    db.session.add(account)

    # Backfill the legacy primary columns on first link
    if is_primary and not user.telegram_user_id:
        user.telegram_user_id = tg_id
        user.telegram_username = tg_username
        user.telegram_first_name = tg_first_name
        user.telegram_connected_at = datetime.utcnow()

    try:
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error("add_telegram_account error: %s", exc)
        return jsonify({"error": "Could not link account"}), 500

    return jsonify({"account": account.to_dict(), "message": "Telegram account linked"}), 201


@settings_bp.route("/account/telegram-accounts/<int:account_id>", methods=["DELETE"])
@jwt_required()
@rate_limit(requests_per_minute=20)
def remove_telegram_account(account_id):
    """Unlink a Telegram account from the current user."""
    user_id = get_jwt_identity()
    user = User.query.get(user_id)
    if not user:
        return jsonify({"error": "User not found"}), 404

    account = UserTelegramAccount.query.filter_by(id=account_id, user_id=user_id).first()
    if not account:
        return jsonify({"error": "Account not found"}), 404

    was_primary = account.is_primary
    db.session.delete(account)

    if was_primary:
        # Promote the next linked account to primary
        next_acct = UserTelegramAccount.query.filter_by(user_id=user_id).order_by(
            UserTelegramAccount.linked_at
        ).first()
        if next_acct:
            next_acct.is_primary = True
            user.telegram_user_id = next_acct.telegram_user_id
            user.telegram_username = next_acct.telegram_username
            user.telegram_first_name = next_acct.telegram_first_name
        else:
            user.telegram_user_id = None
            user.telegram_username = None
            user.telegram_first_name = None
            user.telegram_connected_at = None

    try:
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error("remove_telegram_account error: %s", exc)
        return jsonify({"error": "Could not unlink account"}), 500

    return jsonify({"message": "Telegram account unlinked"})


@settings_bp.route("/account/telegram-accounts/sign-in", methods=["DELETE"])
@jwt_required()
@rate_limit(requests_per_minute=20)
def remove_sign_in_telegram_account():
    """Unlink only the Telegram account stored on the user itself (the one listed with
    no id). Other linked accounts stay; the oldest of them becomes the primary."""
    user = User.query.get(get_jwt_identity())
    if not user:
        return jsonify({"error": "User not found"}), 404
    if not user.telegram_user_id:
        return jsonify({"error": "No Telegram account connected"}), 400
    others = UserTelegramAccount.query.filter(
        UserTelegramAccount.user_id == user.id,
        UserTelegramAccount.telegram_user_id != user.telegram_user_id,
    ).order_by(UserTelegramAccount.linked_at).all()
    # Same guard as Disconnect Telegram: never remove someone's only way to sign in.
    if not others and (not user.email or not user.password_hash):
        return jsonify({
            "error": "Cannot unlink Telegram: it is your only login method. "
                     "Add an email and password first via 'Protect your account'.",
            "code": "TELEGRAM_ONLY_ACCOUNT",
        }), 400
    # A junction row for this same Telegram id (if any) goes too.
    UserTelegramAccount.query.filter_by(user_id=user.id, telegram_user_id=user.telegram_user_id).delete()
    if others:
        nxt = others[0]
        for a in others:
            a.is_primary = a.id == nxt.id
        user.telegram_user_id = nxt.telegram_user_id
        user.telegram_username = nxt.telegram_username
        user.telegram_first_name = nxt.telegram_first_name
    else:
        user.telegram_user_id = None
        user.telegram_username = None
        user.telegram_first_name = None
        user.telegram_connected_at = None
    try:
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error("remove_sign_in_telegram_account error: %s", exc)
        return jsonify({"error": "Could not unlink account"}), 500
    return jsonify({"message": "Telegram account unlinked"})


@settings_bp.route("/account/telegram-accounts/<int:account_id>/set-primary", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=20)
def set_primary_telegram_account(account_id):
    """Set a linked Telegram account as the primary one."""
    user_id = get_jwt_identity()
    user = User.query.get(user_id)
    if not user:
        return jsonify({"error": "User not found"}), 404

    account = UserTelegramAccount.query.filter_by(id=account_id, user_id=user_id).first()
    if not account:
        return jsonify({"error": "Account not found"}), 404

    # Demote current primary, promote selected account — do NOT overwrite User.telegram_user_id
    # (that legacy field is only used as a fallback; multi-account lookup goes via UserTelegramAccount)
    UserTelegramAccount.query.filter_by(user_id=user_id, is_primary=True).update({"is_primary": False})
    account.is_primary = True

    try:
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error("set_primary_telegram_account error: %s", exc)
        return jsonify({"error": "Could not update primary account"}), 500

    return jsonify({"account": account.to_dict(), "message": "Primary account updated"})


# ── Command Routing / Topic Access Control (custom bots) ──────────────────────

_ROUTABLE_COMMANDS = ["/xp", "/rank", "/leaderboard", "/level", "/rules", "/help", "/stats"]


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/command-routing", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def get_custom_command_routing(bot_id, group_id):
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        routing = (group.settings or {}).get("command_routing", {
            "topics": [], "commands": {}, "restricted_reply": "silent",
            "restricted_message": "⚠️ This command is only available in the {topic} topic.",
        })
        return jsonify({"routing": routing, "routable_commands": _ROUTABLE_COMMANDS})
    except Exception as e:
        logger.error(f"get_custom_command_routing error: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/command-routing", methods=["PUT"])
@jwt_required()
@rate_limit(requests_per_minute=20)
def update_custom_command_routing(bot_id, group_id):
    try:
        from sqlalchemy.orm.attributes import flag_modified
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        data = request.get_json() or {}

        current = dict(group.settings or {})
        routing = dict(current.get("command_routing", {}))

        if "commands" in data and isinstance(data["commands"], dict):
            existing_cmds = dict(routing.get("commands") or {})
            for cmd, rule in data["commands"].items():
                if not isinstance(rule, dict):
                    continue
                scope = rule.get("scope", "all_group")
                if scope not in ("all_group", "specific_topics", "disabled"):
                    continue
                topic_ids = [str(t) for t in (rule.get("topic_ids") or [])]
                existing_cmds[cmd] = {"scope": scope, "topic_ids": topic_ids}
            routing["commands"] = existing_cmds

        if "restricted_reply" in data:
            val = data["restricted_reply"]
            if val in ("silent", "message"):
                routing["restricted_reply"] = val

        if "restricted_message" in data and isinstance(data["restricted_message"], str):
            routing["restricted_message"] = data["restricted_message"][:300]

        current["command_routing"] = routing
        group.settings = current
        flag_modified(group, "settings")
        db.session.commit()
        return jsonify({"routing": routing, "message": "Command routing updated"})
    except Exception as e:
        logger.error(f"update_custom_command_routing error: {e}", exc_info=True)
        db.session.rollback()
        return jsonify({"error": str(e)}), 500

@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/command-table", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def get_custom_command_table(bot_id, group_id):
    try:
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        from ..command_table import build_table, recent_failures, bot_group_command_names
        out = build_table(group.settings or {}, bot_group_command_names(group.id), official=False)
        out["delete_failures_24h"] = recent_failures([group.telegram_group_id])
        return jsonify(out)
    except Exception as e:
        logger.error(f"get_custom_command_table error: {e}", exc_info=True)
        return jsonify({"error": "Could not load the command table"}), 500


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/command-table", methods=["PUT"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def update_custom_command_table(bot_id, group_id):
    try:
        from sqlalchemy.orm.attributes import flag_modified
        user = _get_current_user()
        if not user:
            return jsonify({"error": "User not found"}), 404
        bot, group, err = _get_bot_and_group(user, bot_id, group_id)
        if err:
            return err
        from ..command_table import apply_table, build_table, bot_group_command_names
        customs = bot_group_command_names(group.id)
        try:
            new = apply_table(group.settings or {}, (request.get_json() or {}).get("commands"), customs)
        except ValueError as ve:
            return jsonify({"error": str(ve)}), 400
        group.settings = new
        flag_modified(group, "settings")
        db.session.commit()
        return jsonify(build_table(group.settings, customs, official=False))
    except Exception as e:
        logger.error(f"update_custom_command_table error: {e}", exc_info=True)
        db.session.rollback()
        return jsonify({"error": "Could not save the command table"}), 500


# ── Escalation endpoints ──────────────────────────────────────────────────────

def _escalation_list(q):
    """Shared list response: newest first, optional status filter, plus counts so
    the dashboard can show Waiting / Answered tabs without loading everything."""
    from sqlalchemy import func
    counts = dict(q.with_entities(EscalationEvent.status, func.count(EscalationEvent.id))
                  .group_by(EscalationEvent.status).all())
    learned = q.filter(EscalationEvent.learned.is_(True)).count()
    status = request.args.get("status")
    if status in ("pending", "resolved", "ignored"):
        q = q.filter_by(status=status)
    elif status == "learned":
        q = q.filter(EscalationEvent.learned.is_(True))
    limit = max(1, min(request.args.get("limit", 100, type=int) or 100, 200))
    events = q.order_by(EscalationEvent.created_at.desc()).limit(limit).all()
    return jsonify({
        "escalations": [e.to_dict() for e in events],
        "counts": {"pending": counts.get("pending", 0), "resolved": counts.get("resolved", 0),
                   "ignored": counts.get("ignored", 0), "learned": learned},
    })


def _apply_escalation_patch(ev):
    """Status edits as before; `answer` resolves it the same way a Telegram reply
    does (auto-learn per `learn`, else the group's setting) and can post the
    answer in the group as a reply to the question."""
    data = request.get_json(silent=True) or {}
    answer = (data.get("answer") or "").strip()
    if answer:
        from ..bot_features.escalation import resolve_event, post_answer_to_group
        learn = data.get("learn")
        learned = resolve_event(ev, answer, None, source="dashboard",
                                learn=None if learn is None else bool(learn))
        posted = bool(data.get("post_to_group")) and post_answer_to_group(ev, answer)
        if posted:
            ev.context_data = {**(ev.context_data or {}), "posted_to_group": True}
            db.session.commit()
        return jsonify({**ev.to_dict(), "learned_now": learned, "posted": posted})
    if "status" in data and data["status"] in ("pending", "resolved", "ignored"):
        ev.status = data["status"]
        if data["status"] == "resolved" and not ev.resolved_at:
            ev.resolved_at = datetime.utcnow()
    if "admin_answer" in data:
        ev.admin_answer = str(data["admin_answer"])[:4000]
    db.session.commit()
    return jsonify(ev.to_dict())


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/escalations", methods=["GET"])
@jwt_required()
def list_escalations(bot_id, group_id):
    user_id = int(get_jwt_identity())
    user = User.query.get(user_id)
    if not user:
        return jsonify({"error": "Not found"}), 404
    from ..group_access import get_legacy_bot_group
    bot, group = get_legacy_bot_group(user_id, bot_id, group_id)
    if not bot or not group:
        return jsonify({"error": "Not found"}), 404
    return _escalation_list(EscalationEvent.query.filter_by(group_id=group_id))


@settings_bp.route("/telegram-groups/<telegram_group_id>/escalations", methods=["GET"])
@jwt_required()
def list_official_escalations(telegram_group_id):
    user_id = int(get_jwt_identity())
    from ..group_access import get_group_for_user
    if not get_group_for_user(user_id, telegram_group_id):
        return jsonify({"error": "Not found"}), 404
    return _escalation_list(EscalationEvent.query.filter_by(telegram_group_id=str(telegram_group_id), bot_id=None))


@settings_bp.route("/bots/<int:bot_id>/groups/<int:group_id>/escalations/<int:event_id>", methods=["PATCH"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def patch_escalation(bot_id, group_id, event_id):
    user_id = int(get_jwt_identity())
    from ..group_access import get_legacy_bot_group
    bot, _grp = get_legacy_bot_group(user_id, bot_id, group_id)
    if not bot or not _grp:
        return jsonify({"error": "Not found"}), 404
    ev = EscalationEvent.query.get(event_id)
    if not ev or ev.group_id != group_id:
        return jsonify({"error": "Not found"}), 404
    return _apply_escalation_patch(ev)


@settings_bp.route("/telegram-groups/<telegram_group_id>/escalations/<int:event_id>", methods=["PATCH"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def patch_official_escalation(telegram_group_id, event_id):
    from ..group_access import get_group_for_user
    if not get_group_for_user(int(get_jwt_identity()), telegram_group_id):
        return jsonify({"error": "Not found"}), 404
    ev = EscalationEvent.query.get(event_id)
    if not ev or ev.telegram_group_id != str(telegram_group_id) or ev.bot_id is not None:
        return jsonify({"error": "Not found"}), 404
    return _apply_escalation_patch(ev)


# ══════════════════════════════════════════════════════════════════════════════
# GDPR: Data Export (Right to Portability — GDPR Art. 20)
# ══════════════════════════════════════════════════════════════════════════════

@settings_bp.route("/settings/export-data", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=2)
def export_data():
    """Queue a GDPR data export. User receives an email with their data within 24 hours.
    Rate-limited to 1 export per 24 hours per user via Redis.
    """
    user = User.query.get(int(get_jwt_identity()))
    if not user:
        return jsonify({"error": "User not found"}), 404

    # 24-hour rate limit per user via Redis
    try:
        import redis as _redis
        from flask import current_app
        from datetime import date as _date
        r = _redis.from_url(
            current_app.config.get("REDIS_URL", "redis://localhost:6379/0"),
            socket_connect_timeout=1, socket_timeout=1,
        )
        r_key = f"gdpr_export:{user.id}:{_date.today().isoformat()}"
        if r.exists(r_key):
            return jsonify({"error": "Export already requested today. Check your email."}), 429
        r.setex(r_key, 86400, 1)
    except Exception:
        pass  # Redis down — allow through

    try:
        from ..scheduler import generate_gdpr_export
        from ..jobs import dispatch
        dispatch(generate_gdpr_export, user.id)
    except Exception as exc:
        logger.error("Failed to queue GDPR export for user %s: %s", user.id, exc)
        return jsonify({"error": "Failed to queue export. Please try again."}), 500

    # Log for the admin compliance queue (best-effort).
    try:
        from ..models import ComplianceRequest
        db.session.add(ComplianceRequest(
            user_id=user.id, user_email=user.email, request_type="export", status="pending"))
        db.session.commit()
    except Exception:
        db.session.rollback()

    return jsonify({"message": "Export requested. You will receive an email with your data within 24 hours."})


# ══════════════════════════════════════════════════════════════════════════════
# GDPR: Account Deletion (Right to Erasure — GDPR Art. 17)
# ══════════════════════════════════════════════════════════════════════════════

@settings_bp.route("/settings/delete-account", methods=["POST"])
@jwt_required()
def delete_account():
    """Soft-delete the user's account. Hard deletion of PII is scheduled 30 days later.

    Requires current password. If 2FA is enabled, also requires a TOTP code.
    """
    user = User.query.get(int(get_jwt_identity()))
    if not user:
        return jsonify({"error": "User not found"}), 404

    data = request.get_json(silent=True) or {}
    password = data.get("password", "")
    if not password or not user.check_password(password):
        return jsonify({"error": "Invalid password"}), 403

    # Require TOTP code if 2FA is enabled
    if getattr(user, "totp_enabled", False):
        totp_code = data.get("totp_code", "").strip()
        if not totp_code:
            return jsonify({"error": "TOTP code required", "requires_totp": True}), 403
        try:
            import pyotp
            from ..utils.encryption import decrypt_value
            secret = decrypt_value(user.totp_secret_encrypted) if user.totp_secret_encrypted else None
            if not secret or not pyotp.TOTP(secret).verify(totp_code, valid_window=1):
                return jsonify({"error": "Invalid TOTP code"}), 403
        except Exception as exc:
            logger.error("TOTP verification failed for account deletion user=%s: %s", user.id, exc)
            return jsonify({"error": "TOTP verification failed"}), 500

    # Soft-delete: mark account, suspend access immediately
    user.deleted_at = datetime.utcnow()
    user.is_suspended = True

    # Stop all bots immediately
    try:
        from ..bot_manager import bot_manager
        for bot in Bot.query.filter_by(user_id=user.id).all():
            try:
                bot_manager.stop_bot(bot.id)
            except Exception:
                pass
    except Exception as exc:
        logger.warning("Could not stop bots on account deletion user=%s: %s", user.id, exc)

    db.session.commit()

    # Log for the admin compliance queue (best-effort).
    try:
        from ..models import ComplianceRequest
        db.session.add(ComplianceRequest(
            user_id=user.id, user_email=user.email, request_type="delete", status="pending",
            note="Soft-deleted; hard deletion scheduled in 30 days."))
        db.session.commit()
    except Exception:
        db.session.rollback()

    # Hard deletion happens 30 days from now. It is NOT queued here: this used to be
    # hard_delete_user.apply_async(countdown=30*86400), which parked the job in Redis
    # for a month, so a Redis restart or eviction meant the erasure silently never ran.
    # user.deleted_at (set above) is the durable record — the daily hard-delete sweep
    # in the scheduler picks it up once it is 30 days old.

    # Revoke the current JWT by adding it to the blacklist
    try:
        from flask_jwt_extended import get_jwt
        from flask import current_app
        import redis as _redis
        jti = get_jwt().get("jti", "")
        if jti:
            r = _redis.from_url(
                current_app.config.get("REDIS_URL", "redis://localhost:6379/0"),
                socket_connect_timeout=1, socket_timeout=1,
            )
            r.setex(f"jwt_blocklist:{jti}", 86400 * 30, 1)
    except Exception:
        pass

    return jsonify({"message": "Account deletion scheduled. Your data will be permanently removed within 30 days."})
