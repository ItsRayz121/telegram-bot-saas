"""An admin tells the bot whether a raid alarm was right.

False alarm: the lockdown ends, and this group needs one more account before the next alarm
(at most raid_guard.LEARN_MAX more than the setting). Real raid: only recorded. Undo takes
the change back. Kill switch for the learned part: RAID_LEARNING=0.
"""
from datetime import datetime

from .bot_features import raid_guard

KEY = raid_guard.LEARN_KEY


def review(ref, event_id, verdict):
    from sqlalchemy.orm.attributes import flag_modified
    from .models import AuditLog, BotEvent
    if ref.bot_key == "official":
        row = BotEvent.query.filter_by(id=event_id, telegram_group_id=ref.chat_id,
                                       event_type="raid_mode_activated").first()
        attr = "metadata_"
    else:
        row = AuditLog.query.filter_by(id=event_id, group_id=ref.row.id, action_type="raid_mode_activated").first()
        attr = "extra_data"
    if row is None:
        return None
    meta = dict(getattr(row, attr) or {})
    learn = dict(ref.section(KEY))
    extra = raid_guard.learned_extra(ref.settings)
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
        learn["extra"] = extra
        setattr(row, attr, meta)
        flag_modified(row, attr)
        ref.save_section(KEY, learn)
    return {"verdict": verdict, "extra": extra, "max": raid_guard.LEARN_MAX, "metadata": meta}
