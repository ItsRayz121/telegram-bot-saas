"""Give XP to a member of any group a bot runs (official or custom), for features that
reward people outside the message hot path: quizzes, mini-games, streaks.

Each lineage keeps its own ledger, exactly as the level system does: custom groups go
through DatabaseManager.add_xp (Member rows), official groups update OfficialMember and
add an XpEvent. The caller's transaction is committed.
"""
import logging

log = logging.getLogger(__name__)


def grant(ref, user_id, name, amount, reason):
    """Add `amount` XP. Returns True when it was saved. Never raises."""
    from .models import db
    amount = int(amount or 0)
    if amount <= 0:
        return False
    username = name[1:] if name and name.startswith("@") else None
    first = None if username else (name or None)
    try:
        if ref.bot_key != "official":
            from .database import DatabaseManager
            DatabaseManager.add_xp(ref.row.id, user_id, amount, username, first, reason=reason)
            return True
        from .bot_features.levels import level_from_xp, role_for_level
        from .models import OfficialMember, XpEvent
        m = OfficialMember.query.filter_by(telegram_group_id=ref.chat_id, telegram_user_id=str(user_id)).first()
        if m is None:
            m = OfficialMember(telegram_group_id=ref.chat_id, telegram_user_id=str(user_id),
                               username=username, first_name=first)
            db.session.add(m)
        m.xp = (m.xp or 0) + amount
        m.xp_1d = (m.xp_1d or 0) + amount
        m.xp_7d = (m.xp_7d or 0) + amount
        m.xp_30d = (m.xp_30d or 0) + amount
        m.level = level_from_xp(m.xp)
        m.role = role_for_level(ref.section("levels").get("roles", []), m.level)
        db.session.flush()
        db.session.add(XpEvent(scope="official", member_id=m.id, amount=amount, reason=reason[:60]))
        db.session.commit()
        return True
    except Exception:  # noqa: BLE001 - a reward must never break the feature that gives it
        db.session.rollback()
        log.exception("XP for %s in %s not saved", user_id, ref.chat_id)
        return False
