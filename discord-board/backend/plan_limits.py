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
    """Kill switch: GUILDIZER_ACCOUNT_PLAN_ENABLED=0 -> campaigns, continuous raids and the
    bot's own jobs look only at Pro bought here, not at the owner's Telegizer plan."""
    return os.environ.get("GUILDIZER_ACCOUNT_PLAN_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")


def bot_owner_plan_enabled() -> bool:
    """Kill switch: GUILDIZER_BOT_OWNER_PLAN_ENABLED=0 -> the plan of the person whose custom
    bot runs a server stops covering that server; only the server owner's plan counts again."""
    return os.environ.get("GUILDIZER_BOT_OWNER_PLAN_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")


_RANK = {"free": 0, "pro": 1, "business": 2, "enterprise": 3}


def _best(tiers) -> str:
    return max(tiers, key=lambda t: _RANK.get(t, 0), default="free")


def _payers(db, guild) -> list[int]:
    """Whose plan covers this server: its Discord owner, and the owner of the custom bot
    that runs it. Someone who only manages the server is not on the list."""
    out = [int(guild.owner_id)] if guild.owner_id else []
    if getattr(guild, "custom_bot_id", None) is not None and bot_owner_plan_enabled():
        from models import CustomBot
        bot = db.get(CustomBot, guild.custom_bot_id)
        if bot is not None and int(bot.owner_user_id) not in out:
            out.append(int(bot.owner_user_id))
    return out


def plan_of(db, guild_id: int) -> str:
    """"pro" or "free", for the limits below. On the dashboard a paid visitor's own plan
    counts too (they may manage a server someone else owns)."""
    from admin import telegizer_token_is_pro
    guild = db.get(Guild, guild_id)
    if guild is None:
        return "free"
    import billing
    if telegizer_token_is_pro() or guild.is_pro or billing.account_is_pro(db, guild.owner_id):
        return "pro"
    return "pro" if guild_pro(db, guild) else "free"


_OWNER_TTL = 3600.0
_owner_cache: dict[int, tuple[float, str]] = {}


def _owner_tier(db, owner_id) -> str:
    """The owner's Telegizer plan: free | pro | business | enterprise. Asked server to
    server and kept for an hour, so it also works in the bot, where nobody is signed in.
    When Telegizer can't be reached, a paid plan last seen on the dashboard counts as
    "pro" (unified_pro_until)."""
    if not owner_id:
        return "free"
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
        tier, ttl = (acct.get("plan") or "free").lower(), _OWNER_TTL
        if tier not in _PAID_TELEGIZER_TIERS:
            tier = "free"
    else:
        user = db.get(User, owner_id)
        until = getattr(user, "unified_pro_until", None)
        tier, ttl = "pro" if until and until > datetime.utcnow() else "free", 300.0
    if len(_owner_cache) > 20_000:
        _owner_cache.clear()
    _owner_cache[int(owner_id)] = (now + ttl, tier)
    return tier


def _own_login_tier(payer_id) -> str | None:
    """The plan from the login on this request, only when `payer_id` is the one signed in.
    Anyone else's plan says nothing about this server: the bot goes by its payers."""
    from flask import g, has_request_context
    if not has_request_context() or str(getattr(g, "user_id", None)) != str(payer_id):
        return None
    from admin import _PAID_TELEGIZER_TIERS, telegizer_token_tier
    tier = telegizer_token_tier()
    return tier if tier in _PAID_TELEGIZER_TIERS else None


def shown_plan(db, guild) -> str:
    """The plan this server is on, by name: free | pro | business | enterprise. The best paid
    Telegizer plan of its payers (_payers) keeps its own name; otherwise Pro bought here, on
    this server or on another one of a payer. The same answer in the API and in the bot."""
    if guild is None:
        return "free"
    if account_plan_enabled():
        payers = _payers(db, guild)
        tier = _best([_own_login_tier(p) or _owner_tier(db, p) for p in payers])
        if tier != "free":
            return tier
        import billing
        if any(billing.account_is_pro(db, p) for p in payers):
            return "pro"
    return "pro" if guild.is_pro else "free"


def guild_pro(db, guild) -> bool:
    """Is this server on a paid plan, by any of those routes."""
    return guild is not None and (guild.is_pro or shown_plan(db, guild) != "free")


ADMIN_LOOKUPS = 20


def shown_plans(db, guilds) -> dict:
    """guild id -> plan name, for the admin lists. At most ADMIN_LOOKUPS owners are asked
    about by name; past that a paid plan reads "pro"."""
    from datetime import datetime

    from models import CustomBot, User
    bot_ids = {gd.custom_bot_id for gd in guilds if gd.custom_bot_id is not None}
    bot_owner = dict(db.query(CustomBot.id, CustomBot.owner_user_id).filter(
        CustomBot.id.in_(bot_ids))) if bot_ids and account_plan_enabled() and bot_owner_plan_enabled() else {}
    payers = {gd.id: [p for p in (gd.owner_id, bot_owner.get(gd.custom_bot_id)) if p] for gd in guilds}
    owners = {p for ps in payers.values() for p in ps}
    if not owners:
        return {gd.id: "pro" if gd.is_pro else "free" for gd in guilds}
    now = datetime.utcnow()
    pro = {o for (o,) in db.query(Guild.owner_id).filter(
        Guild.owner_id.in_(owners), Guild.plan == "pro",
        Guild.plan_expires_at.is_(None) | (Guild.plan_expires_at > now)).distinct()}
    tiers = {}
    if account_plan_enabled():
        paid = [u for (u,) in db.query(User.id).filter(
            User.id.in_(owners), User.unified_pro_until > now).order_by(User.id)]
        for n, uid in enumerate(paid):
            tiers[uid] = _owner_tier(db, uid) if n < ADMIN_LOOKUPS else "pro"
    out = {}
    for gd in guilds:
        tier = _best([tiers.get(p, "free") for p in payers[gd.id]])
        out[gd.id] = tier if tier != "free" else "pro" if gd.is_pro or pro & set(payers[gd.id]) else "free"
    return out


def limit(db, guild_id: int, key: str) -> int:
    plan = plan_of(db, guild_id)
    return LIMITS.get(plan, LIMITS["free"]).get(key, 0)


def limit_response(key: str, value: int):
    from flask import jsonify
    # 402 everywhere a plan limit blocks an action (campaigns set the precedent).
    return jsonify(error="plan_limit_reached", limit_key=key, limit=value,
                   message="Upgrade to Pro for more."), 402
