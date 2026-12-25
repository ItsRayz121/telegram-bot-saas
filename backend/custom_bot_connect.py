"""Connecting and disconnecting a user's own Telegram bot: one path for every way in.

A connected bot is three rows that belong together: ``custom_bots`` (what the dashboard shows),
``bots`` (what BotManager polls) and ``hub_bot_identities`` (Echo). The website, the dashboard,
Echo and the Telegram bot each used to create their own subset with their own limits.
"""
import logging
import uuid

import requests
from sqlalchemy import func

from .custom_bot_access import decide, may_start, removed_in_echo
from .models import Bot, CustomBot, CustomBotTrial, TelegramGroup, User, db

log = logging.getLogger("custom_bot_connect")


class Refused(Exception):
    def __init__(self, message, code, status):
        super().__init__(message)
        self.message, self.code, self.status = message, code, status


def telegram_id(token: str) -> str:
    return token.split(":")[0].strip()


def check_token(token: str) -> dict:
    """The bot's Telegram profile, or Refused. Error texts never contain the token."""
    if ":" not in token or len(token) < 30:
        raise Refused("Invalid bot token format. Expected: 1234567890:AAAA...", "INVALID_TOKEN", 400)
    try:
        body = requests.get(f"https://api.telegram.org/bot{token}/getMe", timeout=10).json()
    except Exception:
        raise Refused("Could not reach Telegram to verify this token. Try again.", "TELEGRAM_UNREACHABLE", 502) from None
    if not body.get("ok") or not (body.get("result") or {}).get("username"):
        raise Refused("Telegram rejected this bot token. Check it is correct.", "INVALID_TOKEN", 400)
    return body["result"]


def _remember_trial(user_id, bot_id) -> None:
    row = db.session.get(CustomBotTrial, bot_id)
    if row is None:
        db.session.add(CustomBotTrial(telegram_bot_id=bot_id, user_id=user_id))
    else:
        row.user_id = user_id


def _mirror_to_echo(cb: CustomBot, token: str) -> None:
    from .assistant.hub_crypto import _enc
    from .assistant.hub_models import HubBotIdentity, HubBotSettings
    hub = HubBotIdentity.query.filter_by(id=cb.hub_bot_id).first() if cb.hub_bot_id else None
    if hub is None:
        hub = HubBotIdentity(id=str(uuid.uuid4()), user_id=cb.owner_user_id, bot_type="custom",
                             display_name=cb.bot_name or cb.bot_username, telegram_bot_token=_enc(token))
        db.session.add(hub)
        db.session.flush()
        db.session.add(HubBotSettings(id=str(uuid.uuid4()), bot_id=hub.id, user_id=cb.owner_user_id))
        cb.hub_bot_id = hub.id
    hub.telegram_bot_token = _enc(token)
    hub.telegram_bot_username = cb.bot_username
    hub.telegram_bot_id = int(telegram_id(token))
    hub.custom_bot_id = cb.id
    hub.is_active = True


def connect(user: User, token: str, profile: dict, app) -> CustomBot:
    """Save and start the bot, or raise Refused. ``profile`` comes from check_token.

    A bot this account already has is updated in place (new token, or removed in Echo before): a
    second row for the same bot would poll it twice."""
    from .bot_manager import bot_manager
    from .utils.encryption import hash_token
    username, bot_id = profile["username"], telegram_id(token)
    # One connection at a time per account, so two quick requests cannot both take the last slot.
    db.session.query(User.id).filter_by(id=user.id).with_for_update().one()

    same = Bot.query.filter_by(bot_token_hash=hash_token(token)).first()
    named = Bot.query.filter(func.lower(Bot.bot_username) == username.lower()).all()
    if (same and same.user_id != user.id) or any(b.user_id != user.id and b.is_active for b in named):
        db.session.rollback()
        raise Refused("This bot is already connected to another Telegizer account.", "ALREADY_CONNECTED", 409)
    record = same or next((b for b in named if b.user_id == user.id), None)
    cb = CustomBot.query.filter(CustomBot.owner_user_id == user.id,
                                func.lower(CustomBot.bot_username) == username.lower()).first()
    is_new = cb is None and record is None
    came_back = cb is not None and removed_in_echo(cb)

    if is_new or came_back:
        verdict = decide(user, bot_id)
        if not verdict["ok"]:
            db.session.rollback()
            raise Refused(verdict["message"], verdict["code"], 403)
        if verdict["reason"] in ("trial", "granted_trial"):
            _remember_trial(user.id, bot_id)
    elif same and cb is not None and cb.status == "active" and cb.hub_bot_id:
        db.session.rollback()
        raise Refused("This bot is already connected to your account.", "ALREADY_CONNECTED", 409)

    if cb is None:
        cb = CustomBot(owner_user_id=user.id, bot_username=username, status="active")
        db.session.add(cb)
    if record is None:
        record = Bot(user_id=user.id, bot_username=username, is_active=True)
        db.session.add(record)
    run = cb.status == "active" or came_back or (cb.status == "error" and may_start(user, cb) is None)
    cb.bot_name = record.bot_name = profile.get("first_name") or username
    cb.set_token(token)
    record.set_token(token)
    if run:
        cb.status = "active"
        record.is_active = True
    db.session.commit()
    try:
        _mirror_to_echo(cb, token)
        db.session.commit()
    except Exception:
        db.session.rollback()
        log.warning("bot %s connected, but not added to Echo", cb.id, exc_info=True)
    if run:
        try:
            bot_manager.restart_bot(record.id, token, app)
        except Exception:
            log.error("bot %s saved but not started; the next start picks it up", cb.id, exc_info=True)
    return cb


def choose_running(user: User, keep_ids, app) -> dict:
    """The owner picks which bots run when they have more than the plan allows. The others are
    paused, never deleted. Nothing is paused unless the owner asks for it here."""
    from .custom_bot_access import custom_bot_allowance
    from .custom_bot_lifecycle import pause_custom_bot, reactivate_custom_bot
    if not isinstance(keep_ids, list) or not keep_ids or not all(type(i) is int for i in keep_ids):
        raise Refused("Choose at least one bot to keep running.", "INVALID_CHOICE", 400)
    db.session.query(User.id).filter_by(id=user.id).with_for_update().one()
    limit = custom_bot_allowance(user)[0]
    keep = set(keep_ids)
    bots = [b for b in CustomBot.query.filter_by(owner_user_id=user.id).order_by(CustomBot.id).all()
            if b.status == "active" or (b.status == "paused" and b.pause_reason != "moved")]
    problem = None
    if limit < 1:
        problem = ("Upgrade to Pro or Enterprise first.", "PLAN_LIMIT", 403)
    elif not keep <= {b.id for b in bots}:
        problem = ("One of these bots is no longer available. Refresh the page.", "INVALID_CHOICE", 400)
    elif len(keep) > limit:
        problem = (f"Your plan runs {limit} custom bot{'s' if limit != 1 else ''} at a time.", "PLAN_LIMIT", 403)
    if problem:
        db.session.rollback()
        raise Refused(*problem)
    paused, started, failed = [], [], []
    for b in bots:                       # pause first, so there is room for the ones to start
        if b.status == "active" and b.id not in keep:
            b.pause_reason, b.grace_started_at = "plan_limit", None
            pause_custom_bot(b)
            paused.append(b.bot_username)
    for b in bots:
        if b.status == "paused" and b.id in keep:
            ok = may_start(user, b) is None and reactivate_custom_bot(b, app)
            (started if ok else failed).append(b.bot_username)
    return {"paused": paused, "started": started, "failed": failed}


def disconnect(user_id: int, username: str) -> None:
    """Remove a bot with its groups and settings. Commits; raises when the database refuses."""
    from .assistant.hub_models import HubBotIdentity
    from .bot_manager import bot_manager
    from .models import purge_bot_dependents
    name = (username or "").lower()
    bots = Bot.query.filter(Bot.user_id == user_id, func.lower(Bot.bot_username) == name).all()
    twins = CustomBot.query.filter(CustomBot.owner_user_id == user_id, func.lower(CustomBot.bot_username) == name).all()
    for b in bots:
        bot_manager.stop_bot(b.id)
        purge_bot_dependents(b)
        db.session.delete(b)
    for cb in twins:
        TelegramGroup.query.filter_by(linked_bot_id=cb.id).update(
            {"linked_bot_id": None, "linked_via_bot_type": "official"})
        if cb.hub_bot_id:
            hub = HubBotIdentity.query.filter_by(id=cb.hub_bot_id, user_id=user_id).first()
            if hub:
                hub.is_active = False
        db.session.delete(cb)
    db.session.commit()


def remember_past_trials() -> int:
    """Bots connected during a trial before this was recorded. Each account is looked at once."""
    seen = db.session.query(CustomBotTrial.user_id).filter(CustomBotTrial.user_id.isnot(None))
    rows = (CustomBot.query.join(User, User.id == CustomBot.owner_user_id)
            .filter(User.trial_used.is_(True), User.subscription_expires.is_(None),
                    User.subscription_tier != "enterprise", User.id.notin_(seen)).all())
    added = 0
    for cb in rows:
        try:
            bot_id = telegram_id(cb.get_token())
        except Exception:
            continue
        if bot_id.isdigit() and db.session.get(CustomBotTrial, bot_id) is None:
            db.session.add(CustomBotTrial(telegram_bot_id=bot_id, user_id=cb.owner_user_id))
            added += 1
    db.session.commit()
    return added
