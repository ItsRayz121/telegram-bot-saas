"""Per-server AI settings: an optional own OpenAI key and the model to use.

GET    /api/guilds/<id>/ai-settings      -> {has_own_key, key_last4, model, models, byok_enabled, platform_configured}
PUT    /api/guilds/<id>/ai-settings      {api_key?, model?}
DELETE /api/guilds/<id>/ai-settings/key  -> remove the own key (back to the platform key)

The key is stored encrypted (crypto.py) and never sent back; only its last 4
characters are shown. Kill switch: GUILDIZER_BYOK_ENABLED=0 makes every server use
the platform key again (stored keys are kept, just ignored).
"""
from __future__ import annotations

from flask import Blueprint, g, jsonify, request

import access
import ai
from auth import login_required
from crypto import decrypt_token, encrypt_token
from models import Guild

ai_settings_bp = Blueprint("ai_settings", __name__)


def _view(guild: Guild) -> dict:
    key = decrypt_token(guild.ai_key_encrypted) if guild.ai_key_encrypted else None
    return {
        "has_own_key": bool(key),
        "key_last4": key[-4:] if key else None,
        "model": guild.ai_model if guild.ai_model in ai.ALLOWED_MODELS else ai.DEFAULT_GUILD_MODEL,
        "models": list(ai.ALLOWED_MODELS),
        "byok_enabled": ai.byok_enabled(),
        "platform_configured": ai.is_configured(),
    }


@ai_settings_bp.get("/api/guilds/<int:guild_id>/ai-settings")
@login_required
def get_ai_settings(guild_id: int):
    ok, err = access.manage_or_403(g.db, g.user_id, guild_id)
    if not ok:
        return err
    return jsonify(_view(g.db.get(Guild, guild_id)))


@ai_settings_bp.put("/api/guilds/<int:guild_id>/ai-settings")
@login_required
def put_ai_settings(guild_id: int):
    ok, err = access.manage_or_403(g.db, g.user_id, guild_id)
    if not ok:
        return err
    guild = g.db.get(Guild, guild_id)
    body = request.get_json(silent=True) or {}
    if "model" in body:
        model = str(body.get("model") or "").strip()
        if model not in ai.ALLOWED_MODELS:
            return jsonify(error="bad_model", models=list(ai.ALLOWED_MODELS)), 400
        guild.ai_model = model
    if "api_key" in body:
        key = str(body.get("api_key") or "").strip()
        if not key.startswith("sk-") or len(key) < 20 or len(key) > 300 or any(ch.isspace() for ch in key):
            return jsonify(error="bad_key"), 400
        guild.ai_key_encrypted = encrypt_token(key)
    g.db.commit()
    ai.forget_guild(guild_id)
    return jsonify(_view(guild))


@ai_settings_bp.delete("/api/guilds/<int:guild_id>/ai-settings/key")
@login_required
def delete_ai_key(guild_id: int):
    ok, err = access.manage_or_403(g.db, g.user_id, guild_id)
    if not ok:
        return err
    guild = g.db.get(Guild, guild_id)
    guild.ai_key_encrypted = None
    g.db.commit()
    ai.forget_guild(guild_id)
    return jsonify(_view(guild))
