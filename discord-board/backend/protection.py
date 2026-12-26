"""Moderation/protection persistence helpers (no Flask, no discord.py).

Owns ModerationSettings self-heal, a plain-dict snapshot the bot consumes, and
ProtectionEvent logging. Mirrors the settings.py pattern so new moderation keys
self-heal on startup without a migration.
"""
from __future__ import annotations

from datetime import datetime

from models import Guild, ModerationSettings, ProtectionEvent

_COLUMN_DEFAULTS = {
    "cf_enabled": False,
    "cf_action": "delete",
    "cf_nsfw": True,
    "cf_invites": True,
    "cf_links": False,
    "cf_custom_words": list,
    "rg_enabled": False,
    "rg_window_seconds": 60,
    "rg_trigger_violators": 5,
    "rg_duplicate_threshold": 5,
    "rg_lockdown_minutes": 10,
    "rg_lockdown_action": "timeout",
    "rg_notify": True,
    "jg_min_account_age_days": 0,
    "extra": dict,
}


# Phase 10 automod matrix + warning ladder + auto-clean. Stored in the `extra`
# JSON column (deep-merged per section, so new keys self-heal without ALTERs).
EXTRA_DEFAULTS = {
    "automod": {
        "external_links": {"enabled": False, "whitelist": [], "action": "delete"},
        "excessive_emojis": {"enabled": False, "max_emojis": 15, "action": "delete"},
        "caps_lock": {"enabled": False, "threshold_percent": 80, "min_length": 15, "action": "delete"},
        "language_filter": {"enabled": False, "scripts": [], "action": "delete"},
        # Phase 1 parity — per-user flood/message-rate guard (enforced by
        # flood_guard.py; distinct from raid_guard's multi-user detection).
        "flood": {"enabled": False, "max_messages": 5, "window_seconds": 10,
                  "action": "timeout", "timeout_minutes": 10},
        # Telegizer parity — smart per-user slow mode (enforced by slow_mode.py):
        # a steady minimum gap between one member's messages, with per-level
        # exemptions. Distinct from flood (bursts) and from Discord's native
        # per-channel Slowmode (rate_limit_per_user). Validated explicitly in
        # protection_api (exempt_min_level must allow 0).
        "slow_mode": {"enabled": False, "seconds_between_messages": 60,
                      "action": "delete", "timeout_minutes": 5,
                      "exempt_min_level": 0, "notify": True,
                      "exclude_channel_ids": [], "exclude_role_ids": [],
                      "exclude_log_channels": True},
        # Phase 1 parity — mixed-script (Cyrillic/Greek) look-alike spoofing.
        "homoglyphs": {"enabled": False, "action": "delete"},
        "media": {"block_attachments": False, "block_stickers": False,
                  "block_voice": False, "block_photos": False,
                  "block_videos": False, "block_gifs": False, "action": "delete"},
        # Phase 18 — Extended content rules (each its own {enabled, action} so the
        # data-driven PUT validator + 2-level merge accept them automatically).
        "email_detection": {"enabled": False, "action": "delete"},
        "contact_sharing": {"enabled": False, "action": "delete"},   # phone numbers
        "spoiler_content": {"enabled": False, "action": "delete"},
        "bot_mentions": {"enabled": False, "action": "delete"},
        # Phase 16/18 — Smart Moderation. Layer 2 = rule-based pattern detection
        # (promotional_detection / hidden_url_detection); Layer 3 = AI relevance
        # (ai_enabled, default True so guilds that already turned smart_mod on keep
        # their AI behaviour). Graceful no-ops without ANTHROPIC_API_KEY.
        "smart_mod": {"enabled": False, "group_topic": "", "trusted_user_ids": [],
                      "ai_rate_limit_seconds": 30, "action": "delete",
                      "promotional_detection": False, "hidden_url_detection": False,
                      "allow_referral_codes": False, "ai_enabled": True,
                      "ai_mode": "enforce"},
        "image_ai": {"enabled": False, "action": "delete",
                     "rate_limit_seconds": 30},
        # Phase 4 native: mirror cf_custom_words into a Discord AutoMod rule so
        # the words stay blocked when the bot is down. Bot-owned state keys
        # (dirty, rule_id, last_synced_at, last_error) live in the stored
        # section but are intentionally NOT defaults — the dashboard PUT only
        # accepts keys listed here.
        "native_sync": {"enabled": False, "block_invites": False,
                        "alert_channel_id": None},
    },
    "warnings": {"max_warnings": 3, "action": "timeout", "timeout_minutes": 30,
                 "window_hours": 0},
    "auto_clean": {"join_messages": False,
                   # Phase 2 parity — broader system-message cleanup.
                   "boost_messages": False, "pin_notifications": False,
                   "warn_messages_seconds": 0, "action_messages_seconds": 0},
    "escalation": {"enabled": False, "keywords": [], "alert_channel_id": None,
                   "types": [], "learn_from_replies": False},
    # Phase 11 — join captcha (quarantine-role pattern) + foreign-bot policy
    "verification": {
        "enabled": False, "method": "button",        # button | math | word
        "timeout_seconds": 300, "max_attempts": 3,
        "on_timeout": "kick",                         # kick | keep
        "verify_on": "join",                          # join | first_message
        "auto_delete_on_timeout": True,               # delete the challenge on timeout
        "role_id": None, "channel_id": None,          # filled by the bot at setup
    },
    "bot_policy": {
        "enabled": False, "policy": "kick_untrusted",  # kick_untrusted | alert_only
        "trusted_bot_ids": [], "alert_channel_id": None,
    },
    # Dashboard-parity sections (UI + persistence first; bot enforcement rolls
    # out per section — keys self-heal like every other extra section).
    "emoji_reactions": {
        "enabled": False, "admin_thumbs_up": False,
        "sentiment_reactions": False, "cooldown_minutes": 10,
    },
    # Phase 3 parity — human-like social replies to appreciation (social_replies.py).
    # mode: minimal | professional | friendly | community_manager
    "social_replies": {
        "enabled": False, "react_to_appreciation": True,
        "reply_to_appreciation": True, "cooldown_minutes": 5, "mode": "friendly",
    },
    # delete_unauthorized: scrub text-style command misuse. per_command: who may
    # run each moderation command — "admins_only" (default) keeps the native
    # permission gate; "everyone" opens it to all members (parity with Telegizer).
    "command_permissions": {
        "delete_unauthorized": False,
        "per_command": {
            "warn": "admins_only", "ban": "admins_only",
            "mute": "admins_only", "kick": "admins_only",
        },
    },
    # Escalating punishment ladder: steps = [{"at", "action", "minutes", "window_hours"}]
    "warn_ladder": {"enabled": False, "steps": [], "require_approval": []},
    # AI knowledge-base auto-reply behaviour (consumed by knowledge.py /ask layer)
    # Anti-nuke guard: per-executor sliding windows over destructive admin
    # actions (audit-log attributed). 0 disables a single threshold.
    "anti_nuke": {
        "enabled": False, "window_seconds": 300,
        "max_bans": 5, "max_kicks": 5,
        "max_channel_deletes": 3, "max_role_deletes": 3,
        # Added later, so 0 (off) unless the owner sets them: a server that already
        # uses the guard must not start stripping admins for something new.
        "max_webhook_creates": 0, "max_channel_creates": 0,
        "max_role_creates": 0, "max_admin_grants": 0,
        "action": "strip_roles",   # strip_roles | ban | alert_only
        "whitelist_user_ids": [], "alert_channel_id": None,
    },
    # Shared ban list across the owner's servers (shared_bans.py). Not exported: it
    # reaches into other servers, so only the owner can switch it on.
    "shared_bans": {"enabled": False},
    "kb_replies": {
        "enabled": False, "mention_only": True, "low_confidence_fallback": False,
        "min_words": 3, "reply_length": "medium",   # short | medium | long
        "emoji_usage": "some",                       # none | some | lots
        "formality": "casual",                       # casual | neutral | formal
        # professional_support | friendly | expert | concise | community_manager
        "personality": "professional_support",
        "custom_instructions": "",                   # free-text rules appended to the prompt
    },
    # Image Understanding (Multimodal AI) — distinct from automod.image_ai (NSFW
    # removal). When @mentioned with an image (+caption), the bot analyzes the
    # screenshot/error/chart and replies; low-confidence results escalate via the
    # existing "ai_image" escalation type. Smart gating keeps the API cost low.
    "image_understanding": {
        "enabled": False,
        "mention_only": True,
        "require_caption": True,
        "escalate_low_confidence": True,
        "cost_mode": "balanced",          # aggressive_savings | balanced | quality
        "confidence_threshold": 0.65,
        "max_image_size_mb": 5,
    },
    "reports": {"enabled": True, "alert_channel_id": None,
                # XP when an admin marks a report good (report_review.py); 0 = off.
                "reward_xp": 20, "penalty_xp": 50},
    # Written by raid_review.py only: what false alarms taught the raid guard.
    "raid_learning": {"extra": 0, "lifted_at": None},
    # Phase 1 parity — mod-action log channel. When enabled + a channel is set,
    # every moderation action (automod removals + manual mod commands) is
    # mirrored there as an embed (mod_log.py).
    "mod_log": {"enabled": False, "channel_id": None},
    # Deleted / edited messages, posted to a staff channel (message_log.py).
    "message_log": {"enabled": False, "channel_id": None, "log_deletes": True,
                    "log_edits": True, "ignore_channel_ids": []},
    # Ban appeals (appeals.py). wait_days: how long after a decline before trying again.
    "appeals": {"enabled": False, "dm_on_ban": True, "question": "", "wait_days": 30},
    # Phase 2 parity — consolidated critical-alerts channel. One place an admin
    # gets the high-signal safety events, instead of wiring each feature's own
    # channel. Additive: per-feature alert channels still work (admin_alerts.py).
    "admin_alerts": {"enabled": False, "channel_id": None,
                     "on_ban": True, "on_raid": True,
                     "on_nuke": True, "on_report": False, "on_appeal": True},
}


def update_extra_section(db, guild_id: int, section: str, patch: dict) -> None:
    """Bot-side helper: persist keys into one extra section (e.g. the verification
    role/channel ids created at setup, or a newly trusted bot id)."""
    row = db.get(ModerationSettings, guild_id)
    if row is None:
        return
    extra = dict(row.extra or {})
    sect = dict(extra.get(section) or {})
    sect.update(patch)
    extra[section] = sect
    row.extra = extra


def _merged_extra(row: ModerationSettings) -> dict:
    """extra deep-merged over EXTRA_DEFAULTS (two levels: section -> sub-section)."""
    stored = row.extra or {}
    out = {}
    for section, sect_default in EXTRA_DEFAULTS.items():
        sect_stored = stored.get(section) or {}
        merged = {}
        for key, val in sect_default.items():
            if isinstance(val, dict):
                merged[key] = {**val, **(sect_stored.get(key) or {})}
            else:
                merged[key] = sect_stored.get(key, val)
        out[section] = merged
    return out


def get_or_create(db, guild_id: int) -> ModerationSettings:
    row = db.get(ModerationSettings, guild_id)
    if row is None:
        row = ModerationSettings(guild_id=guild_id, cf_custom_words=[], extra={})
        db.add(row)
    else:
        _backfill(row)
    return row


def _backfill(row: ModerationSettings) -> None:
    for attr, default in _COLUMN_DEFAULTS.items():
        if getattr(row, attr, None) is None:
            setattr(row, attr, default() if callable(default) else default)


def self_heal(db, guild_ids: list[int]) -> int:
    created = 0
    for gid in guild_ids:
        if db.get(Guild, gid) is None:
            continue
        if db.get(ModerationSettings, gid) is None:
            get_or_create(db, gid)
            created += 1
        else:
            _backfill(db.get(ModerationSettings, gid))
    return created


def load_snapshot(db, guild_id: int) -> dict | None:
    """Plain-dict moderation config for the bot's event handlers."""
    row = db.get(ModerationSettings, guild_id)
    if row is None:
        return None
    return {
        "cf_enabled": bool(row.cf_enabled),
        "cf_action": row.cf_action or "delete",
        "cf_nsfw": bool(row.cf_nsfw),
        "cf_invites": bool(row.cf_invites),
        "cf_links": bool(row.cf_links),
        "cf_custom_words": list(row.cf_custom_words or []),
        "rg_enabled": bool(row.rg_enabled),
        "rg_window_seconds": row.rg_window_seconds or 60,
        "rg_trigger_violators": row.rg_trigger_violators or 5,
        "rg_duplicate_threshold": row.rg_duplicate_threshold or 5,
        "rg_lockdown_minutes": row.rg_lockdown_minutes or 10,
        "rg_lockdown_action": row.rg_lockdown_action or "timeout",
        "rg_notify": bool(row.rg_notify),
        "rg_notify_channel_id": row.rg_notify_channel_id,
        "manual_lockdown_until": row.manual_lockdown_until,
        "jg_min_account_age_days": row.jg_min_account_age_days or 0,
        **_merged_extra(row),
    }


def log_event(db, guild_id: int, category: str, action: str, *,
              user_id=None, username=None, channel_id=None, detail=None, meta=None) -> None:
    db.add(ProtectionEvent(
        guild_id=guild_id,
        category=category,
        action=action,
        user_id=user_id,
        username=(username or "")[:120] or None,
        channel_id=channel_id,
        detail=(detail or "")[:255] or None,
        meta=meta,
        created_at=datetime.utcnow(),
    ))
