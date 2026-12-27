"""Tier-expiry lifecycle for custom bots: pause -> retain -> delete.

Custom bots require Pro/Enterprise to exist (Config.MAX_CUSTOM_BOTS['free'] == 0),
but historically nothing happened to a bot's dedicated polling thread when its
owner's subscription lapsed or trial expired -- it kept running at full cost,
indefinitely, until someone manually deleted the row.

This module runs the daily stage machine (see STAGES below) that:
  1. Warns the owner 2 and 1 days before their trial/subscription lapses.
  2. On the day it lapses, snapshots WHY (trial vs paid churn matters for both
     copy and timeline) and sends the full three-option message: move to the
     official bot for free, export settings, or reactivate at a discount.
  3. Sends grace-period reminders, then pauses the bot's poller.
  4. Only with CUSTOM_BOT_LIFECYCLE_DELETE_ENABLED=1: sends a retention reminder, then
     permanently deletes the bot. Off by default.

An owner who renews during the grace period is dropped from the lifecycle. Moving the groups to
the official bot is official_move.py.

Every stage fires at most once per bot, via an exactly-once claim
(custom_bot_lifecycle_stages, same INSERT ... ON CONFLICT idiom as
scheduled_job_runs / _JOB_CLAIM_SQL in app.py) -- safe to re-run on every daily
tick and safe across restarts/redeploys.

Kill switches (see REVERT.md):
  CUSTOM_BOT_LIFECYCLE_ENABLED  (default "1") -- master switch, no deploy needed.
  CUSTOM_BOT_LIFECYCLE_DRY_RUN  (default "1") -- ship ON. Logs every stage's
      intended action (notify / pause / delete) without sending anything or
      touching a bot, mirroring the RETENTION_DRY_RUN precedent in retention.py.
      Flip to "0" only after reviewing a day or two of logs.
"""
import asyncio
import logging
import os
from datetime import datetime, timedelta

from sqlalchemy import text

from .models import db, CustomBot, CustomBotLifecycleStage, User, Bot

logger = logging.getLogger(__name__)


def _env_flag(name, default):
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


ENABLED = _env_flag("CUSTOM_BOT_LIFECYCLE_ENABLED", True)
DRY_RUN = _env_flag("CUSTOM_BOT_LIFECYCLE_DRY_RUN", True)

# Retention stages: the "your data will be deleted" reminder and the delete itself.
RETENTION_STAGES = {"day_8", "day_10", "day_17", "day_22"}


def delete_enabled() -> bool:
    """A connected bot is never removed automatically: a lapsed bot is only
    paused and stays connected until its owner deletes it or comes back.
    Set CUSTOM_BOT_LIFECYCLE_DELETE_ENABLED=1 to bring back the retention
    reminder and the automatic delete (read live, so no restart is needed)."""
    return _env_flag("CUSTOM_BOT_LIFECYCLE_DELETE_ENABLED", False)

# Claimed once per lapse when the lifecycle is live (see _restart_from_day_0).
LIVE_MARK = "live"

# reason -> ordered (stage, days, phase, action).
# phase 'grace'  measures from grace_started_at while status == 'active'.
# phase 'paused' measures from paused_at        while status == 'paused'.
STAGES = {
    "trial_expired": [
        ("day_1", 1, "grace", "remind"),
        ("day_3", 3, "grace", "pause"),
        ("day_8", 5, "paused", "remind"),
        ("day_10", 7, "paused", "delete"),
    ],
    "subscription_expired": [
        ("day_3", 3, "grace", "remind"),
        ("day_6", 6, "grace", "remind"),
        ("day_7", 7, "grace", "pause"),
        ("day_17", 10, "paused", "remind"),
        ("day_22", 15, "paused", "delete"),
    ],
}

DISCOUNT_CODE = {"trial_expired": "TRIAL20", "subscription_expired": "COMEBACK20"}
RETENTION_DAYS = {"trial_expired": 7, "subscription_expired": 15}

_CLAIM_SQL = text(
    "INSERT INTO custom_bot_lifecycle_stages (bot_id, stage, sent_at) VALUES (:bot_id, :stage, :now) "
    "ON CONFLICT (bot_id, stage) DO NOTHING RETURNING bot_id"
)


def claim_stage(bot_id: int, stage: str) -> bool:
    """True if this call wins the claim on *stage* for *bot_id* -- i.e. it has not
    fired before. Fails CLOSED: a DB error skips the tick rather than risk a
    duplicate DM, email, pause, or delete.

    A dry run never claims: it only reports whether the stage is still open. It used to claim,
    so by the time the lifecycle went live the owners' stages were spent without a message."""
    if DRY_RUN:
        return CustomBotLifecycleStage.query.filter_by(bot_id=bot_id, stage=stage).first() is None
    try:
        with db.engine.connect() as conn:
            won = conn.execute(_CLAIM_SQL, {"bot_id": bot_id, "stage": stage, "now": datetime.utcnow()}).fetchone()
            conn.commit()
            return won is not None
    except Exception as exc:
        logger.error("[custom_bot_lifecycle] claim failed bot=%s stage=%s: %s", bot_id, stage, exc)
        return False


def start_grace_period(bot: CustomBot, reason: str) -> None:
    """Called the instant a bot owner's tier flips to free (from inside
    downgrade_expired_subscriptions / expire_trials). Must run there and not in
    the daily tick, because by the time the tick runs, User.trial_ends_at /
    subscription_expires_at are already cleared -- this is the only moment we
    can still tell a trial lapse apart from a paid churn."""
    if not ENABLED:
        return
    if not bot.pause_reason:
        bot.pause_reason = reason
        bot.grace_started_at = datetime.utcnow()
        # Commit immediately rather than waiting for the caller's end-of-loop
        # commit: if a LATER user in the same batch throws before that commit,
        # this bot's grace-period state must not be lost while the day_0 claim
        # below (a separate connection) may already have gone through.
        db.session.commit()
    # Not gated on "did we just set pause_reason above" — if a previous run set
    # pause_reason but then failed before claiming/sending day_0 (transient DB
    # error), this retries the claim on every subsequent call until it wins,
    # instead of silently never notifying the owner.
    if DRY_RUN:
        logger.info("[custom_bot_lifecycle][DRY_RUN] lapse noted bot=%s reason=%s", bot.id, bot.pause_reason)
        return
    claim_stage(bot.id, LIVE_MARK)
    if claim_stage(bot.id, "day_0"):
        user = User.query.get(bot.owner_user_id)
        if user:
            _safe_fire_stage(bot, user, bot.pause_reason, "day_0", "remind")


def start_lapse(user: User, reason: str) -> None:
    """The owner's plan has just ended, however it ended (ran out, cancelled, refunded, changed by
    an admin). Call it after the new plan is set. Does nothing while something else, such as a
    granted custom-bot trial, still covers the bots."""
    if _owner_may_run_bots(user):
        return
    for bot in CustomBot.query.filter_by(owner_user_id=user.id, status="active").all():
        start_grace_period(bot, reason)


def _clear_lapse(bot: CustomBot) -> None:
    """Back to normal, and ready to go through every stage again after a future lapse."""
    bot.pause_reason = None
    bot.grace_started_at = None
    bot.paused_at = None
    bot.retention_deadline_at = None
    CustomBotLifecycleStage.query.filter_by(bot_id=bot.id).delete()
    db.session.commit()


def _owner_may_run_bots(user: User) -> bool:
    from .custom_bot_access import custom_bot_allowance
    return custom_bot_allowance(user)[0] > 0


def _restart_from_day_0(bot: CustomBot, user: User) -> None:
    """This lapse was only ever seen by a dry run, so its owner was told nothing: start the
    grace period today, with the first message, instead of pausing without a warning."""
    CustomBotLifecycleStage.query.filter(CustomBotLifecycleStage.bot_id == bot.id,
                                         CustomBotLifecycleStage.stage != LIVE_MARK).delete()
    bot.grace_started_at = datetime.utcnow()
    db.session.commit()
    if claim_stage(bot.id, "day_0"):
        _safe_fire_stage(bot, user, bot.pause_reason, "day_0", "remind")


def run_lifecycle_tick(app) -> None:
    if not ENABLED:
        logger.info("[custom_bot_lifecycle] disabled via CUSTOM_BOT_LIFECYCLE_ENABLED=0")
        return
    with app.app_context():
        now = datetime.utcnow()
        try:
            _run_pre_expiry_warnings(now)
            _start_unrecorded_lapses()
            _run_grace_and_retention(now)
        except Exception:
            logger.error("[custom_bot_lifecycle] tick failed", exc_info=True)


def _start_unrecorded_lapses() -> None:
    """Bots still running for an owner whose plan no longer covers them, with no lapse noted (the
    plan ended before lapses were recorded). They get day 0 today, like everyone else."""
    from .models import PaymentHistory
    for bot in CustomBot.query.filter_by(status="active", pause_reason=None).all():
        user = db.session.get(User, bot.owner_user_id)
        if not user or _owner_may_run_bots(user):
            continue
        paid = PaymentHistory.query.filter_by(user_id=user.id, status="confirmed").first()
        start_grace_period(bot, "subscription_expired" if paid else "trial_expired")


def _run_pre_expiry_warnings(now: datetime) -> None:
    for offset, stage in ((2, "pre_2d"), (1, "pre_1d")):
        target_date = (now + timedelta(days=offset)).date()

        paid_users = User.query.filter(
            User.subscription_tier.in_(["pro", "enterprise"]),
            User.subscription_expires.isnot(None),
            db.func.date(User.subscription_expires) == target_date,
        ).all()
        for user in paid_users:
            for bot in CustomBot.query.filter_by(
                owner_user_id=user.id, status="active", pause_reason=None
            ).all():
                if claim_stage(bot.id, stage):
                    _safe_fire_stage(bot, user, "subscription_expired", stage, "remind")

        trial_users = User.query.filter(
            User.subscription_tier == "pro",
            User.trial_ends_at.isnot(None),
            User.subscription_expires.is_(None),
            db.func.date(User.trial_ends_at) == target_date,
        ).all()
        for user in trial_users:
            for bot in CustomBot.query.filter_by(
                owner_user_id=user.id, status="active", pause_reason=None
            ).all():
                if claim_stage(bot.id, stage):
                    _safe_fire_stage(bot, user, "trial_expired", stage, "remind")


def _days_since(start: datetime, now: datetime) -> int:
    """Whole days, give or take an hour: the nightly job does not start at the same second every
    night, and a run 17 seconds "early" once pushed every reminder to the next day."""
    return (now - start + timedelta(hours=1)).days


def _run_grace_and_retention(now: datetime) -> None:
    bots = CustomBot.query.filter(
        CustomBot.pause_reason.isnot(None),
        CustomBot.status.in_(["active", "paused"]),
    ).all()
    for bot in bots:
        reason = bot.pause_reason
        user = User.query.get(bot.owner_user_id)
        if not user or reason not in STAGES:
            continue
        if bot.status == "active":
            if _owner_may_run_bots(user):
                # They renewed during the grace period. A paused bot is resumed by the owner's
                # Reactivate button; one that is still running must simply not be paused.
                if DRY_RUN:
                    logger.info("[custom_bot_lifecycle][DRY_RUN] owner renewed, would clear bot=%s", bot.id)
                else:
                    _clear_lapse(bot)
                continue
            if not DRY_RUN and claim_stage(bot.id, LIVE_MARK):
                _restart_from_day_0(bot, user)
                continue
        for stage, days, phase, action in STAGES.get(reason, []):
            if stage in RETENTION_STAGES and not delete_enabled():
                continue          # paused only: no deletion warning, no delete
            if phase == "grace":
                if bot.status != "active" or not bot.grace_started_at:
                    continue
                if _days_since(bot.grace_started_at, now) < days:
                    continue
            else:
                if bot.status != "paused" or not bot.paused_at:
                    continue
                if _days_since(bot.paused_at, now) < days:
                    continue
            if not claim_stage(bot.id, stage):
                continue
            _safe_fire_stage(bot, user, reason, stage, action, now)
            break                 # one step a day, so a reminder is never followed by the pause at once
        db.session.commit()


# ── Actions ──────────────────────────────────────────────────────────────────

def _find_twin_bot(bot: CustomBot):
    """The polling record BotManager actually keys off (see routes/custom_bots.py
    delete_custom_bot for the same lookup)."""
    return Bot.query.filter_by(user_id=bot.owner_user_id, bot_username=bot.bot_username).first()


def pause_custom_bot(bot: CustomBot) -> None:
    from .bot_manager import bot_manager

    twin = _find_twin_bot(bot)
    if twin:
        try:
            bot_manager.stop_bot(twin.id)
        except Exception as exc:
            logger.warning("[custom_bot_lifecycle] stop_bot failed bot=%s: %s", bot.id, exc)
        twin.is_active = False
    else:
        # No matching Bot (polling) record — nothing was actually stopped. Mark
        # status='paused' below anyway so the ledger stays in sync, but log loudly:
        # without this, the dashboard shows "Paused" while the poller (if it
        # exists at all under a mismatched username) keeps running at full cost.
        logger.error(
            "[custom_bot_lifecycle] no twin Bot row found for bot=%s (@%s) -- marking paused in the "
            "ledger, but could NOT confirm the poller was actually stopped. Check manually.",
            bot.id, bot.bot_username,
        )

    bot.status = "paused"
    bot.paused_at = datetime.utcnow()
    bot.retention_deadline_at = (bot.paused_at + timedelta(days=RETENTION_DAYS.get(bot.pause_reason, 15))
                                 if delete_enabled() and bot.pause_reason in STAGES else None)
    db.session.commit()


def reactivate_custom_bot(bot: CustomBot, app) -> bool:
    """Resume a paused bot after the owner upgrades. Does NOT go through
    add_custom_bot's MAX_CUSTOM_BOTS check -- this resumes an existing row, it
    does not create a new one."""
    from .bot_manager import bot_manager

    twin = _find_twin_bot(bot)
    if not twin:
        return False
    try:
        twin.is_active = True
        started = bot_manager.start_bot(twin.id, twin.get_token(), app)
    except Exception as exc:
        logger.error("[custom_bot_lifecycle] reactivate failed bot=%s: %s", bot.id, exc)
        return False
    if not started:
        return False

    bot.status = "active"
    _clear_lapse(bot)
    try:
        from .official_move import move_back
        move_back(bot)
    except Exception:
        db.session.rollback()
        logger.error("[custom_bot_lifecycle] groups not moved back bot=%s", bot.id, exc_info=True)
    return True


def delete_custom_bot(bot: CustomBot) -> None:
    """Permanently remove a bot whose retention window has run out. Mirrors
    routes/custom_bots.py delete_custom_bot's cleanup so both paths leave the
    same state behind."""
    from .models import purge_bot_dependents, TelegramGroup
    from .bot_manager import bot_manager

    bot_id = bot.id
    twin = _find_twin_bot(bot)
    if twin:
        try:
            bot_manager.stop_bot(twin.id)
        except Exception:
            pass
        try:
            purge_bot_dependents(twin)
            db.session.delete(twin)
        except Exception as exc:
            logger.warning("[custom_bot_lifecycle] purge twin failed bot=%s: %s", bot_id, exc)

    TelegramGroup.query.filter_by(linked_bot_id=bot_id).update({
        "linked_bot_id": None,
        "linked_via_bot_type": "official",
    })

    if bot.hub_bot_id:
        try:
            from .assistant.hub_models import HubBotIdentity as _HBI
            hub_bot = _HBI.query.filter_by(id=bot.hub_bot_id, user_id=bot.owner_user_id).first()
            if hub_bot:
                hub_bot.is_active = False
        except Exception:
            pass

    db.session.delete(bot)
    db.session.commit()
    logger.info("[custom_bot_lifecycle] deleted bot=%s (retention window elapsed)", bot_id)


# ── Messaging ────────────────────────────────────────────────────────────────

def _bot_stats(bot: CustomBot):
    try:
        from .bot_links import resolve_connected_groups
        groups = resolve_connected_groups(bot)
        return len(groups), sum(g.get("member_count") or 0 for g in groups)
    except Exception:
        return 0, 0


def _frontend_url() -> str:
    try:
        from flask import current_app
        return current_app.config.get("FRONTEND_URL", "https://telegizer.com")
    except Exception:
        return "https://telegizer.com"


def _safe_fire_stage(bot: CustomBot, user: User, reason: str, stage: str, action: str, now=None) -> None:
    """A stage's claim is already committed by the time this runs — if anything
    below throws, the stage stays marked as fired and will never retry. Isolating
    the failure here (instead of letting it propagate) at least keeps ONE bot's
    problem from aborting the whole tick and blocking every other bot still due
    that day. See REVERT.md for the residual risk this doesn't fully close."""
    try:
        _fire_stage(bot, user, reason, stage, action, now)
    except Exception:
        logger.error(
            "[custom_bot_lifecycle] stage processing failed bot=%s stage=%s action=%s "
            "-- claim already committed, this will NOT retry automatically",
            bot.id, stage, action, exc_info=True,
        )


def _fire_stage(bot: CustomBot, user: User, reason: str, stage: str, action: str, now=None) -> None:
    group_count, member_count = _bot_stats(bot)
    copy = _copy_for(reason, stage, bot, group_count, member_count, now)

    if DRY_RUN:
        logger.info(
            "[custom_bot_lifecycle][DRY_RUN] bot=%s user=%s reason=%s stage=%s action=%s dm=%r",
            bot.id, user.id, reason, stage, action, copy["dm"][:120],
        )
    else:
        if action != "delete":
            # No DM on the final deletion stage by design: the message says
            # "email/dashboard only" and we don't want the owner's last contact
            # with their own bot to be a DM that arrives seconds before it's gone.
            _send_dm(bot, user, copy)
        _send_email(user, copy)
        _send_inapp(user, copy, stage)
        if reason == "trial_expired" and user.custom_bot_reminded_at is None:
            user.custom_bot_reminded_at = datetime.utcnow()
            db.session.commit()

    if action == "pause":
        if DRY_RUN:
            logger.info("[custom_bot_lifecycle][DRY_RUN] would pause bot=%s", bot.id)
        else:
            try:
                pause_custom_bot(bot)
            except Exception:
                logger.error(
                    "[custom_bot_lifecycle] PAUSE FAILED bot=%s -- notification was sent but the "
                    "poller may still be running at full cost; check manually", bot.id, exc_info=True,
                )
    elif action == "delete":
        if not delete_enabled():      # belt and braces: never delete while the switch is off
            logger.info("[custom_bot_lifecycle] delete disabled, keeping bot=%s", bot.id)
        elif DRY_RUN:
            logger.info("[custom_bot_lifecycle][DRY_RUN] would delete bot=%s", bot.id)
        else:
            try:
                delete_custom_bot(bot)
            except Exception:
                logger.error(
                    "[custom_bot_lifecycle] DELETE FAILED bot=%s -- notification was sent but the "
                    "bot row may still exist; check manually", bot.id, exc_info=True,
                )


def _send_dm(bot: CustomBot, user: User, copy: dict) -> None:
    tg_id = getattr(user, "telegram_user_id", None)
    if not tg_id:
        return
    try:
        token = bot.get_token()
    except Exception as exc:
        logger.info("[custom_bot_lifecycle] could not decrypt token bot=%s: %s", bot.id, exc)
        return

    async def _send():
        import telegram
        b = telegram.Bot(token=token)
        buttons = telegram.InlineKeyboardMarkup([
            [telegram.InlineKeyboardButton("Move my groups (free)", url=copy["lifecycle_url"])],
            [telegram.InlineKeyboardButton("Keep my bot with Pro", url=copy["pricing_url"])],
        ])
        await b.send_message(chat_id=int(tg_id), text=copy["dm"], reply_markup=buttons,
                             disable_web_page_preview=True)

    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(_send())
    except Exception as exc:
        # Best-effort: owner may have blocked or never started their own bot.
        logger.info("[custom_bot_lifecycle] bot DM failed bot=%s user=%s: %s", bot.id, user.id, exc)
    finally:
        loop.close()


def _send_email(user: User, copy: dict) -> None:
    if not user.email:
        return
    try:
        from .notifications import send_email, _base_template
        html = _base_template(copy["email_body_html"], copy["email_title"])
        send_email(user.email, copy["email_subject"], html, copy.get("email_body_text"))
    except Exception as exc:
        logger.info("[custom_bot_lifecycle] email failed user=%s: %s", user.id, exc)


def _send_inapp(user: User, copy: dict, stage: str) -> None:
    try:
        from .routes.notifications import create_notification
        create_notification(
            user.id,
            f"custom_bot_lifecycle_{stage}",
            copy["inapp_title"],
            copy["inapp_message"],
            metadata={"url": copy["lifecycle_url"]},
        )
    except Exception as exc:
        logger.info("[custom_bot_lifecycle] in-app notification failed user=%s: %s", user.id, exc)


def _copy_for(reason: str, stage: str, bot: CustomBot, group_count: int, member_count: int, now=None) -> dict:
    """Texts for one stage. Only promise what happens: nothing is deleted, plans do not renew by
    themselves, and XP and settings stay whether or not the owner comes back."""
    fe = _frontend_url()
    username = bot.bot_username
    code = DISCOUNT_CODE.get(reason, "COMEBACK20")
    lifecycle_url = f"{fe}/dashboard/bots/{bot.id}/lifecycle"
    pricing_url = f"{fe}/pricing?promo={code}"
    groups = f"{group_count} group{'s' if group_count != 1 else ''}"
    is_trial = reason == "trial_expired"
    plan = "Pro trial" if is_trial else "Pro plan"
    grace = 3 if is_trial else 7
    # A paid plan has 7 days to renew before the account moves to Free; the bot's own days start then.
    after_plan = 3 if is_trial else 14
    official = "@telegizer_bot"
    choices = (f"You can move your groups to {official} for free, with their settings and XP, "
               f"or keep your own bot with Pro (code {code} takes 20% off).")

    def pkg(dm, subject, title, message):
        html = "".join(f"<p>{part}</p>" for part in dm.split("\n\n"))
        html += (f'<a href="{lifecycle_url}" class="btn">Move my groups or keep my bot</a>')
        return {
            "dm": dm, "email_subject": subject, "email_title": title, "email_body_html": html,
            "email_body_text": f"{dm}\n\n{lifecycle_url}", "inapp_title": title, "inapp_message": message,
            "lifecycle_url": lifecycle_url, "pricing_url": pricing_url,
        }

    if stage in ("pre_2d", "pre_1d"):
        when = "in 2 days" if stage == "pre_2d" else "tomorrow"
        return pkg(
            f"Your {plan} ends {when}. @{username} keeps working for {after_plan} more days after that, "
            f"then it pauses in {groups}.\n\n{choices}",
            f"Your {plan} ends {when}",
            f"{plan} ends {when}",
            f"@{username} pauses {after_plan} days after your {plan} ends.",
        )

    if stage == "day_0":
        return pkg(
            f"Your {plan} has ended. @{username} keeps working for {grace} more days, then it "
            f"pauses in {groups}. Your settings and member XP are kept.\n\n{choices}",
            f"@{username} pauses in {grace} days",
            f"Your {plan} has ended",
            f"@{username} pauses in {grace} days. Move its groups for free or renew Pro.",
        )

    if (reason, stage) in (("trial_expired", "day_1"), ("subscription_expired", "day_3"),
                           ("subscription_expired", "day_6")):
        # Counted from today, so a reminder that goes out late still names the right day.
        started = getattr(bot, "grace_started_at", None)
        passed = _days_since(started, now or datetime.utcnow()) if started else int(stage[4:])
        left = max(1, grace - passed)
        when = "tomorrow" if left == 1 else f"in {left} days"
        return pkg(
            f"@{username} pauses {when}. After that it stops moderating {groups} until you "
            f"renew or move them.\n\n{choices}",
            f"@{username} pauses {when}",
            f"@{username} pauses {when}",
            f"@{username} pauses {when}. Move its groups for free or renew Pro.",
        )

    if (reason, stage) in (("trial_expired", "day_3"), ("subscription_expired", "day_7")):
        kept = ("Nothing is deleted, and it stays connected to your groups." if not delete_enabled()
                else f"Your setup is kept for {RETENTION_DAYS[reason]} more days, then it is deleted.")
        return pkg(
            f"@{username} is paused, so {groups} are not being moderated by it now. {kept}\n\n{choices}",
            f"@{username} is paused",
            f"@{username} is paused",
            f"@{username} is paused. Move its groups for free, or renew Pro to switch it back on.",
        )

    if stage in ("day_8", "day_17"):
        days_left = 2 if stage == "day_8" else 5
        return pkg(
            f"@{username} and its settings for {groups} are deleted in {days_left} days.\n\n{choices}",
            f"@{username} is deleted in {days_left} days",
            f"{days_left} days left to keep @{username}",
            f"@{username} is deleted in {days_left} days.",
        )

    if stage in ("day_10", "day_22"):
        return pkg(
            f"@{username} and its settings have been deleted. Your account is still open, and "
            f"{official} is free to use in your groups.",
            f"@{username} was deleted", f"@{username} deleted",
            f"@{username} and its settings were deleted.",
        )

    return pkg(f"There is an update on @{username}.", f"Update on @{username}", "Bot plan update",
               f"There is an update on @{username}.")
