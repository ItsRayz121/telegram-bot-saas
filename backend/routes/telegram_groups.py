"""
API routes for the official Telegizer bot group ecosystem.

Endpoints:
  GET  /api/telegram-groups              — list user's linked groups
  POST /api/telegram-groups/link         — link a group using a code
  GET  /api/telegram-groups/<id>         — get single group
  PUT  /api/telegram-groups/<id>         — update group settings
  DELETE /api/telegram-groups/<id>       — unlink group
  POST /api/telegram-groups/link-code    — admin: generate code manually (fallback)
  GET  /api/telegram-groups/<id>/events  — event log for a group
  GET  /api/telegram-groups/<id>/commands — list custom commands (proxy)
  GET/POST /api/telegram-groups/<id>/scheduled-messages — CRUD official scheduled messages
  GET/POST /api/telegram-groups/<id>/polls              — CRUD official polls
  GET/POST/DELETE /api/telegram-groups/<id>/knowledge   — CRUD knowledge base documents
  GET/POST/PUT/DELETE /api/telegram-groups/<id>/auto-responses — CRUD auto-responses
  GET/POST/DELETE /api/telegram-groups/<id>/invite-links — CRUD invite links
  GET/POST/DELETE /api/telegram-groups/<id>/api-key     — CRUD AI provider API key
"""

import os
import secrets as _secrets
from datetime import datetime, timedelta
from flask import Blueprint, request, jsonify, Response
from flask_jwt_extended import jwt_required, get_jwt_identity
from ..models import db, User, TelegramGroup, TelegramGroupLinkCode, BotEvent, OfficialWarning, OfficialMember, Bot, CustomBot, OfficialScheduledMessage, OfficialPoll, KnowledgeDocument, KnowledgeSource, AutoResponse, InviteLink, InviteLinkJoin, UserApiKey, OfficialRaid, OfficialWebhookIntegration, OfficialReportedMessage
from ..middleware.rate_limit import rate_limit
from .. import engagement as eng
from ..config import Config
from ..group_defaults import apply_group_defaults, fill_missing_defaults

tg_groups_bp = Blueprint("telegram_groups", __name__, url_prefix="/api/telegram-groups")

LEADERBOARD_EXPORT_MAX = 20000


def _current_user():
    return User.query.get(int(get_jwt_identity()))


def _owns_group(user_id: int, group_id: str, owner_only: bool = False) -> "TelegramGroup | None":
    """Return the group if the user owns it or has per-group team access.

    Viewers are read-only (403 on writes). owner_only=True is for unlinking and
    API keys. See group_access.py.
    """
    from ..group_access import get_group_for_user
    return get_group_for_user(user_id, group_id, owner_only=owner_only)


# subscription_tier is independent of bot lineage — a Pro/Enterprise user's
# official-bot groups get paid features exactly like a custom bot's would.
from ..utils.plan_gating import require_paid as _require_paid


# ── List user's linked groups ──────────────────────────────────────────────────

@tg_groups_bp.route("", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def list_groups():
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    groups = TelegramGroup.query.filter(
        TelegramGroup.owner_user_id == user.id,
        TelegramGroup.is_disabled == False,
        db.or_(
            TelegramGroup.group_context == "group_management",
            TelegramGroup.group_context == None,  # noqa: E711 — SQL IS NULL
        ),
        # Private groups from custom bots belong in Assistant Hub only.
        # A group is private when username IS NULL *or* username == "" (empty string).
        db.not_(
            db.and_(
                TelegramGroup.linked_via_bot_type == "custom",
                db.or_(
                    TelegramGroup.username.is_(None),    # SQL IS NULL
                    TelegramGroup.username == "",         # empty string stored by bot_manager
                ),
            )
        ),
    ).order_by(TelegramGroup.linked_at.desc()).limit(500).all()

    groups_data = [g.to_dict() for g in groups]
    for _d in groups_data:
        _d["access_role"] = "owner"

    # Groups shared with this user via per-group team access (rights set by role).
    from ..group_access import shared_groups_for_user
    _owned_ids = {g.telegram_group_id for g in groups}
    _rows = list(groups)
    for _sg, _role in shared_groups_for_user(user.id):
        if _sg.telegram_group_id in _owned_ids:
            continue
        _rows.append(_sg)
        _d = _sg.to_dict()
        _d["access_role"] = _role
        groups_data.append(_d)

    from ..bot_links import custom_pages
    _pages = custom_pages(_rows)
    for _d in groups_data:
        _d["custom_page"] = _pages.get(_d["telegram_group_id"])

    # Also surface groups that were linked via the legacy bot_manager runner
    # (stored in the old Bot/Group tables, never migrated to TelegramGroup).
    new_system_tg_ids = {d["telegram_group_id"] for d in groups_data}

    old_bots = Bot.query.filter_by(user_id=user.id).all()
    custom_bots = CustomBot.query.filter_by(owner_user_id=user.id).all()
    custom_bot_id_by_username = {cb.bot_username: cb.id for cb in custom_bots if cb.bot_username}

    # Build lookup: custom_bot.id → display name
    custom_bot_name_by_id = {
        cb.id: (cb.bot_name or f"@{cb.bot_username}")
        for cb in custom_bots
    }
    custom_bot_username_by_id = {cb.id: cb.bot_username for cb in custom_bots}

    # Build reverse lookup: telegram_group_id → old Bot, for enriching TelegramGroup rows
    # that have linked_via_bot_type='custom' but a NULL linked_bot_id.
    tg_id_to_old_bot = {}
    for old_bot in old_bots:
        for grp in old_bot.groups:
            tg_id_to_old_bot[grp.telegram_group_id] = old_bot

    # Enrich TelegramGroup rows that are custom but missing linked_bot_id
    for g in groups_data:
        if g.get("linked_via_bot_type") == "custom" and not g.get("linked_bot_id"):
            ob = tg_id_to_old_bot.get(g["telegram_group_id"])
            if ob:
                bid = custom_bot_id_by_username.get(ob.bot_username)
                if bid:
                    g["linked_bot_id"] = bid
                    g["linked_bot_name"] = custom_bot_name_by_id.get(bid)
                    g["linked_bot_username"] = custom_bot_username_by_id.get(bid)

    # Pre-fetch HubConnectedGroup records for all custom bots owned by this user,
    # so we can skip private custom-bot groups that already live in Assistant Hub.
    from ..assistant.hub_models import HubConnectedGroup, HubBotIdentity
    hub_bot_ids = [
        hb.id for hb in HubBotIdentity.query.filter_by(user_id=user.id, bot_type="custom").all()
    ]
    hub_private_tg_ids: set = set()
    if hub_bot_ids:
        hub_groups = HubConnectedGroup.query.filter(
            HubConnectedGroup.bot_id.in_(hub_bot_ids),
            HubConnectedGroup.is_active == True,  # noqa: E712
        ).all()
        hub_private_tg_ids = {
            str(hg.telegram_group_id) for hg in hub_groups if not hg.is_public_group
        }

    for old_bot in old_bots:
        # A Bot record whose username matches a CustomBot is a custom-bot polling thread.
        # Private groups for such bots are owned by Assistant Hub — don't show them here.
        is_custom_bot_record = bool(custom_bot_id_by_username.get(old_bot.bot_username))

        for grp in old_bot.groups:
            if grp.telegram_group_id in new_system_tg_ids:
                continue  # already present in TelegramGroup
            # Private groups belonging to custom bots are owned by Assistant Hub — skip them.
            if is_custom_bot_record and grp.telegram_group_id in hub_private_tg_ids:
                continue
            linked_bot_id = custom_bot_id_by_username.get(old_bot.bot_username)
            groups_data.append({
                # grp.id is the Group table PK — required for /bot/:bot_id/group/:group_id routing
                "id": grp.id,
                "telegram_group_id": grp.telegram_group_id,
                "title": grp.group_name or "Unknown Group",
                "username": None,
                "invite_link": None,
                "owner_user_id": user.id,
                "linked_via_bot_type": "custom",
                "linked_bot_id": linked_bot_id,
                "linked_bot_name": custom_bot_name_by_id.get(linked_bot_id) if linked_bot_id else None,
                "linked_bot_username": custom_bot_username_by_id.get(linked_bot_id) if linked_bot_id else None,
                # old_bot.id is the Bot table PK — needed for /api/bots/<bot_id>/... endpoints
                "legacy_bot_id": old_bot.id,
                "bot_status": "active" if old_bot.is_active else "inactive",
                "bot_permissions": None,
                "linked_at": None,
                "last_activity": old_bot.last_active.isoformat() if old_bot.last_active else None,
                "is_disabled": False,
                "created_at": None,
                "updated_at": None,
                "member_count": grp.telegram_member_count or 0,
                "description": None,
                "source": "legacy",
            })

    # Shared groups that only exist in the legacy Bot/Group tables (older custom-bot
    # runner) — per-group or whole-bot grants, always from the group's current owner.
    from ..models import Group as _LegacyGroup
    from ..group_access import grants_by_owner as _grants_by_owner
    _have = {d["telegram_group_id"] for d in groups_data}
    for _owner_id, _granted in _grants_by_owner(user.id).items():
        if not _granted:
            continue
        for _lg, _ob in (db.session.query(_LegacyGroup, Bot)
                         .join(Bot, Bot.id == _LegacyGroup.bot_id)
                         .filter(_LegacyGroup.telegram_group_id.in_(list(_granted)),
                                 Bot.user_id == _owner_id).all()):
            if _lg.telegram_group_id in _have:
                continue
            _have.add(_lg.telegram_group_id)
            _cbid = custom_bot_id_by_username.get(_ob.bot_username)
            groups_data.append({
                "id": _lg.id,
                "telegram_group_id": _lg.telegram_group_id,
                "title": _lg.group_name or "Unknown Group",
                "username": None, "invite_link": None,
                "owner_user_id": _ob.user_id,
                "linked_via_bot_type": "custom",
                "linked_bot_id": _cbid,
                "linked_bot_name": custom_bot_name_by_id.get(_cbid) if _cbid else (_ob.bot_name or None),
                "linked_bot_username": custom_bot_username_by_id.get(_cbid) if _cbid else None,
                "legacy_bot_id": _ob.id,
                "bot_status": "active" if _ob.is_active else "inactive",
                "bot_permissions": None, "linked_at": None,
                "last_activity": _ob.last_active.isoformat() if _ob.last_active else None,
                "is_disabled": False, "created_at": None, "updated_at": None,
                "member_count": _lg.telegram_member_count or 0,
                "description": None, "source": "legacy",
                "access_role": _granted[_lg.telegram_group_id],
            })

    # Inject linked_bot_name into groups already in the TelegramGroup table
    for g in groups_data:
        if g.get("linked_bot_id") and "linked_bot_name" not in g:
            bid = g["linked_bot_id"]
            g["linked_bot_name"] = custom_bot_name_by_id.get(bid)
            g["linked_bot_username"] = custom_bot_username_by_id.get(bid)

    return jsonify({"groups": groups_data})


# ── Link a group via code ──────────────────────────────────────────────────────

@tg_groups_bp.route("/link", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=10)
def link_group():
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    data = request.get_json() or {}
    code = (data.get("code") or "").strip().upper()
    if not code:
        return jsonify({"error": "Verification code is required"}), 400

    link_code = TelegramGroupLinkCode.query.filter_by(code=code).first()
    if not link_code:
        return jsonify({"error": "Invalid verification code"}), 400

    if not link_code.is_valid:
        return jsonify({"error": "Code has expired or already been used"}), 400

    # Check not already claimed by another user
    tg = TelegramGroup.query.filter_by(
        telegram_group_id=link_code.telegram_group_id
    ).first()

    if not tg:
        return jsonify({"error": "Group not found. Make sure the bot is in the group."}), 404

    if tg.owner_user_id and tg.owner_user_id != user.id:
        return jsonify({"error": "This group is already linked to another account"}), 409

    # ── Pillar separation guard ────────────────────────────────────────────────
    # Block linking a group that is already connected to this user's Assistant Hub.
    # Hub groups live in hub_connected_groups (separate table). Silently merging
    # them into Group Management would expose moderation features (XP, welcome
    # messages, analytics, warnings) on what was intended as a private assistant
    # group. The user must explicitly disconnect from Hub first.
    from ..assistant.hub_models import HubConnectedGroup, HubBotIdentity
    hub_bot_ids = [
        b.id for b in HubBotIdentity.query.filter_by(user_id=user.id).all()
    ]
    if hub_bot_ids:
        hub_clash = HubConnectedGroup.query.filter(
            HubConnectedGroup.bot_id.in_(hub_bot_ids),
            HubConnectedGroup.telegram_group_id == int(tg.telegram_group_id),
        ).first()
        if hub_clash:
            return jsonify({
                "error": (
                    "This group is already connected to Echo. "
                    "Echo groups are separate from Group Management groups. "
                    "To use it for Group Management, disconnect it from Echo first."
                ),
                "code": "HUB_GROUP_CONFLICT",
                "hint": "Go to Echo → Groups → Disconnect, then try linking again.",
            }), 409

    # Enforce per-tier official group limit
    max_groups = Config.MAX_OFFICIAL_GROUPS.get(user.subscription_tier, 3)
    if max_groups != -1:
        current_count = TelegramGroup.query.filter_by(
            owner_user_id=user.id, is_disabled=False
        ).count()
        if tg.owner_user_id != user.id and current_count >= max_groups:
            return jsonify({
                "error": (
                    f"Your {user.subscription_tier.capitalize()} plan allows {max_groups} "
                    f"linked group(s). Upgrade to Pro to link unlimited groups."
                ),
                "code": "GROUP_LIMIT_REACHED",
                "limit": max_groups,
            }), 403

    # Mark code used and link the group
    link_code.used_at = datetime.utcnow()
    tg.owner_user_id = user.id
    tg.bot_status = "active"
    tg.linked_at = datetime.utcnow()
    tg.linked_via_bot_type = "official"
    # Clear any custom-bot pointer left over from a previous linking. Without
    # this the group keeps a stale linked_bot_id, shows the "Official Telegizer"
    # badge, and is then filtered OUT of the official-bot view — present in the
    # all-groups list but missing from @telegizer_bot's own page.
    tg.linked_bot_id = None
    tg.group_context = "group_management"
    # Fill in any default sections the group may be missing (handles both
    # brand-new groups and those created before a feature was added).
    fill_missing_defaults(tg)
    db.session.commit()

    # Log event
    ev = BotEvent(
        telegram_group_id=tg.telegram_group_id,
        event_type="group_linked",
        message=f"Group linked by user {user.id}",
        metadata_={"user_id": user.id, "user_email": user.email},
    )
    db.session.add(ev)
    db.session.commit()

    return jsonify({"group": tg.to_dict(), "message": "Group linked successfully"})


# ── Get single group ───────────────────────────────────────────────────────────

@tg_groups_bp.route("/<group_id>", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def get_group(group_id):
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    from ..bot_links import custom_pages
    from ..group_access import role_for_ui
    return jsonify({"group": {**tg.to_dict(), "custom_page": custom_pages([tg]).get(tg.telegram_group_id)},
                    "access_role": role_for_ui(user.id, tg.telegram_group_id, tg.owner_user_id)})


# ── Update group settings (title, invite link, etc.) ──────────────────────────

@tg_groups_bp.route("/<group_id>", methods=["PUT"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def update_group(group_id):
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    data = request.get_json() or {}
    if "title" in data and data["title"]:
        tg.title = data["title"][:255]
    if "invite_link" in data:
        tg.invite_link = data["invite_link"]

    db.session.commit()
    return jsonify({"group": tg.to_dict()})


# ── Unlink / remove group ──────────────────────────────────────────────────────

@tg_groups_bp.route("/<group_id>", methods=["DELETE"])
@jwt_required()
@rate_limit(requests_per_minute=10)
def unlink_group(group_id):
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    tg = _owns_group(user.id, group_id, owner_only=True)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    # Deactivate matching HubConnectedGroup so Assistant Hub stays in sync.
    # The TelegramGroup stores linked_bot_id → CustomBot.id; we follow the FK
    # chain: CustomBot → hub_bot_id → HubBotIdentity → HubConnectedGroup.
    if tg.linked_bot_id:
        try:
            cb = CustomBot.query.filter_by(id=tg.linked_bot_id).first()
            if cb and cb.hub_bot_id:
                from ..assistant.hub_models import HubConnectedGroup as _HCG
                hub_grp = _HCG.query.filter_by(
                    bot_id=cb.hub_bot_id,
                    telegram_group_id=tg.telegram_group_id,
                    user_id=user.id,
                ).first()
                if hub_grp:
                    hub_grp.is_active = False
                    hub_grp.pause_reason = "user_unlinked"
        except Exception as _e:
            import logging as _log
            _log.getLogger(__name__).warning(
                "unlink_group: hub sync failed for tg=%s: %s", group_id, _e
            )

    from ..group_access import revoke_group_access
    revoke_group_access(tg.telegram_group_id, owner_user_id=user.id)
    tg.owner_user_id = None
    tg.bot_status = "pending"
    tg.linked_at = None
    tg.linked_bot_id = None
    tg.linked_via_bot_type = "official"
    db.session.commit()

    ev = BotEvent(
        telegram_group_id=tg.telegram_group_id,
        event_type="group_unlinked",
        message=f"Group unlinked by user {user.id}",
        metadata_={"user_id": user.id},
    )
    db.session.add(ev)
    db.session.commit()

    return jsonify({"message": "Group unlinked successfully"})


# ── Group event log ────────────────────────────────────────────────────────────

@tg_groups_bp.route("/<group_id>/events", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def get_group_events(group_id):
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    page = request.args.get("page", 1, type=int)
    per_page = min(request.args.get("per_page", 50, type=int), 100)

    paginated = BotEvent.query.filter_by(
        telegram_group_id=group_id
    ).order_by(BotEvent.created_at.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )

    return jsonify({
        "events": [e.to_dict() for e in paginated.items],
        "total": paginated.total,
        "page": page,
        "pages": paginated.pages,
    })


# ── Pending groups (bot added but not linked) ──────────────────────────────────

@tg_groups_bp.route("/pending", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def get_pending_groups():
    """Groups this user added the bot to that never got linked to an account.

    Two things were wrong here before:

    1. It filtered on bot_status == "pending", but on_my_chat_member calls
       _refresh_permissions right after _upsert_group, which sets the status to
       "active" before linking is even attempted. So a group where the bot works
       correctly could never appear — only ones where fetching permissions
       failed. A group that failed to auto-link was invisible in both this list
       and GET /api/telegram-groups, with no way to find it in the dashboard.

    2. It returned every unlinked group on the platform to any logged-in user —
       titles, usernames, member counts. Harmless while nothing called it, a
       leak the moment it was wired into the UI. Scoped now to groups this user
       personally added the bot to, proven by the bot_added event.

    Claiming still requires a /linkgroup code — this only makes the group
    visible so the user knows it exists and what to do about it.
    """
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    # Every Telegram identity belonging to this account (legacy column + the
    # junction table), mirroring _user_by_tg_id() in official_bot.py.
    from ..models import UserTelegramAccount
    my_tg_ids = {str(a.telegram_user_id) for a in
                 UserTelegramAccount.query.filter_by(user_id=user.id).all()}
    if user.telegram_user_id:
        my_tg_ids.add(str(user.telegram_user_id))
    if not my_tg_ids:
        # No Telegram account connected — nothing can be attributed to them.
        return jsonify({"groups": []})

    unlinked = TelegramGroup.query.filter(
        TelegramGroup.owner_user_id.is_(None),
        TelegramGroup.is_disabled == False,  # noqa: E712
        TelegramGroup.bot_status != "removed",
    ).order_by(TelegramGroup.created_at.desc()).limit(200).all()
    if not unlinked:
        return jsonify({"groups": []})

    # Attribute each group to whoever added the bot. Filtering in Python keeps
    # this portable — JSON column querying differs between Postgres and SQLite.
    by_tg_id = {g.telegram_group_id: g for g in unlinked}
    events = BotEvent.query.filter(
        BotEvent.telegram_group_id.in_(list(by_tg_id.keys())),
        BotEvent.event_type.in_(["bot_added", "group_unlinked"]),
    ).order_by(BotEvent.created_at.asc()).all()

    # unlink_group() sets owner_user_id = NULL, which makes a group the user
    # deliberately removed look exactly like one that never linked. Without
    # this, every group they ever unlinked gets resurfaced as "waiting to be
    # linked" — which is the opposite of what they asked for.
    added_at = {}     # tg_id -> newest bot_added by THIS user
    unlinked_at = {}  # tg_id -> newest deliberate unlink
    for ev in events:
        gid = ev.telegram_group_id
        if ev.event_type == "group_unlinked":
            unlinked_at[gid] = ev.created_at
            continue
        added_by = (ev.metadata_ or {}).get("added_by_telegram_id")
        if added_by is not None and str(added_by) in my_tg_ids:
            added_at[gid] = ev.created_at

    mine = []
    for gid, when_added in added_at.items():
        when_unlinked = unlinked_at.get(gid)
        # Only re-surface if the bot was added again AFTER the last removal —
        # that is a genuine new join, not a group they chose to get rid of.
        if when_unlinked and when_unlinked >= when_added:
            continue
        grp = by_tg_id.get(gid)
        if grp:
            mine.append(grp)

    mine.sort(key=lambda g: g.created_at or datetime.min, reverse=True)

    return jsonify({
        "groups": [g.to_dict() for g in mine],
        "hint": (
            "Run /linkgroup in the group, then open the bot privately to get "
            "your code and paste it below."
        ) if mine else None,
    })


# ── Warnings ───────────────────────────────────────────────────────────────────

@tg_groups_bp.route("/<group_id>/warnings", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def list_warnings(group_id):
    """List warnings in a group with pagination, search and identity enrichment.

    Previously capped at 200 rows with no total, so "Active Warnings" appeared
    stuck at 200 for busy groups. Now returns the real total plus a paginated
    page, and enriches each row with the member's name/username (not just the
    raw target_user_id).
    """
    from sqlalchemy import or_ as _or
    from ..models import OfficialMember

    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    q = OfficialWarning.query.filter_by(telegram_group_id=group_id)

    target_user_id = request.args.get("user_id")
    if target_user_id:
        q = q.filter_by(target_user_id=str(target_user_id))

    include_inactive = request.args.get("include_inactive", "false").lower() == "true"
    if not include_inactive:
        q = q.filter_by(active=True)

    search = (request.args.get("search") or "").strip()
    if search:
        like = f"%{search}%"
        q = q.filter(_or(
            OfficialWarning.target_user_id.ilike(like),
            OfficialWarning.target_username.ilike(like),
            OfficialWarning.moderator_username.ilike(like),
            OfficialWarning.reason.ilike(like),
            OfficialWarning.message_text.ilike(like),
        ))

    # Honest total (drives the count badge) + page slice.
    total = q.count()
    try:
        page = max(1, int(request.args.get("page", 1)))
    except (TypeError, ValueError):
        page = 1
    try:
        per_page = min(200, max(1, int(request.args.get("per_page", 50))))
    except (TypeError, ValueError):
        per_page = 50

    rows = (
        q.order_by(OfficialWarning.created_at.desc())
        .offset((page - 1) * per_page).limit(per_page).all()
    )

    # Enrich with member identity (one lookup map, not N queries).
    uid_set = {w.target_user_id for w in rows}
    members = {}
    if uid_set:
        for m in OfficialMember.query.filter(
            OfficialMember.telegram_group_id == group_id,
            OfficialMember.telegram_user_id.in_(uid_set),
        ).all():
            members[m.telegram_user_id] = m

    out = []
    for w in rows:
        d = w.to_dict()
        m = members.get(w.target_user_id)
        d["full_name"] = (m.first_name if m and m.first_name else None)
        d["resolved_username"] = (w.target_username or (m.username if m else None))
        out.append(d)

    # Active-warning total (separate from the filtered list) for the count badge.
    active_total = OfficialWarning.query.filter_by(
        telegram_group_id=group_id, active=True
    ).count()

    return jsonify({
        "warnings": out,
        "total": total,
        "active_total": active_total,
        "page": page,
        "per_page": per_page,
        "pages": (total + per_page - 1) // per_page if per_page else 1,
    }), 200


@tg_groups_bp.route("/<group_id>/warnings/<int:warning_id>", methods=["DELETE"])
@jwt_required()
@rate_limit(requests_per_minute=20)
def remove_warning(group_id, warning_id):
    """Deactivate (soft-delete) a specific warning."""
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    w = OfficialWarning.query.filter_by(id=warning_id, telegram_group_id=group_id).first()
    if not w:
        return jsonify({"error": "Warning not found"}), 404

    w.active = False
    db.session.commit()
    return jsonify({"message": "Warning removed"}), 200


# ── Member moderation actions (dashboard-initiated) ────────────────────────────

@tg_groups_bp.route("/<group_id>/members/<user_id>/moderate", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=20)
def moderate_official_member(group_id, user_id):
    """Run a moderation action on one member from the dashboard.

    Supported actions: warn / mute / kick / ban / tempban. Performs the Telegram
    call through the live official bot, records a mod-log BotEvent (so it shows up
    in the Audit Log) and updates the member row. Single, owner-chosen target only
    — never bulk — per the anti-ban rule.
    """
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    data = request.get_json() or {}
    action = (data.get("action") or "").strip().lower()
    if action not in {"warn", "mute", "kick", "ban", "tempban", "unmute", "unban"}:
        return jsonify({"error": f"Invalid action '{action}'"}), 400
    reason = (data.get("reason") or "").strip() or "Action taken from dashboard"
    try:
        duration_minutes = int(data.get("duration_minutes") or 0)
    except (TypeError, ValueError):
        duration_minutes = 0

    member = OfficialMember.query.filter_by(
        telegram_group_id=group_id, telegram_user_id=str(user_id)
    ).first()
    target_username = member.username if member else None
    target_name = (member.first_name if member and member.first_name else None) \
        or (f"@{target_username}" if target_username else f"User {user_id}")
    moderator_name = user.full_name or user.email or "Dashboard admin"

    meta = {
        "target_user_id": str(user_id),
        "target_username": target_username or "",
        "moderator_username": moderator_name,
        "moderator_id": str(user.id),
        "reason": reason,
        "source": "dashboard",
    }

    # warn is a pure DB action — no Telegram call required.
    if action == "warn":
        w = OfficialWarning(
            telegram_group_id=group_id,
            target_user_id=str(user_id),
            target_username=target_username,
            moderator_username=moderator_name,
            reason=reason,
            active=True,
        )
        db.session.add(w)
        if member:
            member.warnings = (member.warnings or 0) + 1
        db.session.add(BotEvent(
            telegram_group_id=str(group_id), event_type="mod_warning",
            message=f"{target_name} warned by {moderator_name}: {reason}", metadata_=meta,
        ))
        db.session.commit()
        return jsonify({"ok": True, "action": action}), 200

    # All other actions need a Telegram call. Prefer the in-process official-bot
    # loop when present, but on web instances the official bot runs in a SEPARATE
    # worker so that loop is absent — fall back to a standalone Bot(token) so the
    # dashboard mod actions still work (the action is a single REST call). This is
    # the same pattern used by the digest/report senders (official_settings.py).
    from telegram import ChatPermissions
    chat_id = int(group_id)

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
                permissions=ChatPermissions(can_send_messages=False),
                until_date=until,
            )
        elif action == "unmute":
            # Lift the restriction by restoring the group's DEFAULT member
            # permissions (so the member is back to normal, not subtly limited).
            # Fall back to a permissive set if the chat perms can't be read.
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

    import asyncio
    from ..official_bot import get_official_bot_loop
    live_bot, loop = get_official_bot_loop()
    try:
        if live_bot and loop:
            asyncio.run_coroutine_threadsafe(_do(live_bot), loop).result(timeout=15)
        else:
            token = (Config.TELEGRAM_BOT_TOKEN or "").strip()
            if not token:
                return jsonify({"error": "Bot is not configured — set TELEGRAM_BOT_TOKEN."}), 503
            import telegram
            asyncio.run(_do(telegram.Bot(token=token)))
    except Exception as exc:
        return jsonify({"error": f"Telegram refused the action: {exc}"}), 502

    event_type = {"ban": "mod_ban", "tempban": "mod_tempban",
                  "kick": "mod_kick", "mute": "mod_mute",
                  "unmute": "mod_unmute", "unban": "mod_unban"}[action]
    if action == "tempban":
        meta["duration_minutes"] = duration_minutes or 1440
    if action == "mute":
        meta["duration_minutes"] = duration_minutes or 60
        if member:
            member.is_muted = True
            member.mute_until = datetime.utcnow() + timedelta(minutes=(duration_minutes or 60))
    if action == "unmute" and member:
        member.is_muted = False
        member.mute_until = None
    if action == "unban" and member and hasattr(member, "is_banned"):
        member.is_banned = False
    from ..member_presence import mark_removed, clear_removed
    if action in ("kick", "ban"):
        mark_removed(member, "kicked" if action == "kick" else "banned")
    elif action == "unban":
        clear_removed(member)

    db.session.add(BotEvent(
        telegram_group_id=str(group_id), event_type=event_type,
        message=f"{target_name} {action} by {moderator_name}: {reason}", metadata_=meta,
    ))
    db.session.commit()
    from .. import shared_bans
    if action == "ban":
        shared_bans.on_ban("official", group_id, user_id, target_name, reason)
    elif action == "unban":
        shared_bans.on_unban("official", group_id, user_id)
    return jsonify({"ok": True, "action": action}), 200


# ── Mod-log (BotEvent stream for mod actions) ──────────────────────────────────

@tg_groups_bp.route("/<group_id>/mod-log", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def get_mod_log(group_id):
    """Return moderation events (ban/kick/mute/warn/purge) for a group."""
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    # Shared with the Analytics insights so the Audit Log and its summaries agree
    # (this list used to omit mod_warn and mod_tempmute, which the bot writes).
    from ..analytics_insights import OFFICIAL_MOD_EVENT_TYPES as MOD_EVENT_TYPES
    page = request.args.get("page", 1, type=int)
    per_page = min(request.args.get("per_page", 50, type=int), 100)

    q = BotEvent.query.filter(
        BotEvent.telegram_group_id == group_id,
        BotEvent.event_type.in_(MOD_EVENT_TYPES),
    )
    # Same period + action filters the grouped Audit Log view uses, so the two
    # views always cover the same events. days omitted / "all" = whole history.
    _days_raw = (request.args.get("days") or "").lower().rstrip("d")
    if _days_raw.isdigit() and int(_days_raw) > 0:
        q = q.filter(BotEvent.created_at >= datetime.utcnow() - timedelta(days=int(_days_raw)))
    _action = (request.args.get("action_type") or "").strip()
    if _action:
        from ..analytics_insights import _OFFICIAL_ACTION
        q = q.filter(BotEvent.event_type.in_([t for t, a in _OFFICIAL_ACTION.items() if a == _action]) or ["__none__"])

    # Free-text search across the event message + serialized metadata (target
    # name / id / username, moderator, reason). Cast the JSON to text so a single
    # ilike covers every field the Audit Log surfaces.
    search = (request.args.get("q") or request.args.get("search") or "").strip()
    if search:
        like = f"%{search}%"
        q = q.filter(db.or_(
            BotEvent.message.ilike(like),
            db.cast(BotEvent.metadata_, db.Text).ilike(like),
        ))

    paginated = q.order_by(BotEvent.created_at.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )

    return jsonify({
        "events": [e.to_dict() for e in paginated.items],
        "total": paginated.total,
        "page": page,
        "pages": paginated.pages,
    }), 200


# ── Protection log (bot-spam protection: bot policy + raid mode) ─────────────────

# Events written by bot_guard (Phase 1), the NSFW/button filter surfaces through
# the mod-log, and raid_guard (Phase 3). Surfaced separately from /mod-log so
# admins can see what the protection system did at JOIN time (which never appears
# as a normal moderation action).
PROTECTION_EVENT_TYPES = (
    "bot_restricted", "bot_banned", "bot_join_trusted", "bot_join_unhandled",
    "bot_join", "bot_approved", "raid_mode_activated", "raid_lockdown_join",
    "shared_ban", "shared_ban_paused",
    "spam_list_flag", "spam_list_ban", "spam_list_manual_ban", "spam_list_unban",
    "join_request_approved", "join_request_declined", "join_request_waiting",
)


@tg_groups_bp.route("/<group_id>/protection-log", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def get_protection_log(group_id):
    """Return bot-protection + raid-mode events for a group (join-time actions
    that never show up as normal moderation)."""
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    page = request.args.get("page", 1, type=int)
    per_page = min(request.args.get("per_page", 50, type=int), 100)

    paginated = BotEvent.query.filter(
        BotEvent.telegram_group_id == group_id,
        BotEvent.event_type.in_(PROTECTION_EVENT_TYPES),
    ).order_by(BotEvent.created_at.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )

    return jsonify({
        "events": [e.to_dict() for e in paginated.items],
        "total": paginated.total,
        "page": page,
        "pages": paginated.pages,
    }), 200


# ── AI Activity (Analytics → AI Activity) ────────────────────────────────────────

def _official_ai_status_flags(tg):
    """Resolve the four AI Status booleans for an official-bot group."""
    settings = tg.settings or {}
    # Smart Moderation is saved at automod.smart_mod.enabled by the Moderation tab.
    # (The old top-level "smart_mod" key is kept as a fallback for legacy groups.)
    smart = (settings.get("automod", {}) or {}).get("smart_mod", {}) or {}
    legacy_smart = settings.get("smart_mod", {}) or {}
    moderation_enabled = bool(
        smart.get("enabled") or legacy_smart.get("enabled")
        or settings.get("ai_moderation") or settings.get("smart_spam_detection")
    )
    integrations_connected = OfficialWebhookIntegration.query.filter_by(
        telegram_group_id=tg.telegram_group_id, is_active=True
    ).first() is not None
    kb_configured = KnowledgeDocument.query.filter_by(
        telegram_group_id=tg.telegram_group_id
    ).first() is not None
    from ..config import Config
    provider_connected = bool(Config.OPENAI_API_KEY) or UserApiKey.query.filter_by(
        telegram_group_id=tg.telegram_group_id, is_active=True
    ).first() is not None
    return moderation_enabled, integrations_connected, kb_configured, provider_connected


@tg_groups_bp.route("/<group_id>/ai-activity", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def get_ai_activity(group_id):
    """AI Activity metrics + timeline for an official-bot group."""
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    from ..ai_activity import activity_summary, parse_days as parse_activity_days
    page = request.args.get("page", 1, type=int)
    category = request.args.get("category") or None
    status = request.args.get("status") or None
    return jsonify(activity_summary("official", group_id, page=page, category=category, status=status,
                                    days=parse_activity_days(request.args.get("days")))), 200


@tg_groups_bp.route("/<group_id>/ai-activity/<int:activity_id>/feedback", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def ai_activity_feedback(group_id, activity_id):
    """Record admin feedback on an AI action and (optionally) teach the bot.

    Stores a {rating, note, corrected_answer} block on the activity's meta so the
    AI Activity tab reflects the correction. For a knowledge answer, a corrected
    answer can be saved back as an AI-knowledge auto-reply so the next matching
    question gets the improved answer — a real learning loop.
    """
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    from ..models import AIActivity
    from sqlalchemy.orm.attributes import flag_modified
    act = AIActivity.query.filter_by(
        id=activity_id, scope="official", group_ref=str(group_id)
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
        meta["answer"] = corrected[:1000]  # reflect the correction in the preview
    act.meta = meta
    flag_modified(act, "meta")

    saved_to_kb = False
    if save_to_kb and corrected and act.category == "knowledge" and act.detail:
        db.session.add(AutoResponse(
            telegram_group_id=str(group_id),
            trigger_text=act.detail[:500],
            response_text=corrected,
            match_type="contains",
            use_as_ai_knowledge=True,
            is_enabled=True,
        ))
        saved_to_kb = True

    db.session.commit()
    return jsonify({"ok": True, "saved_to_kb": saved_to_kb}), 200


@tg_groups_bp.route("/<group_id>/ai-status", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def get_ai_status(group_id):
    """AI Status panel for an official-bot group."""
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    from ..ai_activity import ai_status
    mod, integ, kb, prov = _official_ai_status_flags(tg)
    return jsonify(ai_status(
        "official", group_id,
        moderation_enabled=mod, integrations_connected=integ,
        kb_configured=kb, provider_connected=prov,
    )), 200


# ── XP Leaderboard ─────────────────────────────────────────────────────────────

@tg_groups_bp.route("/<group_id>/leaderboard", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def get_leaderboard(group_id):
    """Return top members by XP for a group."""
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    # export=1 (CSV download) returns every ranked member, not just the top 100.
    limit = min(request.args.get("limit", 20, type=int),
                LEADERBOARD_EXPORT_MAX if request.args.get("export") == "1" else 100)
    period = request.args.get("period", "all")
    has_wallet = request.args.get("has_wallet")
    search = (request.args.get("q") or "").strip().lower()

    def _apply_search(qry):
        if not search:
            return qry
        like = f"%{search}%"
        return qry.filter(db.or_(
            OfficialMember.username.ilike(like),
            OfficialMember.first_name.ilike(like),
            OfficialMember.telegram_user_id.ilike(like),
            OfficialMember.wallet_address.ilike(like),
        ))

    # Period (1d/7d/30d): compute the true rolling window straight from the XP
    # ledger so Today / 7 Days / 30 Days never collapse onto all-time XP.
    if period in ("1d", "7d", "30d"):
        from ..database import xp_period_subquery
        sums_sq = xp_period_subquery("official", period)
        q = (
            db.session.query(OfficialMember, sums_sq.c.psum)
            .join(sums_sq, sums_sq.c.mid == OfficialMember.id)
            .filter(
                OfficialMember.telegram_group_id == group_id,
                sums_sq.c.psum > 0,
            )
        )
        if has_wallet == "true":
            q = q.filter(
                OfficialMember.wallet_address.isnot(None),
                OfficialMember.wallet_address != "",
            )
        q = _apply_search(q)
        total_ranked = q.count()
        # id ASC is a deterministic tie-break only: it never reorders members with
        # different XP, it just stops equal-XP members swapping between requests.
        rows = q.order_by(sums_sq.c.psum.desc(), OfficialMember.id.asc()).limit(limit).all()
        col = {"1d": "xp_1d", "7d": "xp_7d", "30d": "xp_30d"}[period]
        out = []
        for m, psum in rows:
            setattr(m, col, int(psum or 0))  # surface accurate window XP to the client
            out.append(m.to_dict())
        from ..analytics_insights import GroupScope as _GS, annotate_removed
        annotate_removed(_GS("official", tg), [m for m, _ in rows], out)
        return jsonify({"members": out, "total_ranked": total_ranked, "period": period}), 200

    members_q = OfficialMember.query.filter_by(telegram_group_id=group_id)
    if has_wallet == "true":
        members_q = members_q.filter(
            OfficialMember.wallet_address.isnot(None),
            OfficialMember.wallet_address != "",
        )
    members_q = _apply_search(members_q)
    total_ranked = members_q.count()
    members = members_q.order_by(OfficialMember.xp.desc(), OfficialMember.id.asc()).limit(limit).all()
    from ..analytics_insights import GroupScope, week_xp_for
    week = week_xp_for(GroupScope("official", tg), [m.id for m in members])
    out = []
    for m in members:
        d = m.to_dict()
        d["xp_week_ledger"] = week.get(m.id, 0)   # true 7-day XP (lifetime view only)
        out.append(d)
    from ..analytics_insights import annotate_removed
    annotate_removed(GroupScope("official", tg), members, out)
    return jsonify({"members": out, "total_ranked": total_ranked, "period": "all"}), 200


# ── Forum Topics ──────────────────────────────────────────────────────────────

@tg_groups_bp.route("/<group_id>/forum-topics", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def get_forum_topics(group_id):
    """Return cached forum topics discovered by the bot for this group."""
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    from ..models import db
    from ..config import Config
    from ..forum_topics import topics_for
    topics = topics_for(db, tg, tg.telegram_group_id, (Config.TELEGRAM_BOT_TOKEN or "").strip())
    return jsonify({"topics": topics}), 200


# ── Official-group Digest ──────────────────────────────────────────────────────

@tg_groups_bp.route("/<group_id>/digest", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def get_digest_settings(group_id):
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    digest = (tg.settings or {}).get("digest", {})
    return jsonify({"digest": digest}), 200


@tg_groups_bp.route("/<group_id>/digest", methods=["PUT"])
@jwt_required()
@rate_limit(requests_per_minute=20)
def update_digest_settings(group_id):
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    data = request.get_json() or {}
    settings = dict(tg.settings or {})
    # Merge into existing digest config so last_daily/weekly/monthly timestamps survive
    existing_digest = dict(settings.get("digest", {}))
    valid_delivery = {"dm", "group"}
    delivery = data.get("delivery", existing_digest.get("delivery", "dm"))
    if delivery not in valid_delivery:
        delivery = "dm"
    existing_digest.update({
        "enabled":       bool(data.get("enabled", existing_digest.get("enabled", False))),
        "frequency":     data.get("frequency", existing_digest.get("frequency", "daily")),
        "schedule_time": (data.get("schedule_time") or existing_digest.get("schedule_time") or "09:00")[:5],
        "delivery":      delivery,
        # Legacy fields kept for scheduler compatibility
        "daily":         data.get("frequency", existing_digest.get("frequency", "daily")) == "daily",
        "weekly":        data.get("frequency", existing_digest.get("frequency", "daily")) == "weekly",
        "monthly":       data.get("frequency", existing_digest.get("frequency", "daily")) == "monthly",
        "send_to_group": delivery == "group",
    })
    settings["digest"] = existing_digest
    # Keep assistant.ai_digest_enabled in sync so message buffering + AI summary activate correctly
    assistant = dict(settings.get("assistant", {}))
    assistant["ai_digest_enabled"] = existing_digest["enabled"]
    settings["assistant"] = assistant
    tg.settings = settings
    db.session.commit()
    return jsonify({"digest": existing_digest}), 200


@tg_groups_bp.route("/<group_id>/digest/send", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=5)
def send_digest_now(group_id):
    """Trigger an on-demand digest for this group."""
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    from ..official_bot import _runner
    try:
        import asyncio
        from ..official_bot import _build_official_digest, _send_official_digest
        loop = _runner.loop
        if not loop or not loop.is_running():
            return jsonify({"error": "Official bot is not running"}), 503

        future = asyncio.run_coroutine_threadsafe(
            _send_official_digest(_runner.application.bot, tg, days=7),
            loop,
        )
        future.result(timeout=30)
        return jsonify({"message": "Digest sent"}), 200
    except Exception as exc:
        # The send now raises when nobody received the digest (it used to report
        # "Digest sent" regardless). Show a reason the owner can act on.
        from ..retry_policy import friendly
        return jsonify({"error": f"The digest wasn't delivered: {friendly(exc)}"}), 422


@tg_groups_bp.route("/<group_id>/digest/history", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def get_digest_history(group_id):
    from ..models import DigestLog
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    logs = (
        DigestLog.query
        .filter_by(group_id=tg.telegram_group_id)
        .order_by(DigestLog.sent_at.desc())
        .limit(20)
        .all()
    )
    return jsonify({"history": [l.to_dict() for l in logs]}), 200


# ── Official Scheduled Messages ───────────────────────────────────────────────

@tg_groups_bp.route("/<group_id>/scheduled-messages", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def list_official_scheduled_messages(group_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404
    msgs = OfficialScheduledMessage.query.filter_by(
        telegram_group_id=group_id
    ).order_by(OfficialScheduledMessage.send_at.asc()).all()
    from ..utils.schedule_edit import needs_tz_review
    return jsonify([{**m.to_dict(), "tz_review": needs_tz_review(m)} for m in msgs])


@tg_groups_bp.route("/<group_id>/scheduled-messages", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def create_official_scheduled_message(group_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    data = request.get_json() or {}
    title = (data.get("title") or "").strip()
    message_text = (data.get("message_text") or "").strip()
    send_at_raw = data.get("send_at")
    if not title or not message_text or not send_at_raw:
        return jsonify({"error": "title, message_text, and send_at are required"}), 400

    from ..utils.schedule_edit import to_naive_utc, ScheduleEditError
    tz_name = (data.get("timezone") or "UTC").strip() or "UTC"
    try:
        send_at = to_naive_utc(send_at_raw, tz_name)  # wall time in the chosen timezone -> UTC
    except (ValueError, AttributeError, ScheduleEditError):
        return jsonify({"error": "Invalid send_at format — use ISO 8601"}), 400

    repeat_interval = data.get("repeat_interval")
    if repeat_interval is not None:
        try:
            repeat_interval = int(repeat_interval)
            if repeat_interval < 60:
                return jsonify({"error": "repeat_interval must be at least 60 minutes"}), 400
            if repeat_interval > 525600:  # 1 year in minutes
                return jsonify({"error": "repeat_interval must be at most 525600 minutes (1 year)"}), 400
        except (TypeError, ValueError):
            return jsonify({"error": "repeat_interval must be an integer (minutes)"}), 400

    msg = OfficialScheduledMessage(
        telegram_group_id=group_id,
        title=title,
        message_text=message_text,
        media_url=data.get("media_url"),
        buttons=data.get("buttons"),
        send_at=send_at,
        repeat_interval=repeat_interval,
        stop_date=to_naive_utc(data["stop_date"], tz_name) if data.get("stop_date") else None,
        pin_message=bool(data.get("pin_message", False)),
        auto_delete_after=data.get("auto_delete_after"),
        link_preview_enabled=bool(data.get("link_preview_enabled", True)),
        topic_id=data.get("topic_id"),
        timezone=tz_name,
    )
    db.session.add(msg)
    db.session.commit()
    try:
        from ..routes.auth import _mark_onboarding_step
        _mark_onboarding_step(user, "schedule_created")
    except Exception:
        pass
    return jsonify(msg.to_dict()), 201


@tg_groups_bp.route("/<group_id>/scheduled-messages/<int:msg_id>", methods=["PUT"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def update_official_scheduled_message(group_id, msg_id):
    from ..utils.schedule_edit import apply_edit, ScheduleEditError
    user = _current_user()
    tg = _owns_group(user.id, group_id)  # viewers are rejected for PUT inside get_group_for_user
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    # Row lock: the delivery poll flips is_sent/send_at on the same row, so an edit that races a
    # send either waits for it (and then sees is_sent) or goes first. Never two versions.
    msg = (OfficialScheduledMessage.query
           .filter_by(id=msg_id, telegram_group_id=group_id).with_for_update().first())
    if not msg:
        return jsonify({"error": "Message not found"}), 404
    try:
        apply_edit(msg, request.get_json(silent=True) or {})
    except ScheduleEditError as e:
        db.session.rollback()
        return jsonify({"error": e.message, **({"code": e.code} if e.code else {})}), e.status
    db.session.commit()
    return jsonify(msg.to_dict())


@tg_groups_bp.route("/<group_id>/scheduled-messages/<int:msg_id>", methods=["DELETE"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def delete_official_scheduled_message(group_id, msg_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    msg = OfficialScheduledMessage.query.filter_by(id=msg_id, telegram_group_id=group_id).first()
    if not msg:
        return jsonify({"error": "Message not found"}), 404

    db.session.delete(msg)
    db.session.commit()
    return jsonify({"message": "Deleted"}), 200


# ── AI reply sample (dashboard preview only) ─────────────────────────────────

@tg_groups_bp.route("/<group_id>/ai-reply-sample", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=6, per="user")
def ai_reply_sample(group_id):
    """Generate ONE example answer with the draft personality settings. Preview only.

    Uses the real prompt builder (bot_features.ai_personality.build_system_prompt) and the real
    provider call (KnowledgeBaseSystem._generate_answer), but answers a question the admin typed
    from "knowledge" the admin typed: no group data is read, nothing is sent, and nothing is logged
    as AI activity, memory, knowledge or analytics. Costs one provider call (see backend/ai_preview.py).
    Viewers are rejected (non-GET), owners/managers only.
    """
    from .. import ai_preview as prev
    from ..group_access import plan_user

    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404
    payload, status = prev.generate_group_sample(
        plan_owner=plan_user(user, tg.owner_user_id), owner_user_id=tg.owner_user_id,
        telegram_group_id=tg.telegram_group_id, group_name=tg.title,
        lock_key=f"tg:{user.id}:{tg.telegram_group_id}", data=request.get_json(silent=True) or {})
    return jsonify(payload), status


# ── Forum Topics (1-F-02) ──────────────────────────────────────────────────────

@tg_groups_bp.route("/<group_id>/topics", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def get_group_topics(group_id):
    """Return forum topics for a forum group. Cached in group.settings['topics']."""
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    if not tg.is_forum:
        return jsonify({"error": "Not a forum group"}), 400

    # Return cached topics if available
    cached = (tg.settings or {}).get("topics")
    if cached:
        return jsonify({"topics": cached}), 200

    # Try to fetch live from Telegram bot
    import requests as _req
    from ..config import Config
    token = Config.TELEGRAM_BOT_TOKEN
    if not token:
        return jsonify({"topics": [{"id": 1, "name": "General"}]}), 200

    try:
        resp = _req.get(
            f"https://api.telegram.org/bot{token}/getForumTopics",
            params={"chat_id": tg.telegram_chat_id},
            timeout=5,
        )
        data = resp.json()
        if data.get("ok"):
            raw = data.get("result", {}).get("topics", [])
            topics = [{"id": t["message_thread_id"], "name": t["name"]} for t in raw]
        else:
            topics = [{"id": 1, "name": "General"}]
    except Exception:
        topics = [{"id": 1, "name": "General"}]

    # Cache in settings
    settings = dict(tg.settings or {})
    settings["topics"] = topics
    tg.settings = settings
    db.session.commit()

    return jsonify({"topics": topics}), 200


@tg_groups_bp.route("/<group_id>/topics/default", methods=["PUT"])
@jwt_required()
@rate_limit(requests_per_minute=20)
def set_default_topic(group_id):
    """Set the default forum topic ID for group messages."""
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    topic_id = request.json.get("topic_id")
    if not isinstance(topic_id, int):
        return jsonify({"error": "topic_id must be an integer"}), 400

    settings = dict(tg.settings or {})
    settings["default_topic_id"] = topic_id
    tg.settings = settings
    db.session.commit()
    return jsonify({"default_topic_id": topic_id}), 200


# ── Official Polls ─────────────────────────────────────────────────────────────

@tg_groups_bp.route("/<group_id>/polls", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def list_official_polls(group_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404
    polls = OfficialPoll.query.filter_by(
        telegram_group_id=group_id
    ).order_by(OfficialPoll.scheduled_at.asc()).limit(500).all()
    return jsonify([p.to_dict() for p in polls])


@tg_groups_bp.route("/<group_id>/polls", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def create_official_poll(group_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    data = request.get_json() or {}
    question = (data.get("question") or "").strip()
    options = data.get("options") or []
    if not question or len(options) < 2:
        return jsonify({"error": "question and at least 2 options are required"}), 400
    if len(options) > 10:
        return jsonify({"error": "Telegram allows at most 10 poll options"}), 400

    scheduled_at = None
    if data.get("scheduled_at"):
        try:
            scheduled_at = datetime.fromisoformat(data["scheduled_at"].replace("Z", "+00:00")).replace(tzinfo=None)
        except (ValueError, AttributeError):
            return jsonify({"error": "Invalid scheduled_at format — use ISO 8601"}), 400

    poll = OfficialPoll(
        telegram_group_id=group_id,
        question=question,
        options=options,
        correct_option_index=data.get("correct_option_index"),
        is_quiz=bool(data.get("is_quiz", False)),
        is_anonymous=bool(data.get("is_anonymous", True)),
        allows_multiple=bool(data.get("allows_multiple", False)),
        explanation=data.get("explanation"),
        scheduled_at=scheduled_at,
        timezone=data.get("timezone", "UTC"),
    )
    db.session.add(poll)
    db.session.commit()
    return jsonify(poll.to_dict()), 201


@tg_groups_bp.route("/<group_id>/polls/<int:poll_id>", methods=["DELETE"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def delete_official_poll(group_id, poll_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    poll = OfficialPoll.query.filter_by(id=poll_id, telegram_group_id=group_id).first()
    if not poll:
        return jsonify({"error": "Poll not found"}), 404

    db.session.delete(poll)
    db.session.commit()
    return jsonify({"message": "Deleted"}), 200


# ── Knowledge Base ─────────────────────────────────────────────────────────────

@tg_groups_bp.route("/<group_id>/knowledge", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def list_knowledge_docs(group_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    docs = KnowledgeDocument.query.filter_by(
        telegram_group_id=group_id
    ).order_by(KnowledgeDocument.created_at.desc()).limit(500).all()
    return jsonify({"documents": [d.to_dict() for d in docs]}), 200


@tg_groups_bp.route("/<group_id>/knowledge", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=10)
def upload_knowledge_doc(group_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 400

    f = request.files["file"]
    filename = f.filename or "upload"
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "txt"
    if ext not in ("txt", "md", "pdf", "docx"):
        return jsonify({"error": "Unsupported file type. Use txt, md, pdf, or docx."}), 400

    content_bytes = f.read()
    if len(content_bytes) > 10 * 1024 * 1024:
        return jsonify({"error": "File too large (max 10 MB)"}), 413

    from ..bot_features.knowledge_base import KnowledgeBaseSystem
    from flask import current_app
    kb = KnowledgeBaseSystem(current_app._get_current_object())
    doc_dict, err = kb.process_document(
        group_id=None,
        filename=filename,
        file_type=ext,
        content_bytes=content_bytes,
        telegram_group_id=group_id,
    )
    if err:
        return jsonify({"error": err}), 422
    return jsonify({"document": doc_dict}), 201


@tg_groups_bp.route("/<group_id>/knowledge/<int:doc_id>", methods=["DELETE"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def delete_knowledge_doc(group_id, doc_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    doc = KnowledgeDocument.query.filter_by(id=doc_id, telegram_group_id=group_id).first()
    if not doc:
        return jsonify({"error": "Document not found"}), 404

    db.session.delete(doc)
    db.session.commit()
    return jsonify({"message": "Deleted"}), 200


# ── Knowledge Base: external sources (website / Telegram / X / YouTube / any URL) ──
# Mirrors routes/knowledge.py's custom-bot version exactly — same model
# (KnowledgeSource), same ingestion (KnowledgeBaseSystem.process_external_source),
# same Pro gate and limits — scoped to telegram_group_id instead of group_id.
_MAX_SOURCES_PER_GROUP = 20
_SOURCE_SYNC_COOLDOWN = timedelta(seconds=60)


@tg_groups_bp.route("/<group_id>/knowledge/sources", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def list_knowledge_sources(group_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404
    sources = KnowledgeSource.query.filter_by(telegram_group_id=group_id).order_by(KnowledgeSource.created_at.desc()).all()
    return jsonify({"sources": [s.to_dict() for s in sources]}), 200


@tg_groups_bp.route("/<group_id>/knowledge/sources", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=10)
def create_knowledge_source(group_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404
    from ..group_access import plan_user
    paid_error = _require_paid(plan_user(user, tg.owner_user_id), "External knowledge sources")
    if paid_error:
        return paid_error

    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    if not url or not url.lower().startswith(("http://", "https://")):
        return jsonify({"error": "Please provide a valid URL starting with http:// or https://"}), 400
    label = (data.get("label") or "").strip()[:120] or None

    from ..bot_features.knowledge_sources import detect_source_type, SOURCE_TYPES
    source_type = data.get("source_type") or detect_source_type(url)
    if source_type not in SOURCE_TYPES:
        source_type = "website"

    existing_count = KnowledgeSource.query.filter_by(telegram_group_id=group_id).count()
    if existing_count >= _MAX_SOURCES_PER_GROUP:
        return jsonify({"error": f"Limit of {_MAX_SOURCES_PER_GROUP} knowledge sources per group reached."}), 400

    source = KnowledgeSource(telegram_group_id=group_id, source_type=source_type, url=url, label=label)
    db.session.add(source)
    db.session.commit()
    return jsonify({"source": source.to_dict()}), 201


@tg_groups_bp.route("/<group_id>/knowledge/sources/<int:source_id>/sync", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=20)
def sync_knowledge_source(group_id, source_id):
    if os.environ.get("KNOWLEDGE_SOURCES_ENABLED", "1") == "0":
        return jsonify({"error": "External knowledge source syncing is temporarily disabled."}), 503
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404
    from ..group_access import plan_user
    paid_error = _require_paid(plan_user(user, tg.owner_user_id), "External knowledge sources")
    if paid_error:
        return paid_error
    source = KnowledgeSource.query.filter_by(id=source_id, telegram_group_id=group_id).first()
    if not source:
        return jsonify({"error": "Source not found"}), 404

    from flask import current_app
    from ..bot_features.knowledge_base import KnowledgeBaseSystem
    from .. import knowledge_source_api as ksapi
    kb = KnowledgeBaseSystem(current_app._get_current_object())
    result = kb.sync_external_source(source, trigger="manual")
    body, status = ksapi.sync_response(result, source)
    return jsonify(body), status


@tg_groups_bp.route("/<group_id>/knowledge/sources/<int:source_id>", methods=["DELETE"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def delete_knowledge_source(group_id, source_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404
    source = KnowledgeSource.query.filter_by(id=source_id, telegram_group_id=group_id).first()
    if not source:
        return jsonify({"error": "Source not found"}), 404
    from .. import knowledge_source_api as ksapi
    ksapi.delete_source(source)
    return jsonify({"message": "Deleted"}), 200


def _owned_source(group_id, source_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return None, None, None, (jsonify({"error": "Group not found"}), 404)
    source = KnowledgeSource.query.filter_by(id=source_id, telegram_group_id=group_id).first()
    if not source:
        return None, None, None, (jsonify({"error": "Source not found"}), 404)
    return user, tg, source, None


@tg_groups_bp.route("/<group_id>/knowledge/sources/<int:source_id>/preview", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def preview_knowledge_source(group_id, source_id):
    """Stored extracted text + metadata. Never fetches, never calls AI."""
    _, _, source, err = _owned_source(group_id, source_id)
    if err:
        return err
    from .. import knowledge_source_api as ksapi
    return jsonify(ksapi.preview_payload(source, request.args.get("q", ""))), 200


@tg_groups_bp.route("/<group_id>/knowledge/sources/<int:source_id>", methods=["PATCH"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def update_knowledge_source(group_id, source_id):
    user, tg, source, err = _owned_source(group_id, source_id)
    if err:
        return err
    from ..group_access import plan_user
    from .. import knowledge_source_api as ksapi, knowledge_sync as kg
    owner_paid = kg.is_paid(plan_user(user, tg.owner_user_id))
    body, status = ksapi.update_source(source, request.get_json(silent=True) or {}, owner_paid)
    return jsonify(body), status


@tg_groups_bp.route("/<group_id>/knowledge/sources/<int:source_id>/versions", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def list_source_versions(group_id, source_id):
    _, _, source, err = _owned_source(group_id, source_id)
    if err:
        return err
    from .. import knowledge_source_api as ksapi
    return jsonify(ksapi.list_versions(source)), 200


@tg_groups_bp.route("/<group_id>/knowledge/sources/<int:source_id>/versions/<int:version_id>/activate", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=5)
def activate_source_version(group_id, source_id, version_id):
    user, tg, source, err = _owned_source(group_id, source_id)
    if err:
        return err
    from ..group_access import plan_user
    paid_error = _require_paid(plan_user(user, tg.owner_user_id), "External knowledge sources")
    if paid_error:
        return paid_error
    from flask import current_app
    from ..bot_features.knowledge_base import KnowledgeBaseSystem
    ok, error = KnowledgeBaseSystem(current_app._get_current_object()).activate_version(source.id, version_id)
    if not ok:
        return jsonify({"error": error}), 400
    db.session.refresh(source)
    return jsonify({"source": source.to_dict()}), 200


# ── Auto-Responses ─────────────────────────────────────────────────────────────

@tg_groups_bp.route("/<group_id>/auto-responses", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def list_auto_responses(group_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    responses = AutoResponse.query.filter_by(
        telegram_group_id=group_id
    ).order_by(AutoResponse.created_at.asc()).limit(500).all()
    return jsonify({"auto_responses": [r.to_dict() for r in responses]}), 200


@tg_groups_bp.route("/<group_id>/auto-responses", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def create_auto_response(group_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    data = request.get_json() or {}
    trigger = (data.get("trigger_text") or "").strip()
    response_text = (data.get("response_text") or "").strip()
    if not trigger or not response_text:
        return jsonify({"error": "trigger_text and response_text are required"}), 400

    match_type = data.get("match_type", "contains")
    if match_type not in ("exact", "contains", "starts_with"):
        return jsonify({"error": "match_type must be exact, contains, or starts_with"}), 400

    ar = AutoResponse(
        telegram_group_id=group_id,
        trigger_text=trigger[:500],
        response_text=response_text,
        match_type=match_type,
        is_case_sensitive=bool(data.get("is_case_sensitive", False)),
        is_enabled=bool(data.get("is_enabled", True)),
    )
    db.session.add(ar)
    db.session.commit()
    return jsonify({"auto_response": ar.to_dict()}), 201


@tg_groups_bp.route("/<group_id>/auto-responses/<int:ar_id>", methods=["PUT"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def update_auto_response(group_id, ar_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    ar = AutoResponse.query.filter_by(id=ar_id, telegram_group_id=group_id).first()
    if not ar:
        return jsonify({"error": "Auto-response not found"}), 404

    data = request.get_json() or {}
    if "trigger_text" in data:
        ar.trigger_text = data["trigger_text"][:500]
    if "response_text" in data:
        ar.response_text = data["response_text"]
    if "match_type" in data:
        if data["match_type"] not in ("exact", "contains", "starts_with"):
            return jsonify({"error": "Invalid match_type"}), 400
        ar.match_type = data["match_type"]
    if "is_case_sensitive" in data:
        ar.is_case_sensitive = bool(data["is_case_sensitive"])
    if "is_enabled" in data:
        ar.is_enabled = bool(data["is_enabled"])
    if "use_as_ai_knowledge" in data:
        ar.use_as_ai_knowledge = bool(data["use_as_ai_knowledge"])

    db.session.commit()
    return jsonify({"auto_response": ar.to_dict()}), 200


@tg_groups_bp.route("/<group_id>/auto-responses/<int:ar_id>", methods=["DELETE"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def delete_auto_response(group_id, ar_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    ar = AutoResponse.query.filter_by(id=ar_id, telegram_group_id=group_id).first()
    if not ar:
        return jsonify({"error": "Auto-response not found"}), 404

    db.session.delete(ar)
    db.session.commit()
    return jsonify({"message": "Deleted"}), 200


# ── Invite Links ───────────────────────────────────────────────────────────────

@tg_groups_bp.route("/<group_id>/invite-links", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def list_invite_links(group_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    links = InviteLink.query.filter_by(
        telegram_group_id=group_id
    ).order_by(InviteLink.created_at.desc()).all()
    return jsonify({"invite_links": [lnk.to_dict(include_analytics=True) for lnk in links]}), 200


@tg_groups_bp.route("/<group_id>/invite-links", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=10)
def create_invite_link(group_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    data = request.get_json() or {}
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"error": "name is required"}), 400

    max_uses = data.get("max_uses")
    expire_date = None
    if data.get("expire_date"):
        try:
            expire_date = datetime.fromisoformat(
                data["expire_date"].replace("Z", "+00:00")
            ).replace(tzinfo=None)
        except (ValueError, AttributeError):
            return jsonify({"error": "Invalid expire_date format — use ISO 8601"}), 400

    # Ask the official bot to create the link via Telegram API
    telegram_invite_link = None
    from ..official_bot import get_official_bot_loop
    bot, loop = get_official_bot_loop()
    if bot and loop:
        import asyncio
        try:
            kwargs = {"chat_id": int(group_id), "name": name[:32]}
            if max_uses:
                kwargs["member_limit"] = int(max_uses)
            if expire_date:
                import time
                kwargs["expire_date"] = int(expire_date.timestamp())
            future = asyncio.run_coroutine_threadsafe(
                bot.create_chat_invite_link(**kwargs), loop
            )
            tg_link_obj = future.result(timeout=15)
            telegram_invite_link = tg_link_obj.invite_link
        except Exception as exc:
            return jsonify({"error": f"Telegram API error: {exc}"}), 502

    lnk = InviteLink(
        telegram_group_id=group_id,
        name=name[:100],
        telegram_invite_link=telegram_invite_link,
        max_uses=int(max_uses) if max_uses else None,
        expire_date=expire_date,
        created_by_user_id=user.id,
    )
    db.session.add(lnk)
    db.session.commit()
    return jsonify({"invite_link": lnk.to_dict()}), 201


@tg_groups_bp.route("/<group_id>/invite-links/<int:link_id>", methods=["DELETE"])
@jwt_required()
@rate_limit(requests_per_minute=20)
def delete_invite_link(group_id, link_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    lnk = InviteLink.query.filter_by(id=link_id, telegram_group_id=group_id).first()
    if not lnk:
        return jsonify({"error": "Invite link not found"}), 404

    # Revoke on Telegram side if possible
    if lnk.telegram_invite_link:
        from ..official_bot import get_official_bot_loop
        bot, loop = get_official_bot_loop()
        if bot and loop:
            import asyncio
            try:
                asyncio.run_coroutine_threadsafe(
                    bot.revoke_chat_invite_link(
                        chat_id=int(group_id),
                        invite_link=lnk.telegram_invite_link,
                    ),
                    loop,
                ).result(timeout=10)
            except Exception:
                pass

    db.session.delete(lnk)
    db.session.commit()
    return jsonify({"message": "Deleted"}), 200


# ── AI Provider API Key (for official groups) ──────────────────────────────────

@tg_groups_bp.route("/<group_id>/api-key", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def get_official_api_key(group_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id, owner_only=True)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    record = UserApiKey.query.filter_by(
        telegram_group_id=group_id, is_active=True
    ).order_by(UserApiKey.created_at.desc()).first()
    return jsonify({"api_key": record.to_dict() if record else None}), 200


@tg_groups_bp.route("/<group_id>/api-key", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=10)
def set_official_api_key(group_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id, owner_only=True)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    data = request.get_json() or {}
    provider = (data.get("provider") or "").strip()
    api_key_raw = (data.get("api_key") or "").strip()
    if not provider or not api_key_raw:
        return jsonify({"error": "provider and api_key are required"}), 400
    if provider not in ("openai", "openrouter", "anthropic", "gemini", "custom"):
        return jsonify({"error": "Invalid provider"}), 400

    from ..utils.encryption import encrypt_value

    # Deactivate existing keys for this telegram group
    UserApiKey.query.filter_by(telegram_group_id=group_id).update({"is_active": False})

    record = UserApiKey(
        telegram_group_id=group_id,
        user_id=user.id,
        provider=provider,
        api_key_encrypted=encrypt_value(api_key_raw),
        base_url=data.get("base_url") or None,
        model_name=data.get("model_name") or None,
        is_active=True,
    )
    db.session.add(record)
    db.session.commit()
    return jsonify({"api_key": record.to_dict()}), 201


@tg_groups_bp.route("/<group_id>/api-key", methods=["DELETE"])
@jwt_required()
@rate_limit(requests_per_minute=10)
def delete_official_api_key(group_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id, owner_only=True)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    UserApiKey.query.filter_by(telegram_group_id=group_id).update({"is_active": False})
    db.session.commit()
    return jsonify({"message": "API key deactivated"}), 200


# ── AI Provider API Key Test ───────────────────────────────────────────────────

@tg_groups_bp.route("/<group_id>/api-key/test", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=10)
def test_official_api_key(group_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id, owner_only=True)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    record = UserApiKey.query.filter_by(
        telegram_group_id=group_id, is_active=True
    ).order_by(UserApiKey.created_at.desc()).first()
    if not record:
        return jsonify({"error": "No API key configured"}), 404

    from ..utils.encryption import decrypt_value, DecryptionError
    try:
        raw_key = decrypt_value(record.api_key_encrypted)
    except DecryptionError:
        return jsonify({"error": "Failed to decrypt stored API key — check ENCRYPTION_KEY config"}), 500

    try:
        if record.provider == "openai":
            import openai
            client = openai.OpenAI(api_key=raw_key, base_url=record.base_url or None)
            client.models.list()
        elif record.provider == "anthropic":
            import anthropic
            client = anthropic.Anthropic(api_key=raw_key)
            client.models.list()
        elif record.provider in ("openrouter", "custom"):
            import requests as req
            base = record.base_url or "https://openrouter.ai/api/v1"
            resp = req.get(f"{base}/models", headers={"Authorization": f"Bearer {raw_key}"}, timeout=10)
            resp.raise_for_status()
        elif record.provider == "gemini":
            import requests as req
            resp = req.get(
                f"https://generativelanguage.googleapis.com/v1beta/models?key={raw_key}",
                timeout=10,
            )
            resp.raise_for_status()
        else:
            return jsonify({"error": f"Test not supported for provider '{record.provider}'"}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 200

    return jsonify({"ok": True, "provider": record.provider}), 200


# ── Members Directory ──────────────────────────────────────────────────────────

@tg_groups_bp.route("/<group_id>/members", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def list_official_members(group_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    page = max(1, int(request.args.get("page", 1)))
    per_page = min(100, max(1, int(request.args.get("per_page", 50))))
    q = (request.args.get("q") or "").strip().lower()
    role_filter = request.args.get("role")
    is_verified = request.args.get("is_verified")
    is_muted = request.args.get("is_muted")
    is_admin = request.args.get("is_admin")
    has_wallet = request.args.get("has_wallet")
    has_warnings = request.args.get("has_warnings")
    sort_by = request.args.get("sort_by", "xp")
    sort_dir = request.args.get("sort_dir", "desc")
    period = request.args.get("period", "all")
    period_is_window = period in ("1d", "7d", "30d")

    query = OfficialMember.query.filter_by(telegram_group_id=group_id)

    # Role shown is derived from current XP + the group's current role ladder, so rows
    # saved before roles were maintained (or before a ladder edit) are never stale.
    from ..bot_features.levels import role_for_level, level_from_xp
    _roles = (tg.settings or {}).get("levels", {}).get("roles", [])

    def _member_view(m, roles):
        d = m.to_dict()
        d["role"] = role_for_level(roles, level_from_xp(m.xp or 0))
        return d

    if q:
        query = query.filter(
            db.or_(
                OfficialMember.username.ilike(f"%{q}%"),
                OfficialMember.first_name.ilike(f"%{q}%"),
            )
        )
    if role_filter:
        query = query.filter(OfficialMember.role == role_filter)
    if is_verified is not None:
        query = query.filter(OfficialMember.is_verified == (is_verified.lower() == "true"))
    if is_muted is not None:
        query = query.filter(OfficialMember.is_muted == (is_muted.lower() == "true"))
    if is_admin is not None:
        query = query.filter(OfficialMember.is_admin == (is_admin.lower() == "true"))
    if has_wallet is not None:
        if has_wallet.lower() == "true":
            query = query.filter(OfficialMember.wallet_address.isnot(None), OfficialMember.wallet_address != "")
        else:
            query = query.filter(
                db.or_(OfficialMember.wallet_address.is_(None), OfficialMember.wallet_address == "")
            )
    if has_warnings is not None and has_warnings.lower() == "true":
        query = query.filter(OfficialMember.warnings > 0)
    # Records-based filter: members holding >=1 ACTIVE warning record (the same
    # definition the Warnings tab and the Members summary use).
    from ..analytics_insights import GroupScope as _GS, warned_user_ids_query, active_warning_counts
    _sc = _GS("official", tg)
    if (request.args.get("has_active_warnings") or "").lower() == "true":
        query = query.filter(OfficialMember.telegram_user_id.in_(warned_user_ids_query(_sc).scalar_subquery()))
    # Members stat tiles (Active / New / Left / Banned) filter the list too.
    from ..analytics_insights import filter_members_by_status
    query = filter_members_by_status(_sc, query, (request.args.get("status") or "").lower(), period)

    total = query.count()

    # Period (1d/7d/30d): outer-join the XP ledger so the displayed window XP and
    # (when sorting by XP) the ordering both come from the true rolling window.
    if period_is_window:
        from ..database import xp_period_subquery
        from sqlalchemy import func
        sums_sq = xp_period_subquery("official", period)
        psum = func.coalesce(sums_sq.c.psum, 0)
        jq = query.outerjoin(sums_sq, sums_sq.c.mid == OfficialMember.id).add_columns(psum.label("psum"))
        if sort_by == "xp":
            order_expr = psum
        else:
            order_expr = getattr(OfficialMember, sort_by, OfficialMember.xp)
        jq = jq.order_by(order_expr.desc() if sort_dir == "desc" else order_expr.asc())
        rows = jq.offset((page - 1) * per_page).limit(per_page).all()
        col = {"1d": "xp_1d", "7d": "xp_7d", "30d": "xp_30d"}[period]
        members_out = []
        for m, psum_val in rows:
            setattr(m, col, int(psum_val or 0))
            members_out.append(_member_view(m, _roles))
        from ..analytics_insights import annotate_removed
        annotate_removed(_sc, [m for m, _ in rows], members_out)
        _wc = active_warning_counts(_sc, [d["telegram_user_id"] for d in members_out])
        for d in members_out:
            d["active_warnings"] = _wc.get(d["telegram_user_id"], 0)
        return jsonify({
            "members": members_out,
            "total": total,
            "page": page,
            "per_page": per_page,
            "pages": max(1, (total + per_page - 1) // per_page),
        }), 200

    col = getattr(OfficialMember, sort_by, OfficialMember.xp)
    query = query.order_by(col.desc() if sort_dir == "desc" else col.asc())
    members = query.offset((page - 1) * per_page).limit(per_page).all()

    _out = [_member_view(m, _roles) for m in members]
    from ..analytics_insights import annotate_removed
    annotate_removed(_sc, members, _out)
    _wc = active_warning_counts(_sc, [d["telegram_user_id"] for d in _out])
    for d in _out:
        d["active_warnings"] = _wc.get(d["telegram_user_id"], 0)
    return jsonify({
        "members": _out,
        "total": total,
        "page": page,
        "per_page": per_page,
        "pages": max(1, (total + per_page - 1) // per_page),
    }), 200


# ── Raids ──────────────────────────────────────────────────────────────────────

@tg_groups_bp.route("/<group_id>/raids", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def list_official_raids(group_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    raids = OfficialRaid.query.filter_by(
        telegram_group_id=group_id
    ).order_by(OfficialRaid.created_at.desc()).all()
    return jsonify({"raids": [r.to_dict() for r in raids]}), 200


@tg_groups_bp.route("/<group_id>/raids", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=10)
def create_official_raid(group_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    data = request.get_json() or {}
    tweet_url = (data.get("tweet_url") or "").strip()
    if not tweet_url:
        return jsonify({"error": "tweet_url is required"}), 400

    duration_hours = int(data.get("duration_hours", 24))
    ends_at = datetime.utcnow() + timedelta(hours=duration_hours)

    raid = OfficialRaid(
        telegram_group_id=group_id,
        tweet_url=tweet_url,
        goals=data.get("goals") or {},
        duration_hours=duration_hours,
        xp_reward=int(data.get("xp_reward", 100)),
        pin_message=bool(data.get("pin_message", True)),
        reminders_enabled=bool(data.get("reminders_enabled", True)),
        is_active=True,
        ends_at=ends_at,
        participants=[],
    )
    db.session.add(raid)
    db.session.commit()

    # Announce raid in the Telegram group
    from ..official_bot import get_official_bot_loop
    bot, loop = get_official_bot_loop()
    if bot and loop:
        import asyncio
        goals_text = ""
        if raid.goals:
            goals_text = "\n".join(
                f"  • {g.get('type', 'action').title()}: {g.get('target', 0)}"
                for g in (raid.goals if isinstance(raid.goals, list) else [])
            )
        msg = (
            f"🚀 *Raid Started!*\n\n"
            f"Tweet: {tweet_url}\n"
            f"Duration: {duration_hours}h  •  XP Reward: {raid.xp_reward}\n"
            f"{goals_text}\n\n"
            f"Use /raid to participate!"
        )
        try:
            sent = asyncio.run_coroutine_threadsafe(
                bot.send_message(chat_id=int(group_id), text=msg, parse_mode="Markdown"),
                loop,
            ).result(timeout=15)
            if raid.pin_message:
                asyncio.run_coroutine_threadsafe(
                    bot.pin_chat_message(chat_id=int(group_id), message_id=sent.message_id),
                    loop,
                ).result(timeout=10)
        except Exception:
            pass

    return jsonify({"raid": raid.to_dict()}), 201


# ── Engagement Campaigns (official-bot lineage) ──────────────────────────────
# Thin wrappers over backend/engagement.py — identical behavior to the custom-bot
# routes in routes/settings.py, keyed by telegram_group_id instead of group_id.

def _eng_err(e: "eng.EngagementError"):
    body, status = e.to_response()
    return jsonify(body), status


def _x_autoverify_available(owner_user_id=None):
    """Whether real-time X auto-verify can actually run right now — i.e. a
    twitterapi.io key is configured (the owner's BYO key or the platform key) AND the
    admin kill-switch is on. Cheap (no API call). The campaign builder uses this to
    warn when the 'Auto-verify on X' toggle would silently degrade to manual review
    for lack of a key."""
    try:
        from .. import twitter_verify
        return bool(twitter_verify.enabled(owner_user_id))
    except Exception:
        return False


@tg_groups_bp.route("/<group_id>/campaigns", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def list_official_campaigns(group_id):
    user = _current_user()
    if not _owns_group(user.id, group_id):
        return jsonify({"error": "Group not found"}), 404
    campaigns = eng.list_campaigns("official", telegram_group_id=group_id, status=request.args.get("status"))
    x_status = "disabled"
    try:
        from .. import twitter_verify
        x_status = twitter_verify.autoverify_status(user.id)
    except Exception:
        pass
    return jsonify({
        "campaigns": campaigns,
        "x_autoverify_available": _x_autoverify_available(user.id),
        "x_autoverify_status": x_status,
    }), 200


@tg_groups_bp.route("/<group_id>/campaigns", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=15)
def create_official_campaign(group_id):
    user = _current_user()
    if not _owns_group(user.id, group_id):
        return jsonify({"error": "Group not found"}), 404
    try:
        campaign = eng.create_campaign(
            user, request.get_json() or {},
            scope="official", owner_user_id=user.id, telegram_group_id=group_id,
        )
        return jsonify({"campaign": campaign.to_dict(include_analytics=True)}), 201
    except eng.EngagementError as e:
        db.session.rollback()
        return _eng_err(e)
    except Exception as e:
        db.session.rollback()
        return jsonify({"error": "Failed to create campaign"}), 500


@tg_groups_bp.route("/<group_id>/campaigns/<int:campaign_id>", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def get_official_campaign(group_id, campaign_id):
    user = _current_user()
    if not _owns_group(user.id, group_id):
        return jsonify({"error": "Group not found"}), 404
    try:
        c = eng.get_campaign(campaign_id, "official", telegram_group_id=group_id)
        return jsonify({"campaign": c.to_dict(include_analytics=True)}), 200
    except eng.EngagementError as e:
        return _eng_err(e)


@tg_groups_bp.route("/<group_id>/campaigns/<int:campaign_id>", methods=["PATCH"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def update_official_campaign(group_id, campaign_id):
    user = _current_user()
    if not _owns_group(user.id, group_id):
        return jsonify({"error": "Group not found"}), 404
    try:
        c = eng.get_campaign(campaign_id, "official", telegram_group_id=group_id)
        c = eng.update_campaign(c, request.get_json() or {}, user=user)
        return jsonify({"campaign": c.to_dict(include_analytics=True)}), 200
    except eng.EngagementError as e:
        db.session.rollback()
        return _eng_err(e)
    except Exception:
        db.session.rollback()
        return jsonify({"error": "Failed to update campaign"}), 500


@tg_groups_bp.route("/<group_id>/campaigns/<int:campaign_id>/post", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=15)
def post_official_campaign(group_id, campaign_id):
    """Manually (re)post the campaign announcement to the group — used by the
    dashboard 'Post to group' / retry action when a previous post failed."""
    user = _current_user()
    if not _owns_group(user.id, group_id):
        return jsonify({"error": "Group not found"}), 404
    try:
        c = eng.get_campaign(campaign_id, "official", telegram_group_id=group_id)
        c = eng.repost_campaign(c)
        return jsonify({"campaign": c.to_dict(include_analytics=True)}), 200
    except eng.EngagementError as e:
        db.session.rollback()
        return _eng_err(e)
    except Exception:
        db.session.rollback()
        return jsonify({"error": "Failed to post campaign"}), 500


@tg_groups_bp.route("/<group_id>/campaigns/<int:campaign_id>/post", methods=["DELETE"])
@jwt_required()
@rate_limit(requests_per_minute=15)
def delete_official_campaign_post(group_id, campaign_id):
    """Delete the published group announcement from Telegram (admin action)."""
    user = _current_user()
    if not _owns_group(user.id, group_id):
        return jsonify({"error": "Group not found"}), 404
    try:
        c = eng.get_campaign(campaign_id, "official", telegram_group_id=group_id)
        c = eng.delete_campaign_post(c)
        return jsonify({"campaign": c.to_dict(include_analytics=True)}), 200
    except eng.EngagementError as e:
        db.session.rollback()
        return _eng_err(e)
    except Exception:
        db.session.rollback()
        return jsonify({"error": "Failed to delete campaign post"}), 500


@tg_groups_bp.route("/<group_id>/campaigns/<int:campaign_id>/submissions", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def list_official_submissions(group_id, campaign_id):
    user = _current_user()
    if not _owns_group(user.id, group_id):
        return jsonify({"error": "Group not found"}), 404
    try:
        c = eng.get_campaign(campaign_id, "official", telegram_group_id=group_id)
        return jsonify({"submissions": eng.list_submissions(c, status=request.args.get("status"))}), 200
    except eng.EngagementError as e:
        return _eng_err(e)


@tg_groups_bp.route("/<group_id>/campaigns/<int:campaign_id>/submissions/<int:submission_id>/review", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def review_official_submission(group_id, campaign_id, submission_id):
    user = _current_user()
    if not _owns_group(user.id, group_id):
        return jsonify({"error": "Group not found"}), 404
    data = request.get_json() or {}
    try:
        c = eng.get_campaign(campaign_id, "official", telegram_group_id=group_id)
        sub = eng.review_submission(
            c, submission_id, data.get("action"),
            reviewed_by=user.id, reason=data.get("reason"),
            expected_status=data.get("expected_status"),
        )
        return jsonify({"submission": sub.to_dict()}), 200
    except eng.EngagementError as e:
        db.session.rollback()
        return _eng_err(e)


@tg_groups_bp.route("/<group_id>/member-submissions/<tg_user_id>", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def member_submission_history_official(group_id, tg_user_id):
    """All campaign submissions by one member in this group (submission history)."""
    user = _current_user()
    if not _owns_group(user.id, group_id):
        return jsonify({"error": "Group not found"}), 404
    subs = eng.list_user_submissions("official", tg_user_id, telegram_group_id=group_id)
    return jsonify({"submissions": subs}), 200


@tg_groups_bp.route("/<group_id>/campaigns/<int:campaign_id>/leaderboard", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def official_campaign_leaderboard(group_id, campaign_id):
    """Ranked participant board for a campaign (premium — gated on owner plan)."""
    user = _current_user()
    if not _owns_group(user.id, group_id):
        return jsonify({"error": "Group not found"}), 404
    try:
        c = eng.get_campaign(campaign_id, "official", telegram_group_id=group_id)
        return jsonify(eng.campaign_leaderboard(
            c,
            limit=request.args.get("limit", eng.LEADERBOARD_DEFAULT_LIMIT),
            offset=request.args.get("offset", 0),
        )), 200
    except eng.EngagementError as e:
        return _eng_err(e)


@tg_groups_bp.route("/<group_id>/campaigns/<int:campaign_id>/submissions/export", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=10)
def export_official_submissions(group_id, campaign_id):
    user = _current_user()
    if not _owns_group(user.id, group_id):
        return jsonify({"error": "Group not found"}), 404
    try:
        c = eng.get_campaign(campaign_id, "official", telegram_group_id=group_id)
        tg = _owns_group(user.id, group_id)
        csv_text, fname = eng.submissions_export(c, request.args, tg.title if tg else "")
        return Response(
            csv_text, mimetype="text/csv; charset=utf-8",
            headers={"Content-Disposition": f"attachment; filename={fname}"},
        )
    except eng.EngagementError as e:
        return _eng_err(e)


@tg_groups_bp.route("/<group_id>/campaigns/<int:campaign_id>/submissions/<int:submission_id>/file", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=120)
def official_submission_file(group_id, campaign_id, submission_id):
    """Stream a submission's uploaded screenshot/photo so the admin can review it.
    The proof lives on Telegram's servers; we download it via the official bot."""
    user = _current_user()
    if not _owns_group(user.id, group_id):
        return jsonify({"error": "Group not found"}), 404
    try:
        c = eng.get_campaign(campaign_id, "official", telegram_group_id=group_id)
        result = eng.get_submission_file(c, submission_id)
        if not result:
            return jsonify({"error": "No file for this submission, or it could not be fetched"}), 404
        data, ctype = result
        return Response(data, mimetype=ctype, headers={"Cache-Control": "private, max-age=300"})
    except eng.EngagementError as e:
        return _eng_err(e)


# ── Webhooks ───────────────────────────────────────────────────────────────────

@tg_groups_bp.route("/<group_id>/webhooks", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def list_official_webhooks(group_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    hooks = OfficialWebhookIntegration.query.filter_by(
        telegram_group_id=group_id
    ).order_by(OfficialWebhookIntegration.created_at.desc()).all()
    return jsonify({"webhooks": [h.to_dict() for h in hooks]}), 200


@tg_groups_bp.route("/<group_id>/webhooks", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=10)
def create_official_webhook(group_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    data = request.get_json() or {}
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"error": "name is required"}), 400

    hook = OfficialWebhookIntegration(
        telegram_group_id=group_id,
        name=name[:100],
        webhook_token=_secrets.token_urlsafe(32),
        description=data.get("description"),
        message_template=data.get("message_template") or "📡 *{name}*\n\n{payload}",
        is_active=bool(data.get("is_active", True)),
    )
    db.session.add(hook)
    db.session.commit()
    return jsonify({"webhook": hook.to_dict()}), 201


@tg_groups_bp.route("/<group_id>/webhooks/<int:hook_id>", methods=["PUT"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def update_official_webhook(group_id, hook_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    hook = OfficialWebhookIntegration.query.filter_by(id=hook_id, telegram_group_id=group_id).first()
    if not hook:
        return jsonify({"error": "Webhook not found"}), 404

    data = request.get_json() or {}
    if "name" in data:
        hook.name = data["name"][:100]
    if "description" in data:
        hook.description = data["description"]
    if "message_template" in data:
        hook.message_template = data["message_template"]
    if "is_active" in data:
        hook.is_active = bool(data["is_active"])

    db.session.commit()
    return jsonify({"webhook": hook.to_dict()}), 200


@tg_groups_bp.route("/<group_id>/webhooks/<int:hook_id>", methods=["DELETE"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def delete_official_webhook(group_id, hook_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    hook = OfficialWebhookIntegration.query.filter_by(id=hook_id, telegram_group_id=group_id).first()
    if not hook:
        return jsonify({"error": "Webhook not found"}), 404

    db.session.delete(hook)
    db.session.commit()
    return jsonify({"message": "Deleted"}), 200


# ── Public Webhook Trigger ─────────────────────────────────────────────────────

@tg_groups_bp.route("/webhook-trigger/<token>", methods=["POST"])
@rate_limit(requests_per_minute=30)
def trigger_official_webhook(token):
    hook = OfficialWebhookIntegration.query.filter_by(webhook_token=token, is_active=True).first()
    if not hook:
        return jsonify({"error": "Invalid or inactive webhook token"}), 404

    data = request.get_json() or {}
    payload = data.get("payload") or ""
    name = hook.name
    msg = hook.message_template.replace("{name}", name).replace("{payload}", str(payload))
    for k, v in (data.get("vars") or {}).items():
        msg = msg.replace(f"{{{k}}}", str(v))

    from ..official_bot import get_official_bot_loop
    bot, loop = get_official_bot_loop()
    if not bot or not loop:
        return jsonify({"error": "Bot unavailable"}), 503

    import asyncio
    try:
        asyncio.run_coroutine_threadsafe(
            bot.send_message(
                chat_id=int(hook.telegram_group_id),
                text=msg,
                parse_mode="Markdown",
            ),
            loop,
        ).result(timeout=15)
    except Exception as exc:
        import logging as _log
        _log.getLogger(__name__).warning("[WEBHOOK_TRIGGER] delivery failed for hook %s: %s", hook.id, exc)
        return jsonify({"error": "Telegram delivery failed"}), 502

    return jsonify({"ok": True}), 200


# ── Invite Link Analytics ──────────────────────────────────────────────────────

@tg_groups_bp.route("/<group_id>/invite-links/<int:link_id>/analytics", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def get_invite_link_analytics(group_id, link_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    lnk = InviteLink.query.filter_by(id=link_id, telegram_group_id=group_id).first()
    if not lnk:
        return jsonify({"error": "Invite link not found"}), 404

    joins = InviteLinkJoin.query.filter_by(invite_link_id=link_id).order_by(InviteLinkJoin.joined_at.desc()).all()
    return jsonify({
        "invite_link": lnk.to_dict(include_analytics=True),
        "joins": [
            {
                "id": j.id,
                "telegram_user_id": j.telegram_user_id,
                "username": j.username,
                "first_name": j.first_name,
                "joined_at": j.joined_at.isoformat() + "Z",
            }
            for j in joins
        ],
        "total_joins": len(joins),
    }), 200


# ── Reports ────────────────────────────────────────────────────────────────────

@tg_groups_bp.route("/<group_id>/reports", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def list_official_reports(group_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    status_filter = request.args.get("status")
    query = OfficialReportedMessage.query.filter_by(telegram_group_id=group_id)
    if status_filter in ("open", "resolved"):
        query = query.filter_by(status=status_filter)

    reports = query.order_by(OfficialReportedMessage.created_at.desc()).all()
    return jsonify({"reports": [r.to_dict() for r in reports]}), 200


@tg_groups_bp.route("/<group_id>/reports/<int:report_id>/resolve", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def resolve_official_report(group_id, report_id):
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    report = OfficialReportedMessage.query.filter_by(id=report_id, telegram_group_id=group_id).first()
    if not report:
        return jsonify({"error": "Report not found"}), 404

    report.status = "resolved"
    db.session.commit()
    return jsonify({"report": report.to_dict()}), 200


# ── 1-B-02: Dashboard-side link code generation ────────────────────────────────

@tg_groups_bp.route("/generate-link-code", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=20)
def generate_link_code():
    """Generate a one-time TLG-XXXXXXXX code for the user to run in their group."""
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    data = request.get_json() or {}
    bot_id = data.get("bot_id")  # None = official bot

    # Delete any existing unused dashboard-generated codes for this user
    TelegramGroupLinkCode.query.filter_by(user_id=user.id, used=False).delete()

    import secrets as _s
    import string as _str
    alphabet = _str.ascii_uppercase + _str.digits
    code = "TLG-" + "".join(_s.choice(alphabet) for _ in range(8))
    while TelegramGroupLinkCode.query.filter_by(code=code).first():
        code = "TLG-" + "".join(_s.choice(alphabet) for _ in range(8))

    expires_at = datetime.utcnow() + timedelta(minutes=12)
    link_code = TelegramGroupLinkCode(
        code=code,
        user_id=user.id,
        bot_id=bot_id,
        expires_at=expires_at,
        used=False,
    )
    db.session.add(link_code)
    db.session.commit()

    return jsonify({
        "code": code,
        "expires_at": expires_at.isoformat() + "Z",
        "instructions": f"Run /linkgroup {code} in your Telegram group",
    }), 200


# ── 1-B-04: Link status polling ────────────────────────────────────────────────

@tg_groups_bp.route("/link-status", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def link_status():
    """Poll whether a dashboard-generated link code has been consumed by the bot."""
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    code = request.args.get("code", "").upper()
    if not code:
        return jsonify({"error": "code parameter required"}), 400

    link_code = TelegramGroupLinkCode.query.filter_by(code=code, user_id=user.id).first()
    if not link_code:
        return jsonify({"status": "expired"}), 200

    if link_code.used:
        group = TelegramGroup.query.filter_by(owner_user_id=user.id).order_by(
            TelegramGroup.linked_at.desc()
        ).first()
        group_data = None
        if group:
            group_data = {
                "id": group.telegram_group_id,
                "title": group.title,
                "member_count": group.member_count or 0,
            }
        return jsonify({"status": "linked", "group": group_data}), 200

    if datetime.utcnow() > link_code.expires_at:
        return jsonify({"status": "expired"}), 200

    return jsonify({
        "status": "pending",
        "expires_at": link_code.expires_at.isoformat() + "Z",
    }), 200


# ── 1-B-05: Bot permissions endpoint ──────────────────────────────────────────

@tg_groups_bp.route("/<group_id>/permissions", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=30)
def get_group_permissions(group_id):
    """Return the stored bot permissions for a group."""
    user = _current_user()
    tg = _owns_group(user.id, group_id)
    if not tg:
        return jsonify({"error": "Group not found"}), 404

    perms = tg.bot_permissions or {}
    score = perms.get("permission_score", 0)
    return jsonify({
        "permissions": perms,
        "permission_score": score,
        "access_tier": perms.get("access_tier", "Unknown"),
    }), 200

