"""One tiny "is there any work?" query for the bot's 20 s loop.

The loop runs once per bot identity and used to read four queues, full rows each time, just to
find them empty. This asks for yes/no flags in one query, shared by every identity in the
process, and a queue is only read when its flag is on.

- A flag may be on with nothing to do (the queue is then read, as before). It is only off when
  the queue was empty at most WORK_PULSE_SECONDS ago (default 10 s).
- If the query fails, every flag is on, so a problem here never hides work.
- Kill switch: WORK_PULSE_SECONDS=0 reads every queue on every pass again.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timedelta

from sqlalchemy import and_, exists, or_, select

from database import SessionLocal
from models import Campaign, CampaignSubmission, GuildBackup

log = logging.getLogger(__name__)
QUEUES = ("post", "close", "unpost", "notices", "backups")
ALL_ON = dict.fromkeys(QUEUES, True)

_lock = threading.Lock()
_last: tuple[float, dict] | None = None


def _ttl() -> float:
    try:
        return max(0.0, float(os.getenv("WORK_PULSE_SECONDS", "10")))
    except ValueError:
        return 10.0


def _read() -> dict:
    now = datetime.utcnow()
    conditions = (
        and_(Campaign.needs_post.is_(True), Campaign.status == "active"),
        # Wider than campaigns_to_close() on purpose; that function makes the real decision.
        and_(Campaign.post_status == "posted", Campaign.message_id.isnot(None),
             or_(and_(Campaign.status == "active", Campaign.ends_at <= now),
                 and_(Campaign.status == "closed", Campaign.posted_at >= now - timedelta(days=14)))),
        Campaign.needs_unpost.is_(True),
        CampaignSubmission.notify_status == "pending",
        or_(GuildBackup.needs_snapshot.is_(True), GuildBackup.needs_restore.is_(True)),
    )
    db = SessionLocal()
    try:
        row = db.execute(select(*[exists().where(c).label(q) for q, c in zip(QUEUES, conditions)])).one()
        return {q: bool(v) for q, v in zip(QUEUES, row)}
    finally:
        db.close()
        SessionLocal.remove()


def pending() -> dict:
    """{queue: may have work}. Never raises. Blocking: call from a worker thread."""
    global _last
    ttl = _ttl()
    if ttl <= 0:
        return dict(ALL_ON)
    with _lock:
        if _last is None or time.monotonic() - _last[0] >= ttl:
            try:
                _last = (time.monotonic(), _read())
            except Exception:  # noqa: BLE001
                log.warning("work check failed; reading every queue", exc_info=True)
                return dict(ALL_ON)
        return dict(_last[1])


def reset() -> None:
    global _last
    with _lock:
        _last = None
