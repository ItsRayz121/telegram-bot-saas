"""An admin tells the bot whether a raid alarm was right (port of Telegizer's raid_review.py).

False alarm: the lockdown ends, and this server needs one more account before the next alarm
(at most raid_guard.LEARN_MAX more than the setting). Real raid: only recorded. Undo takes
the change back. Kill switch for the learned part: RAID_LEARNING=0.
"""
from datetime import datetime

import protection
import raid_guard
from models import ProtectionEvent


def review(db, guild_id: int, event_id: int, verdict):
    """verdict: "real" | "false" | None (undo). None when there is no such alarm. Caller commits."""
    row = db.get(ProtectionEvent, event_id)
    if row is None or row.guild_id != guild_id or row.category != "raid":
        return None
    ms = protection.get_or_create(db, guild_id)
    db.flush()
    meta = dict(row.meta or {})
    learn = dict((ms.extra or {}).get(raid_guard.LEARN_KEY) or {})
    extra = raid_guard.learned_extra({raid_guard.LEARN_KEY: learn})
    before = meta.get("verdict")
    if before != verdict:
        if before == "false" and meta.pop("raised", False):
            extra = max(0, extra - 1)
        if verdict == "false":
            learn["lifted_at"] = datetime.utcnow().isoformat()
            if extra < raid_guard.LEARN_MAX:
                extra += 1
                meta["raised"] = True
        meta["verdict"] = verdict
        row.meta = meta
        protection.update_extra_section(db, guild_id, raid_guard.LEARN_KEY, {**learn, "extra": extra})
    return {"verdict": verdict, "extra": extra, "max": raid_guard.LEARN_MAX, "metadata": meta}
