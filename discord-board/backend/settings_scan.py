"""Short-lived shared cache for the "scan every server's extra settings" reads.

The 20 s post loop runs once per bot identity (the official bot plus every
white-label bot in this process), and on each pass self_roles, tickets (twice) and
automod_sync each read the `extra` JSON of EVERY server from the database. Since the
database moved off Railway's private network, every one of those reads is billed
egress on the database host. One read per table every few seconds, shared by all callers,
gives the same answers.

- Writes made in this process (an ORM insert, update or delete of a
  GuildSettings / ModerationSettings row) clear the cache straight away.
- Dashboard writes come from the separate web process, so the bot sees them at most
  SETTINGS_SCAN_CACHE_SECONDS later (default 10 s; the loop itself runs every 20 s).
- Kill switch: SETTINGS_SCAN_CACHE_SECONDS=0 reads the database every time, as before.

Callers get deep copies, so changing a returned dict never changes the cache.
"""
from __future__ import annotations

import copy
import os
import threading
import time

from sqlalchemy import event, text
from sqlalchemy.orm import Session, object_session

from database import SessionLocal
from models import GuildSettings, ModerationSettings


def _ttl() -> float:
    try:
        return max(0.0, float(os.getenv("SETTINGS_SCAN_CACHE_SECONDS", "10")))
    except ValueError:
        return 10.0


_lock = threading.Lock()
_cache: dict[str, tuple[float, list[tuple[int, dict]]]] = {}
_prints: dict[str, str] = {}        # fingerprint of the rows in _cache


def _fingerprint(model) -> str | None:
    """A short hash of every server's `extra`, worked out inside Postgres, so an unchanged table
    costs a few bytes instead of all its rows. None = unknown, read the rows.
    Kill switch: SETTINGS_SCAN_FINGERPRINT=0."""
    if os.getenv("SETTINGS_SCAN_FINGERPRINT", "1").strip().lower() in ("0", "false", "off", "no"):
        return None
    db = SessionLocal()
    try:
        if db.get_bind().dialect.name != "postgresql":
            return None
        return db.execute(text(
            f"SELECT md5(string_agg(guild_id::text || md5(extra::text), ',' ORDER BY guild_id)) "
            f"FROM {model.__tablename__} WHERE extra IS NOT NULL")).scalar()
    except Exception:  # noqa: BLE001 - the full read below still works
        return None
    finally:
        db.close()
        SessionLocal.remove()


def _scan(model) -> list[tuple[int, dict]]:
    db = SessionLocal()
    try:
        rows = db.query(model.guild_id, model.extra).filter(model.extra.isnot(None)).all()
        return [(gid, extra or {}) for gid, extra in rows]
    finally:
        db.close()
        SessionLocal.remove()


def _cached(key: str, model) -> list[tuple[int, dict]]:
    ttl = _ttl()
    if ttl <= 0:
        return _scan(model)
    with _lock:   # one caller reads the DB; the others wait and reuse its result
        hit = _cache.get(key)
        if hit is None or time.monotonic() - hit[0] >= ttl:
            # Fingerprint first: a write between the two reads then shows up as a change next time.
            fp, now = _fingerprint(model), time.monotonic()
            same = hit is not None and fp is not None and fp == _prints.get(key)
            hit = (now, hit[1] if same else _scan(model))
            _cache[key] = hit
            _prints[key] = fp
        return copy.deepcopy(hit[1])


def guild_extras() -> list[tuple[int, dict]]:
    """[(guild_id, GuildSettings.extra)] for every server that has extra settings."""
    return _cached("guild", GuildSettings)


def moderation_extras() -> list[tuple[int, dict]]:
    """[(guild_id, ModerationSettings.extra)] for every server that has extra settings."""
    return _cached("moderation", ModerationSettings)


def invalidate() -> None:
    with _lock:
        _cache.clear()
        _prints.clear()


def _on_write(_mapper, _connection, target) -> None:
    # Clear now, and again once the transaction commits: another thread may re-read
    # between the flush and the commit and cache the old value.
    invalidate()
    sess = object_session(target)
    if sess is not None:
        sess.info["settings_scan_dirty"] = True


def _after_commit(sess) -> None:
    if sess.info.pop("settings_scan_dirty", False):
        invalidate()


for _model in (GuildSettings, ModerationSettings):
    for _evt in ("after_insert", "after_update", "after_delete"):
        event.listen(_model, _evt, _on_write)
event.listen(Session, "after_commit", _after_commit)
