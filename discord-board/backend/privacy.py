"""/privacy: what Guildizer stores about a Discord member, deleting it, and the
AI opt-out. Pure database functions (sync; call off the event loop). The slash
command and its buttons live in bot_core.attach_builtin_commands.

Delete removes the member's OWN data everywhere: notes, reminders, tasks, saved
X handle, wallets, XP/levels and XP history in every server, and unlinks their
id from the AI and command usage logs. It KEEPS server safety and payout
records (warnings, reports, scheduled bans, campaign submissions, role
applications), which belong to the servers. The privacy policy says the same.

Kill switches (config.py): GUILDIZER_PRIVACY_DELETE_ENABLED, GUILDIZER_AI_OPTOUT_ENABLED.
"""
import time

from config import Config
from database import SessionLocal
from models import (
    BotDm,
    SupportChat,
    SupportMessage,
    AIOptOut,
    AITokenUsage,
    Birthday,
    Campaign,
    CampaignSubmission,
    FeatureUsageEvent,
    GiveawayEntry,
    Member,
    MemberWarning,
    ModReport,
    Note,
    Reminder,
    RoleApplication,
    SocialIdentity,
    Suggestion,
    SuggestionVote,
    Task,
    XpEvent,
    XpMonthly,
)


def _session():
    return SessionLocal()


def _close(db):
    db.close()
    SessionLocal.remove()


def summary(user_id: int, guild_id: int | None) -> dict:
    """What we hold for this member: their own items everywhere, plus this server's
    records about them (guild_id None in DMs)."""
    db = _session()
    try:
        out = {
            "notes": db.query(Note).filter(Note.user_id == user_id).count(),
            "reminders": db.query(Reminder).filter(Reminder.user_id == user_id).count(),
            "tasks": db.query(Task).filter(Task.user_id == user_id).count(),
            "x_handle": db.query(SocialIdentity).filter(SocialIdentity.user_id == user_id).count() > 0,
            "servers_with_xp": db.query(Member).filter(Member.user_id == user_id).count(),
            "wallets": db.query(Member).filter(Member.user_id == user_id,
                                               Member.wallet.isnot(None),
                                               Member.wallet != "").count(),
            "ai_opted_out": db.get(AIOptOut, user_id) is not None,
            "here": None,
        }
        if guild_id:
            m = db.get(Member, (guild_id, user_id))
            out["here"] = {
                "xp": (m.xp or 0) if m else 0,
                "level": (m.level or 1) if m else 1,
                "messages": (m.messages or 0) if m else 0,
                "warnings": db.query(MemberWarning).filter(
                    MemberWarning.guild_id == guild_id, MemberWarning.user_id == user_id).count(),
                "reports": db.query(ModReport).filter(
                    ModReport.guild_id == guild_id, ModReport.target_id == user_id).count(),
                "submissions": db.query(CampaignSubmission).join(
                    Campaign, Campaign.id == CampaignSubmission.campaign_id).filter(
                    Campaign.guild_id == guild_id,
                    CampaignSubmission.user_id == user_id).count(),
                "role_applications": db.query(RoleApplication).filter(
                    RoleApplication.guild_id == guild_id,
                    RoleApplication.user_id == user_id).count(),
            }
        return out
    finally:
        _close(db)


def delete_user_data(user_id: int) -> dict:
    """Delete the member's own data in every server. Returns rows affected per kind.
    One transaction: all of it goes, or none of it does."""
    db = _session()
    try:
        counts = {}
        for name, model in (("notes", Note), ("reminders", Reminder), ("tasks", Task),
                            ("x_handle", SocialIdentity), ("xp_history", XpEvent),
                            ("xp_monthly", XpMonthly), ("giveaway_entries", GiveawayEntry),
                            ("birthdays", Birthday), ("suggestions", Suggestion),
                            ("suggestion_votes", SuggestionVote), ("servers", Member)):
            counts[name] = db.query(model).filter(model.user_id == user_id).delete(
                synchronize_session=False)
        # The official bot's DM support log and queued DMs are keyed by Discord id.
        for name, model in (("support_messages", SupportMessage), ("support_chats", SupportChat),
                            ("bot_dms", BotDm)):
            counts[name] = db.query(model).filter(model.discord_user_id == user_id).delete(
                synchronize_session=False)
        for name, model in (("ai_usage_unlinked", AITokenUsage),
                            ("command_usage_unlinked", FeatureUsageEvent)):
            counts[name] = db.query(model).filter(model.user_id == user_id).update(
                {model.user_id: None}, synchronize_session=False)
        db.commit()
        return counts
    except Exception:
        db.rollback()
        raise
    finally:
        _close(db)


# ── AI opt-out (read on the message path, so cached) ───────────────────────────
_OPTOUT_TTL = 60.0
_optout_cache: dict[int, tuple[bool, float]] = {}


def is_opted_out(user_id: int) -> bool:
    """True if the member turned the AI assistant off. Cached for a minute per user;
    any error counts as not opted out so a DB blip never breaks message handling."""
    if not Config.ai_optout_enabled():
        return False
    hit = _optout_cache.get(user_id)
    now = time.monotonic()
    if hit and hit[1] > now:
        return hit[0]
    try:
        db = _session()
        try:
            value = db.get(AIOptOut, user_id) is not None
        finally:
            _close(db)
    except Exception:  # noqa: BLE001
        return False
    _optout_cache[user_id] = (value, now + _OPTOUT_TTL)
    return value


def set_opt_out(user_id: int, opted_out: bool) -> bool:
    """Save the member's choice. Returns the new state."""
    db = _session()
    try:
        row = db.get(AIOptOut, user_id)
        if opted_out and row is None:
            db.add(AIOptOut(user_id=user_id))
        elif not opted_out and row is not None:
            db.delete(row)
        db.commit()
    finally:
        _close(db)
    _optout_cache[user_id] = (opted_out, time.monotonic() + _OPTOUT_TTL)
    return opted_out
