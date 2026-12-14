"""A Telegizer blip must not sign a linked Discord account out of the mini app / website
("Connect your Discord" appearing although Discord is connected)."""
import os
import sys
import tempfile

_DB = os.path.join(tempfile.mkdtemp(), "linkout.db")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_DB}")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests  # noqa: E402


class _Resp:
    def __init__(self, status, uid=None):
        self.status_code = status
        self._uid = uid

    def json(self):
        return {"user": {"id": self._uid}}


def _ids(monkeypatch, responses, times):
    import account_link
    from config import Config
    monkeypatch.setattr(Config, "TELEGIZER_API_URL", "https://api.example", raising=False)
    monkeypatch.setattr(account_link, "enabled", lambda: True)
    clock = [0.0]
    monkeypatch.setattr(account_link.time, "time", lambda: clock[0])
    it = iter(responses)

    def fake_get(*a, **k):
        nxt = next(it)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt
    monkeypatch.setattr(account_link.requests, "get", fake_get)
    import app as appmod
    out = []
    with appmod.app.test_request_context(headers={account_link.TOKEN_HEADER: "tok-link"}):
        for t in times:
            clock[0] = t
            out.append(account_link.telegizer_user_id())
    return out


def test_network_error_keeps_the_known_login(monkeypatch):
    import account_link
    account_link._cache.clear()
    assert _ids(monkeypatch, [_Resp(200, 42), requests.Timeout("slow")], [0.0, 5000.0]) == [42, 42]


def test_server_error_keeps_the_known_login(monkeypatch):
    import account_link
    account_link._cache.clear()
    assert _ids(monkeypatch, [_Resp(200, 42), _Resp(503)], [0.0, 5000.0]) == [42, 42]


def test_logged_out_token_is_not_kept(monkeypatch):
    import account_link
    account_link._cache.clear()
    assert _ids(monkeypatch, [_Resp(200, 42), _Resp(401)], [0.0, 5000.0]) == [42, None]


def test_caches_drop_expired_entries():
    import time as _t
    import account_link as al
    now = _t.time()
    al._cache.clear(); al._good.clear()
    for i in range(al._PRUNE_AT + 5):
        al._cache[f"old{i}"] = (now - 1, 1)
        al._good[f"old{i}"] = (now - al._STALE_OK - 1, 1)
    al._cache["live"] = (now + 60, 2)
    al._good["live"] = (now, 2)
    al._prune(now)
    assert list(al._cache) == ["live"] and list(al._good) == ["live"]
