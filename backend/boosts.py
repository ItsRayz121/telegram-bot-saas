"""Boost rewards for Telegram groups (official + custom bots): XP and a thank-you when a
member boosts the group with Telegram Premium.

Telegram sends chat_boost updates only to a bot that is an admin of the group. Each boost has
its own id, so one boost is rewarded once, even when Telegram sends the update again. A boost
that is taken back keeps its XP: Telegram gives no reliable warning before a boost ends.
Giveaway and gift-code boosts are rewarded only when Telegram names the member. Taking a
boost back and boosting again makes a new boost id, so a member is paid for at most
PAID_PER_MONTH boosts per group in 30 days (Premium gives 4 boosts at a time).

Off by default (settings["boosts"]). Kill switch: BOOST_REWARDS_ENABLED=0.
"""
import logging
import os

from . import group_ref

log = logging.getLogger(__name__)

KEY = "boosts"
MESSAGE_MAX = 300
DEFAULT_MESSAGE = "🚀 {name} boosted the group! +{xp} XP"
PAID_PER_MONTH = 4


class BoostError(Exception):
    def __init__(self, message, status=400, code="invalid"):
        super().__init__(message)
        self.message, self.status, self.code = message, status, code


def enabled() -> bool:
    return os.environ.get("BOOST_REWARDS_ENABLED", "1").strip().lower() not in ("0", "off", "false", "no")


def config(section) -> dict:
    raw = section if isinstance(section, dict) else {}
    try:
        xp = int(raw.get("xp", 100))
    except (TypeError, ValueError):
        xp = 100
    return {"enabled": bool(raw.get("enabled")), "xp": xp if 0 <= xp <= 5000 else 100,
            "thank": raw.get("thank", True) is not False,
            "message": str(raw.get("message") or "").strip()[:MESSAGE_MAX],
            "topic_id": raw.get("topic_id") or None}


def save_settings(ref, body) -> dict:
    try:
        xp = int(body.get("xp", 100))
    except (TypeError, ValueError):
        xp = -1
    if not 0 <= xp <= 5000:
        raise BoostError("XP must be between 0 and 5000.")
    topic = body.get("topic_id")
    if topic not in (None, "") and not str(topic).lstrip("-").isdigit():
        raise BoostError("That topic isn't valid.")
    cfg = config(body)
    ref.save_section(KEY, cfg)
    return cfg


def render(cfg, name, xp) -> str:
    text = cfg["message"] or DEFAULT_MESSAGE
    return text.replace("{name}", name or "A member").replace("{xp}", str(xp))


def reward(ref, boost_id, user_id, name) -> str | None:
    """Pay one boost once. Returns the thank-you text to post, or None. Commits."""
    from datetime import datetime, timedelta
    from sqlalchemy.exc import IntegrityError
    from .models import db, BoostReward
    cfg = config(ref.section(KEY))
    if not cfg["enabled"] or not enabled():
        return None
    recent = (BoostReward.query.filter_by(chat_id=ref.chat_id, bot_key=ref.bot_key, user_id=user_id)
              .filter(BoostReward.created_at >= datetime.utcnow() - timedelta(days=30), BoostReward.xp > 0).count())
    xp = cfg["xp"] if recent < PAID_PER_MONTH else 0
    db.session.add(BoostReward(chat_id=ref.chat_id, bot_key=ref.bot_key, boost_id=str(boost_id)[:120],
                               user_id=user_id, name=(name or "")[:120], xp=xp))
    try:
        db.session.commit()
    except IntegrityError:          # the same boost again
        db.session.rollback()
        return None
    if xp:
        from . import member_xp
        member_xp.grant(ref, user_id, name, xp, "boost")
    capped = cfg["xp"] and not xp                # paid enough this month: no post either, so it can't be farmed for noise
    return render(cfg, name, xp) if cfg["thank"] and not capped else None


def overview(ref) -> dict:
    from .models import BoostReward
    rows = (BoostReward.query.filter_by(chat_id=ref.chat_id, bot_key=ref.bot_key)
            .order_by(BoostReward.id.desc()).limit(30).all())
    return {"settings": config(ref.section(KEY)), "kill_switch": not enabled(), "default_message": DEFAULT_MESSAGE,
            "boosts": [{"id": b.id, "name": b.name or "Member", "xp": b.xp, "created_at": b.created_at.isoformat() + "Z"}
                       for b in rows]}


def register(application, app, bot_key):
    import asyncio
    from telegram.ext import ChatBoostHandler
    from .appeals import _ref

    async def on_boost(update, context):
        cb = update.chat_boost
        if not cb or not cb.boost:
            return
        user = getattr(cb.boost.source, "user", None)
        if not user or user.is_bot:
            return
        name = user.first_name or (f"@{user.username}" if user.username else str(user.id))

        def work():
            with app.app_context():
                ref = _ref(cb.chat.id, bot_key, context.bot.id)
                if ref is None:
                    return None, None
                cfg = config(ref.section(KEY))
                return reward(ref, cb.boost.boost_id, user.id, name), cfg["topic_id"]
        try:
            text, topic = await asyncio.to_thread(work)
            if text:
                await context.bot.send_message(chat_id=cb.chat.id, text=text,
                                               message_thread_id=int(topic) if topic else None)
        except Exception as exc:  # noqa: BLE001 - a boost must never break the bot
            log.warning("[boosts] boost in %s not rewarded: %s", cb.chat.id, exc)

    application.add_handler(ChatBoostHandler(on_boost, chat_boost_types=ChatBoostHandler.CHAT_BOOST), group=7)
