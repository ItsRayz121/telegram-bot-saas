"""How many custom (bring-your-own-token) bots an account may have.

Every signup gets a 14-day Pro trial. Each custom bot costs us its own poller, so:
  * a paid Pro / Enterprise plan has the plan's limit (Config.MAX_CUSTOM_BOTS);
  * the signup trial includes ONE bot, once. Deleting it does not free the slot for a different
    bot, and a bot that was tried once cannot be tried again from a new account;
  * an admin can grant a custom-bot trial (User.custom_bot_trial_ends_at), also 1 bot.

``decide`` is the only answer to "may this account connect a bot?". Every way in (website,
dashboard, Echo, the Telegram bot) goes through custom_bot_connect.connect, which calls it.

Switches: CUSTOM_BOT_TRIAL_GATE_ENABLED=1 (the default; production sets 0) takes custom bots out of
the signup trial completely. CUSTOM_BOT_TRIAL_ONE_BOT=0 gives trials the full Pro limit again.
"""
import os
from datetime import datetime

from .config import Config

TRIAL_DAYS = 14
TRIAL_MAX_BOTS = 1
GRANTED_TRIAL_MAX_BOTS = 1


def _on(name) -> bool:
    return os.environ.get(name, "1").strip().lower() not in ("0", "false", "no", "off")


def gate_enabled() -> bool:
    return _on("CUSTOM_BOT_TRIAL_GATE_ENABLED")


def is_on_free_trial(user, now=None) -> bool:
    """Pro via the signup trial, i.e. nothing has been paid."""
    now = now or datetime.utcnow()
    return bool(_is_unpaid_pro(user) and user.trial_ends_at > now)


def _is_unpaid_pro(user) -> bool:
    """Also true in the hours between the trial's end and the nightly job that ends it: without
    that, an account whose trial has just run out would count as a paying one."""
    return bool(user.subscription_tier == "pro" and user.subscription_expires is None
                and user.trial_ends_at is not None)


def has_granted_trial(user, now=None) -> bool:
    now = now or datetime.utcnow()
    end = getattr(user, "custom_bot_trial_ends_at", None)
    return bool(end and end > now)


def custom_bot_allowance(user, now=None):
    """Return (max_bots, reason). reason: paid | granted_trial | trial | free_trial | free."""
    now = now or datetime.utcnow()
    tier_max = Config.MAX_CUSTOM_BOTS.get(user.subscription_tier, 0)
    on_trial = _is_unpaid_pro(user)
    if has_granted_trial(user, now) and (on_trial or tier_max == 0):
        return GRANTED_TRIAL_MAX_BOTS, "granted_trial"
    if on_trial:
        if gate_enabled():
            return 0, "free_trial"
        return (TRIAL_MAX_BOTS, "trial") if _on("CUSTOM_BOT_TRIAL_ONE_BOT") else (tier_max, "paid")
    return (tier_max, "paid") if tier_max > 0 else (0, "free")


def _bots_of(user_id):
    """(custom bots still connected, names of all of them). Removing a bot in Echo only marks it
    inactive, and that frees its slot; an admin switching a bot off does not."""
    from .assistant.hub_models import HubBotIdentity
    from .models import Bot, CustomBot
    kept, removed = {}, set()
    for cb in CustomBot.query.filter_by(owner_user_id=user_id).all():
        name = (cb.bot_username or "").lower()
        if removed_in_echo(cb, HubBotIdentity):
            removed.add(name)
        else:
            kept[name] = cb
    for b in Bot.query.filter_by(user_id=user_id).all():
        name = (b.bot_username or "").lower()
        if name not in removed:
            kept.setdefault(name, None)
    return kept


def removed_in_echo(cb, identity_model=None) -> bool:
    if cb.status != "inactive" or not cb.hub_bot_id:
        return False
    if identity_model is None:
        from .assistant.hub_models import HubBotIdentity as identity_model
    hub = identity_model.query.filter_by(id=cb.hub_bot_id).first()
    return bool(hub and not hub.is_active)


def decide(user, telegram_bot_id=None) -> dict:
    """May this account connect a NEW bot (this one, when its Telegram id is known)?"""
    from .models import CustomBotTrial
    limit, reason = custom_bot_allowance(user)
    used = len(_bots_of(user.id))
    out = {"limit": limit, "used": used, "reason": reason, "ok": True, "code": None, "message": None,
           "reconnect_only": False}

    def no(code, message):
        out.update(ok=False, code=code, message=message)
        return out

    if limit < 1:
        return no("CUSTOM_BOT_TRIAL_BLOCKED" if reason == "free_trial" else "PLAN_LIMIT", _NO_ACCESS[reason])
    if used >= limit:
        return no("TRIAL_BOT_USED", TRIAL_USED) if reason != "paid" else no(
            "PLAN_LIMIT", f"Your plan includes {limit} custom bots and all are in use. "
                          "Disconnect one or upgrade to add another.")
    if reason == "trial":
        tried = {t.telegram_bot_id for t in CustomBotTrial.query.filter_by(user_id=user.id).all()}
        if telegram_bot_id is None:
            out["reconnect_only"] = bool(tried)
        elif tried:
            if str(telegram_bot_id) not in tried:
                return no("TRIAL_BOT_USED", TRIAL_USED)
        elif CustomBotTrial.query.filter_by(telegram_bot_id=str(telegram_bot_id)).first():
            return no("BOT_ALREADY_TRIED", "This bot has already had its free trial on another account. "
                                           "Upgrade to Pro to connect it.")
    return out


def may_start(user, custom_bot) -> str | None:
    """None when this stopped bot may run again, otherwise the reason it may not."""
    from .models import CustomBot
    limit, reason = custom_bot_allowance(user)
    if limit < 1:
        return "Upgrade to Pro or Enterprise first, then start this bot."
    running = CustomBot.query.filter(CustomBot.owner_user_id == user.id, CustomBot.status == "active",
                                     CustomBot.id != (custom_bot.id if custom_bot else 0)).count()
    if running >= limit:
        return (f"Your plan runs {limit} custom bot{'s' if limit != 1 else ''} at a time. "
                "Choose which bots run on the My Bots page, or upgrade.")
    return None


TRIAL_USED = ("Your free trial includes one custom bot, and you have already used it. "
              "Upgrade to Pro to connect more.")
_NO_ACCESS = {
    "free_trial": "Custom bots aren't included in the free trial. Upgrade to Pro to connect your own "
                  "bot token, or contact support to request a custom-bot trial for your community.",
    "free": "Custom bots are available on Pro/Enterprise plans. Upgrade to connect your own bot token.",
}
