"""
API routes for user-owned custom bots (bring-your-own-token).
"""

from flask import Blueprint, request, jsonify, current_app
from flask_jwt_extended import jwt_required, get_jwt_identity
from ..models import db, User, CustomBot, Bot, TelegramGroup
from ..middleware.rate_limit import rate_limit
from ..config import Config

custom_bots_bp = Blueprint("custom_bots", __name__, url_prefix="/api/custom-bots")


def _current_user():
    return User.query.get(int(get_jwt_identity()))


# ── List user's custom bots ────────────────────────────────────────────────────

@custom_bots_bp.route("", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def list_custom_bots():
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    bots = CustomBot.query.filter_by(owner_user_id=user.id).order_by(
        CustomBot.created_at.desc()
    ).all()

    # Use the shared resolver so the user dashboard and admin detail page can never
    # disagree about which groups a bot is connected to (resolves both the new
    # TelegramGroup.linked_bot_id lineage and the legacy bots/groups tables).
    from ..bot_links import resolve_connected_groups

    result = []
    for bot in bots:
        d = bot.to_dict()
        d["linked_groups_count"] = len(resolve_connected_groups(bot))
        result.append(d)

    return jsonify({"bots": result})


# ── Validate a bot token (preview before save) ────────────────────────────────

@custom_bots_bp.route("/validate-token", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=10)
def validate_bot_token():
    """Verify a bot token with Telegram and return bot info — does NOT save anything."""
    data = request.get_json() or {}
    bot_token = (data.get("bot_token") or "").strip()

    if not bot_token:
        return jsonify({"error": "bot_token is required"}), 400
    if ":" not in bot_token or len(bot_token) < 30:
        return jsonify({"error": "Invalid bot token format. Expected format: 1234567890:AAAA..."}), 400

    try:
        import requests as _req
        resp = _req.get(
            f"https://api.telegram.org/bot{bot_token}/getMe",
            timeout=10,
        )
        result = resp.json()
        if not result.get("ok"):
            err = result.get("description", "Token rejected by Telegram")
            return jsonify({"error": f"Telegram rejected this token: {err}"}), 400
        tg = result.get("result", {})
        return jsonify({
            "valid": True,
            "bot_id": tg.get("id"),
            "bot_name": tg.get("first_name"),
            "bot_username": tg.get("username"),
            "can_join_groups": tg.get("can_join_groups", True),
            "can_read_all_group_messages": tg.get("can_read_all_group_messages", False),
            "supports_inline_queries": tg.get("supports_inline_queries", False),
        })
    except Exception as exc:
        return jsonify({"error": f"Could not reach Telegram to verify this token: {exc}"}), 502


# ── Add a custom bot ───────────────────────────────────────────────────────────

@custom_bots_bp.route("", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=5)
def add_custom_bot():
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    from .. import platform_config as _pc
    if not _pc.is_feature_enabled("new_bot_creation_enabled"):
        return jsonify({"error": "New bot creation is temporarily disabled.", "code": "FEATURE_DISABLED"}), 403

    from ..custom_bot_access import custom_bot_allowance, denial_message
    max_bots, access_reason = custom_bot_allowance(user)
    current_count = CustomBot.query.filter_by(owner_user_id=user.id).count()
    if current_count >= max_bots:
        return jsonify({
            "error": denial_message(access_reason),
            "code": "CUSTOM_BOT_TRIAL_BLOCKED" if access_reason == "free_trial" else "PLAN_LIMIT",
            "limit": max_bots,
        }), 403

    data = request.get_json() or {}
    bot_token = (data.get("bot_token") or "").strip()
    bot_username = (data.get("bot_username") or "").strip().lstrip("@")

    if not bot_token:
        return jsonify({"error": "bot_token is required"}), 400
    if not bot_username:
        return jsonify({"error": "bot_username is required"}), 400

    # Basic token format check (1234567890:AAAA...)
    if ":" not in bot_token or len(bot_token) < 30:
        return jsonify({"error": "Invalid bot token format"}), 400

    # Verify token with Telegram
    bot_name = None
    try:
        import requests as _req
        resp = _req.get(
            f"https://api.telegram.org/bot{bot_token}/getMe",
            timeout=10,
        )
        result = resp.json()
        if not result.get("ok"):
            return jsonify({"error": "Telegram rejected this bot token. Check it is correct."}), 400
        tg_data = result.get("result", {})
        bot_name = tg_data.get("first_name")
        bot_username = tg_data.get("username") or bot_username
    except Exception as exc:
        return jsonify({"error": f"Could not verify token with Telegram: {exc}"}), 502

    # Reject duplicate tokens to prevent two polling threads for the same bot
    from ..utils.encryption import hash_token as _hash_token
    token_hash = _hash_token(bot_token)
    if Bot.query.filter_by(bot_token_hash=token_hash).first():
        return jsonify({"error": "This bot token is already connected to an account."}), 409

    custom_bot = CustomBot(
        owner_user_id=user.id,
        bot_name=bot_name,
        bot_username=bot_username,
        status="active",
    )
    custom_bot.set_token(bot_token)
    db.session.add(custom_bot)

    # Create the Bot record that BotManager uses to run the polling thread.
    # Without this, the bot is saved but never actually starts.
    bot_record = Bot(
        user_id=user.id,
        bot_username=bot_username,
        bot_name=bot_name,
        is_active=True,
    )
    bot_record.set_token(bot_token)
    db.session.add(bot_record)
    db.session.flush()   # populate bot_record.id before starting the thread

    db.session.commit()

    # Auto-mirror to Assistant Hub so the bot appears on both sides
    try:
        from ..assistant.hub_models import HubBotIdentity, HubBotSettings
        from ..assistant.hub_crypto import _enc
        import uuid as _uuid
        hub_bot = HubBotIdentity(
            id=str(_uuid.uuid4()),
            user_id=user.id,
            bot_type="custom",
            display_name=bot_name or bot_username,
            telegram_bot_token=_enc(bot_token),
            telegram_bot_username=bot_username,
            is_active=True,
            custom_bot_id=custom_bot.id,
        )
        db.session.add(hub_bot)
        db.session.flush()
        db.session.add(HubBotSettings(id=str(_uuid.uuid4()), bot_id=hub_bot.id, user_id=user.id))
        custom_bot.hub_bot_id = hub_bot.id
        db.session.commit()
    except Exception as _e:
        import logging as _log
        _log.getLogger(__name__).warning("add_custom_bot: hub mirror failed: %s", _e)
        db.session.rollback()

    # Start the polling thread immediately so the bot responds in Telegram right away
    try:
        from ..bot_manager import bot_manager as _bm
        _bm.start_bot(bot_record.id, bot_token, current_app._get_current_object())
    except Exception as e:
        import logging as _log
        _log.getLogger(__name__).error("Failed to start bot thread for bot_id=%s: %s", bot_record.id, e)
        # Bot is saved — it will be picked up by start_all() on next deploy even if thread failed now

    return jsonify({"bot": custom_bot.to_dict(), "message": "Custom bot connected successfully"}), 201


# ── Get a custom bot ───────────────────────────────────────────────────────────

@custom_bots_bp.route("/<int:bot_id>", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def get_custom_bot(bot_id):
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    bot = CustomBot.query.filter_by(id=bot_id, owner_user_id=user.id).first()
    if not bot:
        return jsonify({"error": "Bot not found"}), 404

    data = bot.to_dict()
    data["linked_groups"] = [g.to_dict() for g in bot.linked_groups]
    return jsonify({"bot": data})


# ── Owner-facing live ping (P1.1) ─────────────────────────────────────────────

@custom_bots_bp.route("/<int:bot_id>/ping", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=20)
def ping_custom_bot(bot_id):
    """Let an owner test their own bot live against Telegram (getMe) right now."""
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    bot = CustomBot.query.filter_by(id=bot_id, owner_user_id=user.id).first()
    if not bot:
        return jsonify({"error": "Bot not found"}), 404

    try:
        token = bot.get_token()
    except Exception:
        return jsonify({"ok": False, "error": "Could not read the stored bot token."}), 200

    try:
        import requests as _req
        resp = _req.get(f"https://api.telegram.org/bot{token}/getMe", timeout=10)
        body = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
        if resp.status_code == 200 and body.get("ok"):
            username = (body.get("result") or {}).get("username") or bot.bot_username
            return jsonify({"ok": True, "username": username, "message": f"@{username} is reachable."})
        desc = body.get("description") or f"HTTP {resp.status_code}"
        return jsonify({"ok": False, "error": f"Telegram says: {desc}"}), 200
    except Exception as exc:
        return jsonify({"ok": False, "error": f"Unreachable: {exc}"[:200]}), 200


# ── Disconnect / delete a custom bot ──────────────────────────────────────────

@custom_bots_bp.route("/<int:bot_id>", methods=["DELETE"])
@jwt_required()
@rate_limit(requests_per_minute=10)
def delete_custom_bot(bot_id):
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    bot = CustomBot.query.filter_by(id=bot_id, owner_user_id=user.id).first()
    if not bot:
        return jsonify({"error": "Bot not found"}), 404

    # Stop the polling thread — find the matching Bot record by username
    try:
        from ..bot_manager import bot_manager as _bm
        bot_rec = Bot.query.filter_by(
            user_id=user.id, bot_username=bot.bot_username
        ).first()
        if bot_rec:
            _bm.stop_bot(bot_rec.id)
            # Same FK wall as DELETE /api/bots/<id> — see purge_bot_dependents.
            from ..models import purge_bot_dependents
            purge_bot_dependents(bot_rec)
            db.session.delete(bot_rec)
    except Exception as e:
        import logging as _log
        _log.getLogger(__name__).warning("Could not stop bot thread on disconnect: %s", e)

    # Unlink any groups that used this custom bot
    TelegramGroup.query.filter_by(linked_bot_id=bot_id).update({
        "linked_bot_id": None,
        "linked_via_bot_type": "official",
    })

    # Deactivate the mirrored HubBotIdentity so it disappears from Assistant Hub
    if bot.hub_bot_id:
        try:
            from ..assistant.hub_models import HubBotIdentity as _HBI
            hub_bot = _HBI.query.filter_by(id=bot.hub_bot_id, user_id=user.id).first()
            if hub_bot:
                hub_bot.is_active = False
        except Exception as _e:
            import logging as _log
            _log.getLogger(__name__).warning("delete_custom_bot: hub deactivation failed: %s", _e)

    db.session.delete(bot)
    db.session.commit()

    return jsonify({"message": "Custom bot disconnected"})


# ── Tier-expiry lifecycle: status + reactivation ──────────────────────────────

@custom_bots_bp.route("/<int:bot_id>/lifecycle-status", methods=["GET"])
@jwt_required()
@rate_limit(requests_per_minute=60)
def custom_bot_lifecycle_status(bot_id):
    """Stats + deadlines for the pause/retain/delete banner and lifecycle page."""
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    bot = CustomBot.query.filter_by(id=bot_id, owner_user_id=user.id).first()
    if not bot:
        return jsonify({"error": "Bot not found"}), 404

    from ..bot_links import resolve_connected_groups
    from ..custom_bot_lifecycle import DISCOUNT_CODE
    from .. import official_move

    groups = resolve_connected_groups(bot)
    group_count = len(groups)
    member_count = sum(g.get("member_count") or 0 for g in groups)
    code = DISCOUNT_CODE.get(bot.pause_reason) if bot.pause_reason else None

    return jsonify({
        "bot": bot.to_dict(),
        "group_count": group_count,
        "member_count": member_count,
        "discount_code": code,
        "pricing_url": f"/pricing?promo={code}" if code else None,
        "move": official_move.overview(bot),
    })


@custom_bots_bp.route("/<int:bot_id>/move-to-official", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=20)
def move_custom_bot_groups(bot_id):
    """Hand this bot's groups to the official bot. The page repeats the call when the owner
    comes back from adding the bot in Telegram, so it must be safe to run again."""
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404
    bot = CustomBot.query.filter_by(id=bot_id, owner_user_id=user.id).first()
    if not bot:
        return jsonify({"error": "Bot not found"}), 404
    from .. import official_move
    if not official_move.enabled():
        return jsonify({"error": "Moving groups is switched off right now."}), 503
    return jsonify(official_move.request_move(bot, user))


@custom_bots_bp.route("/<int:bot_id>/reactivate", methods=["POST"])
@jwt_required()
@rate_limit(requests_per_minute=10)
def reactivate_custom_bot_route(bot_id):
    """Resume a paused bot after the owner upgrades. Does not touch
    MAX_CUSTOM_BOTS — this resumes an existing row, it never creates a new one."""
    user = _current_user()
    if not user:
        return jsonify({"error": "User not found"}), 404

    bot = CustomBot.query.filter_by(id=bot_id, owner_user_id=user.id).first()
    if not bot:
        return jsonify({"error": "Bot not found"}), 404
    if bot.status != "paused":
        return jsonify({"error": "This bot is not paused."}), 400
    from ..custom_bot_access import custom_bot_allowance
    if custom_bot_allowance(user)[0] < 1:
        return jsonify({
            "error": "Upgrade to Pro or Enterprise first, then reactivate this bot.",
        }), 403

    from ..custom_bot_lifecycle import reactivate_custom_bot
    from ..official_move import groups_of, official_username
    had_moved = any(g.moved_to_official_at for g in groups_of(bot))
    ok = reactivate_custom_bot(bot, current_app._get_current_object())
    if not ok:
        return jsonify({"error": "Could not reactivate the bot. Check the token is still valid."}), 502

    message = "Bot reactivated"
    if had_moved:
        message += f". It runs your groups again, so remove @{official_username()} from them."
    return jsonify({"message": message, "bot": bot.to_dict()})
