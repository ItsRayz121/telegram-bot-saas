"""Engagement Campaigns — shared core service.

One engine, used by BOTH bot lineages:
  - custom bots  → keyed by group_id (groups.id)
  - official bot → keyed by telegram_group_id (string)

Routes in routes/settings.py (custom) and routes/telegram_groups.py (official)
are thin wrappers that resolve + check ownership, then delegate here. This keeps
campaign logic in one place so custom bots inherit everything the official bot
gets (Bot Lineage Rule).

Phase 1 scope: CRUD + lifecycle + plan gating + submission review + CSV export.
Telegram publishing (Phase 3), bot participation/proof flow (Phase 4),
verification (Phase 5), XP rewards + anti-fraud (Phase 4/6) are added later.
See ENGAGEMENT_CAMPAIGNS_PLAN.md.
"""

import csv
import io
import logging
import os
import time
from datetime import datetime, timedelta

from .models import (
    db,
    EngagementCampaign,
    EngagementCustomField,
    EngagementTask,
    EngagementSubmission,
    SocialIdentity,
    CAMPAIGN_TYPES,
    CAMPAIGN_VERIFICATION_MODES,
    CAMPAIGN_STATUSES,
    CAMPAIGN_FIELD_TYPES,
)

logger = logging.getLogger(__name__)

_PAID_TIERS = {"pro", "enterprise"}

# ── Free-plan caps (premium lifts these) ──────────────────────────────────────
FREE_MAX_ACTIVE_CAMPAIGNS = 1
FREE_MAX_CUSTOM_FIELDS = 3
FREE_MAX_TASKS = 3         # free plans may run up to this many tasks in one campaign (Pro: MAX_TASKS)

# Valid lifecycle transitions for the PATCH `action` verb.
_LIFECYCLE_ACTIONS = {
    "publish": "active",     # draft/paused → active  (actual Telegram post is Phase 3)
    "pause": "paused",       # active → paused
    "reopen": "active",      # paused/closed → active
    "close": "closed",       # any → closed
    "archive": "archived",   # any → archived
}


class EngagementError(Exception):
    """Raised by the service for client-facing errors; routes convert to JSON."""

    def __init__(self, message, status=400, code=None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code

    def to_response(self):
        body = {"error": self.message}
        if self.code:
            body["code"] = self.code
        return body, self.status


# ── Helpers ───────────────────────────────────────────────────────────────────

def _is_paid(user):
    return bool(
        user
        and user.subscription_tier in _PAID_TIERS
        and getattr(user, "subscription_active", True)
    )


def _base_query(scope, group_id=None, telegram_group_id=None):
    q = EngagementCampaign.query
    if scope == "official":
        return q.filter_by(telegram_group_id=str(telegram_group_id))
    return q.filter_by(group_id=group_id)


def _parse_dt(value, field_name):
    if value in (None, ""):
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except Exception:
        raise EngagementError(f"Invalid datetime for {field_name}", 400)


def _coerce_int(value, field_name, *, minimum=None, allow_none=True):
    if value in (None, ""):
        if allow_none:
            return None
        raise EngagementError(f"{field_name} is required", 400)
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise EngagementError(f"{field_name} must be a number", 400)
    if minimum is not None and n < minimum:
        raise EngagementError(f"{field_name} must be >= {minimum}", 400)
    return n


# ── Outbound webhook events ─────────────────────────────────────────────────--

def _fire_campaign_event(campaign, event, extra=None):
    """Fire an outbound webhook event to the campaign OWNER's integrations
    (backend/integrations/dispatcher.py). Best-effort; never raises."""
    if not getattr(campaign, "owner_user_id", None):
        return
    try:
        from flask import current_app
        from .integrations.dispatcher import fire_event
        payload = {
            "campaign_id": campaign.id,
            "title": campaign.title,
            "type": campaign.type,
            "status": campaign.status,
            "group_id": campaign.group_id,
            "telegram_group_id": campaign.telegram_group_id,
        }
        if extra:
            payload.update(extra)
        fire_event(campaign.owner_user_id, event, payload,
                   flask_app=current_app._get_current_object())
    except Exception:
        logger.debug("campaign webhook event %s failed", event, exc_info=True)


def _submission_event(campaign, submission, event):
    _fire_campaign_event(campaign, event, {
        "submission_id": submission.id,
        "task_id": submission.task_id,
        "telegram_user_id": submission.telegram_user_id,
        "telegram_username": submission.telegram_username,
        "status": submission.status,
    })


# ── Read ──────────────────────────────────────────────────────────────────────

def list_campaigns(scope, *, group_id=None, telegram_group_id=None, status=None, limit=200):
    q = _base_query(scope, group_id, telegram_group_id)
    if status:
        q = q.filter(EngagementCampaign.status == status)
    rows = q.order_by(EngagementCampaign.created_at.desc()).limit(limit).all()
    return [c.to_dict(include_fields=True, include_analytics=True) for c in rows]


def get_campaign(campaign_id, scope, *, group_id=None, telegram_group_id=None):
    c = _base_query(scope, group_id, telegram_group_id).filter(
        EngagementCampaign.id == campaign_id
    ).first()
    if not c:
        raise EngagementError("Campaign not found", 404)
    return c


# ── Gating ──────────────────────────────────────────────────────────────────--

def _check_create_gating(user, *, scope, group_id, telegram_group_id, status, verification_mode, platform, field_count, task_count=0):
    """Raise EngagementError(403) if a free/expired user exceeds free limits."""
    if _is_paid(user):
        return

    # Free plans can run a small multi-task campaign; more tasks are premium.
    if task_count > FREE_MAX_TASKS:
        raise EngagementError(
            f"The free plan allows up to {FREE_MAX_TASKS} tasks per campaign. "
            f"Upgrade to Pro or Enterprise for up to {MAX_TASKS}.",
            403, code="FEATURE_REQUIRES_PRO",
        )

    # Link-validity auto-checks are premium.
    if verification_mode == "link":
        raise EngagementError(
            "Link-validity verification requires a Pro or Enterprise subscription.",
            403, code="FEATURE_REQUIRES_PRO",
        )
    if verification_mode == "x_api":
        raise EngagementError(
            "Automatic X verification requires a Pro or Enterprise subscription.",
            403, code="FEATURE_REQUIRES_PRO",
        )
    # 'auto' verification is free ONLY for Telegram join; other platforms are premium.
    if verification_mode == "auto" and platform != "telegram":
        raise EngagementError(
            "Automatic verification for this platform requires a Pro or Enterprise subscription.",
            403, code="FEATURE_REQUIRES_PRO",
        )
    if field_count > FREE_MAX_CUSTOM_FIELDS:
        raise EngagementError(
            f"The free plan allows up to {FREE_MAX_CUSTOM_FIELDS} custom fields per campaign. "
            "Upgrade to Pro for more.",
            403, code="FEATURE_REQUIRES_PRO",
        )
    # Active-campaign cap (only relevant when creating/publishing as active).
    if status == "active":
        active = _base_query(scope, group_id, telegram_group_id).filter(
            EngagementCampaign.status == "active"
        ).count()
        if active >= FREE_MAX_ACTIVE_CAMPAIGNS:
            raise EngagementError(
                f"The free plan allows {FREE_MAX_ACTIVE_CAMPAIGNS} active campaign at a time. "
                "Close it or upgrade to Pro to run more.",
                403, code="FEATURE_REQUIRES_PRO",
            )


# ── Create ──────────────────────────────────────────────────────────────────--

def create_campaign(user, data, *, scope, owner_user_id, group_id=None, telegram_group_id=None):
    data = data or {}

    title = (data.get("title") or "").strip()
    if not title:
        raise EngagementError("Title is required", 400)
    if len(title) > 200:
        title = title[:200]

    ctype = (data.get("type") or "proof_collection").strip()
    if ctype not in CAMPAIGN_TYPES:
        raise EngagementError(f"Invalid campaign type: {ctype}", 400)

    vmode = (data.get("verification_mode") or "manual").strip()
    if vmode not in CAMPAIGN_VERIFICATION_MODES:
        raise EngagementError(f"Invalid verification_mode: {vmode}", 400)

    status = (data.get("status") or "draft").strip()
    if status not in ("draft", "active"):
        raise EngagementError("Campaign can only be created as 'draft' or 'active'", 400)

    platform = (data.get("platform") or None)
    if platform:
        platform = str(platform).strip().lower() or None

    # Deadline: explicit ends_at wins; else derive from duration_hours.
    starts_at = _parse_dt(data.get("starts_at"), "starts_at")
    ends_at = _parse_dt(data.get("ends_at"), "ends_at")
    if not ends_at and data.get("duration_hours"):
        hours = _coerce_int(data.get("duration_hours"), "duration_hours", minimum=1)
        ends_at = (starts_at or datetime.utcnow()) + timedelta(hours=hours)

    fields_in = data.get("custom_fields") or []
    if not isinstance(fields_in, list):
        raise EngagementError("custom_fields must be a list", 400)

    tasks_in = data.get("tasks")
    task_count = len(tasks_in) if isinstance(tasks_in, list) else 0

    _check_create_gating(
        user, scope=scope, group_id=group_id, telegram_group_id=telegram_group_id,
        status=status, verification_mode=vmode, platform=platform,
        field_count=len(fields_in), task_count=task_count,
    )
    # Real-time X auto-verify (raid) is a Pro/Enterprise feature; free owners can
    # still create the raid, just without automatic verification.
    if (((data.get("settings") or {}).get("auto_verify_x"))
            or _tasks_want_autoverify(tasks_in)) and not _is_paid(user):
        raise EngagementError(
            "Automatic X verification requires a Pro or Enterprise subscription.",
            403, code="FEATURE_REQUIRES_PRO",
        )
    if not _is_paid(user) and _task_pro_message(tasks_in):
        raise EngagementError(_task_pro_message(tasks_in), 403, code="FEATURE_REQUIRES_PRO")

    campaign = EngagementCampaign(
        group_id=group_id,
        telegram_group_id=str(telegram_group_id) if telegram_group_id is not None else None,
        owner_user_id=owner_user_id,
        type=ctype,
        platform=platform,
        title=title,
        description=(data.get("description") or None),
        task_url=(data.get("task_url") or None),
        verification_mode=vmode,
        reward_xp=_coerce_int(data.get("reward_xp"), "reward_xp", minimum=0) or 0,
        reward_label=(data.get("reward_label") or None),
        status=status,
        starts_at=starts_at,
        ends_at=ends_at,
        max_participants=_coerce_int(data.get("max_participants"), "max_participants", minimum=1),
        one_per_user=bool(data.get("one_per_user", True)),
        pin_message=bool(data.get("pin_message", True)),
        message_thread_id=_coerce_int(data.get("message_thread_id"), "message_thread_id"),
        settings=_clean_multi_settings(data.get("settings") or {}),
    )
    db.session.add(campaign)
    db.session.flush()  # get campaign.id for fields

    _replace_custom_fields(campaign, fields_in)
    _replace_tasks(campaign, tasks_in)

    db.session.commit()
    _fire_campaign_event(campaign, "campaign.created")
    if campaign.status == "active":
        _fire_campaign_event(campaign, "campaign.published")
    _maybe_publish(campaign)
    return campaign


def _validate_fields(fields_in):
    """Validate raw proof-field dicts → list of normalized kwargs (no DB writes).
    Shared by campaign-level and task-level field creation."""
    if not isinstance(fields_in, list):
        raise EngagementError("custom_fields must be a list", 400)
    out = []
    seen_keys = set()
    for idx, raw in enumerate(fields_in):
        if not isinstance(raw, dict):
            raise EngagementError("Each custom field must be an object", 400)
        label = (raw.get("label") or "").strip()
        if not label:
            raise EngagementError("Each custom field needs a label", 400)
        ftype = (raw.get("field_type") or "text").strip()
        if ftype not in CAMPAIGN_FIELD_TYPES:
            raise EngagementError(f"Invalid field_type: {ftype}", 400)
        key = (raw.get("key") or label).strip().lower().replace(" ", "_")[:64]
        if key in seen_keys:
            key = f"{key}_{idx}"
        seen_keys.add(key)
        example = (raw.get("example") or "").strip()
        out.append(dict(
            key=key,
            label=label[:200],
            field_type=ftype,
            required=bool(raw.get("required", True)),
            order=_coerce_int(raw.get("order"), "order") or idx,
            example=(example[:255] or None),
        ))
    return out


def _replace_custom_fields(campaign, fields_in):
    """Validate + (re)create campaign-level custom fields. Caller commits."""
    for f in campaign.custom_fields.all():
        db.session.delete(f)
    for kw in _validate_fields(fields_in):
        db.session.add(EngagementCustomField(campaign_id=campaign.id, **kw))


_TASK_GOAL_KEYS = ("likes", "retweets", "comments", "quotes", "follows")
MAX_TASKS = 25            # same cap as Guildizer (Discord's button limit)


def _clean_task_settings(raw, ttype, platform):
    """Whitelist + normalise the per-task X options (auto_verify_x, raid_goals) and
    keep any other keys as-is. Only X-capable tasks (a raid, or an X social task)
    keep them."""
    out = dict(raw) if isinstance(raw, dict) else {}
    x_capable = ttype == "raid" or (
        ttype == "social_task" and (platform or "").lower() in ("x", "twitter")
    )
    out.pop("auto_verify_x", None) if not x_capable else None
    goals_in = out.pop("raid_goals", None)
    if x_capable:
        goals = {}
        if isinstance(goals_in, dict):
            for k in _TASK_GOAL_KEYS:
                try:
                    n = int(goals_in.get(k) or 0)
                except (TypeError, ValueError):
                    n = 0
                if n > 0:
                    goals[k] = min(n, 1_000_000)
        if goals:
            out["raid_goals"] = goals
        out["auto_verify_x"] = bool(out.get("auto_verify_x"))
        if not out["auto_verify_x"]:
            out.pop("auto_verify_x")
    return out


def _tasks_want_autoverify(tasks_in):
    """True if any submitted task asks for X auto-verify (a Pro/Enterprise feature)."""
    return isinstance(tasks_in, list) and any(
        isinstance(t, dict) and isinstance(t.get("settings"), dict)
        and t["settings"].get("auto_verify_x")
        for t in tasks_in
    )


def _task_pro_message(tasks_in):
    """The message for the first per-task option that needs a paid plan, else None.
    Free plans keep: manual / honor / screenshot checks and the automatic Telegram join
    check (it costs us nothing). Paid only: link checks, automatic checks for any other
    platform, and automatic X verification (it spends X API credits)."""
    for t in tasks_in if isinstance(tasks_in, list) else []:
        if not isinstance(t, dict):
            continue
        mode = (t.get("verification_mode") or "manual").strip()
        plat = str(t.get("platform") or "").strip().lower()
        if isinstance(t.get("settings"), dict) and t["settings"].get("auto_verify_x"):
            return "Automatic X verification requires a Pro or Enterprise subscription."
        if mode == "link":
            return "Link-validity verification requires a Pro or Enterprise subscription."
        if mode == "x_api":
            return "Automatic X verification requires a Pro or Enterprise subscription."
        if mode == "auto" and plat != "telegram":
            return "Automatic verification for this platform requires a Pro or Enterprise subscription."
    return None


def _replace_tasks(campaign, tasks_in):
    """Validate + (re)create the campaign's sub-tasks and each task's proof
    fields. Caller commits. `tasks_in` None leaves tasks untouched; an empty list
    clears them (back to single-task)."""
    if tasks_in is None:
        return
    if not isinstance(tasks_in, list):
        raise EngagementError("tasks must be a list", 400)
    if len(tasks_in) > MAX_TASKS:
        # Telegram allows at most 100 buttons per message; 25 keeps the picker readable.
        raise EngagementError(f"A campaign can hold at most {MAX_TASKS} tasks.", 400)
    existing = campaign.tasks.all()
    if existing:
        # Deleting a task CASCADE-deletes its submissions at the DB level — refuse
        # to replace tasks once members have started submitting (data-loss guard).
        existing_ids = [t.id for t in existing]
        if EngagementSubmission.query.filter(
            EngagementSubmission.task_id.in_(existing_ids)
        ).first():
            raise EngagementError(
                "This campaign's tasks can't be changed after members have started "
                "submitting. Close it and create a new campaign instead.", 400,
            )
    for t in existing:
        db.session.delete(t)
    db.session.flush()
    for idx, raw in enumerate(tasks_in):
        if not isinstance(raw, dict):
            raise EngagementError("Each task must be an object", 400)
        title = (raw.get("title") or "").strip()
        if not title:
            raise EngagementError("Each task needs a title", 400)
        ttype = (raw.get("type") or "social_task").strip()
        if ttype not in CAMPAIGN_TYPES:
            raise EngagementError(f"Invalid task type: {ttype}", 400)
        tmode = (raw.get("verification_mode") or "manual").strip()
        if tmode not in CAMPAIGN_VERIFICATION_MODES:
            raise EngagementError(f"Invalid verification_mode: {tmode}", 400)
        platform = raw.get("platform")
        platform = (str(platform).strip().lower() or None) if platform else None
        task = EngagementTask(
            campaign_id=campaign.id,
            order=_coerce_int(raw.get("order"), "order") or idx,
            title=title[:200],
            description=(raw.get("description") or None),
            type=ttype,
            platform=platform,
            task_url=(raw.get("task_url") or None),
            verification_mode=tmode,
            reward_xp=_coerce_int(raw.get("reward_xp"), "reward_xp", minimum=0) or 0,
            reward_label=(raw.get("reward_label") or None),
            settings=_clean_task_settings(raw.get("settings"), ttype, platform),
        )
        db.session.add(task)
        db.session.flush()  # need task.id for its fields
        for kw in _validate_fields(raw.get("custom_fields") or []):
            db.session.add(EngagementCustomField(task_id=task.id, **kw))


# ── Update / lifecycle ────────────────────────────────────────────────────────

# Fields a PATCH may edit directly (content edits, distinct from lifecycle action).
_EDITABLE_FIELDS = {
    "title", "description", "task_url", "platform", "reward_xp",
    "reward_label", "starts_at", "ends_at", "max_participants",
    "one_per_user", "pin_message", "verification_mode", "settings",
}


def update_campaign(campaign, data, *, user=None):
    """Apply a content edit and/or a lifecycle `action`. Returns the campaign."""
    data = data or {}

    # Free plans can edit in up to FREE_MAX_TASKS tasks; more is premium.
    if isinstance(data.get("tasks"), list) and len(data["tasks"]) > FREE_MAX_TASKS and not _is_paid(user):
        raise EngagementError(
            f"The free plan allows up to {FREE_MAX_TASKS} tasks per campaign. "
            f"Upgrade to Pro or Enterprise for up to {MAX_TASKS}.",
            403, code="FEATURE_REQUIRES_PRO",
        )
    # Enabling X auto-verify via an edit is Pro/Enterprise too.
    if ((isinstance(data.get("settings"), dict) and data["settings"].get("auto_verify_x"))
            or _tasks_want_autoverify(data.get("tasks"))) and not _is_paid(user):
        raise EngagementError(
            "Automatic X verification requires a Pro or Enterprise subscription.",
            403, code="FEATURE_REQUIRES_PRO",
        )

    if not _is_paid(user) and _task_pro_message(data.get("tasks")):
        raise EngagementError(_task_pro_message(data.get("tasks")), 403, code="FEATURE_REQUIRES_PRO")
    if data.get("verification_mode") == "x_api" and not _is_paid(user):
        raise EngagementError("Automatic X verification requires a Pro or Enterprise subscription.",
                              403, code="FEATURE_REQUIRES_PRO")

    action = data.get("action")
    if action is not None:
        if action not in _LIFECYCLE_ACTIONS:
            raise EngagementError(f"Unknown action: {action}", 400)
        campaign.status = _LIFECYCLE_ACTIONS[action]

    for key in list(data.keys()):
        if key not in _EDITABLE_FIELDS:
            continue
        value = data[key]
        if key in ("starts_at", "ends_at"):
            setattr(campaign, key, _parse_dt(value, key))
        elif key == "reward_xp":
            campaign.reward_xp = _coerce_int(value, "reward_xp", minimum=0) or 0
        elif key == "max_participants":
            campaign.max_participants = _coerce_int(value, "max_participants", minimum=1)
        elif key in ("one_per_user", "pin_message"):
            setattr(campaign, key, bool(value))
        elif key == "verification_mode":
            if value not in CAMPAIGN_VERIFICATION_MODES:
                raise EngagementError(f"Invalid verification_mode: {value}", 400)
            campaign.verification_mode = value
        elif key == "settings":
            campaign.settings = _clean_multi_settings(value or {})
        else:
            setattr(campaign, key, (value or None) if isinstance(value, str) else value)

    if isinstance(data.get("custom_fields"), list):
        _replace_custom_fields(campaign, data["custom_fields"])
    if "tasks" in data:
        _replace_tasks(campaign, data.get("tasks"))

    db.session.commit()
    if action == "publish":
        _fire_campaign_event(campaign, "campaign.published")
        _maybe_publish(campaign)
    elif action == "close":
        _fire_campaign_event(campaign, "campaign.closed")
        try:
            from .engagement_telegram import mark_post_closed
            mark_post_closed(campaign)      # take the participate buttons off the post
        except Exception:
            logger.debug("mark_post_closed hook failed for %s", getattr(campaign, "id", "?"), exc_info=True)
    elif action is None:
        # Pure content edit (no lifecycle change) → refresh the live group post so
        # it reflects the new title/reward/deadline/tasks/leaderboard.
        _maybe_refresh_post(campaign)
    return campaign


def _reset_post_attempts(campaign):
    """Commit the reset BEFORE posting: a failed post rolls the session back,
    which would otherwise throw the reset away and keep auto-retries off."""
    if not campaign.post_attempts:
        return
    from .models import db
    try:
        campaign.post_attempts = 0
        db.session.commit()
    except Exception:
        db.session.rollback()


def _maybe_publish(campaign):
    """Post the campaign to Telegram on first activation (best-effort).

    Posts when the campaign is active and has not yet been delivered
    (post_status != 'posted'); this also auto-retries a previously failed post
    on the next publish/reopen. A successful post sets post_status='posted' so a
    pause→reopen never double-posts. Publishing failures never break the API."""
    if campaign.status != "active":
        return
    if campaign.post_status == "posted" and campaign.telegram_message_id:
        return
    _reset_post_attempts(campaign)  # an owner action: the automatic retries start over
    try:
        from .engagement_telegram import publish_campaign
        publish_campaign(campaign)
    except Exception:
        logger.exception("campaign publish hook failed for %s", getattr(campaign, "id", "?"))


def _maybe_refresh_post(campaign):
    """Re-render the already-posted group announcement after a content edit
    (best-effort). Only for an active, already-posted campaign — we never re-add
    participate buttons to a paused/closed post."""
    if campaign.status != "active" or campaign.post_status != "posted" or not campaign.telegram_message_id:
        return
    try:
        from .engagement_telegram import edit_campaign_post
        edit_campaign_post(campaign)
    except Exception:
        logger.debug("campaign post refresh hook failed for %s", getattr(campaign, "id", "?"), exc_info=True)


def repost_campaign(campaign):
    """Manual 'Post to group' / retry from the dashboard. Re-sends the group
    announcement (even if a previous attempt failed) and returns the campaign.
    Only meaningful for an active campaign."""
    if campaign.status != "active":
        raise EngagementError("Only an active campaign can be posted to the group.", 400)
    from .engagement_telegram import publish_campaign
    _reset_post_attempts(campaign)  # manual retry: the automatic retries start over
    publish_campaign(campaign)
    return campaign


def delete_campaign_post(campaign):
    """Delete the published group announcement from Telegram, then clear the
    post-tracking columns so the dashboard shows 'Not posted' and the admin can
    repost. Raises EngagementError if Telegram refused the delete."""
    if not campaign.telegram_message_id:
        raise EngagementError("This campaign hasn't been posted to the group.", 400)
    from .engagement_telegram import delete_campaign_post as _delete
    ok, error = _delete(campaign)
    if not ok:
        raise EngagementError(error or "Couldn't delete the group post.", 400)
    campaign.telegram_message_id = None
    campaign.post_status = "none"
    campaign.posted_at = None
    campaign.post_error = None
    db.session.commit()
    return campaign


# ── Submissions ───────────────────────────────────────────────────────────────

def list_submissions(campaign, *, status=None, limit=1000):
    q = campaign.submissions
    if status:
        q = q.filter(EngagementSubmission.status == status)
    rows = q.order_by(EngagementSubmission.created_at.desc()).limit(limit).all()
    return [s.to_dict() for s in rows]


def list_user_submissions(scope, telegram_user_id, *, group_id=None, telegram_group_id=None, limit=200):
    """All campaign submissions by one participant within a group (both lineages),
    enriched with the campaign title/type — powers the per-user submission history
    in the member profile. Returns a list of dicts."""
    tg = str(telegram_user_id)
    camp_ids = [
        c.id for c in _base_query(scope, group_id, telegram_group_id)
        .with_entities(EngagementCampaign.id).all()
    ]
    if not camp_ids:
        return []
    rows = (
        EngagementSubmission.query
        .filter(EngagementSubmission.campaign_id.in_(camp_ids))
        .filter(EngagementSubmission.telegram_user_id == tg)
        .order_by(EngagementSubmission.created_at.desc())
        .limit(limit).all()
    )
    by_id = {c.id: c for c in EngagementCampaign.query.filter(EngagementCampaign.id.in_(camp_ids)).all()}
    out = []
    for s in rows:
        d = s.to_dict()
        c = by_id.get(s.campaign_id)
        d["campaign_title"] = c.title if c else None
        d["campaign_type"] = c.type if c else None
        d["reward_xp"] = c.reward_xp if c else 0
        out.append(d)
    return out


def get_submission_file(campaign, submission_id):
    """Return (bytes, content_type) for a submission's uploaded screenshot/photo,
    or None if there is no file or it can't be fetched. Validates the submission
    belongs to this campaign so one group's owner can't read another's proof.

    The image is stored only as a Telegram file_id; this downloads it through the
    campaign's own lineage bot so the dashboard can finally display it.
    """
    sub = EngagementSubmission.query.filter_by(
        id=submission_id, campaign_id=campaign.id
    ).first()
    if not sub:
        raise EngagementError("Submission not found", 404)
    if not sub.file_id:
        return None
    from .engagement_telegram import fetch_submission_file
    return fetch_submission_file(campaign, sub.file_id)


def review_submission(campaign, submission_id, action, *, reviewed_by=None, reason=None, expected_status=None):
    """Approve or reject a submission. On approve we credit XP idempotently
    (guarded by EngagementSubmission.rewarded) and the verified row is what the
    winner picker / giveaway pool draws from. On reject we credit nothing and
    store the reason. Either way we DM the participant the outcome (best-effort,
    recorded on the submission)."""
    sub = EngagementSubmission.query.filter_by(
        id=submission_id, campaign_id=campaign.id
    ).first()
    if not sub:
        raise EngagementError("Submission not found", 404)
    if action not in ("approve", "reject"):
        raise EngagementError(f"Unknown review action: {action}", 400)
    new_status = "verified" if action == "approve" else "rejected"
    if expected_status is not None:
        # Compare-and-set: the decision is only applied if the submission is still in
        # the state the reviewer was looking at. The check lives in the UPDATE itself,
        # so two admins (or a double click / retry) cannot both decide the same
        # submission - the loser gets a 409 and nothing is changed, rewarded or sent.
        changed = EngagementSubmission.query.filter_by(
            id=sub.id, campaign_id=campaign.id, status=expected_status,
        ).update({
            "status": new_status,
            "reviewed_by": str(reviewed_by) if reviewed_by is not None else None,
            "review_reason": (reason or None),
            "reviewed_at": datetime.utcnow(),
        }, synchronize_session=False)
        if not changed:
            db.session.rollback()
            current = EngagementSubmission.query.filter_by(id=sub.id).first()
            raise EngagementError(
                f"This submission was already {current.status if current else 'changed'} - reload to see the latest.",
                409, code="STALE_SUBMISSION",
            )
        db.session.commit()
        db.session.refresh(sub)
    else:
        sub.status = new_status
        sub.reviewed_by = str(reviewed_by) if reviewed_by is not None else None
        sub.review_reason = (reason or None)
        sub.reviewed_at = datetime.utcnow()
        db.session.commit()
    if action == "approve":
        award_submission(campaign, sub)  # credits XP, then commits
        _refresh_post_progress(campaign)  # update the live quota countdown
    _notify_review(campaign, sub, approved=(action == "approve"), reason=reason)
    _submission_event(
        campaign, sub,
        "campaign.submission.verified" if action == "approve" else "campaign.submission.rejected",
    )
    return sub


def _notify_review(campaign, submission, *, approved, reason=None):
    """DM the participant the review outcome. Best-effort; never raises."""
    try:
        from .engagement_telegram import notify_submission_review
        allow_resubmit = bool((campaign.settings or {}).get("allow_resubmit"))
        notify_submission_review(
            campaign, submission, approved=approved,
            reason=reason, allow_resubmit=allow_resubmit,
        )
    except Exception:
        logger.debug("review notification failed", exc_info=True)


def _sibling_campaign_ids(campaign):
    """All campaign ids in the same group (same lineage) — the dedup scope."""
    q = EngagementCampaign.query.with_entities(EngagementCampaign.id)
    if campaign.group_id:
        q = q.filter(EngagementCampaign.group_id == campaign.group_id)
    else:
        q = q.filter(EngagementCampaign.telegram_group_id == campaign.telegram_group_id)
    return [row[0] for row in q.all()]


# Proof field types whose values must be unique across participants.
_DEDUP_FIELD_TYPES = {"uid", "wallet", "tx_hash", "username", "url"}


def detect_duplicate(campaign, answers, file_hash, fields=None):
    """Return (is_dup, reason) if a normalized proof value or screenshot hash has
    already been used by another participant in this group. Anti-farming guard.
    `fields` defaults to the campaign's fields; pass a task's fields for a
    multi-task submission."""
    answers = answers or {}
    if fields is None:
        fields = campaign.custom_fields.all()
    # Build the set of (key → normalized value) we care about.
    dedup_keys = {
        f.key for f in fields if f.field_type in _DEDUP_FIELD_TYPES
    }
    values = {
        (answers.get(k) or "").strip().lower()
        for k in dedup_keys
        if (answers.get(k) or "").strip()
    }
    if not values and not file_hash:
        return False, None

    sib_ids = _sibling_campaign_ids(campaign)
    if not sib_ids:
        return False, None

    existing = EngagementSubmission.query.filter(
        EngagementSubmission.campaign_id.in_(sib_ids)
    ).all()
    for s in existing:
        if file_hash and s.file_hash and s.file_hash == file_hash:
            return True, "Duplicate screenshot already submitted"
        payload = s.payload or {}
        s_values = {str(v).strip().lower() for v in payload.values() if str(v).strip()}
        if values & s_values:
            return True, "Duplicate proof value already submitted"
    return False, None


def log_suspicious(campaign_id, telegram_user_id, reason):
    """Record a duplicate/fraud signal for admin review. Best-effort."""
    try:
        from .models import SuspiciousActivity
        db.session.add(SuspiciousActivity(
            user_id=None,
            event_type="engagement_duplicate",
            reason=(reason or "duplicate")[:255],
            event_metadata={"campaign_id": campaign_id, "telegram_user_id": str(telegram_user_id)},
        ))
        db.session.commit()
    except Exception:
        logger.debug("log_suspicious failed", exc_info=True)
        try:
            db.session.rollback()
        except Exception:
            pass


def _x_post_autoverify(campaign, spec, spec_fields, answers, tg_user_id, telegram_username):
    """"verified" iff the submitted X post exists, was written by this member's X
    handle and is newer than the campaign start; otherwise "pending" (manual review)."""
    from . import twitter_verify
    from .models import User
    # Backstop: the platform's X credits are only spent for a paid owner.
    if not _is_paid(db.session.get(User, campaign.owner_user_id)):
        return "pending"
    if not twitter_verify.enabled(campaign.owner_user_id):
        return "pending"
    urls = [v for v in (answers or {}).values()
            if isinstance(v, str) and twitter_verify.extract_tweet_id(v)]
    if not urls:
        return "pending"
    # The member's own X handle: the one they saved first, else one typed in a username
    # field. NEVER the post's author - that would let anyone submit somebody else's post.
    typed = _extract_x_handle(answers, spec_fields, None) or (answers or {}).get("x_handle")
    if typed and social_handle_taken(tg_user_id, _normalize_handle(typed), "x"):
        typed = None
    handle = saved_x_handle(tg_user_id) or typed
    if not handle:
        return "pending"
    # One post pays once: the same post can't be re-sent (e.g. with "max per person" above 1).
    from .models import EngagementSubmission
    for u in urls:
        tid_ = twitter_verify.extract_tweet_id(u)
        used = EngagementSubmission.query.filter(
            EngagementSubmission.campaign_id == campaign.id,
            EngagementSubmission.status != "rejected",
            db.cast(EngagementSubmission.payload, db.Text).like(f"%{tid_}%"),
        ).first()
        if used is not None:
            return "pending"
    for u in urls:
        st, _ = twitter_verify.verify_post(u, handle, since=campaign.starts_at,
                                           owner_user_id=campaign.owner_user_id)
        if st != "verified":
            return "pending"
    if not saved_x_handle(tg_user_id):
        set_social_handle(tg_user_id, handle, "x")
    return "verified"


def _task_x_autoverify_on(task):
    if os.environ.get("TASK_X_AUTOVERIFY_ENABLED", "1").strip().lower() in ("0", "false", "no", "off"):
        return False
    s = task.settings or {}
    return bool(s.get("auto_verify_x") and s.get("raid_goals")
                and (task.type == "raid" or (task.platform or "").lower() in ("x", "twitter")))


def saved_x_handle(telegram_user_id):
    """The X handle this person saved once (SocialIdentity, shared across every
    group and bot); None if unset."""
    try:
        return get_social_handle(telegram_user_id, "x")
    except Exception:
        return None


# ── Member-facing task buttons (short label, link + Verify panel) ──────────────

_GOAL_LABEL = {"follows": "🐦 Follow on X", "retweets": "🔁 Repost on X", "comments": "💬 Comment on X",
               "quotes": "🔁 Quote on X", "likes": "❤️ Like on X"}
_PLATFORM_NAME = {"x": "X", "twitter": "X", "telegram": "Telegram", "discord": "Discord", "youtube": "YouTube",
                  "instagram": "Instagram", "tiktok": "TikTok", "facebook": "Facebook", "reddit": "Reddit",
                  "linkedin": "LinkedIn", "medium": "Medium"}
_LABEL_MAX = 28


def task_button_label(task):
    """A short button label for a task, with no XP (XP is shown once it is earned).
    The owner's own `settings.button_label` wins; otherwise it is derived from what the
    task checks ("🐦 Follow on X", "✈️ Join Telegram") or, failing that, the title's
    first words. Telegram buttons are cut off on phones, so keep it short."""
    s = task.settings or {}
    custom = str(s.get("button_label") or "").strip()
    if custom:
        return custom[:_LABEL_MAX]
    platform = (task.platform or "").lower()
    goals = [k for k in _TASK_GOAL_KEYS if (s.get("raid_goals") or {}).get(k)]
    x_task = task.type == "raid" or platform in ("x", "twitter")
    if x_task and len(goals) == 1:
        return _GOAL_LABEL[goals[0]]
    if x_task and goals:
        return "🐦 X task"
    title = (task.title or "").strip()
    low = title.lower()
    pname = _PLATFORM_NAME.get(platform)
    word = ("channel" if "channel" in low else "community" if "community" in low
            else "group" if "group" in low else "")
    if low.startswith("join") and pname:
        return f"{'✈️ ' if platform == 'telegram' else ''}Join {pname}{' ' + word if word else ''}"[:_LABEL_MAX]
    for verb, label in (("follow", "Follow"), ("subscribe", "Subscribe"), ("retweet", "Repost"),
                        ("repost", "Repost"), ("like", "Like"), ("comment", "Comment")):
        if low.startswith(verb) and pname:
            return f"{'🐦 ' if platform in ('x', 'twitter') else ''}{label} on {pname}"[:_LABEL_MAX]
    cut = title.split(":")[0].split(" – ")[0].split(" - ")[0].strip() or title
    return cut if len(cut) <= _LABEL_MAX else cut[:_LABEL_MAX - 1].rstrip() + "…"


def task_panel_kind(campaign, task):
    """How a task can be completed with buttons alone: "x" (open on X, then Verify, checked
    live through the X API), "join" (join the group/channel, then Verify, checked by the
    bot), or None (needs typed / uploaded proof - the normal proof flow). Only tasks whose
    proof fields are at most an X/Telegram username qualify, because the panel cannot
    collect anything else."""
    try:
        fields = task.custom_fields.all()
    except Exception:
        return None
    if any(f.field_type != "username" for f in fields):
        return None
    if _task_x_autoverify_on(task):
        try:
            from . import twitter_verify
            if twitter_verify.enabled(campaign.owner_user_id):
                return "x"
        except Exception:
            return None
        return None
    if task.verification_mode == "auto":
        return "join"
    return None


def check_task_x(campaign, task, handle):
    """Run the live X check for one member without creating a submission.
    Returns {"overall": "verified"|"pending", "results": {goal: {status, detail}}}.
    Never raises; any problem is "pending"."""
    try:
        from types import SimpleNamespace
        from . import twitter_verify
        shim = SimpleNamespace(owner_user_id=campaign.owner_user_id, settings=task.settings or {},
                               task_url=task.task_url or campaign.task_url)
        return twitter_verify.verify_raid(shim, handle)
    except Exception:
        logger.info("check_task_x failed for task %s", getattr(task, "id", "?"), exc_info=True)
        return {"overall": "pending", "results": {}}


RECHECK_MIN_AGE_S = 90        # give X a moment to show the action before the first re-check
RECHECK_WINDOW_MIN = 30       # then keep trying for this long (one try per scheduler run)


DELETED_CHECK_AFTER_H = 24


def flag_deleted_x_posts(limit=20):
    """~24 h after an X-API-verified submission, look once more: if the X post is gone,
    FLAG the submission for the admin ("deleted after verification"). Never changes the
    status and never takes XP back - a human decides. Each run looks at a 6-minute slice
    (it runs every 5 min), so every submission is checked about once. Returns how many
    were flagged. Never raises. Kill switch: X_API_VERIFY_ENABLED=0."""
    if os.environ.get("X_API_VERIFY_ENABLED", "1").strip().lower() in ("0", "false", "no", "off"):
        return 0
    from . import twitter_verify
    now = datetime.utcnow()
    hi = now - timedelta(hours=DELETED_CHECK_AFTER_H)
    flagged_n = 0
    try:
        subs = (EngagementSubmission.query
                .filter(EngagementSubmission.status == "verified",
                        EngagementSubmission.flagged.is_(False),
                        EngagementSubmission.created_at >= hi - timedelta(minutes=6),
                        EngagementSubmission.created_at < hi)
                .limit(limit * 3).all())
    except Exception:
        db.session.rollback()
        logger.exception("flag_deleted_x_posts query failed")
        return 0
    checked = 0
    for sub in subs:
        if checked >= limit:
            break
        try:
            campaign = EngagementCampaign.query.get(sub.campaign_id)
            task = EngagementTask.query.get(sub.task_id) if sub.task_id else None
            spec = task or campaign
            if not campaign or spec.verification_mode != "x_api":
                continue
            urls = [v for v in (sub.payload or {}).values()
                    if isinstance(v, str) and twitter_verify.extract_tweet_id(v)]
            for u in urls:
                checked += 1
                if twitter_verify.post_exists(u, owner_user_id=campaign.owner_user_id) is False:
                    sub.flagged = True
                    sub.flag_reason = "X post was deleted after it was verified"
                    db.session.commit()
                    log_suspicious(campaign.id, sub.telegram_user_id, sub.flag_reason)
                    flagged_n += 1
                    break
        except Exception:
            db.session.rollback()
            logger.info("deleted-post check failed for submission %s", getattr(sub, "id", "?"), exc_info=True)
    return flagged_n


def recheck_pending_x_tasks(limit=20):
    """Re-verify task submissions that were left pending because X had not shown the
    action yet when the member submitted (it can lag by a minute or two).

    Only submissions younger than RECHECK_WINDOW_MIN are retried - one try per run
    (every 5 min), so at most ~6 X calls per submission; after that they wait for a
    human. Upgrade-only, exactly like the submit path: never rejects, never touches a
    flagged (duplicate) submission. Returns how many were verified. Never raises.
    Kill switch: TASK_X_AUTOVERIFY_ENABLED=0."""
    if os.environ.get("TASK_X_AUTOVERIFY_ENABLED", "1").strip().lower() in ("0", "false", "no", "off"):
        return 0
    from types import SimpleNamespace
    from . import twitter_verify
    now = datetime.utcnow()
    done = 0
    try:
        subs = (EngagementSubmission.query
                .filter(EngagementSubmission.status == "pending",
                        EngagementSubmission.task_id.isnot(None),
                        EngagementSubmission.flagged.is_(False),
                        EngagementSubmission.created_at >= now - timedelta(minutes=RECHECK_WINDOW_MIN),
                        EngagementSubmission.created_at <= now - timedelta(seconds=RECHECK_MIN_AGE_S))
                .order_by(EngagementSubmission.created_at.asc()).limit(limit * 3).all())
    except Exception:
        logger.exception("recheck_pending_x_tasks query failed")
        return 0
    deadline = time.monotonic() + 100   # stay inside the scheduler's 150 s job timeout
    checked = 0
    for sub in subs:
        if checked >= limit or time.monotonic() > deadline:
            break
        try:
            task = EngagementTask.query.get(sub.task_id)
            campaign = EngagementCampaign.query.get(sub.campaign_id)
            # A member who submitted while the campaign was open still gets the automatic re-check
            # after it ended: not being able to confirm them is our limit, never theirs.
            if (not task or not campaign or campaign.status in ("draft", "archived")
                    or not _task_x_autoverify_on(task)):
                continue
            if not twitter_verify.enabled(campaign.owner_user_id):
                continue
            typed = None
            for f in task.custom_fields.all():
                if f.field_type == "username" and (sub.payload or {}).get(f.key):
                    typed = (sub.payload or {}).get(f.key)
                    break
            if typed and social_handle_taken(sub.telegram_user_id, _normalize_handle(typed), "x"):
                typed = None
            handle = typed or saved_x_handle(sub.telegram_user_id)
            if not handle:
                continue
            checked += 1
            shim = SimpleNamespace(owner_user_id=campaign.owner_user_id, settings=task.settings or {},
                                   task_url=task.task_url or campaign.task_url)
            if twitter_verify.verify_raid(shim, handle).get("overall") != "verified":
                continue
            # Compare-and-set so a human decision (or another worker) made meanwhile wins.
            changed = EngagementSubmission.query.filter_by(id=sub.id, status="pending").update({
                "status": "verified", "reviewed_by": "auto-x",
                "review_reason": "Auto-verified on X (re-check)", "reviewed_at": datetime.utcnow(),
            }, synchronize_session=False)
            db.session.commit()
            if not changed:
                continue
            db.session.refresh(sub)
            award_submission(campaign, sub)
            _refresh_post_progress(campaign)
            _notify_review(campaign, sub, approved=True)
            _submission_event(campaign, sub, "campaign.submission.verified")
            done += 1
        except Exception:
            db.session.rollback()
            logger.info("x task re-check failed for submission %s", getattr(sub, "id", "?"), exc_info=True)
    return done


def _extract_x_handle(answers, fields, telegram_username=None):
    """Find the participant's X/Twitter @handle among their submitted proof fields,
    so raid auto-verify can match them against likers / retweeters / followers.
    Prefers a 'username'-typed field, then any field whose key/label hints at X.
    Never falls back to the Telegram username (different namespace)."""
    answers = answers or {}
    for f in (fields or []):
        if getattr(f, "field_type", None) == "username" and answers.get(f.key):
            return answers.get(f.key)
    _HINTS = ("twitter", "x_user", "xuser", "x_handle", "handle", "username")
    for f in (fields or []):
        label = (getattr(f, "label", "") or "").lower()
        key = (getattr(f, "key", "") or "").lower()
        if any(h in label or h in key for h in _HINTS) and answers.get(f.key):
            return answers.get(f.key)
    return None


def create_submission(campaign, *, telegram_user_id, telegram_username=None,
                      answers=None, file_id=None, file_hash=None, forced_status=None,
                      task_id=None):
    """Shared submission pipeline used by BOTH the bot DM flow and the Mini App
    API. Validates window + one-per-user, decides status by verification mode,
    runs dedup, creates the row, logs fraud signals, and awards XP on verify.

    For a multi-task campaign, `task_id` selects the sub-task; the task's own
    verification_mode / platform / proof fields / reward then govern the
    submission. For a legacy single-task campaign, task_id is None and the
    campaign-level config is used.

    Returns (submission, error_message). error_message is a user-facing string
    when the submission was rejected (closed / duplicate / invalid link)."""
    from .models import EngagementSubmission, OfficialMember
    from .engagement_verify import validate_link_payload, validate_field_value

    tg_user_id = str(telegram_user_id)
    answers = answers or {}

    if not campaign.is_open:
        return None, "This campaign is closed. The submission window has ended."

    # Resolve the task (spec source) for a multi-task campaign.
    task = None
    if task_id is not None:
        task = EngagementTask.query.filter_by(id=task_id, campaign_id=campaign.id).first()
        if not task:
            return None, "That task is no longer available."
    elif campaign.tasks.count() > 0:
        return None, "Please choose a task to complete."

    # `spec` is the task (multi-task) or the campaign (legacy single-task).
    spec = task or campaign
    spec_fields = (task.custom_fields if task else campaign.custom_fields).all()

    allow_resubmit = bool((campaign.settings or {}).get("allow_resubmit"))
    if campaign.one_per_user:
        dupe = EngagementSubmission.query.filter_by(
            campaign_id=campaign.id, task_id=task_id, telegram_user_id=tg_user_id
        ).order_by(EngagementSubmission.created_at.desc()).first()
        # A prior rejected attempt may be resubmitted only if the campaign allows it.
        if dupe and not (dupe.status == "rejected" and allow_resubmit):
            return None, "You have already submitted for this task."
    else:
        _mn, _mx = submission_limits(campaign)
        if _mx and member_submission_count(campaign.id, task_id, tg_user_id) >= _mx:
            return None, f"You've reached the limit of {_mx} submissions for this task."

    # Per-field validation (also covers the Mini App path, which doesn't validate
    # field-by-field like the bot DM flow does). Screenshots validated elsewhere.
    for f in spec_fields:
        if f.field_type == "screenshot":
            continue
        raw = answers.get(f.key)
        if raw in (None, ""):
            if f.required:
                return None, f"Please provide: {f.label}"
            continue
        ok, normalized, err = validate_field_value(f.field_type, raw, platform=spec.platform)
        if not ok:
            return None, err
        answers[f.key] = normalized

    scope = "official" if campaign.telegram_group_id else "custom"
    member_id = None
    if scope == "official":
        m = OfficialMember.query.filter_by(
            telegram_group_id=campaign.telegram_group_id, telegram_user_id=tg_user_id,
        ).first()
        member_id = m.id if m else None

    # Status by verification mode (of the task when multi-task, else the campaign).
    if forced_status:
        status = forced_status
    elif spec.verification_mode == "honor":
        status = "verified"
    elif spec.verification_mode == "link":
        ok, reason = validate_link_payload(spec, answers)
        if not ok:
            return None, reason
        status = "verified"
    elif spec.verification_mode == "x_api":
        # Valid X link required up front (same shape/existence check as "link"), then the
        # X API upgrade below. Never auto-rejects on uncertainty: stays pending.
        ok, reason = validate_link_payload(spec, answers)
        if not ok:
            return None, reason
        status = "pending"
        if os.environ.get("X_API_VERIFY_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off"):
            try:
                status = _x_post_autoverify(campaign, spec, spec_fields, answers, tg_user_id, telegram_username)
            except Exception:
                logger.info("x_api post verify failed for campaign %s", campaign.id, exc_info=True)
    else:
        status = "pending"

    # X raid auto-verify (Pro/Enterprise): when the campaign has it enabled and a
    # key is configured, try to confirm the participant actually performed the
    # selected actions and upgrade pending → verified. Purely additive: it only
    # ever upgrades on a positive match and never auto-rejects (uncertainty stays
    # pending for manual review). See twitter_verify for the safety contract.
    if status == "pending" and campaign.type == "raid" and (campaign.settings or {}).get("auto_verify_x"):
        try:
            from . import twitter_verify
            if twitter_verify.enabled(campaign.owner_user_id):
                handle = _extract_x_handle(answers, spec_fields, telegram_username)
                if handle and twitter_verify.verify_raid(campaign, handle).get("overall") == "verified":
                    status = "verified"
        except Exception:
            logger.info("x raid auto-verify failed for campaign %s", campaign.id, exc_info=True)

    # Same upgrade-only X check for a TASK inside a multi-task campaign that has
    # "Auto-verify on X" on (per-task settings). Kill switch: TASK_X_AUTOVERIFY_ENABLED=0.
    if status == "pending" and task is not None and _task_x_autoverify_on(task):
        try:
            from . import twitter_verify
            from types import SimpleNamespace
            if twitter_verify.enabled(campaign.owner_user_id):
                typed = _extract_x_handle(answers, spec_fields, telegram_username)
                if typed and social_handle_taken(tg_user_id, _normalize_handle(typed), "x"):
                    typed = None   # linked to another account -> never auto-verify it
                handle = typed or saved_x_handle(tg_user_id)
                if typed and not saved_x_handle(tg_user_id):
                    set_social_handle(tg_user_id, typed, "x")   # remember it for next time
                shim = SimpleNamespace(
                    owner_user_id=campaign.owner_user_id,
                    settings=task.settings or {},
                    task_url=task.task_url or campaign.task_url,
                )
                if handle and twitter_verify.verify_raid(shim, handle).get("overall") == "verified":
                    status = "verified"
        except Exception:
            logger.info("x task auto-verify failed for task %s", task.id, exc_info=True)

    # Anti-fraud: duplicate proof / screenshot (dedup against the spec's fields).
    flagged, flag_reason = detect_duplicate(campaign, answers, file_hash, fields=spec_fields)
    if flagged:
        status = "pending"  # never auto-verify/reward a duplicate

    sub = EngagementSubmission(
        campaign_id=campaign.id,
        task_id=task_id,
        telegram_user_id=tg_user_id,
        telegram_username=telegram_username,
        member_id=member_id,
        scope=scope,
        status=status,
        payload=answers,
        file_id=file_id,
        file_hash=file_hash,
        flagged=flagged,
        flag_reason=flag_reason,
    )
    db.session.add(sub)
    db.session.commit()

    if flagged:
        log_suspicious(campaign.id, tg_user_id, flag_reason)
    if status == "verified":
        award_submission(campaign, sub)

    _submission_event(campaign, sub, "campaign.submission.created")
    if sub.status == "verified":
        _submission_event(campaign, sub, "campaign.submission.verified")
        _refresh_post_progress(campaign)

    return sub, None


def _refresh_post_progress(campaign):
    """Best-effort: nudge the live quota countdown in the group post after a
    submission verifies. No-op unless the campaign shows a target block (the
    refresh function self-guards and throttles)."""
    try:
        from .engagement_telegram import refresh_post_progress
        refresh_post_progress(campaign)
    except Exception:
        logger.debug("post-progress refresh failed for %s", getattr(campaign, "id", "?"), exc_info=True)


def _unpaid_action_xp(campaign, submission):
    """Per-action XP raids pay only for actions that actually passed, and only once
    the submission is approved/verified. An action counts when it is 'verified', or
    'manual' (admin accepted it by approving). Failed / not-yet-done actions pay
    nothing now; they pay later (top-up) if the member completes them. Returns the
    {action: xp} not yet recorded in payload['xp_awarded']."""
    if submission.status != "verified":
        return {}
    payload = submission.payload or {}
    if submission.rewarded and "xp_awarded" not in payload:
        return {}  # paid in full under the old rules before per-action tracking

    acts = payload.get("actions") or {}
    paid = payload.get("xp_awarded") or {}
    out = {}
    for action, xp in action_xp_map(campaign).items():
        if action in paid:
            continue
        if (acts.get(action) or {}).get("status") in ("verified", "manual"):
            out[action] = xp
    return out


def award_submission(campaign, submission):
    """Idempotently grant the reward_xp to the submitter — the task's reward for a
    multi-task submission, else the campaign's. Best-effort: never raises, guarded
    by submission.rewarded so it can't double-award. Lineage-aware (custom →
    Member ledger, official → OfficialMember ledger)."""
    reward = campaign_reward_xp(campaign)
    unpaid = None  # {action: xp} still to pay, only for per-action XP raids
    if submission.task_id:
        task = EngagementTask.query.get(submission.task_id)
        reward = submission_reward(campaign, submission.task_id, submission.telegram_user_id,
                                   task.reward_xp if task else 0, exclude_id=submission.id)
    elif action_xp_map(campaign):
        unpaid = _unpaid_action_xp(campaign, submission)
        reward = sum(unpaid.values())
    else:
        reward = submission_reward(campaign, None, submission.telegram_user_id, reward,
                                   exclude_id=submission.id)
    if (submission.rewarded and unpaid is None) or not reward:
        return
    try:
        if campaign.group_id:  # custom lineage
            from .database import DatabaseManager
            DatabaseManager.add_xp(
                campaign.group_id, submission.telegram_user_id,
                reward, submission.telegram_username,
            )
        else:  # official lineage
            from .models import OfficialMember, XpEvent, TelegramGroup
            m = OfficialMember.query.filter_by(
                telegram_group_id=campaign.telegram_group_id,
                telegram_user_id=str(submission.telegram_user_id),
            ).first()
            if m:
                m.xp = (m.xp or 0) + reward
                m.xp_1d = (m.xp_1d or 0) + reward
                m.xp_7d = (m.xp_7d or 0) + reward
                m.xp_30d = (m.xp_30d or 0) + reward
                from .bot_features.levels import level_from_xp, role_for_level
                m.level = level_from_xp(m.xp)
                _tg = TelegramGroup.query.filter_by(telegram_group_id=campaign.telegram_group_id).first()
                m.role = role_for_level(((_tg.settings if _tg else None) or {}).get("levels", {}).get("roles", []), m.level)
                db.session.flush()
                db.session.add(XpEvent(
                    scope="official", member_id=m.id,
                    amount=reward, reason=f"campaign:{campaign.id}",
                ))
        if unpaid is not None:
            from sqlalchemy.orm.attributes import flag_modified
            payload = dict(submission.payload or {})
            paid = dict(payload.get("xp_awarded") or {})
            paid.update(unpaid)
            payload["xp_awarded"] = paid
            submission.payload = payload
            flag_modified(submission, "payload")
        submission.rewarded = True
        db.session.commit()
    except Exception:
        logger.exception("award_submission failed for submission %s", getattr(submission, "id", "?"))
        try:
            db.session.rollback()
        except Exception:
            pass


# ── Per-action verify flow (Engagement V3) ────────────────────────────────────
# Raids / X social-tasks where the member does each action (Like/Repost/Comment/
# Quote/Follow) in the bot DM and taps Verify. One submission per (campaign,user),
# with each action's status stored in payload["actions"]. Likes auto-accept (X has
# no likers endpoint); the rest verify live via twitterapi.io for Pro/Enterprise
# owners, or fall back to manual review for free owners.

# Campaign goal-key (plural) → twitter_verify canonical action (singular).
GOAL_ACTIONS = [
    ("likes", "like"), ("retweets", "retweet"), ("comments", "comment"),
    ("quotes", "quote"), ("follows", "follow"),
]
GOAL_TO_ACTION = dict(GOAL_ACTIONS)
# Actions that can never be auto-verified (no read endpoint) → behavioural gate.
# These can't be proven via the API (X has no likers endpoint), so instead of
# blindly auto-accepting we require the participant to actually OPEN the post
# (tap the action button, which stamps opened_at) and let it SOAK for a few
# seconds before they may Verify — killing the "tap Verify without doing anything"
# abuse. See record_action_open + the like branch of verify_user_action.
AUTO_ACCEPT_ACTIONS = {"like"}
# Golden-period: seconds a user must wait between verify attempts on one action.
ACTION_RETRY_COOLDOWN_DEFAULT = 30
# Verify misses before a provable action (retweet/comment/quote/follow) is sent to
# manual review instead of failing: pass, one retry after the cooldown, then review.
ACTION_MAX_ATTEMPTS = 2
# Like soak: seconds that must pass AFTER the user opens the post before a like
# can be confirmed (per-campaign overridable via settings.like_soak_seconds).
LIKE_SOAK_SECONDS = 30


def _normalize_handle(value):
    try:
        from . import twitter_verify
        return twitter_verify.normalize_handle(value)
    except Exception:
        v = (value or "").strip().lstrip("@")
        return v or None


def _ensure_social_table():
    """Self-heal: create social_identities if a deploy shipped this code before the
    migration created the table (the per-action raid flow is the first thing to
    touch it, so a missing table would silently kill 'Join Raid'). Idempotent."""
    try:
        db.session.rollback()
    except Exception:
        pass
    try:
        SocialIdentity.__table__.create(bind=db.engine, checkfirst=True)
        return True
    except Exception:
        logger.exception("could not ensure social_identities table")
        return False


def get_social_handle(telegram_user_id, platform="x"):
    """The stored handle for this user+platform, or None — so the bot asks once."""
    try:
        row = SocialIdentity.query.filter_by(
            telegram_user_id=str(telegram_user_id), platform=platform
        ).first()
    except Exception:
        # Table not there yet on this deploy → create it and treat as "no handle".
        if not _ensure_social_table():
            return None
        return None
    return row.handle if row else None


HANDLE_TAKEN = "__taken__"   # set_social_handle result: linked to a different account


def social_handle_taken(telegram_user_id, norm_handle, platform="x"):
    """True if a DIFFERENT Telegram account already holds this handle. One handle can
    only be linked to one account, so a single X account can't farm XP through
    several Telegram accounts. Kill switch: SOCIAL_HANDLE_UNIQUE=0."""
    if os.environ.get("SOCIAL_HANDLE_UNIQUE", "1").strip().lower() in ("0", "false", "no", "off"):
        return False
    try:
        return SocialIdentity.query.filter(
            SocialIdentity.platform == platform,
            db.func.lower(SocialIdentity.handle) == (norm_handle or "").lower(),
            SocialIdentity.telegram_user_id != str(telegram_user_id),
        ).first() is not None
    except Exception:
        db.session.rollback()
        return False


def set_social_handle(telegram_user_id, handle, platform="x"):
    """Upsert the user's handle (normalized). Returns the stored handle or None if
    the input wasn't a usable username."""
    norm = _normalize_handle(handle)
    if not norm:
        return None
    if social_handle_taken(telegram_user_id, norm, platform):
        return HANDLE_TAKEN
    for _attempt in (1, 2):
        try:
            row = SocialIdentity.query.filter_by(
                telegram_user_id=str(telegram_user_id), platform=platform
            ).first()
            if row:
                row.handle = norm
            else:
                row = SocialIdentity(telegram_user_id=str(telegram_user_id), platform=platform, handle=norm)
                db.session.add(row)
            db.session.commit()
            return norm
        except Exception:
            db.session.rollback()
            if _attempt == 1 and _ensure_social_table():
                continue  # table just created — retry the upsert once
            logger.exception("set_social_handle failed")
            return None
    return None


def campaign_owner_is_paid(campaign):
    """True if the campaign owner is on a paid tier (Pro/Enterprise). Live X
    verification is gated to paid owners; free owners get manual review."""
    return _is_paid(_campaign_owner(campaign))


def action_xp_map(campaign):
    """{action: xp} the owner set for each targeted action (settings.action_xp,
    keyed like/retweet/comment/quote/follow). Only actions this campaign targets,
    only values > 0. Empty when unset or the kill switch is off."""
    if os.environ.get("ENGAGEMENT_ACTION_XP_ENABLED", "1").strip().lower() in ("0", "false", "no", "off"):
        return {}
    raw = (campaign.settings or {}).get("action_xp")
    if not isinstance(raw, dict):
        return {}
    out = {}
    for _, act, _target in campaign_action_goals(campaign):
        try:
            v = int(raw.get(act) or 0)
        except (TypeError, ValueError):
            v = 0
        if v > 0:
            out[act] = min(v, 100000)
    return out


def campaign_reward_xp(campaign):
    """XP granted for completing the campaign: the sum of the per-action XP when the
    owner set any (Twitter raid / X social task), else the flat reward_xp."""
    per_action = action_xp_map(campaign)
    if per_action:
        return sum(per_action.values())
    return campaign.reward_xp or 0


def submission_limits(campaign):
    """(required, maximum) submissions per member per task. `maximum` None = unlimited.
    One-per-person campaigns are always (1, 1); multi-submission campaigns read
    settings.min_submissions / max_submissions. Raids are always one per person."""
    if getattr(campaign, "one_per_user", True) or getattr(campaign, "type", None) == "raid":
        return 1, 1
    if os.getenv("MULTI_SUBMISSIONS_ENABLED", "1") == "0":   # kill switch: old behaviour
        return 1, None
    s = campaign.settings or {}
    try:
        mx = int(s.get("max_submissions") or 0) or None
    except (TypeError, ValueError):
        mx = None
    try:
        mn = max(1, int(s.get("min_submissions") or 1))
    except (TypeError, ValueError):
        mn = 1
    if mx:
        mn = min(mn, mx)
    return mn, mx


def _clean_multi_settings(settings):
    """Normalise the multi-submission keys in a settings dict (blank/invalid -> removed)."""
    if not isinstance(settings, dict):
        return settings
    out = dict(settings)
    for key, lo, hi in (("min_submissions", 1, 50), ("max_submissions", 1, 1000),
                        ("extra_submission_xp", 0, 100000)):
        if key not in out:
            continue
        raw = out.get(key)
        if raw in (None, ""):
            out.pop(key, None)
            continue
        try:
            out[key] = max(lo, min(hi, int(raw)))
        except (TypeError, ValueError):
            raise EngagementError(f"{key} must be a number", 400)
    mn, mx = out.get("min_submissions"), out.get("max_submissions")
    if mn and mx and mn > mx:
        raise EngagementError("Required submissions can't be more than the maximum.", 400)
    from . import post_template
    post_template.clean_settings(out)
    return out


def member_submission_count(campaign_id, task_id, telegram_user_id, exclude_id=None):
    """Submissions that count toward the cap: everything not rejected."""
    q = EngagementSubmission.query.filter(
        EngagementSubmission.campaign_id == campaign_id,
        EngagementSubmission.task_id == task_id,
        EngagementSubmission.telegram_user_id == str(telegram_user_id),
        EngagementSubmission.status != "rejected",
    )
    if exclude_id:
        q = q.filter(EngagementSubmission.id != exclude_id)
    return q.count()


def submission_reward(campaign, task_id, telegram_user_id, base, exclude_id=None):
    """XP for one approved submission. The first `required` approvals pay the normal
    reward; later ones pay settings.extra_submission_xp when set (else the normal reward)."""
    if (campaign.one_per_user or campaign.type == "raid" or not base
            or os.getenv("MULTI_SUBMISSIONS_ENABLED", "1") == "0"):
        return base
    extra = (campaign.settings or {}).get("extra_submission_xp")
    if extra in (None, ""):
        return base
    mn, _mx = submission_limits(campaign)
    q = EngagementSubmission.query.filter(
        EngagementSubmission.campaign_id == campaign.id,
        EngagementSubmission.task_id == task_id,
        EngagementSubmission.telegram_user_id == str(telegram_user_id),
        EngagementSubmission.rewarded.is_(True),
    )
    if exclude_id:
        q = q.filter(EngagementSubmission.id != exclude_id)
    return int(extra) if q.count() >= mn else base


def campaign_action_goals(campaign):
    """Ordered [(goal_key, action, target)] for the actions this campaign targets,
    reading raid_goals (raid) or social_targets (social_task)."""
    s = campaign.settings or {}
    goals = s.get("raid_goals") if campaign.type == "raid" else s.get("social_targets")
    goals = goals or {}
    return [(gk, act, goals[gk]) for gk, act in GOAL_ACTIONS if goals.get(gk)]


def has_action_flow(campaign):
    """True if this campaign uses the per-action DM verify flow (an X raid or an
    X social-task that targets at least one action)."""
    if campaign.type == "raid":
        return bool(campaign_action_goals(campaign))
    if campaign.type == "social_task":
        if (campaign.platform or "").lower() not in ("x", "twitter"):
            return False
        return bool(campaign_action_goals(campaign))
    return False


def _action_submission(campaign, telegram_user_id, telegram_username=None, create=False):
    """The single (campaign, user) submission that holds the per-action map. The
    action flow is campaign-level, so task_id is always NULL here."""
    sub = EngagementSubmission.query.filter_by(
        campaign_id=campaign.id, task_id=None,
        telegram_user_id=str(telegram_user_id),
    ).order_by(EngagementSubmission.created_at.desc()).first()
    if sub or not create:
        return sub
    scope = "official" if campaign.telegram_group_id else "custom"
    member_id = None
    if scope == "official":
        from .models import OfficialMember
        m = OfficialMember.query.filter_by(
            telegram_group_id=campaign.telegram_group_id,
            telegram_user_id=str(telegram_user_id),
        ).first()
        member_id = m.id if m else None
    sub = EngagementSubmission(
        campaign_id=campaign.id, task_id=None,
        telegram_user_id=str(telegram_user_id), telegram_username=telegram_username,
        member_id=member_id, scope=scope, status="pending",
        payload={"actions": {}},
    )
    db.session.add(sub)
    db.session.commit()
    return sub


def action_status_map(campaign, telegram_user_id):
    """{action: status} for this user's submission, or {} if none yet."""
    sub = _action_submission(campaign, telegram_user_id)
    if not sub:
        return {}
    return {a: (v or {}).get("status") for a, v in ((sub.payload or {}).get("actions") or {}).items()}


def action_retry_remaining(campaign, telegram_user_id, action):
    """Seconds left in the golden-period cooldown for this action, else 0."""
    sub = _action_submission(campaign, telegram_user_id)
    if not sub:
        return 0
    rec = ((sub.payload or {}).get("actions") or {}).get(action) or {}
    last = rec.get("last_attempt")
    if not last:
        return 0
    cooldown = int((campaign.settings or {}).get("action_retry_cooldown", ACTION_RETRY_COOLDOWN_DEFAULT))
    try:
        elapsed = (datetime.utcnow() - datetime.fromisoformat(last)).total_seconds()
    except Exception:
        return 0
    return max(0, int(cooldown - elapsed))


def record_action_open(campaign, *, telegram_user_id, telegram_username, action):
    """Record that the participant OPENED the post for `action` (tapped the action
    button). Stamps opened_at once so the like soak-gate can measure from the first
    real open. Returns the opened_at iso string. No-op (idempotent) if already set.

    Only meaningful for AUTO_ACCEPT actions (likes) — provable actions are proven by
    the API, not by an open — but it's harmless to record for any action."""
    sub = _action_submission(campaign, telegram_user_id, telegram_username, create=True)
    payload = dict(sub.payload or {})
    actions = dict(payload.get("actions") or {})
    rec = dict(actions.get(action) or {})
    if not rec.get("opened_at"):
        rec["opened_at"] = datetime.utcnow().isoformat()
        actions[action] = rec
        payload["actions"] = actions
        sub.payload = payload
        sub.telegram_username = telegram_username or sub.telegram_username
        from sqlalchemy.orm.attributes import flag_modified
        flag_modified(sub, "payload")
        db.session.commit()
    return rec["opened_at"]


def verify_user_action(campaign, *, telegram_user_id, telegram_username, action, handle):
    """Run/record one action verify for a participant and return a result dict
    {status, detail, completed} where status ∈ {verified, failed, manual, cooldown,
    need_open}.

    - like (and any AUTO_ACCEPT action) → can't be API-checked, so we gate on real
      behaviour: the user must have OPENED the post (need_open if not) and let it
      soak ≥ like_soak_seconds (cooldown if too soon); only then "verified". XP is
      still awarded; we never auto-pay a cash reward off a like.
    - retweet/comment/quote/follow → live twitterapi.io check for paid owners with
      auto-verify on; otherwise recorded "manual" for admin review.
    `completed` is True when this tap completed every targeted action → the whole
    submission flips to verified and XP is awarded."""
    sub = _action_submission(campaign, telegram_user_id, telegram_username, create=True)
    payload = dict(sub.payload or {})
    actions = dict(payload.get("actions") or {})
    rec = dict(actions.get(action) or {})
    now_iso = datetime.utcnow().isoformat()

    if action in AUTO_ACCEPT_ACTIONS:
        # Behavioural anti-fraud gate (no API can prove a like — X privatised them).
        opened = rec.get("opened_at")
        if not opened:
            return {"status": "need_open", "completed": False, "all_submitted": False,
                    "detail": "Tap the 👍 Like button to open the post and like it first, "
                              "then come back and tap Verify."}
        soak = int((campaign.settings or {}).get("like_soak_seconds", LIKE_SOAK_SECONDS))
        try:
            elapsed = (datetime.utcnow() - datetime.fromisoformat(opened)).total_seconds()
        except Exception:
            elapsed = soak  # unparseable timestamp → don't trap the user forever
        if elapsed < soak:
            wait = max(1, int(soak - elapsed))
            return {"status": "cooldown", "completed": False, "all_submitted": False,
                    "wait": wait,
                    "detail": f"Like the post, then tap Verify in {wait}s."}
        status, detail = "verified", "Accepted (post opened & liked)"
    else:
        # Record the attempt timestamp up-front so the golden-period cooldown
        # counts from each try (the bot checks action_retry_remaining before calling).
        rec["last_attempt"] = now_iso
        live = False
        try:
            from . import twitter_verify
            live = (campaign_owner_is_paid(campaign)
                    and bool((campaign.settings or {}).get("auto_verify_x"))
                    and twitter_verify.enabled(campaign.owner_user_id))
        except Exception:
            live = False
        if not live:
            status, detail = "manual", "Submitted for manual review"
        else:
            try:
                from . import twitter_verify
                tweet_id = twitter_verify.extract_tweet_id(campaign.task_url)
                target = ((campaign.settings or {}).get("raid_follow_target")
                          or twitter_verify.extract_author_handle(campaign.task_url))
                vstatus, vdetail = twitter_verify.verify_action(
                    action, username=handle, tweet_id=tweet_id, target_handle=target,
                    key=twitter_verify._key(campaign.owner_user_id),
                )
                if vstatus == "verified":
                    status, detail = "verified", vdetail or "Verified on X"
                else:
                    # Not confirmed (X/API can lag, or the API can't see it). Give a
                    # retry after the cooldown; after max_attempts misses, hand it to
                    # an admin instead of failing the member for good.
                    misses = int(rec.get("misses") or 0) + 1
                    rec["misses"] = misses
                    max_attempts = int((campaign.settings or {}).get("action_max_attempts", ACTION_MAX_ATTEMPTS))
                    if misses >= max_attempts:
                        status, detail = "manual", "Couldn't confirm it on X — sent for manual review"
                    else:
                        status, detail = "failed", (
                            "Not detected yet. Wait ~30s, make sure you did it, then tap Verify again.")
            except Exception:
                logger.info("verify_user_action live check failed for %s", campaign.id, exc_info=True)
                status, detail = "failed", "Verification error — try again shortly"

    rec["status"] = status
    actions[action] = rec
    payload["actions"] = actions
    sub.payload = payload
    sub.telegram_username = telegram_username or sub.telegram_username
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(sub, "payload")

    # Completed when every targeted action is verified OR accepted-for-manual.
    targeted = [act for _, act, _ in campaign_action_goals(campaign)]
    done = all((actions.get(a) or {}).get("status") in ("verified", "manual") for a in targeted)
    all_provable_verified = all((actions.get(a) or {}).get("status") == "verified" for a in targeted)
    completed = False
    if done and all_provable_verified:
        sub.status = "verified"
        completed = True
    elif done:
        sub.status = "pending"   # has manual actions awaiting admin review
    db.session.commit()

    if completed:
        award_submission(campaign, sub)
        _submission_event(campaign, sub, "campaign.submission.verified")
    if status == "verified":
        if not completed and sub.status == "verified":
            award_submission(campaign, sub)  # approved earlier; pay this action's XP now
        _refresh_post_progress(campaign)  # live per-action goal counters

    # `all_submitted` is True once every action has a result, even if some are
    # awaiting manual review (free owner) — lets the bot post a clear summary.
    return {"status": status, "detail": detail, "completed": completed, "all_submitted": done}


def action_extra_collected(campaign, telegram_user_id):
    """True if the participant already answered the campaign's extra proof fields
    (wallet/UID/link the bot can't read from X) in the per-action flow. Derived
    from key presence on the action submission payload — no separate marker."""
    keys = [f.key for f in campaign.custom_fields.all()]
    if not keys:
        return True
    sub = _action_submission(campaign, telegram_user_id)
    payload = (sub.payload or {}) if sub else {}
    return all(k in payload for k in keys)


def attach_action_extra_fields(campaign, telegram_user_id, answers, *, telegram_username=None):
    """Merge extra proof-field answers into the participant's per-action submission
    payload (stored top-level so they show in the dashboard / CSV like any field).
    Best-effort; returns True if stored."""
    sub = _action_submission(campaign, telegram_user_id, telegram_username, create=True)
    if not sub:
        return False
    payload = dict(sub.payload or {})
    payload.update(answers or {})
    sub.payload = payload
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(sub, "payload")
    db.session.commit()
    return True


# ── Leaderboards (premium) ─────────────────────────────────────────────────────

LEADERBOARD_DEFAULT_LIMIT = 50
LEADERBOARD_MAX_LIMIT = 200


def _campaign_owner(campaign):
    from .models import User
    if not campaign.owner_user_id:
        return None
    return User.query.get(campaign.owner_user_id)


def leaderboard_premium_ok(campaign):
    """ACCESS gate: per-campaign leaderboard DATA requires the campaign OWNER to be
    on a paid plan (not the viewer's). This is what the dashboard board and the
    API endpoints check, so a paid owner can always view rankings for their own
    campaign — independent of whether the board is surfaced publicly."""
    return _is_paid(_campaign_owner(campaign))


def _leaderboard_default_on(campaign):
    """Intelligent default for whether to SURFACE the leaderboard when the owner
    hasn't set an explicit preference. A ranked board is meaningful for
    competitive / XP-bearing campaigns; it isn't for one-shot data collection
    (UID / wallet / KYC / proof), where everyone submits once and there's nothing
    to rank."""
    if (campaign.reward_xp or 0) > 0:
        return True
    try:
        if campaign.tasks.count() > 0:  # multi-task → ranked by tasks completed
            return True
    except Exception:
        pass
    return campaign.type in ("social_task", "raid")


def leaderboard_visible(campaign):
    """SURFACING gate: whether to show the 🏆 leaderboard button in the group post
    and to participants. Requires the owner to be paid AND the board to be on —
    an explicit settings['leaderboard'] True/False wins; otherwise an intelligent
    default decides (on for XP/multi-task/social/raid, off for pure collection)."""
    pref = (campaign.settings or {}).get("leaderboard")
    if pref is False:
        return False
    if not leaderboard_premium_ok(campaign):
        return False
    if pref is True:
        return True
    return _leaderboard_default_on(campaign)


# Back-compat alias (kept so any external caller keeps working).
def leaderboard_enabled(campaign):
    return leaderboard_visible(campaign)


def campaign_leaderboard(campaign, *, limit=LEADERBOARD_DEFAULT_LIMIT, offset=0,
                         enforce_premium=True, require_visible=False, highlight_user_id=None):
    """Ranked participant board for ONE campaign (premium).

    Ranking is by campaign contribution, derived from the campaign's own VERIFIED
    submissions — the same rows award_submission credits XP from, so the board
    lines up with the XP ledger without re-reading it:
      • primary  → total XP earned (sum of completed-task rewards) (desc)
      • then     → number of verified submissions / tasks completed (desc)
      • tiebreak → earliest verification time (asc) — first to complete ranks higher

    xp_earned sums the reward of each completed task (task.reward_xp for a
    multi-task submission, else the campaign's reward_xp). For a single-task
    campaign this is verified_count * reward_xp — unchanged.

    Returns {campaign_id, campaign_title, reward_xp, total_participants, limit,
    offset, entries:[…], me:{…}|None}. `me` is the highlight_user_id's row (with
    its true rank) even when it falls outside the requested page.
    """
    if enforce_premium and not leaderboard_premium_ok(campaign):
        raise EngagementError(
            "Per-campaign leaderboards require a Pro or Enterprise subscription.",
            403, code="FEATURE_REQUIRES_PRO",
        )
    # Participant-facing surfaces (Mini App card, bot deep-link) honor the owner's
    # visibility choice; the admin dashboard passes require_visible=False so the
    # owner can always inspect rankings for their own campaign.
    if require_visible and not leaderboard_visible(campaign):
        raise EngagementError("The leaderboard isn't shown for this campaign.", 403)

    limit = max(1, min(_coerce_int(limit, "limit", minimum=1) or LEADERBOARD_DEFAULT_LIMIT,
                       LEADERBOARD_MAX_LIMIT))
    offset = max(0, _coerce_int(offset, "offset") or 0)
    default_reward = campaign_reward_xp(campaign) or 0
    task_rewards = {t.id: (t.reward_xp or 0) for t in campaign.tasks.all()}

    # Aggregate each participant's verified submissions. Ordered newest-first so
    # the first username seen per user is the most recent.
    agg = {}
    unames = {}
    for s in (
        EngagementSubmission.query
        .filter(EngagementSubmission.campaign_id == campaign.id)
        .filter(EngagementSubmission.status == "verified")
        .order_by(EngagementSubmission.created_at.desc())
        .all()
    ):
        uid = s.telegram_user_id
        reward = task_rewards.get(s.task_id, default_reward) if s.task_id else default_reward
        _paid = (s.payload or {}).get("xp_awarded")
        if _paid and not s.task_id:
            reward = sum(_paid.values())  # what this member actually earned
        a = agg.get(uid)
        if a is None:
            a = agg[uid] = {"count": 0, "xp": 0, "first": None, "last": None}
        a["count"] += 1
        a["xp"] += reward
        if s.reviewed_at and (a["first"] is None or s.reviewed_at < a["first"]):
            a["first"] = s.reviewed_at
        if s.created_at and (a["last"] is None or s.created_at > a["last"]):
            a["last"] = s.created_at
        if s.telegram_username and uid not in unames:
            unames[uid] = s.telegram_username

    # Highest XP first, then most tasks done, then earliest completion (null last).
    ordered = sorted(
        agg.items(),
        key=lambda kv: (-kv[1]["xp"], -kv[1]["count"], kv[1]["first"] or datetime.max),
    )

    def _entry(rank, uid, a):
        return {
            "rank": rank,
            "telegram_user_id": uid,
            "telegram_username": unames.get(uid),
            "verified_count": a["count"],
            "xp_earned": a["xp"],
            "first_verified_at": a["first"].isoformat() if a["first"] else None,
            "last_activity_at": a["last"].isoformat() if a["last"] else None,
        }

    entries = [_entry(i + 1, uid, a) for i, (uid, a) in enumerate(ordered)]
    reward_xp = 0 if action_xp_map(campaign) else default_reward  # per-action: no flat "each"

    me = None
    if highlight_user_id is not None:
        hid = str(highlight_user_id)
        me = next((e for e in entries if e["telegram_user_id"] == hid), None)

    return {
        "campaign_id": campaign.id,
        "campaign_title": campaign.title,
        "reward_xp": reward_xp,
        "total_participants": len(entries),
        "limit": limit,
        "offset": offset,
        "entries": entries[offset:offset + limit],
        "me": me,
    }


_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _csv_safe(value):
    """Neutralise spreadsheet formula injection in user-controlled text: a leading
    = + - @ (or tab/CR) would be EXECUTED by Excel/Sheets, so prefix an apostrophe.
    Plain numbers pass through untouched."""
    if not isinstance(value, str) or not value:
        return value
    if value[0] in _FORMULA_START:
        try:
            float(value)
            return value
        except ValueError:
            return "'" + value
    return value


def _csv_id(value):
    """Identifiers (Telegram ids, exchange UIDs) must keep leading zeros and every
    digit - spreadsheets otherwise turn them into rounded numbers. Digits-only ids
    are written as ="123", which Excel/Sheets read as text and cannot execute."""
    s = "" if value is None else str(value)
    return f'="{s}"' if s.isdigit() or (s[:1] == "-" and s[1:].isdigit()) else _csv_safe(s)


def submissions_csv(campaign, *, status=None, since=None, until=None):
    """Return a CSV string of submissions for a campaign (all by default; optionally
    only a status and/or a created_at window - the same filters the UI shows)."""
    # Union of campaign-level and all task-level field keys (multi-task safe).
    field_keys = [f.key for f in campaign.custom_fields.all()]
    task_titles = {}
    for t in campaign.tasks.all():
        task_titles[t.id] = t.title
        for f in t.custom_fields.all():
            if f.key not in field_keys:
                field_keys.append(f.key)
    q = campaign.submissions
    if status in ("pending", "verified", "rejected"):
        q = q.filter(EngagementSubmission.status == status)
    if since is not None:
        q = q.filter(EngagementSubmission.created_at >= since)
    if until is not None:
        q = q.filter(EngagementSubmission.created_at < until)
    subs = q.order_by(EngagementSubmission.created_at.asc()).all()
    uid_keys = {f.key for f in campaign.custom_fields.all() if f.field_type in ("uid", "tx_hash")}
    for t in campaign.tasks.all():
        uid_keys |= {f.key for f in t.custom_fields.all() if f.field_type in ("uid", "tx_hash")}
    # Also surface any extra payload keys that aren't a configured field — e.g. a
    # bot-injected default proof field on a review task with no custom fields — so
    # the proof never silently drops out of the export.
    has_actions = False
    for s in subs:
        for k in (s.payload or {}):
            if k == "actions":
                has_actions = True  # per-action verify map → its own flattened column
                continue
            if k not in field_keys:
                field_keys.append(k)
    header = [
        "submission_id", "task_id", "task_title", "telegram_user_id", "telegram_username",
        "status", "created_at_utc", "reviewed_at_utc", "reviewed_by", "review_reason",
    ] + field_keys + (["actions"] if has_actions else []) + ["file_id", "file_hash"]

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    for s in subs:
        payload = s.payload or {}
        row = [
            s.id, s.task_id or "", _csv_safe(task_titles.get(s.task_id, "")),
            _csv_id(s.telegram_user_id), _csv_safe(s.telegram_username or ""),
            s.status,
            (s.created_at.isoformat() + "Z") if s.created_at else "",
            (s.reviewed_at.isoformat() + "Z") if s.reviewed_at else "",
            s.reviewed_by or "", _csv_safe(s.review_reason or ""),
        ] + [(_csv_id(payload.get(k)) if k in uid_keys else _csv_safe(
                "" if payload.get(k) is None else (payload.get(k) if isinstance(payload.get(k), str) else str(payload.get(k)))))
             for k in field_keys]
        if has_actions:
            amap = payload.get("actions") or {}
            row.append("; ".join(
                f"{a}={(v or {}).get('status', '')}" for a, v in amap.items()
            ) if isinstance(amap, dict) else "")
        row += [s.file_id or "", s.file_hash or ""]
        writer.writerow(row)
    return buf.getvalue()


def _slug(text, default="x"):
    import re
    import unicodedata
    s = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    s = re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-").lower()[:40]
    return s or default


def submissions_export(campaign, args, group_label=""):
    """CSV text + a descriptive filename for the submissions export.

    Honours the same filters the screen shows (status, from/to dates as UTC days),
    so a filtered export contains every matching row - not just one page. The text
    starts with a BOM so Excel reads Unicode (Urdu, Arabic, emoji) correctly."""
    status = (args.get("status") or "").strip() or None
    since = until = None
    try:
        if args.get("from"):
            since = datetime.strptime(args["from"][:10], "%Y-%m-%d")
        if args.get("to"):
            until = datetime.strptime(args["to"][:10], "%Y-%m-%d") + timedelta(days=1)
    except ValueError:
        raise EngagementError("Dates must be YYYY-MM-DD", 400)
    text = "\ufeff" + submissions_csv(campaign, status=status, since=since, until=until)
    parts = [_slug(group_label, "group"), _slug(campaign.title, "campaign"), "submissions"]
    if status:
        parts.append(status)
    parts.append(datetime.utcnow().strftime("%Y-%m-%d"))
    return text, "_".join(parts) + ".csv"
