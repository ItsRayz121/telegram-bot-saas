"""Dashboard endpoints for the shared ban list (shared_bans.py). The on/off switch is
saved with the moderation settings; these routes list, add and remove people."""
from __future__ import annotations

from flask import Blueprint, g, jsonify, request
from sqlalchemy import or_

import access
import shared_bans
from auth import login_required
from models import Guild, SharedBan

shared_bans_bp = Blueprint("shared_bans", __name__)
PAGE = 50


def _guild(guild_id: int, owner_only: bool):
    ok, err = access.manage_or_403(g.db, g.user_id, guild_id)
    if not ok:
        return None, err
    gd = g.db.get(Guild, guild_id)
    if gd is None:
        return None, (jsonify(error="not_found"), 404)
    if owner_only and gd.owner_id != g.user_id:
        return None, (jsonify(error="owner_only", message="Only the server owner can change the shared ban list."), 403)
    return gd, None


@shared_bans_bp.get("/api/guilds/<int:guild_id>/shared-bans")
@login_required
def list_shared_bans(guild_id: int):
    gd, err = _guild(guild_id, owner_only=False)
    if err:
        return err
    owner = gd.owner_id == g.user_id
    guilds = shared_bans.members(g.db, gd.owner_id)
    out = {"is_owner": owner, "kill_switch": not shared_bans.enabled(),
           "group_count": len(guilds), "bans": [], "total": 0}
    if not owner:
        return jsonify(out)  # the list covers servers this person may not have access to
    q = g.db.query(SharedBan).filter_by(owner_id=gd.owner_id, lifted_at=None)
    search = (request.args.get("q") or "").strip()
    if search:
        cond = [SharedBan.username.ilike(f"%{search}%")]
        if search.isdigit() and len(search) <= 19:
            cond.append(SharedBan.user_id == int(search))
        q = q.filter(or_(*cond))
    page = max(1, request.args.get("page", 1, type=int))
    names = {x.id: x.name for x in guilds}
    out["total"] = q.count()
    out["groups"] = sorted(n or "Server" for n in names.values())
    out["bans"] = [r.to_dict(names) for r in
                   q.order_by(SharedBan.created_at.desc()).offset((page - 1) * PAGE).limit(PAGE).all()]
    return jsonify(out)


@shared_bans_bp.post("/api/guilds/<int:guild_id>/shared-bans")
@login_required
def add_shared_ban(guild_id: int):
    gd, err = _guild(guild_id, owner_only=True)
    if err:
        return err
    if not shared_bans.enabled():
        return jsonify(error="paused", message="Shared bans are paused right now."), 503
    body = request.get_json(silent=True) or {}
    uid = str(body.get("user_id") or "").strip()
    if not uid.isdigit() or not 15 <= len(uid) <= 19:
        return jsonify(error="bad_user_id", message="Enter the person's Discord user ID (a long number)."), 400
    if int(uid) == gd.owner_id:
        return jsonify(error="target_is_owner", message="That's your own account."), 400
    if not shared_bans.members(g.db, gd.owner_id):
        return jsonify(error="not_enabled", message="Switch on the shared ban list and save first."), 400
    row, is_new = shared_bans.add(g.db, gd.owner_id, int(uid), str(body.get("name") or ""),
                                  str(body.get("reason") or "Added from the dashboard"))
    if is_new:
        shared_bans.in_background(shared_bans.ban_everywhere, row.id)
    return jsonify(ban=row.to_dict(), already_listed=not is_new), (201 if is_new else 200)


@shared_bans_bp.delete("/api/guilds/<int:guild_id>/shared-bans/<int:ban_id>")
@login_required
def remove_shared_ban(guild_id: int, ban_id: int):
    gd, err = _guild(guild_id, owner_only=True)
    if err:
        return err
    row = g.db.query(SharedBan).filter_by(id=ban_id, owner_id=gd.owner_id, lifted_at=None).first()
    if row is None:
        return jsonify(error="not_found"), 404
    shared_bans.lift(g.db, row)
    shared_bans.in_background(shared_bans.unban_everywhere, row.id)
    return jsonify(ok=True)
