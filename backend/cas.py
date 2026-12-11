"""Known-spammer check with CAS (Combot Anti-Spam, https://cas.chat), Telegram only.

With settings["cas"]["enabled"] (off by default) a joining member's Telegram ID is looked up
in the public CAS list. Listed people are banned, or only reported to the activity log.

Needs CAS_API_KEY (Combot account settings). Without it the feature doesn't exist: no
request is made and the dashboard hides the card. CAS asks services that use it to show a
"Powered by CAS" link, which the card does.

CAS being slow or down never blocks a join: no answer counts as "not listed", and after
BREAKER_FAILURES misses in a row we stop asking for BREAKER_SECONDS.

Kill switch: CAS_ENABLED=0, or remove CAS_API_KEY.
"""
import asyncio
import logging
import os
import threading
import time
from collections import OrderedDict

import requests

from . import group_ref

log = logging.getLogger(__name__)

URL = "https://api.cas.chat/check"
TIMEOUT = 3
CACHE_SECONDS, CACHE_MAX = 6 * 3600, 20000
BREAKER_FAILURES, BREAKER_SECONDS = 5, 600

_cache = OrderedDict()        # user id -> (listed, checked at)
_lock = threading.Lock()
_breaker = {"misses": 0, "until": 0.0}


def _key() -> str:
    return os.environ.get("CAS_API_KEY", "").strip()


def available() -> bool:
    return bool(_key()) and os.environ.get("CAS_ENABLED", "1").strip().lower() not in ("0", "off", "false", "no")


def is_on(settings) -> bool:
    cfg = (settings or {}).get("cas")
    return available() and isinstance(cfg, dict) and bool(cfg.get("enabled"))


def is_listed(user_id) -> bool:
    """Blocking lookup. False when not listed, and whenever CAS can't tell us."""
    uid, now = int(user_id), time.time()
    with _lock:
        hit = _cache.get(uid)
        if hit and now - hit[1] < CACHE_SECONDS:
            return hit[0]
        if now < _breaker["until"]:
            return False
    try:
        r = requests.get(URL, params={"user_id": uid}, timeout=TIMEOUT,
                         headers={"Authorization": f"Bearer {_key()}"})
        # ok=true means listed. "Not listed" is an ok=false answer, not an error, so only
        # a bad key, a rate limit or a server fault counts as "CAS can't tell us".
        if r.status_code in (401, 403, 429) or r.status_code >= 500:
            raise RuntimeError(f"HTTP {r.status_code}")
        listed = r.json().get("ok") is True
    except Exception as exc:  # noqa: BLE001
        with _lock:
            _breaker["misses"] += 1
            if _breaker["misses"] >= BREAKER_FAILURES:
                _breaker.update(misses=0, until=now + BREAKER_SECONDS)
                log.warning("[cas] no answers, pausing for %ss: %s", BREAKER_SECONDS, exc)
        return False
    with _lock:
        _breaker["misses"] = 0
        _cache[uid] = (listed, now)
        _cache.move_to_end(uid)
        while len(_cache) > CACHE_MAX:
            _cache.popitem(last=False)
    return listed


async def enforce_join(app, bot, bot_key, chat_id, user) -> bool:
    """Check a joining member. True = banned, so skip the welcome."""
    if app is None or not available():
        return False
    try:
        with app.app_context():
            ref = group_ref.get(chat_id, bot_key)
            if not ref or not is_on(ref.settings):
                return False
            ban = ref.section("cas").get("action") != "log"
        if not await asyncio.to_thread(is_listed, user.id):
            return False
        if ban:
            await bot.ban_chat_member(chat_id=chat_id, user_id=user.id)
        name = f"@{user.username}" if getattr(user, "username", None) else (user.first_name or user.id)
        with app.app_context():
            from .models import db
            group_ref.get(chat_id, bot_key).log(
                "cas_ban" if ban else "cas_alert",
                f"{name} is a known spammer on CAS: " + ("banned on join" if ban else "joined, not banned"),
                user.id, f"https://cas.chat/query?u={user.id}")
            db.session.commit()
        return ban
    except Exception as exc:  # noqa: BLE001
        log.warning("[cas] join check failed in %s: %s", chat_id, exc)
        return False
