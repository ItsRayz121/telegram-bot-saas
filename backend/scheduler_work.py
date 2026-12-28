"""One small read per scheduler tick. The individual jobs still claim and process work."""
import logging
import os
from datetime import datetime, timedelta

from sqlalchemy import exists, or_, select

from . import models as m

log = logging.getLogger(__name__)


def pending(now=None):
    """Return possible work, or None to run every original check.

    Include the next minute so crossing a deadline between checks does not skip it.
    Never cache across ticks. Live quizzes and active giveaways may need counter
    refreshes even when their end times are far away.
    """
    if os.environ.get("SCHEDULER_WORK_CHECK", "1").strip().lower() in ("0", "false", "off", "no"):
        return None
    now = now or datetime.utcnow()
    soon = now + timedelta(minutes=1)

    def due(model, when):
        return exists().where(model.is_sent.is_(False), when <= soon)

    checks = {
        "messages": due(m.ScheduledMessage, m.ScheduledMessage.send_at),
        "polls": due(m.Poll, m.Poll.scheduled_at),
        "official_messages": due(m.OfficialScheduledMessage, m.OfficialScheduledMessage.send_at),
        "official_polls": due(m.OfficialPoll, m.OfficialPoll.scheduled_at),
        "joins": exists().where(m.JoinRequest.status == "open", m.JoinRequest.expires_at <= soon),
        "giveaways": exists().where(or_(
            m.Giveaway.status == "active",
            (m.Giveaway.status == "ended") & (m.Giveaway.announce_at <= soon))),
        "quizzes": or_(
            exists().where(or_(m.QuizRound.status == "live",
                               (m.QuizRound.status == "scheduled") & (m.QuizRound.post_at <= soon))),
            exists().where(m.QuizConfig.auto.is_(True), m.QuizConfig.next_at <= soon)),
        "games": exists().where(m.GameRound.status == "live", m.GameRound.ends_at <= soon),
        "alerts": exists().where(m.SocialAlert.active.is_(True), m.SocialAlert.next_check_at <= soon),
        "reminders": exists().where(m.WorkspaceReminder.is_delivered.is_(False),
                                    m.WorkspaceReminder.remind_at <= soon),
        "meetings": exists().where(m.Meeting.is_complete.is_(False), m.Meeting.reminder_sent.is_(False),
                                   m.Meeting.scheduled_at > now),
        "automations": exists().where(m.AutomationWorkflow.is_active.is_(True)),
        "campaigns": exists().where(m.EngagementCampaign.status == "active",
                                    m.EngagementCampaign.post_status.in_(("none", "failed"))),
    }
    try:
        row = m.db.session.execute(select(*checks.values())).one()
    except Exception:
        m.db.session.rollback()
        log.warning("Scheduler work check failed, running individual checks", exc_info=True)
        return None
    return {name for name, needed in zip(checks, row) if needed}
