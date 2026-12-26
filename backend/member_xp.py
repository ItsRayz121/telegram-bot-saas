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


def take(ref, user_id, amount, reason):
    """Remove up to `amount` XP (never below 0). Returns the XP removed. Never raises."""
    from .models import db, Member, OfficialMember, XpEvent
    from .bot_features.levels import level_from_xp, role_for_level
    from .database import DatabaseManager
    official = ref.bot_key == "official"
    try:
        if official:
            m = OfficialMember.query.filter_by(telegram_group_id=ref.chat_id, telegram_user_id=str(user_id)).first()
        else:
            m = Member.query.filter_by(group_id=ref.row.id, telegram_user_id=str(user_id)).first()
        amount = min(int(amount or 0), (m.xp or 0) if m else 0)
        if amount <= 0:
            return 0
        m.xp -= amount
        for col in ("xp_1d", "xp_7d", "xp_30d"):
            setattr(m, col, max(0, (getattr(m, col) or 0) - amount))
        # The two bots count levels differently (see grant()).
        m.level = level_from_xp(m.xp) if official else DatabaseManager._calculate_level(m.xp)
        m.role = role_for_level(ref.section("levels").get("roles", []), m.level)
        db.session.add(XpEvent(scope="official" if official else "custom", member_id=m.id,
                               amount=-amount, reason=reason[:60]))
        db.session.commit()
        return amount
    except Exception:  # noqa: BLE001
        db.session.rollback()
        log.exception("XP of %s in %s not taken", user_id, ref.chat_id)
        return 0
