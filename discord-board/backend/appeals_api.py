"""Ban appeal endpoints (appeals.py): the public appeal page and the staff list."""
from __future__ import annotations

import time
from collections import deque

from flask import Blueprint, g, jsonify, request

import access
import appeals
from auth import login_required
from database import SessionLocal
from models import BanAppeal, Guild

appeals_bp = Blueprint("appeals", __name__)
_hits: dict[int, deque] = {}


def _too_fast(user_id: int) -> bool:
    """Each lookup is a Discord call: 20 a minute per person is plenty."""
    if len(_hits) > 5000:
        _hits.clear()
    now, q = time.monotonic(), _hits.setdefault(user_id, deque())
    while q and now - q[0] > 60:
        q.popleft()
    q.append(now)
    return len(q) > 20


def _with_db(fn):
    db = SessionLocal()
    try:
        return fn(db)
    finally:
        db.close()
        SessionLocal.remove()


@appeals_bp.get("/api/appeals/<int:guild_id>")
def appeal_page(guild_id: int):
    """Public. Names the server only when it takes appeals."""
    def work(db):
        guild = db.get(Guild, guild_id)
        if not appeals.is_on(db, guild):
            return jsonify(error="off"), 404
        return jsonify(server={"id": str(guild.id), "name": guild.name or "Server", "icon": guild.icon},
                       text_min=appeals.TEXT_MIN, text_max=appeals.TEXT_MAX)
    return _with_db(work)


def _who(guild_id):
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    who = appeals.read_token(body.get("token"), guild_id)
    if who is None:
        return None, body, (jsonify(error="sign_in"), 401)
    if _too_fast(who[0]):
        return None, body, (jsonify(error="too_fast"), 429)
    return who, body, None


@appeals_bp.post("/api/appeals/<int:guild_id>/state")
def appeal_state(guild_id: int):
    who, _, err = _who(guild_id)
    if err:
        return err
    return _with_db(lambda db: jsonify(name=who[1], **appeals.state(db, db.get(Guild, guild_id), who[0])))


@appeals_bp.post("/api/appeals/<int:guild_id>")
def appeal_submit(guild_id: int):
    who, body, err = _who(guild_id)
    if err:
        return err
    return _with_db(lambda db: jsonify(
        appeals.submit(db, db.get(Guild, guild_id), who[0], who[1], str(body.get("text") or ""))))


@appeals_bp.get("/api/guilds/<int:guild_id>/appeals")
@login_required
def list_appeals(guild_id: int):
    ok, err = access.manage_or_403(g.db, g.user_id, guild_id)
    if not ok:
        return err
    q = g.db.query(BanAppeal).filter_by(guild_id=guild_id)
    waiting = q.filter_by(status=appeals.OPEN).order_by(BanAppeal.id).limit(100).all()
    decided = q.filter(BanAppeal.status != appeals.OPEN).order_by(BanAppeal.decided_at.desc()).limit(20).all()
    return jsonify(open=[a.to_dict() for a in waiting], decided=[a.to_dict() for a in decided],
                   link=appeals.page_url(guild_id), kill_switch=not appeals.enabled())


@appeals_bp.post("/api/guilds/<int:guild_id>/appeals/<int:appeal_id>")
@login_required
def decide_appeal(guild_id: int, appeal_id: int):
    ok, err = access.manage_or_403(g.db, g.user_id, guild_id)
    if not ok:
        return err
    body = request.get_json(silent=True) or {}
    if body.get("decision") not in ("accept", "decline"):
        return jsonify(error="bad_decision"), 400
    appeal = g.db.get(BanAppeal, appeal_id)
    if appeal is None or appeal.guild_id != guild_id:
        return jsonify(error="not_found"), 404
    problem = appeals.decide(g.db, g.db.get(Guild, guild_id), appeal, body["decision"] == "accept",
                             g.user_id, str(body.get("reply") or ""))
    if problem:
        message = {"already_decided": "Someone already answered this appeal.",
                   "missing_permission": "The bot needs the Ban Members permission to lift this ban.",
                   }.get(problem, "Discord didn't answer. Try again in a minute.")
        return jsonify(error=problem, message=message), 409 if problem == "already_decided" else 502
    return jsonify(ok=True)
