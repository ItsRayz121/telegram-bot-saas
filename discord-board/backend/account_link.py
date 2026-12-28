"""Keep a user's Discord servers on their Telegizer account.

Telegram groups never "disappear" because they belong to the Telegizer account.
Discord servers used to hang off a separate Discord-login cookie, so clearing
cookies, logging out or a new browser meant "Connect Discord" again. Now:

- Link (once, right after a fresh "Connect Discord"): the Discord user row records
  the Telegizer user id. Linking needs both logins in the same request, so nobody
  can attach someone else's Discord account.
- Every later request on the website carries the Telegizer login
  (X-Telegizer-Token). When it belongs to a linked account, that IS the Discord
  identity, with or without a Discord cookie. It also wins over a leftover cookie
  from someone else on a shared computer.
- Honest list: without a fresh Discord login we'd never notice someone losing
  Manage Server. So the Discord refresh token is kept (encrypted) and the server list is re-read from Discord when it is
  older than REFRESH_AFTER. (After "Add Guildizer" the token also carries the bot
  scope; refreshing never re-adds the bot.) A failed Discord call keeps the list; a
  revoked authorization removes access.

Several Discord accounts per Telegizer account: linking another Discord account
keeps the earlier ones. The website shows one at a time: the one named in the
X-Guildizer-Account header (it must be linked to this login), else the most recently
linked. Kill switch: GUILDIZER_MULTI_DISCORD_ENABLED=0 (linking moves the account
again, as before; links made meanwhile stay, and the newest one is used).

Kill switch: GUILDIZER_ACCOUNT_LINK_ENABLED=0 (Telegizer logins stop counting as
Discord logins; cookies and the Activity keep working).
"""
from __future__ import annotations

import hashlib
import logging
import os
import time
from datetime import datetime, timedelta

import requests
from flask import has_request_context, request
from sqlalchemy import func

import crypto
import discord_api
from config import Config
from models import User

log = logging.getLogger("guildizer.account_link")

TOKEN_HEADER = "X-Telegizer-Token"
ACCOUNT_HEADER = "X-Guildizer-Account"
REFRESH_AFTER = timedelta(hours=12)
RETRY_AFTER = timedelta(minutes=5)
_TTL, _FAIL_TTL = 60.0, 5.0
_cache: dict[str, tuple[float, int | None]] = {}
# Last verified Telegizer user per token. When Telegizer is slow or down (network error,
# 5xx) that answer keeps counting for this long, so a blip doesn't sign a linked Discord
# account out ("Connect your Discord" with Discord connected). A 401 (logged out) is
# never covered by it.
_STALE_OK = 6 * 3600.0
_good: dict[str, tuple[float, int]] = {}


def enabled() -> bool:
    return os.getenv("GUILDIZER_ACCOUNT_LINK_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")


def multi_enabled() -> bool:
    return os.getenv("GUILDIZER_MULTI_DISCORD_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")


def telegizer_user_id() -> int | None:
    """The Telegizer user id behind this request's X-Telegizer-Token, verified with the
    Telegizer API (cached briefly). None when absent, invalid, or unreachable."""
    if not (enabled() and Config.TELEGIZER_API_URL and has_request_context()):
        return None
    token = (request.headers.get(TOKEN_HEADER) or "").strip()
    if not token:
        return None
    key = hashlib.sha256(token.encode()).hexdigest()
    now = time.time()
    hit = _cache.get(key)
    if hit and hit[0] > now:
        return hit[1]
    uid, ttl = None, _TTL
    try:
        resp = requests.get(f"{Config.TELEGIZER_API_URL}/api/auth/me",
                            headers={"Authorization": f"Bearer {token}"}, timeout=6)
        if resp.status_code == 200:
            raw = ((resp.json() or {}).get("user") or {}).get("id")
            uid = int(raw) if raw is not None else None
            if uid is not None:
                _good[key] = (now, uid)
        else:
            ttl = _FAIL_TTL
            if resp.status_code >= 500:
                uid = _recent_good(key, now)
    except (requests.RequestException, ValueError, TypeError):
        ttl = _FAIL_TTL
        uid = _recent_good(key, now)
    _prune(now)
    _cache[key] = (now + ttl, uid)
    return uid


_PRUNE_AT = 2000   # entries; one per login token, and tokens rotate, so sweep now and then


def _prune(now: float) -> None:
    """Drop expired entries so the per-token caches can't grow for the life of the process."""
    if len(_cache) > _PRUNE_AT:
        for k in [k for k, (exp, _) in _cache.items() if exp <= now]:
            _cache.pop(k, None)
    if len(_good) > _PRUNE_AT:
        for k in [k for k, (at, _) in _good.items() if now - at >= _STALE_OK]:
            _good.pop(k, None)


def _recent_good(key: str, now: float) -> int | None:
    hit = _good.get(key)
    return hit[1] if hit and now - hit[0] < _STALE_OK else None


_signin_flag: list = [0.0, True]


def signin_flag_on() -> bool:
    """Telegizer's admin switch for "Continue with Discord" (/api/auth/discord/config),
    cached a minute. Unreachable means on: Telegizer still refuses the ticket itself
    when the switch is off, so this only keeps people from a dead-end button."""
    now = time.monotonic()
    if _signin_flag[0] > now:
        return _signin_flag[1]
    on = True
    if Config.TELEGIZER_API_URL:
        try:
            r = requests.get(f"{Config.TELEGIZER_API_URL}/api/auth/discord/config", timeout=3)
            if r.status_code == 200:
                on = bool(r.json().get("enabled", True))
        except (requests.RequestException, ValueError):
            on = True
    _signin_flag[0], _signin_flag[1] = now + _TTL, on
    return on


def linked_users(db, tg_id: int) -> list:
    """Discord accounts linked to this Telegizer account, newest link first.
    "Log out everywhere" (session_epoch bump) ends a link too."""
    rows = db.query(User).filter(User.telegizer_user_id == tg_id).all()
    live = [u for u in rows if int(u.telegizer_link_epoch or 0) == int(u.session_epoch or 0)]
    live.sort(key=lambda u: (u.telegizer_linked_at or datetime.min, u.id), reverse=True)
    return live


def _wanted_account() -> int | None:
    raw = (request.headers.get(ACCOUNT_HEADER) or "").strip() if has_request_context() else ""
    return int(raw) if raw.isdigit() and len(raw) <= 20 else None


def linked_discord_id(db) -> int | None:
    tg = telegizer_user_id()
    if tg is None:
        return None
    users = linked_users(db, tg)
    if not users:
        return None
    wanted = _wanted_account()
    for u in users:
        if u.id == wanted:
            return u.id
    return users[0].id


def linked_for_discord(db, discord_id: int) -> int | None:
    """The Telegizer account this Discord account is linked to (live link only)."""
    if not enabled():
        return None
    user = db.get(User, int(discord_id))
    if user is None or user.telegizer_user_id is None:
        return None
    if int(user.telegizer_link_epoch or 0) != int(user.session_epoch or 0):
        return None
    return int(user.telegizer_user_id)


def newest_stamp(db, tg_id: int) -> datetime:
    """A link time later than every other account's. Two links inside one clock tick
    would otherwise tie, and the wrong account would be shown by default."""
    last = db.query(func.max(User.telegizer_linked_at)).filter(User.telegizer_user_id == tg_id).scalar()
    now = datetime.utcnow()
    return max(now, last + timedelta(microseconds=1)) if last else now


def link(db, discord_id: int, tg_id: int) -> None:
    """Attach this Discord account to the Telegizer account. With several accounts
    allowed the earlier ones stay linked; otherwise re-linking moves it."""
    if not multi_enabled():
        for other in db.query(User).filter(User.telegizer_user_id == tg_id, User.id != discord_id):
            other.telegizer_user_id = None
    user = db.get(User, discord_id)
    if user is not None:
        user.telegizer_user_id = tg_id
        user.telegizer_link_epoch = int(user.session_epoch or 0)
        user.telegizer_linked_at = newest_stamp(db, tg_id)


def unlink(db, discord_id: int) -> None:
    user = db.get(User, discord_id)
    if user is not None:
        user.telegizer_user_id = None


def store_refresh_token(user, refresh: str | None) -> None:
    user.refresh_token = crypto.encrypt_token(refresh) if refresh else None


def read_refresh_token(user) -> str | None:
    return crypto.decrypt_token(user.refresh_token) if user.refresh_token else None


def may_try(now: datetime):
    """Filter: nobody has asked Discord for this user's servers in the last few minutes."""
    return User.guilds_tried_at.is_(None) | (User.guilds_tried_at < now - RETRY_AFTER)


def refresh_memberships_if_stale(db, discord_id: int, sync_memberships) -> None:
    """Re-read the user's servers from Discord when the stored list is old.

    `sync_memberships(db, user_id, guilds)` is auth._sync_memberships (passed in to
    avoid a circular import). Never raises: the dashboard must load either way.
    """
    user = db.get(User, discord_id)
    if user is None or not user.refresh_token:
        return
    now = datetime.utcnow()
    if user.guilds_synced_at and now - user.guilds_synced_at < REFRESH_AFTER:
        return
    refresh = read_refresh_token(user)
    if not refresh:
        return
    # One caller at a time: Discord swaps the refresh token on use, so a second request with the
    # old one could be refused, which would wipe this person's access. Others skip for RETRY_AFTER,
    # and so does everyone after a failure. guilds_synced_at stays the time Discord last confirmed.
    claimed = (db.query(User).filter(User.id == discord_id, may_try(now))
               .update({"guilds_tried_at": now}, synchronize_session=False))
    db.commit()
    if claimed != 1:
        return
    try:
        token = discord_api.refresh_token(refresh)
        # Discord has used up the old token: save the new one before anything else can fail.
        store_refresh_token(user, token.get("refresh_token") or refresh)
        db.commit()
        guilds = discord_api.get_user_guilds(token["access_token"])
    except requests.HTTPError as exc:
        status = getattr(exc.response, "status_code", None)
        if status in (400, 401):
            # Authorization revoked in Discord (or token dead): we can no longer
            # verify anything, so access ends until they connect Discord again.
            log.info("Discord refresh refused for %s; removing stored access", discord_id)
            store_refresh_token(user, None)
            sync_memberships(db, discord_id, [])
            user.guilds_synced_at = datetime.utcnow()
            db.commit()
        else:
            log.warning("Server list refresh failed for %s: HTTP %s", discord_id, status)
        return
    except Exception:  # noqa: BLE001 - Discord down/slow: keep the current list, retry later
        db.rollback()
        log.warning("Server list refresh failed for %s", discord_id, exc_info=True)
        return
    try:
        sync_memberships(db, discord_id, guilds)
        user.guilds_synced_at = datetime.utcnow()
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        log.warning("Saving refreshed server list failed for %s", discord_id, exc_info=True)
