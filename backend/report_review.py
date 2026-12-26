"""Member reports: what an admin needs to judge one, and what the verdict does.

* The last few messages of each member are kept in memory only, and only in groups that
  allow /report. When someone is reported, the reported person's last messages are saved
  with the report. Nothing is saved about members nobody reports. The saved text is
  deleted after KEEP_DAYS.
* An admin marks a report good or false. A good one can reward the reporter and take XP
  from the reported member (settings["reports"]["reward_xp"], ["penalty_xp"]; 0 = off).
  A false one changes no XP. Nothing happens until an admin decides.

Kill switches: REPORT_MESSAGES=0 (save no messages), REPORT_XP=0 (verdicts change no XP).
"""
import logging
import os
from collections import OrderedDict, deque
from datetime import datetime, timedelta

log = logging.getLogger(__name__)

KEEP_MESSAGES = 4
MEMBERS_MAX = 4000
TEXT_MAX = 400
KEEP_DAYS = 30
REWARD_XP, PENALTY_XP, XP_MAX = 20, 50, 1000

_recent = OrderedDict()       # (chat id, user id) -> deque[(message id, text, when)]


def _on(name) -> bool:
    return os.environ.get(name, "1").strip().lower() not in ("0", "off", "false", "no")


def _section(settings) -> dict:
    cfg = (settings or {}).get("reports")
    return cfg if isinstance(cfg, dict) else {}


def _text(message) -> str:
    raw = " ".join((getattr(message, "text", None) or getattr(message, "caption", None) or "").split())
    if not raw:
        for kind in ("photo", "video", "animation", "sticker", "voice", "document", "audio", "poll"):
            if getattr(message, kind, None):
                return f"[{kind}]"
    return raw if len(raw) <= TEXT_MAX else raw[:TEXT_MAX - 1] + "…"


def _when(message) -> str:
    at = getattr(message, "date", None)
    return (at.replace(tzinfo=None) if at else datetime.utcnow()).isoformat(timespec="seconds")


def remember(settings, message, default_on=True):
    """Keep a new message for a while, in memory. Never raises."""
    try:
        user = getattr(message, "from_user", None)
        if user is None or user.is_bot or not _section(settings).get("enabled", default_on) or not _on("REPORT_MESSAGES"):
            return
        text = _text(message)
        if not text or text.startswith("/"):
            return
        key = (str(message.chat_id), str(user.id))
        _recent.setdefault(key, deque(maxlen=KEEP_MESSAGES)).append((message.message_id, text, _when(message)))
        _recent.move_to_end(key)
        while len(_recent) > MEMBERS_MAX:
            _recent.popitem(last=False)
    except Exception as exc:  # noqa: BLE001 - must never break the message path
        log.debug("report buffer skipped a message: %s", exc)


def snapshot(chat, user_id, reported=None):
    """What is saved with a report: the member's last messages, the reported one marked."""
    if not _on("REPORT_MESSAGES"):
        return None
    rows = [{"id": i, "text": t, "at": at} for i, t, at in _recent.get((str(chat.id), str(user_id)), ())]
    link = None
    if reported is not None:
        hit = next((r for r in rows if r["id"] == reported.message_id), None)
        if hit is None and _text(reported):
            hit = {"id": reported.message_id, "text": _text(reported), "at": _when(reported)}
            rows = [hit] + rows[-(KEEP_MESSAGES - 1):]
        if hit:
            hit["reported"] = True
        if getattr(chat, "username", None):
            link = f"https://t.me/{chat.username}/{reported.message_id}"
        elif str(chat.id).startswith("-100"):
            link = f"https://t.me/c/{str(chat.id)[4:]}/{reported.message_id}"
    return {"messages": rows, "link": link} if rows or link else None


def forget_old() -> int:
    """Delete saved message text older than KEEP_DAYS. Runs with the daily cleanup."""
    from sqlalchemy import null
    from .models import db, OfficialReportedMessage, ReportedMessage
    cutoff = datetime.utcnow() - timedelta(days=KEEP_DAYS)
    n = 0
    for model in (ReportedMessage, OfficialReportedMessage):
        n += model.query.filter(model.created_at < cutoff, model.details.isnot(None)).update(
            {model.details: null()}, synchronize_session=False)
    db.session.commit()
    return n


# ── Dashboard side ───────────────────────────────────────────────────────────

def query(ref):
    from .models import OfficialReportedMessage, ReportedMessage
    if ref.bot_key == "official":
        return OfficialReportedMessage, OfficialReportedMessage.query.filter_by(telegram_group_id=ref.chat_id)
    return ReportedMessage, ReportedMessage.query.filter_by(group_id=ref.row.id)


def amounts(settings):
    """(reward, penalty) in XP."""
    def read(key, default):
        try:
            return max(0, min(XP_MAX, int(_section(settings).get(key, default))))
        except (TypeError, ValueError):
            return default
    return read("reward_xp", REWARD_XP), read("penalty_xp", PENALTY_XP)


def decide(ref, report_id, outcome, reviewer_id):
    """outcome: "good" | "false". Returns the report, or None when it isn't open any more.

    The status change is one conditional UPDATE, so two admins pressing at the same time
    can never pay the XP twice."""
    from . import member_xp
    from .models import db
    model, q = query(ref)
    changed = q.filter(model.id == report_id, model.status == "open").update(
        {model.status: "resolved", model.outcome: outcome, model.reviewed_by: reviewer_id,
         model.reviewed_at: datetime.utcnow()}, synchronize_session=False)
    db.session.commit()
    if not changed:
        return None
    report = db.session.get(model, report_id)
    db.session.refresh(report)
    if outcome != "good" or not _on("REPORT_XP") or not ref.section("levels").get("enabled", True):
        return report
    reward, penalty = amounts(ref.settings)
    reporter, target = str(report.reporter_user_id), str(report.reported_user_id or "")
    msg_id = report.reported_message_id
    gave = took = 0
    if reward and reporter != target and member_xp.grant(
            ref, reporter, f"@{report.reporter_username}" if report.reporter_username else None,
            reward, "report_reward"):
        gave = reward
    # Several people can report the same message: the member pays for it once.
    paid = bool(msg_id) and query(ref)[1].filter(
        model.reported_message_id == msg_id, model.outcome == "good", model.id != report_id,
        model.penalty_xp > 0).first() is not None
    if penalty and target and reporter != target and not paid:
        took = member_xp.take(ref, target, penalty, "report_penalty")
    q = query(ref)[1].filter(model.id == report_id)
    q.update({model.reward_xp: gave, model.penalty_xp: took}, synchronize_session=False)
    db.session.commit()
    report = db.session.get(model, report_id)
    db.session.refresh(report)
    return report
