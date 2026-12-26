"""Behavior-based raid detection for Guildizer.

Copied (not imported) from the Telegizer raid guard. The detection philosophy is
unchanged: we do NOT lock on raw join-rate (healthy spikes trip that); we detect
the *behaviour* of a raid — many DISTINCT accounts tripping the content filter, or
many DISTINCT accounts posting the SAME text, inside a short window.

Once detected, the guild enters a temporary lockdown: members who join while it's
active are auto-restricted (timeout) or kicked. Lockdown auto-expires; expiry is
checked lazily so a worker restart simply clears it. Manual lockdown is persisted
in the DB (ModerationSettings.manual_lockdown_until) and passed in by the caller.

Pure except for module-level per-process windows. Discord-side actions (timeout /
kick) live in the bot, not here, so this stays unit-testable.
"""
from __future__ import annotations

import hashlib
import os
from collections import deque
from datetime import datetime, timedelta

_DEFAULTS = {
    "rg_enabled": False,
    "rg_window_seconds": 60,
    "rg_trigger_violators": 5,
    "rg_duplicate_threshold": 5,
    "rg_lockdown_minutes": 10,
    "min_text_len": 8,
}

# Per-process sliding windows + active-lockdown registry, keyed by guild_id (str).
_violations: dict = {}   # gid -> deque[(user_id, details, ts)]
_dupes: dict = {}        # gid -> deque[(user_id, text_hash, name, ts)]
_active: dict = {}       # gid -> lockdown-expiry datetime
_started: dict = {}      # gid -> when that lockdown began
_why: dict = {}          # gid -> what set off the last alarm (shown to the admins)

# What the admins taught the bot (raid_review.py): cfg[LEARN_KEY] =
# {"extra": accounts needed on top of the setting, "lifted_at": last "false alarm"}.
LEARN_KEY = "raid_learning"
LEARN_MAX = 5


def get_config(cfg: dict) -> dict:
    merged = dict(_DEFAULTS)
    try:
        merged.update({k: v for k, v in (cfg or {}).items() if v is not None})
    except Exception:
        pass
    return merged


def learned_extra(cfg: dict) -> int:
    """Accounts to add to both triggers after false alarms, 0..LEARN_MAX."""
    if os.environ.get("RAID_LEARNING", "1").strip().lower() in ("0", "off", "false", "no"):
        return 0
    try:
        return max(0, min(LEARN_MAX, int(((cfg or {}).get(LEARN_KEY) or {}).get("extra") or 0)))
    except (TypeError, ValueError, AttributeError):
        return 0


def _lift_if_told(cid: str, cfg: dict) -> None:
    """End a running lockdown an admin called a false alarm. The dashboard runs in another
    process, so it leaves a timestamp in the settings."""
    start = _started.get(cid)
    if cid not in _active or not start:
        return
    try:
        raw = ((cfg or {}).get(LEARN_KEY) or {}).get("lifted_at")
        if raw and datetime.fromisoformat(str(raw)) >= start:
            deactivate(cid)
    except (TypeError, ValueError, AttributeError):
        pass


def why(guild_id) -> dict:
    """What set off the last alarm: kind, accounts, count, needed, window, sample, rules."""
    return dict(_why.get(str(guild_id)) or {})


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
        "kind": kind, "count": len(people), "needed": needed, "window": int(cfg.get("rg_window_seconds", 60)),
        "minutes": int(cfg.get("rg_lockdown_minutes", 10)), "accounts": list(people.values())[:20],
        "sample": next((r["text"][:200] for r in rows if r.get("text")), ""),
        "rules": sorted({r["rule"] for r in rows if r.get("rule")})[:6],
    }
    activate(cid, cfg.get("rg_lockdown_minutes", 10))


# ── auto-lockdown state ───────────────────────────────────────────────────────
def is_active(guild_id) -> bool:
    gid = str(guild_id)
    exp = _active.get(gid)
    if not exp:
        return False
    if datetime.utcnow() >= exp:
        _active.pop(gid, None)
        return False
    return True


def seconds_remaining(guild_id) -> int:
    exp = _active.get(str(guild_id))
    if not exp:
        return 0
    return max(0, int((exp - datetime.utcnow()).total_seconds()))


def activate(guild_id, minutes) -> None:
    _started[str(guild_id)] = datetime.utcnow()
    _active[str(guild_id)] = datetime.utcnow() + timedelta(minutes=max(1, int(minutes)))


def deactivate(guild_id) -> None:
    _active.pop(str(guild_id), None)


# ── manual emergency lockdown (persisted in DB, passed in) ────────────────────
def manual_active(manual_until) -> bool:
    """manual_until: a datetime (naive UTC) or None."""
    return bool(manual_until and datetime.utcnow() < manual_until)


def is_locked_down(guild_id, manual_until, cfg: dict | None = None) -> bool:
    """True under EITHER an auto-detected raid lockdown OR a manual one."""
    _lift_if_told(str(guild_id), cfg)
    return is_active(guild_id) or manual_active(manual_until)


# ── behavioral detectors ──────────────────────────────────────────────────────
def _prune(dq: deque, cutoff: datetime) -> None:
    while dq and dq[0][-1] < cutoff:
        dq.popleft()


def note_violation(guild_id, user_id, cfg: dict, name="", rule="", text="") -> bool:
    """Record a content-filter violation. Returns True only on the call that
    newly activates raid mode (so the caller alerts exactly once)."""
    c = get_config(cfg)
    if not c.get("rg_enabled") or user_id is None:
        return False
    gid = str(guild_id)
    _lift_if_told(gid, cfg)
    if is_active(gid):
        return False
    now = datetime.utcnow()
    dq = _violations.setdefault(gid, deque())
    dq.append((user_id, {"id": user_id, "name": name, "rule": rule, "text": text or ""}, now))
    _prune(dq, now - timedelta(seconds=int(c.get("rg_window_seconds", 60))))
    distinct = {item[0] for item in dq}
    needed = max(2, int(c.get("rg_trigger_violators", 5))) + learned_extra(cfg)
    if len(distinct) >= needed:
        _alarm(gid, c, "violations", [item[1] for item in dq], needed)
        dq.clear()
        return True
    return False


def note_message(guild_id, user_id, text, cfg: dict, name="") -> bool:
    """Record a message for duplicate-flood detection (many distinct accounts
    posting identical text). Returns True only on the activating call."""
    c = get_config(cfg)
    if not c.get("rg_enabled") or user_id is None or not text:
        return False
    t = text.strip()
    if len(t) < int(c.get("min_text_len", 8)):
        return False
    gid = str(guild_id)
    _lift_if_told(gid, cfg)
    if is_active(gid):
        return False
    now = datetime.utcnow()
    h = hashlib.sha1(t.lower().encode("utf-8", "ignore")).hexdigest()
    dq = _dupes.setdefault(gid, deque())
    dq.append((user_id, h, name, now))
    _prune(dq, now - timedelta(seconds=int(c.get("rg_window_seconds", 60))))
    distinct_for_text = {item[0] for item in dq if item[1] == h}
    needed = max(2, int(c.get("rg_duplicate_threshold", 5))) + learned_extra(cfg)
    if len(distinct_for_text) >= needed:
        _alarm(gid, c, "same_text",
               [{"id": i[0], "name": i[2], "text": t} for i in dq if i[1] == h], needed)
        dq.clear()
        return True
    return False


def activation_notice(seconds_left: int = 0) -> str:
    mins = max(1, round(seconds_left / 60)) if seconds_left else None
    tail = f" for ~{mins} min" if mins else ""
    return (
        "🛡️ **Raid mode activated** — I detected coordinated spam from multiple "
        f"accounts. New members are being automatically restricted{tail} until "
        "things settle. Admins can lift this anytime from the dashboard."
    )
