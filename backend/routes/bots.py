from flask import Blueprint, request, jsonify, current_app
from flask_jwt_extended import jwt_required, get_jwt_identity

from ..models import db, User, Bot, CustomBot, Group, AdminAuditLog
from ..middleware.rate_limit import rate_limit

bots_bp = Blueprint("bots", __name__, url_prefix="/api/bots")


def _get_current_user():
    user_id = get_jwt_identity()
    return User.query.get(int(user_id))


def _enrich_bot(bot) -> dict:
    """Add internal runtime fields and compute public health_status.

    Public health is derived solely from user intent (is_active) and
    last-seen activity. Infrastructure states (thread alive, watchdog
    recovery, Railway rolling deploy) are kept internal and never
    surface as a user-facing badge.

    Token is never included in normal responses. Use POST /reveal-token
    with password re-authentication to access the raw token.
    """
    from ..bot_manager import bot_manager
    from datetime import datetime, timedelta

    d = bot.to_dict()

    # Show a masked token (last 4 chars only) so the UI can display a hint
    # without exposing the full credential.
    raw_token = bot.get_token() or ""
    d["token_masked"] = ("•" * max(0, len(raw_token) - 4) + raw_token[-4:]) if raw_token else ""

    # thread_alive is an internal diagnostic field — kept in payload for
    # admin tooling and the /status endpoint but NOT used for health_status.
    d["thread_alive"] = bot_manager.is_running(bot.id)

    # ── Public health_status ───────────────────────────────────────────
    # Layer 1 (infrastructure) is invisible to users.
    # Layer 2 (public health) is driven only by is_active + last_active.
    if not bot.is_active:
        d["health_status"] = "offline"
    elif bot.last_active is None:
        # Freshly added bot — thread is starting up. Show Active, not a warning.
        d["health_status"] = "active"
    else:
        age = datetime.utcnow() - bot.last_active
        if age <= timedelta(days=7):
            d["health_status"] = "active"
        elif age <= timedelta(days=30):
            d["health_status"] = "idle"
        else:
            d["health_status"] = "unreachable"

    return d


@bots_bp.route("", methods=["GET"])
@jwt_required()
def get_bots():
    user = _get_current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    bots = Bot.query.filter_by(user_id=user.id).all()
    from ..custom_bot_access import decide
    return jsonify({"bots": [_enrich_bot(b) for b in bots], "slots": decide(user)}), 200


@bots_bp.route("", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=10)
def create_bot():
    user = _get_current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    from .. import platform_config as _pc
    if not _pc.is_feature_enabled("new_bot_creation_enabled"):
        return jsonify({"error": "New bot creation is temporarily disabled.", "code": "FEATURE_DISABLED"}), 403

    from .. import custom_bot_connect as cbc
    from ..custom_bot_access import custom_bot_allowance, decide
    if custom_bot_allowance(user)[0] < 1:
        verdict = decide(user)
        return jsonify({"error": verdict["message"], "code": verdict["code"]}), 403
    token = ((request.get_json(silent=True) or {}).get("bot_token") or "").strip()
    if not token:
        return jsonify({"error": "bot_token is required"}), 400
    try:
        twin = cbc.connect(user, token, cbc.check_token(token), current_app._get_current_object())
    except cbc.Refused as no:
        return jsonify({"error": no.message, "code": no.code}), no.status
    bot = Bot.query.filter_by(user_id=user.id, bot_username=twin.bot_username).first()

    try:
        from ..notifications import send_bot_added_notification
        send_bot_added_notification(user.email, user.full_name, twin.bot_name, twin.bot_username)
    except Exception:
        pass

    return jsonify({"bot": bot.to_dict(), "message": "Bot added successfully"}), 201


@bots_bp.route("/<int:bot_id>", methods=["DELETE"])
@jwt_required()
def delete_bot(bot_id):
    user = _get_current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    bot = Bot.query.filter_by(id=bot_id, user_id=user.id).first()
    if not bot:
        return jsonify({"error": "Bot not found"}), 404

    from ..custom_bot_connect import disconnect
    try:
        disconnect(user.id, bot.bot_username)
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception(f"Failed to delete bot {bot_id}: {e}")
        return jsonify({"error": "Failed to delete bot. Please try again."}), 500

    return jsonify({"message": "Bot deleted successfully"}), 200


@bots_bp.route("/<int:bot_id>", methods=["GET"])
@jwt_required()
def get_bot(bot_id):
    user = _get_current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    bot = Bot.query.filter_by(id=bot_id, user_id=user.id).first()
    if not bot:
        return jsonify({"error": "Bot not found"}), 404

    return jsonify({"bot": _enrich_bot(bot)}), 200


@bots_bp.route("/<int:bot_id>/groups", methods=["GET"])
@jwt_required()
def get_bot_groups(bot_id):
    user = _get_current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    bot = Bot.query.filter_by(id=bot_id, user_id=user.id).first()
    if not bot:
        return jsonify({"error": "Bot not found"}), 404

    # Every group this bot is in is listed, public or private. Private groups
    # (no @username) are managed by custom bots all the time, so they must show
    # up here. Only 1:1 chats with the bot are left out.
    groups = Group.query.filter(
        Group.bot_id == bot_id,
        Group.chat_type != "private",
    ).all()
    return jsonify({"groups": [g.to_dict() for g in groups]}), 200


@bots_bp.route("/<int:bot_id>/groups/<int:group_id>", methods=["DELETE"])
@jwt_required()
def disconnect_bot_group(bot_id, group_id):
    """
    Disconnect a single group from a custom bot.

    Ownership chain verified: user → Bot → Group.
    Only deletes the Group record (bot-group link in the old system).
    Does NOT touch TelegramGroup, official bot groups, or analytics records
    stored by telegram_group_id.
    """
    user = _get_current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    bot = Bot.query.filter_by(id=bot_id, user_id=user.id).first()
    if not bot:
        return jsonify({"error": "Bot not found"}), 404

    group = Group.query.filter_by(id=group_id, bot_id=bot.id).first()
    if not group:
        return jsonify({"error": "Group not found or does not belong to this bot"}), 404

    group_name = group.group_name or str(group.telegram_group_id)
    from ..group_access import revoke_group_access
    revoke_group_access(group.telegram_group_id, owner_user_id=user.id)
    db.session.delete(group)
    db.session.commit()

    return jsonify({"message": f"Group '{group_name}' disconnected from bot"}), 200


@bots_bp.route("/<int:bot_id>/toggle", methods=["POST"])
@jwt_required()
def toggle_bot(bot_id):
    user = _get_current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    bot = Bot.query.filter_by(id=bot_id, user_id=user.id).first()
    if not bot:
        return jsonify({"error": "Bot not found"}), 404

    from ..bot_manager import bot_manager

    if bot.is_active:
        bot_manager.stop_bot(bot_id)
        bot.is_active = False
        msg = "Bot stopped"
    else:
        # A bot that was paused or switched off for a reason needs the same checks as Reactivate.
        # One stopped by its owner (status still active) just starts again.
        from ..custom_bot_access import may_start
        from ..custom_bot_lifecycle import reactivate_custom_bot
        twin = CustomBot.query.filter_by(owner_user_id=user.id, bot_username=bot.bot_username).first()
        app = current_app._get_current_object()
        if twin is None or twin.status != "active":
            if twin is not None and twin.status == "inactive":
                return jsonify({"error": "This bot was switched off. Contact support to turn it on again."}), 403
            problem = may_start(user, twin)
            if problem:
                return jsonify({"error": problem, "code": "PLAN_LIMIT"}), 403
        if twin is not None and twin.status == "paused":
            if not reactivate_custom_bot(twin, app):
                return jsonify({"error": "Could not start the bot. Check the token is still valid."}), 502
        else:
            bot.is_active = True
            if twin is not None:
                twin.status = "active"
            bot_manager.start_bot(bot_id, bot.get_token(), app)
        msg = "Bot started"

    db.session.commit()
    return jsonify({"message": msg, "is_active": bot.is_active}), 200


@bots_bp.route("/<int:bot_id>/status", methods=["GET"])
@jwt_required()
def bot_status(bot_id):
    user = _get_current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    bot = Bot.query.filter_by(id=bot_id, user_id=user.id).first()
    if not bot:
        return jsonify({"error": "Bot not found"}), 404

    from ..bot_manager import bot_manager
    running = bot_manager.is_running(bot_id)

    auto_restarted = False
    if not running and bot.is_active:
        auto_restarted = bot_manager.start_bot(bot_id, bot.get_token(), current_app._get_current_object())

    return jsonify({
        "bot_id": bot_id,
        "is_active": bot.is_active,
        "thread_alive": running,
        "auto_restarted": auto_restarted,
    }), 200


@bots_bp.route("/<int:bot_id>/reveal-token", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=5)
def reveal_token(bot_id):
    """Step-up authentication: requires current account password.

    Returns the raw decrypted bot token once per confirmed request.
    Every successful reveal is recorded in AuditLog for security monitoring.
    """
    user = _get_current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    bot = Bot.query.filter_by(id=bot_id, user_id=user.id).first()
    if not bot:
        return jsonify({"error": "Bot not found"}), 404

    data = request.get_json(silent=True) or {}
    password = data.get("password", "")
    if not password:
        return jsonify({"error": "password is required"}), 400

    if not user.check_password(password):
        return jsonify({"error": "Invalid password"}), 403

    token = bot.get_token()
    if not token:
        return jsonify({"error": "Token unavailable"}), 500

    # Audit log — every token reveal is tracked for security review
    import json
    audit = AdminAuditLog(
        admin_id=user.id,
        action="bot_token_revealed",
        method="POST",
        path=f"/api/bots/{bot_id}/reveal-token",
        payload_json=json.dumps({"bot_id": bot_id, "bot_username": bot.bot_username}),
        ip_address=request.remote_addr,
    )
    db.session.add(audit)
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()

    masked = "•" * max(0, len(token) - 4) + token[-4:]
    return jsonify({"token": token, "masked": masked}), 200
