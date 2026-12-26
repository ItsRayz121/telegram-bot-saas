"""
Behavior-based raid mode (Phase 3 of the bot-spam protection work).

WHY BEHAVIOR, NOT JOIN-RATE
───────────────────────────
A naive "N joins in M seconds → lock the group" trips constantly on healthy
communities — a shout-out, a product launch, a timezone waking up all spike the
join rate without any abuse. The owner explicitly rejected join-rate locking for
exactly this reason. Instead we detect the *behaviour* of a raid: many DISTINCT
accounts tripping the spam filters, or many DISTINCT accounts posting the SAME
message, inside a short window. Those are coordinated-attack signatures that
ordinary activity does not produce.

Once a raid is detected the group enters a temporary lockdown: members who join
*while the raid is active* are auto-restricted (muted) or kicked so the flood
can't keep growing, and admins are alerted once. The lockdown auto-expires after
`lockdown_minutes` — no persistent timer is needed; expiry is checked lazily on
read, so a process restart simply clears the (safe) lockdown.

Runtime-agnostic and Flask-free, like [bot_guard]: pure functions over a plain
`settings` dict plus module-level per-process windows. Both the official
Telegizer bot and custom bots import it so they raid-protect identically
(per the bot-lineage rule).
"""

import hashlib
import logging
import os
from collections import deque
from datetime import datetime, timedelta

from telegram import ChatPermissions

logger = logging.getLogger(__name__)

# Defaults used when a group predates the raid_guard settings section. OFF by
# default: raids are rare and a false activation restricts genuine newcomers, so
# this is opt-in per group (admins enable it from the dashboard).
_DEFAULTS = {
    "enabled": False,
    "window_seconds": 60,
    "trigger_violators": 5,      # distinct users tripping automod within the window
    "duplicate_threshold": 5,    # distinct users posting identical text within the window
    "min_text_len": 8,           # ignore short/empty messages for duplicate detection
    "lockdown_minutes": 10,
    "lockdown_action": "mute",   # what happens to members who join during a raid: mute | kick
    # Who gets restricted from MESSAGING while a raid is active:
    #   recent_joiners → only members who join during the raid (default, narrow)
    #   all            → every non-admin who posts is muted (group goes read-only)
    "lockdown_scope": "recent_joiners",
    "notify": True,
    # Auto-delete the in-group "Raid mode activated" alert after N seconds so it
    # doesn't linger in the chat. 0 = keep it (default); e.g. 60 = remove after 1 min.
    "notice_auto_delete_seconds": 0,
}

# Per-process sliding windows + active-lockdown registry, keyed by chat_id (str).
# Per-process only (each runtime imports its own copy). Losing this on restart is
# safe: in-flight windows reset and any active lockdown simply lifts.
_violations: dict = {}   # chat_id -> deque[(user_id, details, ts)]
_dupes: dict = {}        # chat_id -> deque[(user_id, text_hash, name, ts)]
_active: dict = {}       # chat_id -> lockdown-expiry datetime
_started: dict = {}      # chat_id -> when that lockdown began
_why: dict = {}          # chat_id -> what set off the last alarm (shown to the admins)

# What the admins taught the bot (raid_review.py): settings[LEARN_KEY] =
# {"extra": accounts needed on top of the setting, "lifted_at": last "false alarm"}.
LEARN_KEY = "raid_learning"
LEARN_MAX = 5


def get_config(settings: dict) -> dict:
    """Return the group's raid_guard config merged over defaults (never raises)."""
    merged = dict(_DEFAULTS)
    try:
        merged.update(settings.get("raid_guard", {}) or {})
    except Exception:
        pass
    return merged


def learned_extra(settings: dict) -> int:
    """Accounts to add to both triggers after false alarms, 0..LEARN_MAX."""
    if os.environ.get("RAID_LEARNING", "1").strip().lower() in ("0", "off", "false", "no"):
        return 0
    try:
        return max(0, min(LEARN_MAX, int(((settings or {}).get(LEARN_KEY) or {}).get("extra") or 0)))
    except (TypeError, ValueError, AttributeError):
        return 0


def _lift_if_told(cid: str, settings: dict) -> None:
    """End a running lockdown an admin called a false alarm. The dashboard runs in another
    process, so it leaves a timestamp in the settings."""
    start = _started.get(cid)
    if cid not in _active or not start:
        return
    try:
        raw = ((settings or {}).get(LEARN_KEY) or {}).get("lifted_at")
        if raw and datetime.fromisoformat(str(raw)) >= start:
            deactivate(cid)
    except (TypeError, ValueError, AttributeError):
        pass


def name_of(message) -> str:
    u = getattr(message, "from_user", None)
    return "" if u is None else (f"@{u.username}" if u.username else (u.first_name or ""))[:64]


def why(chat_id) -> dict:
    """What set off the last alarm: kind, accounts, count, needed, window, sample, rules."""
    return dict(_why.get(str(chat_id)) or {})


def explain(info: dict) -> str:
    """One plain sentence for the activity log."""
    if not info:
        return "Coordinated spam detected"
    did = ("posted the same message" if info.get("kind") == "same_text" else "broke the spam rules")
    return f"{info['count']} accounts {did} within {info['window']} seconds"


def _alarm(cid: str, cfg: dict, kind: str, rows: list, needed: int) -> None:
    people = {}
    for row in rows:
        people.setdefault(row["id"], {"id": str(row["id"]), "name": row.get("name") or ""})
    _why[cid] = {
        "kind": kind, "count": len(people), "needed": needed, "window": int(cfg.get("window_seconds", 60)),
        "minutes": int(cfg.get("lockdown_minutes", 10)), "accounts": list(people.values())[:20],
        "sample": next((r["text"][:200] for r in rows if r.get("text")), ""),
        "rules": sorted({r["rule"] for r in rows if r.get("rule")})[:6],
    }
    activate(cid, cfg.get("lockdown_minutes", 10))


# ── Lockdown state ────────────────────────────────────────────────────────────

def is_active(chat_id) -> bool:
    """True while a raid lockdown is in effect. Lazily expires past entries so no
    background timer is needed."""
    cid = str(chat_id)
    exp = _active.get(cid)
    if not exp:
        return False
    if datetime.utcnow() >= exp:
        _active.pop(cid, None)
        return False
    return True


def seconds_remaining(chat_id) -> int:
    exp = _active.get(str(chat_id))
    if not exp:
        return 0
    return max(0, int((exp - datetime.utcnow()).total_seconds()))


# ── Manual emergency lockdown (Phase 4b) ──────────────────────────────────────
# The web API and the bot run in SEPARATE processes, so the dashboard can't flip
# the in-memory lockdown above. Instead an admin's "emergency lockdown" persists
# an expiry timestamp in settings (raid_guard.manual_lockdown_until, ISO-8601),
# which the join handlers consult. This works even when auto raid detection is
# disabled — it's a deliberate manual panic button.

def manual_lockdown_until(settings: dict):
    """Parse the persisted manual-lockdown expiry, or None. Tolerant of a
    trailing 'Z' / '+00:00' (timestamps are written in naive UTC)."""
    try:
        raw = (settings.get("raid_guard", {}) or {}).get("manual_lockdown_until")
    except Exception:
        raw = None
    if not raw:
        return None
    try:
        s = str(raw).strip().replace("Z", "").replace("+00:00", "")
        return datetime.fromisoformat(s)
    except Exception:
        return None


def manual_active(settings: dict) -> bool:
    dt = manual_lockdown_until(settings)
    return bool(dt and datetime.utcnow() < dt)


def is_locked_down(chat_id, settings: dict) -> bool:
    """True if the group is under EITHER an auto-detected raid lockdown (in-memory)
    OR an admin's persisted emergency lockdown. Use this at join time."""
    _lift_if_told(str(chat_id), settings)
    return is_active(chat_id) or manual_active(settings)


def activate(chat_id, minutes) -> None:
    _started[str(chat_id)] = datetime.utcnow()
    _active[str(chat_id)] = datetime.utcnow() + timedelta(minutes=max(1, int(minutes)))


def deactivate(chat_id) -> None:
    _active.pop(str(chat_id), None)


# ── Behavioral detectors ──────────────────────────────────────────────────────

def _prune(dq: deque, cutoff: datetime) -> None:
    while dq and dq[0][-1] < cutoff:
        dq.popleft()


def note_violation(chat_id, user_id, settings: dict, name="", rule="", text="") -> bool:
    """Record an automod violation. Returns True only on the call that newly
    activates raid mode (so the caller alerts exactly once)."""
    cfg = get_config(settings)
    if not cfg.get("enabled") or user_id is None:
        return False
    cid = str(chat_id)
    _lift_if_told(cid, settings)
    if is_active(cid):
        return False  # already locked down — don't re-alert on every violation
    now = datetime.utcnow()
    dq = _violations.setdefault(cid, deque())
    dq.append((user_id, {"id": user_id, "name": name, "rule": rule, "text": text or ""}, now))
    _prune(dq, now - timedelta(seconds=cfg.get("window_seconds", 60)))
    distinct = {item[0] for item in dq}
    needed = max(2, int(cfg.get("trigger_violators", 5))) + learned_extra(settings)
    if len(distinct) >= needed:
        _alarm(cid, cfg, "violations", [item[1] for item in dq], needed)
        dq.clear()
        return True
    return False


def note_message(chat_id, user_id, text, settings: dict, name="") -> bool:
    """Record a message for duplicate-flood detection (many distinct accounts
    posting the same text). Returns True only on the call that newly activates
    raid mode."""
    cfg = get_config(settings)
    if not cfg.get("enabled") or user_id is None or not text:
        return False
    t = text.strip()
    if len(t) < int(cfg.get("min_text_len", 8)):
        return False
    cid = str(chat_id)
    _lift_if_told(cid, settings)
    if is_active(cid):
        return False
    now = datetime.utcnow()
    h = hashlib.sha1(t.lower().encode("utf-8", "ignore")).hexdigest()
    dq = _dupes.setdefault(cid, deque())
    dq.append((user_id, h, name, now))
    _prune(dq, now - timedelta(seconds=cfg.get("window_seconds", 60)))
    distinct_for_text = {item[0] for item in dq if item[1] == h}
    needed = max(2, int(cfg.get("duplicate_threshold", 5))) + learned_extra(settings)
    if len(distinct_for_text) >= needed:
        _alarm(cid, cfg, "same_text",
               [{"id": i[0], "name": i[2], "text": t} for i in dq if i[1] == h], needed)
        dq.clear()
        return True
    return False


# ── Lockdown actions (Telegram side) ──────────────────────────────────────────

def lockdown_seconds_left(chat_id, settings: dict) -> int:
    """Seconds until both the auto raid lockdown and any emergency lockdown end."""
    left = seconds_remaining(chat_id)
    dt = manual_lockdown_until(settings or {})
    if dt:
        left = max(left, int((dt - datetime.utcnow()).total_seconds()))
    return max(0, left)


async def _restrict_member(bot, chat_id, user_id, seconds=600) -> bool:
    # Always time-limited: these members skip verification on join, so a mute
    # with no until_date would keep them silenced long after the raid ended.
    # Telegram treats < 30 s as "forever", hence the 60 s floor.
    until = datetime.utcnow() + timedelta(seconds=max(60, int(seconds or 600)))
    try:
        await bot.restrict_chat_member(
            chat_id=chat_id, user_id=user_id,
            permissions=ChatPermissions(can_send_messages=False),
            until_date=until,
        )
        return True
    except Exception as exc:
        logger.debug("raid restrict failed (chat=%s user=%s): %s", chat_id, user_id, exc)
        return False


async def _kick_member(bot, chat_id, user_id) -> bool:
    try:
        await bot.ban_chat_member(chat_id=chat_id, user_id=user_id)
        await bot.unban_chat_member(chat_id=chat_id, user_id=user_id)
        return True
    except Exception as exc:
        logger.debug("raid kick failed (chat=%s user=%s): %s", chat_id, user_id, exc)
        return False


async def lockdown_joiner(bot, chat_id, user_id, settings: dict) -> str:
    """Apply the configured lockdown action to a member who joined during an
    active raid. Returns the action actually taken: mute | kick | none."""
    cfg = get_config(settings)
    if cfg.get("lockdown_action") == "kick":
        return "kick" if await _kick_member(bot, chat_id, user_id) else "none"
    secs = lockdown_seconds_left(chat_id, settings) or cfg.get("lockdown_minutes", 10) * 60
    return "mute" if await _restrict_member(bot, chat_id, user_id, secs) else "none"


def lockdown_scope(settings: dict) -> str:
    """'all' (mute every non-admin who posts) or 'recent_joiners' (default)."""
    return "all" if get_config(settings).get("lockdown_scope") == "all" else "recent_joiners"


async def restrict_message_sender(bot, chat_id, message, user_id) -> bool:
    """Delete a message and mute its sender until the raid lockdown ends.

    Used for lockdown_scope='all' so the group becomes read-only for non-admins
    during a raid — restricting MESSAGING rather than joining. The mute carries an
    until_date tied to the lockdown window, so it self-lifts (no group-wide
    permission change to restore)."""
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message.message_id)
    except Exception:
        pass
    secs = max(60, seconds_remaining(chat_id) or 600)
    until = datetime.utcnow() + timedelta(seconds=secs)
    try:
        await bot.restrict_chat_member(
            chat_id=chat_id, user_id=user_id,
            permissions=ChatPermissions(can_send_messages=False),
            until_date=until,
        )
        return True
    except Exception as exc:
        logger.debug("raid message-lock failed (chat=%s user=%s): %s", chat_id, user_id, exc)
        return False


def activation_notice(seconds_left: int = 0, scope: str = "recent_joiners") -> str:
    """Linkless in-group alert posted once when raid mode activates."""
    mins = max(1, round(seconds_left / 60)) if seconds_left else None
    tail = f" for ~{mins} min" if mins else ""
    who = ("Everyone except admins is temporarily muted"
           if scope == "all" else "New members are temporarily muted")
    return (
        "🛡️ *Raid mode activated* — I detected coordinated spam from multiple "
        f"accounts. {who}{tail} until things settle. Admins can lift this anytime "
        "by disabling Raid Mode or marking it a false alarm in the dashboard."
    )
