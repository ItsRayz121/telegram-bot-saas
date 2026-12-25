"""Admin funnel: free trial -> own bot connected -> reminder sent -> paid or moved.

Counts accounts, not bots. An account is in the period by its signup date, because the trial starts
at signup and ``trial_ends_at`` is cleared when it ends. Outcomes count only when they came after the
account's first reminder. Reminders are recorded since 2026-12-26 (``User.custom_bot_reminded_at``).
"""
from datetime import datetime, timedelta

from sqlalchemy import and_, exists, func, or_

from .models import Bot, CustomBot, CustomBotTrial, Group, PaymentHistory, User, db


def funnel(days: int = 0) -> dict:
    paid_row = and_(PaymentHistory.user_id == User.id, PaymentHistory.status == "confirmed",
                    PaymentHistory.amount_usd > 0)                # gifts are 0
    paid = exists().where(paid_row)
    reminded = User.custom_bot_reminded_at.isnot(None)
    # Unpaid with a bot also means "connected for free": an admin grant empties CustomBotTrial.user_id.
    connected = or_(exists().where(CustomBotTrial.user_id == User.id), reminded,
                    and_(exists().where(CustomBot.owner_user_id == User.id), ~paid))
    paid_after = exists().where(and_(paid_row, func.coalesce(PaymentHistory.confirmed_at, PaymentHistory.created_at)
                                     >= User.custom_bot_reminded_at))
    moved_after = exists().where(and_(Group.bot_id == Bot.id, Bot.user_id == User.id,
                                      Group.moved_to_official_at >= User.custom_bot_reminded_at))

    base = db.session.query(func.count(User.id)).filter(User.trial_used.is_(True))
    if days:
        base = base.filter(User.created_at >= datetime.utcnow() - timedelta(days=days))

    def count(*where):
        return base.filter(*where).scalar() or 0

    out = {
        "days": days,
        "trial": count(),
        "connected": count(connected),
        "reminded": count(reminded),
        "paid": count(reminded, paid_after),
        "moved": count(reminded, ~paid_after, moved_after),       # paid wins when both happened
        "paid_without_reminder": count(connected, ~reminded, paid),
    }
    out["no_action"] = out["reminded"] - out["paid"] - out["moved"]
    return out
