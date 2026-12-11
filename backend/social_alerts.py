"""Social alerts: the bot posts in a group when a YouTube channel, RSS feed, X account or
Twitch channel has something new. Works for official and custom bots (group_ref).

social_feeds.py reads the sources and holds the rules it shares with the Discord board;
this file stores alerts and posts to Telegram. run_due() is called by the scheduler loop.

Kill switch: SOCIAL_ALERTS_ENABLED=0 stops checking and posting. Nothing is deleted, and
when it's switched back on only posts from the last 48 hours can be announced.
"""
import logging
from datetime import datetime, timedelta

from . import group_ref, retry_policy
from . import social_feeds as feeds

log = logging.getLogger(__name__)

LIMITS = {"free": 1, "pro": 10, "enterprise": 25}      # alerts switched on, per group
MAX_SAVED = 50
CHECKS_PER_RUN = 40


class AlertError(Exception):
    def __init__(self, message, status=400, code="invalid"):
        super().__init__(message)
        self.message, self.status, self.code = message, status, code


def limit_for(owner_id):
    from .engagement import _is_paid
    from .models import db, User
    user = db.session.get(User, owner_id) if owner_id else None
    return LIMITS.get(user.subscription_tier, LIMITS["pro"]) if _is_paid(user) else LIMITS["free"]


def x_key(owner_id):
    """Only the owner's own key: alerts never spend the platform's X credits."""
    from .twitter_verify import _owner_key
    return _owner_key(owner_id)


def _rows(ref):
    from .models import SocialAlert
    return SocialAlert.query.filter_by(chat_id=ref.chat_id, bot_key=ref.bot_key)


def overview(ref):
    from .models import SocialAlert
    return {"alerts": [a.to_dict() for a in _rows(ref).order_by(SocialAlert.id).all()],
            "limit": limit_for(ref.owner_id), "kinds": feeds.available_kinds(),
            "has_x_key": bool(x_key(ref.owner_id)), "kill_switch": not feeds.enabled(),
            "default_templates": feeds.DEFAULT_TEMPLATES}


def _check_limit(ref, but=None):
    cap = limit_for(ref.owner_id)
    q = _rows(ref).filter_by(active=True)
    if but is not None:
        from .models import SocialAlert
        q = q.filter(SocialAlert.id != but)
    if q.count() >= cap:
        raise AlertError(f"Your plan allows {cap} active alert{'' if cap == 1 else 's'} in this group. "
                         "Pause another one or upgrade.", 403, "PLAN_LIMIT_REACHED")


def _text(value):
    return str(value or "").strip()[:feeds.TEMPLATE_MAX] or None


def _topic(value):
    if value in (None, "", 0, "0"):
        return None
    if not str(value).isdigit():
        raise AlertError("That topic isn't valid.")
    return int(value)


def create(ref, user_id, body):
    from .models import db, SocialAlert
    kind = body.get("kind")
    if kind not in feeds.available_kinds():
        raise AlertError("Choose what to follow.")
    topic, template = _topic(body.get("topic_id")), _text(body.get("template"))
    _check_limit(ref)
    if _rows(ref).count() >= MAX_SAVED:
        raise AlertError(f"This group already has {MAX_SAVED} alerts. Delete one first.")
    try:
        key, name = feeds.resolve(kind, str(body.get("source") or ""), x_key(ref.owner_id))
    except feeds.FeedError as exc:
        raise AlertError(str(exc))
    if _rows(ref).filter_by(kind=kind, source_key=key, topic_id=topic).first():
        raise AlertError(f"This group already follows {name} here.", 409, "duplicate")
    row = SocialAlert(chat_id=ref.chat_id, bot_key=ref.bot_key, owner_user_id=ref.owner_id, created_by=user_id,
                      kind=kind, source_key=key, name=name[:120], topic_id=topic, template=template,
                      next_check_at=datetime.utcnow())
    db.session.add(row)
    db.session.commit()
    return row


def get(ref, alert_id):
    row = _rows(ref).filter_by(id=alert_id).first()
    if row is None:
        raise AlertError("That alert doesn't exist any more.", 404, "not_found")
    return row


def update(ref, row, body):
    from .models import db
    if "topic_id" in body:
        row.topic_id = _topic(body["topic_id"])
    if "template" in body:
        row.template = _text(body["template"])
    if "active" in body and bool(body["active"]) != row.active:
        if body["active"]:
            _check_limit(ref, but=row.id)
            row.seen = None                     # start again from now: no backlog
            row.failures, row.last_error, row.next_check_at = 0, None, datetime.utcnow()
        row.active = bool(body["active"])
    db.session.commit()
    return row


def delete(row):
    from .models import db
    db.session.delete(row)
    db.session.commit()


def send(ref, row, post):
    """(ok, error)."""
    params = {"chat_id": ref.chat_id, "text": feeds.render(row.kind, row.template, row.name, post)}
    if row.topic_id:
        params["message_thread_id"] = row.topic_id
    ok, res = group_ref.telegram_call(ref.token(), "sendMessage", **params)
    return ok, "" if ok else str(res)


def send_test(ref, row):
    ok, error = send(ref, row, feeds.sample_post(row.kind))
    if not ok:
        raise AlertError(retry_policy.friendly(error), 502, "telegram")


# ── Checking ─────────────────────────────────────────────────────────────────

def _failed(row, ref, error, fatal, now):
    """Wait longer after each failure, then pause the alert and tell the owner once."""
    from .models import db
    row.failures = (row.failures or 0) + 1
    row.last_error = str(error)[:300]
    if not fatal and row.failures < feeds.MAX_TRIES:
        row.next_check_at = now + timedelta(minutes=feeds.WAITS_MIN[row.failures - 1])
        db.session.commit()
        return
    row.active = False
    db.session.commit()
    retry_policy.notify_owner(row.owner_user_id, "social_alert", f"Alerts for {row.name} are paused",
                              f"In {ref.title}: {row.last_error} Switch the alert on again when it's fixed.",
                              group_id=row.chat_id, ref=f"social_alert:{row.id}")


def _apply(row, result, now):
    """Announce what's new for one alert. Returns the number of messages sent."""
    from .models import db
    ref = group_ref.get(row.chat_id, row.bot_key)
    if ref is None:
        row.active, row.last_error = False, "The bot is no longer in this group."
        db.session.commit()
        return 0
    if isinstance(result, feeds.FeedError):
        _failed(row, ref, result, result.fatal, now)
        return 0
    new, skipped = feeds.pick_new(row.kind, result, row.seen, now, row.last_posted_at)
    row.seen = feeds.remember(row.seen, skipped)
    sent = 0
    for post in new:
        # Marked before sending: if this process dies here one post is missed, never doubled.
        before = list(row.seen)
        row.seen = feeds.remember(before, [post.id])
        db.session.commit()
        ok, error = send(ref, row, post)
        if not ok:
            row.seen = before
            _failed(row, ref, retry_policy.friendly(error), retry_policy.is_permanent(error), now)
            return sent
        sent += 1
        row.last_posted_at = now
    row.failures, row.last_error = 0, None
    db.session.commit()
    return sent


def run_due(now=None):
    """Check every alert whose time has come. Each source is read once for everyone following it."""
    from .models import db, SocialAlert
    stats = {"checked": 0, "sent": 0}
    if not feeds.enabled():
        return stats
    now = now or datetime.utcnow()
    due = (SocialAlert.query.filter(SocialAlert.active.is_(True), SocialAlert.next_check_at <= now)
           .order_by(SocialAlert.next_check_at).limit(CHECKS_PER_RUN).all())
    claimed = []
    for row in due:
        # The claim: only one process gets to move this row's time forward.
        got = (SocialAlert.query.filter(SocialAlert.id == row.id, SocialAlert.active.is_(True), SocialAlert.next_check_at <= now)
               .update({"next_check_at": now + timedelta(minutes=feeds.EVERY_MIN[row.kind])}, synchronize_session=False))
        db.session.commit()
        if got:
            claimed.append(row.id)
    if not claimed:
        return stats
    rows = SocialAlert.query.filter(SocialAlert.id.in_(claimed)).all()
    keys = {r.id: (r.kind, r.source_key, x_key(r.owner_user_id) if r.kind == "x" else "") for r in rows}
    db.session.commit()                         # no transaction stays open while we wait for websites
    found = feeds.fetch_many(keys.values())
    for row_id, source in keys.items():
        try:
            row = db.session.get(SocialAlert, row_id)
            if row is None or not row.active:
                continue
            stats["checked"] += 1
            stats["sent"] += _apply(row, found[source], now)
        except Exception:  # noqa: BLE001
            db.session.rollback()
            log.exception("social alert %s failed", row_id)
    return stats
