"""Echo on the Free plan: a small AI allowance with a hard daily budget, and correct times.
python -m pytest backend/tests/test_echo_free.py"""
import json
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from zoneinfo import ZoneInfo

import pytest

from backend.tests.test_echo_groups import FakeRedis, OLD, env, key, msg, owner  # noqa: F401
from backend import ai_config, secret_vault
from backend.assistant import ai_key_resolver as kr, hub_digest, hub_extraction as ex, hub_message_router as router
from backend.assistant.handlers import _ai
from backend.assistant.personal_assistant import process_message
from backend.models import db

KHI = "Asia/Karachi"


@pytest.fixture
def free(env, monkeypatch):
    app, r = env
    r.incrbyfloat = lambda k, v: r.d.__setitem__(k, float(r.d.get(k, 0)) + v)
    r.execute = lambda: [1, True]
    monkeypatch.setattr(kr, "_get_redis", lambda: r)
    monkeypatch.setattr(secret_vault, "get_secret", lambda name: "sk-platform")
    ai_config.invalidate_cache()
    u, _, g = owner(1, tz=KHI)
    u.subscription_tier = "free"
    db.session.commit()
    yield app, r, u, g
    ai_config.invalidate_cache()


def test_free_allowance_is_for_echo_only(free):
    _, _, u, _ = free
    assert kr.get_workspace_ai_key(u, echo=True)["source"] == "platform"
    with pytest.raises(kr.QuotaExceededError):
        kr.get_workspace_ai_key(u)


def test_free_allowance_stops_per_person_and_for_everyone(free, monkeypatch):
    _, r, u, _ = free
    kr.get_workspace_ai_key(u, echo=True)
    kr.record_token_usage(u, 30_000)
    with pytest.raises(kr.QuotaExceededError):
        kr.get_workspace_ai_key(u, echo=True)
    u.workspace_ai_tokens_today = 0
    kr.record_token_usage(u, 400_000)  # more than $0.10
    u.workspace_ai_tokens_today = 0
    with pytest.raises(kr.QuotaExceededError, match="used up for today"):
        kr.get_workspace_ai_key(u, echo=True)
    monkeypatch.setattr(kr, "_get_redis", lambda: None)  # cannot count: no free AI
    with pytest.raises(kr.QuotaExceededError):
        kr.get_workspace_ai_key(u, echo=True)


def test_paid_use_does_not_touch_the_free_budget(free):
    _, r, u, _ = free
    u.subscription_tier = "pro"
    kr.record_token_usage(u, 100_000)
    assert kr._free_pool_key() not in r.d


@pytest.mark.parametrize("name", ["ai_echo_free_tokens", "ai_echo_free_pool_usd"])
def test_either_setting_at_zero_switches_it_off(free, name):
    _, _, u, _ = free
    ai_config.set_value(name, 0)
    with pytest.raises(kr.QuotaExceededError):
        kr.get_workspace_ai_key(u, echo=True)


def test_chat_use_is_counted(free, monkeypatch):
    _, _, u, _ = free
    resp = NS(status_code=200, is_success=True, raise_for_status=lambda: None,
              json=lambda: {"choices": [{"message": {"content": "{}"}}], "usage": {"total_tokens": 321}})
    monkeypatch.setattr(_ai, "_client", NS(post=lambda *a, **k: resp))
    _ai.call_ai(kr.get_workspace_ai_key(u, echo=True), "s", "m")
    assert u.workspace_ai_tokens_today == 321


def test_free_groups_are_read_in_portions(free, monkeypatch):
    app, r, u, g = free
    monkeypatch.setattr(ex, "_call_openai", lambda **k: (ex._validate_output("{}"), 1, "m"))
    def run(text, minutes):
        router.buffer_hub_message(app, OLD, msg(text))
        g.last_batch_at = datetime.utcnow() - timedelta(minutes=minutes)
        db.session.commit()
        return ex._run("bot1", "grp1")["status"]
    assert run("nice one", 60) == "waiting" and r.llen(key(1)) == 1
    assert run("meeting tomorrow", 10) == "waiting"
    assert run("ok", 25) == "complete" and r.llen(key(1)) == 0   # urgent message waiting, 20 minutes passed
    u.subscription_tier = "pro"
    assert run("nice one", 1) == "complete"


def test_a_busy_group_is_read_in_parts_and_nothing_is_dropped(free, monkeypatch):
    app, r, u, _ = free
    u.subscription_tier = "pro"
    db.session.commit()
    seen = []
    def ai(**k):
        seen.append(len(k["messages"]))
        if len(seen) == 1:
            r.rpush(key(1), json.dumps({"ts": datetime.utcnow().isoformat(), "text": "arrived meanwhile"}))
        return ex._validate_output("{}"), 1, "m"
    monkeypatch.setattr(ex, "_call_openai", ai)
    for i in range(200):
        router.buffer_hub_message(app, OLD, msg(f"meeting {i}"))
    ex._run("bot1", "grp1")
    assert r.get("assistant:priority:bot1:grp1")  # the rest follows in 2 minutes
    ex._run("bot1", "grp1")
    assert seen == [150, 51]


def _openai(monkeypatch, finish="stop"):
    import openai
    calls = []
    def create(**k):
        calls.append(k)
        return NS(usage=NS(total_tokens=5), model="m",
                  choices=[NS(finish_reason=finish, message=NS(content="{}"))])
    monkeypatch.setattr(openai, "OpenAI", lambda **k: NS(chat=NS(completions=NS(create=create))))
    return calls


def test_ai_sees_when_each_message_was_sent_in_local_time(free, monkeypatch):
    _, _, u, g = free
    calls = _openai(monkeypatch)
    ex._call_openai(user=u, group=g, messages=[{"ts": "2026-12-25T20:30:00", "sender": "A", "text": "tomorrow 3pm"}],
                    bot_id="bot1", key_config={"api_key": "k"}, tz_name=KHI)
    assert "[Sat 2026-12-26 01:30] A: tomorrow 3pm" in calls[0]["messages"][1]["content"]


def test_cut_off_answer_is_tried_again(free, monkeypatch):
    app, r, _, _ = free
    _openai(monkeypatch, finish="length")
    router.buffer_hub_message(app, OLD, msg())
    assert ex._run("bot1", "grp1")["status"] == "error" and r.llen(key(1)) == 1


@pytest.mark.parametrize("task,line", [
    ({"title": "fix user_name", "priority": "high"}, "• fix user\\_name"),
    ({"title": "pay", "due_date": "2026-12-30"}, "• pay — due 2026-12-30"),
])
def test_task_alert_is_sent_with_and_without_a_date(free, monkeypatch, task, line):
    sent = []
    monkeypatch.setattr("backend.assistant.hub_token.resolve_hub_send_token", lambda b: "t")
    monkeypatch.setattr("backend.telegram_safe.safe_send_message", lambda t, c, text, **k: sent.append(text))
    ex._send_deadline_alert_dm(free[2].id, [task], subject="x", bot_id="bot1")
    assert sent and sent[0].endswith(line)


# ── times ─────────────────────────────────────────────────────────────────────

def _local(iso): return datetime.fromisoformat(iso).replace(tzinfo=timezone.utc).astimezone(ZoneInfo(KHI))


@pytest.mark.parametrize("hint,hour,minute", [
    ("tomorrow 3pm", 15, 0), ("friday at 10", 10, 0), ("today at 15:30", 15, 30), ("tomorrow 12am", 0, 0),
    ("at 3 pm", 15, 0), ("monday", 12, 0), ("tomorrow noon", 12, 0)])
def test_times_without_ai_are_local(hint, hour, minute):
    got = _ai.fallback_datetime(hint, KHI)
    when = _local(got["iso"])
    assert (when.hour, when.minute) == (hour, minute) and "Karachi time" in got["human"]
    if "today" not in hint:
        assert when > datetime.now(ZoneInfo(KHI))


def test_relative_and_impossible_times():
    got = datetime.fromisoformat(_ai.fallback_datetime("in 2 hours", KHI)["iso"])
    assert abs(got - datetime.utcnow() - timedelta(hours=2)) < timedelta(minutes=1)
    assert _ai.fallback_datetime("at 99:99", KHI)["iso"] is None
    assert _ai.fallback_datetime("sometime", KHI)["iso"] is None


@pytest.mark.parametrize("answer,tz,utc", [
    ("2026-12-30T15:00:00", KHI, "2026-12-30T10:00:00"),
    ("2026-12-30T15:00:00+02:00", KHI, "2026-12-30T13:00:00"),
    ("2026-12-30T15:00:00+05:00", "Pakistan time", "2026-12-30T10:00:00")])
def test_ai_times_are_converted_by_us(monkeypatch, answer, tz, utc):
    monkeypatch.setattr(_ai, "call_ai", lambda *a: json.dumps({"iso": answer}))
    assert _ai.resolve_datetime({"api_key": "k"}, "x", tz)["iso"] == utc


def test_reminder_works_in_chat_when_the_ai_allowance_is_used_up(free):
    from backend.models import WorkspaceReminder
    _, _, u, _ = free
    ai_config.set_value("ai_echo_free_tokens", 0)
    out = process_message(u.id, "remind me to call Ali tomorrow 3pm")
    assert out["intent"] == "create_reminder" and "03:00 PM Karachi time" in out["reply"]
    assert WorkspaceReminder.query.one().remind_at.hour == 10
    assert "03:00 PM Karachi time" in process_message(u.id, "show my reminders")["reply"]
    talk = process_message(u.id, "what do you think about life")
    assert "remind me" in talk["reply"] and "own" in talk["reply"]


def test_digest_goes_out_on_the_owners_clock_once(free, monkeypatch):
    _, _, u, _ = free
    from backend.assistant import hub_settings_resolver
    now = datetime(2026, 12, 26, 21, 5, tzinfo=ZoneInfo(KHI))
    monkeypatch.setattr(router, "_local_now", lambda uid: now)
    monkeypatch.setattr(hub_settings_resolver, "get_effective_settings",
                        lambda b: {"digest_enabled": True, "digest_time": "21:00"})
    sent = []
    monkeypatch.setattr(hub_digest, "_build_and_deliver", lambda *a: sent.append(1) or True)
    assert hub_digest._deliver_all() == 1
    now = now.replace(hour=20)
    assert hub_digest._deliver_all() == 0
