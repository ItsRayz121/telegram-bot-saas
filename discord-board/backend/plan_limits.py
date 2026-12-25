"""Per-plan feature limits (Phase 18). One matrix, enforced at create-time in
the APIs. Safety features are never limited (see the Phase 5 decision:
monetize engagement, never paywall safety).
"""
from __future__ import annotations

import os
import time

from models import Guild

LIMITS = {
    "free": {
        "active_campaigns": 1,
        "workflows": 3,
        "mirrors": 1,
        "inbound_webhooks": 2,
        "outbound_webhooks": 2,
        "scheduled_messages": 3,
        "auto_responses": 5,
        "knowledge_docs": 5,
        # Matches Telegizer's FREE_MAX_CUSTOM_FIELDS. Pro is capped at 4 by
        # Discord's modal limit (5 components incl. the proof input), not by plan.
        "campaign_fields": 3,
        "social_alerts": 1,
        "giveaways": 1,
        "quiz_questions": 50,
        "quiz_queued": 3,         # scheduled + running quizzes at once
        "quiz_ai_batches": 3,     # AI question batches per server per UTC day
        "rewards": 3,             # rewards listed in the shop
    },
    "pro": {
        "active_campaigns": 10,
        "workflows": 25,
        "mirrors": 10,
        "inbound_webhooks": 10,
        "outbound_webhooks": 10,
        "scheduled_messages": 25,
        "auto_responses": 50,
        "knowledge_docs": 50,
        "campaign_fields": 4,
        "social_alerts": 10,
        "giveaways": 10,
        "quiz_questions": 500,
        "quiz_queued": 20,
        "quiz_ai_batches": 20,
        "rewards": 50,
    },
}

# White-label custom bots are the top-tier feature: the connecting user must
# manage at least one Pro guild.
CUSTOM_BOTS_REQUIRE_PRO = True


def account_plan_enabled() -> bool:
    """Kill switch: GUILDIZER_ACCOUNT_PLAN_ENABLED=0 -> campaigns and continuous raids
    look only at the server's own Pro again, not at the owner's Telegizer plan."""
    return os.environ.get("GUILDIZER_ACCOUNT_PLAN_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")


def plan_of(db, guild_id: int) -> str:
    """"pro" or "free", for limits."""
    return "free" if plan_name(db, db.get(Guild, guild_id)) == "free" else "pro"


def plan_name(db, guild) -> str:
    """The plan to show for this server: free | pro | business | enterprise. A paid
    Telegizer plan covers Guildizer too, and keeps its own name."""
    if guild is None:
        return "free"
    # Unified subscription, from the login on this request (no-op in the bot).
    from admin import _PAID_TELEGIZER_TIERS, telegizer_token_tier
    tier = telegizer_token_tier()
    if tier in _PAID_TELEGIZER_TIERS:
        return tier
    if guild.is_pro:
        return "pro"
    # Account-level: Pro on any of the owner's servers unlocks them all.
    import billing
    return "pro" if billing.account_is_pro(db, guild.owner_id) else "free"


_OWNER_TTL = 3600.0
_owner_cache: dict[int, tuple[float, bool]] = {}


def _owner_pays(db, owner_id) -> bool:
    """Does this server's owner have a paid Telegizer plan? For the bot, which has no
    login to read it from: asked server to server and kept for an hour. When Telegizer
    can't be reached, the plan last seen on the dashboard counts (unified_pro_until)."""
    if not owner_id:
        return False
    now = time.monotonic()
    hit = _owner_cache.get(int(owner_id))
    if hit and hit[0] > now:
        return hit[1]
    from datetime import datetime

    import account_link
    import dm_support
    from admin import _PAID_TELEGIZER_TIERS
    from models import User
    tg_id = account_link.linked_for_discord(db, owner_id)
    acct = dm_support.fetch_account(tg_id) if tg_id is not None else None
    if acct:
        pays, ttl = (acct.get("plan") or "free").lower() in _PAID_TELEGIZER_TIERS, _OWNER_TTL
    else:
        user = db.get(User, owner_id)
        until = getattr(user, "unified_pro_until", None)
        pays, ttl = bool(until and until > datetime.utcnow()), 300.0
    if len(_owner_cache) > 20_000:
        _owner_cache.clear()
    _owner_cache[int(owner_id)] = (now + ttl, pays)
    return pays


def guild_pro(db, guild) -> bool:
    """Is this server on a paid plan, by any route: its own Pro, the owner's Pro on
    another server, or the owner's paid Telegizer plan. Works in the API and in the bot."""
    if guild is None:
        return False
    if guild.is_pro:
        return True
    if not account_plan_enabled():
        return False
    return plan_name(db, guild) != "free" or _owner_pays(db, guild.owner_id)


def shown_plan(db, guild) -> str:
    """plan_name, but never "free" on a server guild_pro treats as paid (e.g. a team
    manager looking at a server whose owner pays)."""
    name = plan_name(db, guild)
    return "pro" if name == "free" and guild_pro(db, guild) else name


def limit(db, guild_id: int, key: str) -> int:
    plan = plan_of(db, guild_id)
    return LIMITS.get(plan, LIMITS["free"]).get(key, 0)


def limit_response(key: str, value: int):
    from flask import jsonify
    # 402 everywhere a plan limit blocks an action (campaigns set the precedent).
    return jsonify(error="plan_limit_reached", limit_key=key, limit=value,
                   message="Upgrade to Pro for more."), 402
