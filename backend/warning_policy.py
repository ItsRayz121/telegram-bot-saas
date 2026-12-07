"""One warning-escalation policy for both bot lineages.

Groups carry up to three overlapping warning configs from earlier releases:

  1. moderation.escalation_enabled + escalation_steps   (the ladder)
  2. warning_escalation {enabled, warning_threshold, ...} (single threshold)
  3. moderation.max_warnings + warning_action            (oldest single action)

Before this module, the bots could run 1 and 2 on the same warning (two mutes,
two notices). Now exactly one of them is used, in that order of preference, and
the dashboard edits only the ladder. `effective_steps` turns whichever config is
live into ladder steps, so callers only deal with one shape.

Pure functions: no DB, no Telegram. Callers pass a `count_in_window(hours)`
callback that returns the member's active warning count (hours=None = all).
"""

ACTIONS = ("mute", "tempban", "kick", "ban")


def _int(v, default):
    try:
        n = int(v)
        return n if n > 0 else default
    except (TypeError, ValueError):
        return default


def _window(v):
    try:
        n = int(v)
        return n if n > 0 else None
    except (TypeError, ValueError):
        return None


def _step(at, action, minutes=60, hours=24, window=None):
    return {
        "at_warning": _int(at, 3),
        "action": action,
        "duration_minutes": _int(minutes, 60),
        "duration_hours": _int(hours, 24),
        "time_window_hours": _window(window),
    }


def effective_steps(settings):
    """The live escalation ladder for these group settings, sorted by at_warning.

    Returns (source, steps) where source is 'ladder' | 'single' | 'max_warnings'
    | 'off'. An empty list means warnings are recorded but nothing happens."""
    settings = settings or {}
    mod = settings.get("moderation", {}) or {}
    we = settings.get("warning_escalation", {}) or {}

    if mod.get("escalation_enabled"):
        steps = [
            _step(s.get("at_warning"), s.get("action", "mute"), s.get("duration_minutes", 60),
                  s.get("duration_hours", 24), s.get("time_window_hours"))
            for s in (mod.get("escalation_steps") or [])
            if isinstance(s, dict) and s.get("action", "mute") in ACTIONS
        ]
        # An enabled ladder with no steps means "no automatic action"; it must not
        # fall through to the older configs the dashboard no longer shows.
        return "ladder", sorted(steps, key=lambda s: s["at_warning"])

    if we.get("enabled"):
        action = we.get("action_type", "mute")
        if action not in ACTIONS:
            return "single", []
        window = we.get("time_window_hours", 24)
        return "single", [_step(we.get("warning_threshold", 3), action,
                                we.get("mute_duration_minutes", 60), 24, window)]

    # Same default as group_defaults.py; never ban a group that set nothing.
    action = mod.get("warning_action", "mute")
    if action not in ACTIONS:
        return "off", []
    return "max_warnings", [_step(mod.get("max_warnings", 3), action,
                                  mod.get("mute_duration_minutes", 60), 24, None)]


def pick_step(steps, count_in_window):
    """Highest step the member has reached, or (None, 0).

    Each step counts warnings in its own window, so a step with a 24h window and
    a step counting all-time warnings can coexist."""
    cache = {}
    for step in sorted(steps, key=lambda s: s["at_warning"], reverse=True):
        w = step.get("time_window_hours")
        if w not in cache:
            cache[w] = int(count_in_window(w) or 0)
        if cache[w] >= step["at_warning"]:
            return step, cache[w]
    return None, 0


def describe(step):
    """Short human text for a step's action, e.g. 'muted 1h', 'banned for 30d'."""
    a = step["action"]
    if a == "mute":
        m = step["duration_minutes"]
        return f"muted {m // 60}h" if m >= 60 and m % 60 == 0 else f"muted {m}m"
    if a == "tempban":
        h = step["duration_hours"]
        return f"banned for {h // 24}d" if h >= 24 and h % 24 == 0 else f"banned for {h}h"
    return "kicked" if a == "kick" else "banned"
