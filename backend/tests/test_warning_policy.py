"""One warning-escalation policy for both bots (backend/warning_policy.py).

Run from the repo root:  python -m pytest backend/tests/test_warning_policy.py
"""
from backend import warning_policy as wp


def _ladder(*steps, enabled=True):
    return {"moderation": {"escalation_enabled": enabled, "escalation_steps": list(steps)}}


def test_ladder_wins_over_single_threshold():
    s = _ladder({"at_warning": 3, "action": "mute", "duration_minutes": 60})
    s["warning_escalation"] = {"enabled": True, "warning_threshold": 2, "action_type": "ban"}
    src, steps = wp.effective_steps(s)
    assert src == "ladder"
    assert [x["action"] for x in steps] == ["mute"]


def test_single_threshold_used_when_ladder_off():
    s = _ladder(enabled=False)
    s["warning_escalation"] = {"enabled": True, "warning_threshold": 4, "action_type": "mute",
                               "time_window_hours": 24, "mute_duration_minutes": 120}
    src, steps = wp.effective_steps(s)
    assert src == "single"
    assert steps[0]["at_warning"] == 4 and steps[0]["time_window_hours"] == 24
    assert steps[0]["duration_minutes"] == 120


def test_max_warnings_fallback_and_off():
    src, steps = wp.effective_steps({"moderation": {"max_warnings": 5, "warning_action": "kick"}})
    assert src == "max_warnings" and steps[0]["at_warning"] == 5 and steps[0]["action"] == "kick"
    src, steps = wp.effective_steps({"moderation": {"warning_action": "none"}})
    assert (src, steps) == ("off", [])


def test_enabled_empty_ladder_does_not_fall_through():
    s = _ladder()
    s["moderation"]["warning_action"] = "ban"
    assert wp.effective_steps(s) == ("ladder", [])


def test_pick_highest_reached_step():
    _, steps = wp.effective_steps(_ladder(
        {"at_warning": 3, "action": "mute", "duration_minutes": 60},
        {"at_warning": 5, "action": "tempban", "duration_hours": 720},
        {"at_warning": 6, "action": "ban"},
    ))
    assert wp.pick_step(steps, lambda h: 2) == (None, 0)
    assert wp.pick_step(steps, lambda h: 4)[0]["action"] == "mute"
    assert wp.pick_step(steps, lambda h: 5)[0]["action"] == "tempban"
    assert wp.pick_step(steps, lambda h: 13)[0]["action"] == "ban"


def test_pick_uses_each_steps_window():
    _, steps = wp.effective_steps(_ladder(
        {"at_warning": 3, "action": "mute", "time_window_hours": 24},
        {"at_warning": 5, "action": "ban"},
    ))
    counts = {24: 3, None: 4}
    step, n = wp.pick_step(steps, lambda h: counts[h])
    assert step["action"] == "mute" and n == 3


def test_unknown_actions_dropped_and_describe():
    _, steps = wp.effective_steps(_ladder({"at_warning": 2, "action": "explode"},
                                          {"at_warning": 3, "action": "tempban", "duration_hours": 48}))
    assert len(steps) == 1
    assert wp.describe(steps[0]) == "banned for 2d"
    assert wp.describe({"action": "mute", "duration_minutes": 90, "duration_hours": 24}) == "muted 90m"
    assert wp.describe({"action": "mute", "duration_minutes": 120, "duration_hours": 24}) == "muted 2h"


def test_unset_warning_action_mutes_never_bans():
    # Matches group_defaults.py; an old group with no warning_action must not start banning.
    src, steps = wp.effective_steps({"moderation": {"max_warnings": 3}})
    assert src == "max_warnings" and steps[0]["action"] == "mute"
