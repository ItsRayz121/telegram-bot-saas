"""Unified plan bridge: a slow or unreachable Telegizer API must not flip a paid
server to Free for a while (it did: "External sources are a Pro feature" on Enterprise)."""
import os
import sys
import tempfile

_DB = os.path.join(tempfile.mkdtemp(), "bridge.db")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_DB}")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests  # noqa: E402


class _Resp:
    def __init__(self, status, tier=None):
        self.status_code = status
        self._tier = tier

    def json(self):
        return {"user": {"subscription_tier": self._tier}}


def _tier_with(monkeypatch, responses, clock):
    import admin
    from config import Config
    monkeypatch.setattr(Config, "TELEGIZER_API_URL", "https://api.example", raising=False)
    monkeypatch.setattr(admin.time, "time", lambda: clock[0])
    it = iter(responses)

    def fake_get(*a, **k):
        nxt = next(it)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt
    monkeypatch.setattr(admin.requests, "get", fake_get)
    import app as appmod
    with appmod.app.test_request_context(headers={admin._BRIDGE_TOKEN_HEADER: "tok-1"}):
        out = []
        for t in clock[1]:
            clock[0] = t
            out.append(admin.telegizer_token_tier())
        return out


def test_network_error_keeps_the_last_good_tier(monkeypatch):
    import admin
    admin._bridge_cache.clear()
    clock = [0.0, [0.0, 1000.0]]
    got = _tier_with(monkeypatch, [_Resp(200, "Enterprise"), requests.ConnectionError("down")], clock)
    assert got == ["enterprise", "enterprise"]


def test_server_error_keeps_the_last_good_tier(monkeypatch):
    import admin
    admin._bridge_cache.clear()
    clock = [0.0, [0.0, 1000.0]]
    got = _tier_with(monkeypatch, [_Resp(200, "pro"), _Resp(502)], clock)
    assert got == ["pro", "pro"]


def test_expired_login_still_fails_closed(monkeypatch):
    import admin
    admin._bridge_cache.clear()
    clock = [0.0, [0.0, 1000.0]]
    got = _tier_with(monkeypatch, [_Resp(200, "pro"), _Resp(401)], clock)
    assert got == ["pro", None]
