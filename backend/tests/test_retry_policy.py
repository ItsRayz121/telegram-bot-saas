"""The shared retry rule: 4 tries 1/5/15 min apart, no retries on errors that
cannot fix themselves, kill switch restores unlimited retries.

Run from the repo root:  python -m pytest backend/tests/test_retry_policy.py
"""
from datetime import datetime, timedelta

from backend import retry_policy as rp


class Forbidden(Exception):
    pass


def test_backoff_schedule(monkeypatch):
    monkeypatch.delenv("RETRY_CAPS", raising=False)
    t = datetime(2026, 12, 7, 12, 0)
    assert rp.due(0, None, t)
    assert not rp.due(1, t, t + timedelta(seconds=59))
    assert rp.due(1, t, t + timedelta(seconds=60))
    assert not rp.due(2, t, t + timedelta(minutes=4))
    assert rp.due(3, t, t + timedelta(minutes=15))


def test_cap_and_permanent_errors(monkeypatch):
    monkeypatch.delenv("RETRY_CAPS", raising=False)
    monkeypatch.delenv("RETRY_MAX_ATTEMPTS", raising=False)
    assert not rp.exhausted(3)
    assert rp.exhausted(4)
    assert rp.exhausted(1, Forbidden("bot was blocked by the user"))
    assert rp.exhausted(1, Exception("Bad Request: chat not found"))
    assert not rp.exhausted(1, Exception("Timed out"))
    assert not rp.exhausted(1, Exception("Too Many Requests: retry after 5"))


def test_kill_switch_and_custom_cap(monkeypatch):
    monkeypatch.setenv("RETRY_CAPS", "off")
    assert not rp.exhausted(100, Forbidden("x"))
    assert rp.due(9, datetime.utcnow())
    monkeypatch.setenv("RETRY_CAPS", "on")
    monkeypatch.setenv("RETRY_MAX_ATTEMPTS", "5")
    assert not rp.exhausted(4) and rp.exhausted(5)


def test_friendly_reasons():
    assert "admin permission" in rp.friendly(Exception("Not enough rights to send"))
    assert "no longer in" in rp.friendly(Exception("Forbidden: bot was kicked from the group chat"))
    assert "Reconnect" in rp.friendly(Exception("invalid_grant"))


def test_undelivered_digest_reason_is_readable():
    # The "Send digest now" route shows this text when nobody got the digest.
    msg = f"The digest wasn't delivered: {rp.friendly(Exception('Forbidden: bot was kicked from the supergroup chat'))}"
    assert msg == "The digest wasn't delivered: The bot is no longer in this group or channel."
