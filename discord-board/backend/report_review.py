"""Member reports: what an admin needs to judge one, and what the verdict does.
Port of Telegizer's backend/report_review.py (copied, not imported).

* The last few messages of each member are kept in memory only, in servers that allow
  /report. When someone is reported, the reported person's last messages are saved with
  the report. Nothing is saved about members nobody reports. The saved text is deleted
  after KEEP_DAYS.
* A good report can reward the reporter and take XP from the reported member
  (extra.reports.reward_xp / penalty_xp; 0 = off). A false one changes no XP.

Kill switches: REPORT_MESSAGES=0 (save no messages), REPORT_XP=0 (verdicts change no XP).
"""
from __future__ import annotations

import logging
import os
from collections import OrderedDict, deque
from datetime import datetime, timedelta

log = logging.getLogger("guildizer.reports")

KEEP_MESSAGES = 4
MEMBERS_MAX = 4000
TEXT_MAX = 400
KEEP_DAYS = 30
XP_MAX = 1000

_recent: OrderedDict = OrderedDict()   # (guild id, user id) -> deque[(message id, text, when, channel id)]


def _on(name: str) -> bool:
    return os.environ.get(name, "1").strip().lower() not in ("0", "off", "false", "no")


def _text(message) -> str:
    raw = " ".join((message.content or "").split())
    if not raw:
        if getattr(message, "attachments", None):
            return "[file]"
        if getattr(message, "stickers", None):
            return "[sticker]"
    return raw if len(raw) <= TEXT_MAX else raw[:TEXT_MAX - 1] + "…"


def _row(message) -> tuple:
    at = getattr(message, "created_at", None)
    at = at.replace(tzinfo=None) if at else datetime.utcnow()
    return message.id, _text(message), at.isoformat(timespec="seconds"), message.channel.id


def remember(cfg: dict | None, message) -> None:
    """Keep a new message for a while, in memory. Never raises."""
    try:
        if not _on("REPORT_MESSAGES") or ((cfg or {}).get("reports") or {}).get("enabled", True) is False:
            return
        row = _row(message)
        if not row[1]:
            return
        key = (int(message.guild.id), int(message.author.id))
        _recent.setdefault(key, deque(maxlen=KEEP_MESSAGES)).append(row)
        _recent.move_to_end(key)
        while len(_recent) > MEMBERS_MAX:
            _recent.popitem(last=False)
    except Exception as exc:  # noqa: BLE001 - must never break the message path
        log.debug("report buffer skipped a message: %s", exc)


def snapshot(guild_id: int, user_id: int, reported=None) -> dict | None:
    """What is saved with a report: the member's last messages, the reported one marked."""
    if not _on("REPORT_MESSAGES"):
        return None

    def out(i, t, at, ch):
        return {"id": str(i), "text": t, "at": at, "link": f"https://discord.com/channels/{guild_id}/{ch}/{i}"}

    rows = [out(*r) for r in _recent.get((int(guild_id), int(user_id)), ())]
    link = None
    if reported is not None:
        hit = next((r for r in rows if r["id"] == str(reported.id)), None)
        if hit is None:
            hit = out(*_row(reported))
            if hit["text"]:
                rows = [hit] + rows[-(KEEP_MESSAGES - 1):]
        hit["reported"] = True
        link = hit["link"]
    return {"messages": rows, "link": link} if rows or link else None


def forget_old(db) -> int:
    """Delete saved message text older than KEEP_DAYS. Runs with the daily retention loop."""
    from sqlalchemy import null
    from models import ModReport
    cutoff = datetime.utcnow() - timedelta(days=KEEP_DAYS)
    return (db.query(ModReport).filter(ModReport.created_at < cutoff, ModReport.details.isnot(None))
            .update({ModReport.details: null()}, synchronize_session=False))


def amounts(cfg: dict) -> tuple[int, int]:
    """(reward, penalty) in XP."""
    rp = cfg.get("reports") or {}
    return (max(0, min(XP_MAX, int(rp.get("reward_xp") or 0))),
            max(0, min(XP_MAX, int(rp.get("penalty_xp") or 0))))


def xp_on(db, guild_id: int) -> bool:
    from models import GuildSettings
    row = db.get(GuildSettings, guild_id)
    return bool(row and row.levels_enabled)


def decide(db, guild_id: int, report_id: int, status: str, reviewer_id: int):
    """status: "actioned" (good report) | "dismissed" (false report). Returns the report, or
    None when it isn't open any more. The caller commits.

    The status change is one conditional UPDATE, so two admins pressing at the same time
    can never pay the XP twice."""
    import leveling
    import protection
    from models import Member, ModerationSettings, ModReport
    if status not in ("actioned", "dismissed"):
        return None
    changed = db.query(ModReport).filter(
        ModReport.id == report_id, ModReport.guild_id == guild_id, ModReport.status == "open").update(
        {ModReport.status: status, ModReport.reviewed_by: reviewer_id,
         ModReport.reviewed_at: datetime.utcnow()}, synchronize_session=False)
    if not changed:
        return None
    report = db.get(ModReport, report_id)
    db.refresh(report)
    if status != "actioned" or not _on("REPORT_XP") or not xp_on(db, guild_id):
        return report
    ms = db.get(ModerationSettings, guild_id)
    reward, penalty = amounts(protection._merged_extra(ms) if ms else protection.EXTRA_DEFAULTS)
    report.reward_xp = report.penalty_xp = 0
    if report.reporter_id == report.target_id:
        return report
    if reward:
        leveling.add_xp(db, guild_id, report.reporter_id, reward, report.reporter_name, reason="report_reward")
        report.reward_xp = reward
    # Several people can report the same message: the member pays for it once.
    paid = report.message_id is not None and db.query(ModReport.id).filter(
        ModReport.guild_id == guild_id, ModReport.message_id == report.message_id,
        ModReport.id != report.id, ModReport.penalty_xp > 0).first() is not None
    member = db.get(Member, {"guild_id": guild_id, "user_id": report.target_id}) if report.target_id else None
    take = min(penalty, (member.xp or 0) if member else 0)
    if take > 0 and not paid:
        leveling.add_xp(db, guild_id, report.target_id, -take, report.target_name, reason="report_penalty")
        report.penalty_xp = take
    return report
