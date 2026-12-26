"""Share a whole bot (Telegizer parity): one code gives someone every server a bot looks
after for you, now and later, as manager or viewer.

bot_key is "official" (servers you manage that Guildizer itself serves) or "bot:<id>" (servers
of a custom bot you own). A share is checked live on every request: it stops covering a server
the moment you no longer manage it, or it moves to another bot. A seat given on one server
(Team tab) wins over a share. Shares never allow changing teams, like seats (team_api._owner_or_403).

  GET    /api/bot-team/bots                       your bots that can be shared
  GET    /api/bot-team/mine                       shares other people gave you
  GET    /api/bot-team/bots/<key>/team            people and open codes
  POST   /api/bot-team/bots/<key>/team/invites    {role}  one-use code (redeemed at /api/team/redeem)
  DELETE /api/bot-team/bots/<key>/team/invites/<id>
  PUT    /api/bot-team/bots/<key>/team/members/<uid>   {role}
  DELETE /api/bot-team/bots/<key>/team/members/<uid>
  DELETE /api/bot-team/shares/<id>                leave a share you were given

Kill switch: GUILD_BOT_SHARING=0 (shares stop giving access; single-server seats keep working).
"""
from __future__ import annotations

import os
import secrets
from datetime import datetime, timedelta

from flask import Blueprint, g, jsonify, request

from auth import login_required
from models import BotShare, BotShareInvite, CustomBot, Guild, User, UserGuild

bot_sharing_bp = Blueprint("bot_sharing", __name__)

OFFICIAL = "official"
ROLES = ("manager", "viewer")
MAX_PEOPLE = 10
CODE_DAYS = 7


def enabled() -> bool:
    import access
    return access.team_access_enabled() and os.environ.get(
        "GUILD_BOT_SHARING", "1").strip().lower() not in ("0", "false", "off", "no")


# ── Access ───────────────────────────────────────────────────────────────────

def _servers(db, owner_id: int, key: str):
    """Query of the servers this owner's share of this bot covers right now."""
    q = (db.query(Guild).join(UserGuild, UserGuild.guild_id == Guild.id)
         .filter(UserGuild.user_id == owner_id, UserGuild.can_manage.is_(True)))
    if key == OFFICIAL:
        return q.filter(Guild.bot_present.is_(True), Guild.custom_bot_id.is_(None))
    return (q.join(CustomBot, CustomBot.id == Guild.custom_bot_id)
            .filter(CustomBot.id == int(key[4:]), CustomBot.owner_user_id == owner_id))


def share_role(db, user_id: int, guild_id: int):
    """'manager' | 'viewer' through a whole-bot share, else None."""
    if not enabled():
        return None
    roles = {s.role for s in db.query(BotShare).filter(BotShare.user_id == user_id).all()
             if _servers(db, s.owner_id, s.bot_key).filter(Guild.id == guild_id).first() is not None}
    return "manager" if "manager" in roles else "viewer" if roles else None


def shared_guild_ids(db, user_id: int) -> list[int]:
    if not enabled():
        return []
    return [gu.id for s in db.query(BotShare).filter(BotShare.user_id == user_id).all()
            for gu in _servers(db, s.owner_id, s.bot_key).all()]


def forget_bot(db, bot_id: int) -> None:
    """A deleted custom bot takes its shares and open codes with it. The caller commits."""
    for model in (BotShare, BotShareInvite):
        db.query(model).filter(model.bot_key == f"bot:{bot_id}").delete(synchronize_session=False)


def forget_user(db, user_id: int) -> int:
    """Everything this person shared or was given. The caller commits."""
    n = db.query(BotShare).filter((BotShare.user_id == user_id) | (BotShare.owner_id == user_id)).delete(
        synchronize_session=False)
    return n + db.query(BotShareInvite).filter(BotShareInvite.owner_id == user_id).delete(synchronize_session=False)


def label(db, key: str) -> str:
    if key == OFFICIAL:
        return "Guildizer"
    bot = db.get(CustomBot, int(key[4:]))
    return bot.bot_username if bot else "a removed bot"


# ── Codes ────────────────────────────────────────────────────────────────────

def redeem(db, user_id: int, code: str):
    """(body, status) for a whole-bot code, or None when the code isn't one. Commits."""
    import access
    inv = db.query(BotShareInvite).filter(BotShareInvite.code == code).one_or_none()
    if inv is None:
        return None
    if not enabled() or not inv.is_open() or not _owns(db, inv.owner_id, inv.bot_key):
        return {"error": "invalid_or_used_code"}, 404
    if inv.owner_id == user_id:
        return {"error": "own_bot", "message": "This is your own bot."}, 400
    role, owner_id, key = inv.role, inv.owner_id, inv.bot_key
    claimed = (db.query(BotShareInvite).filter(BotShareInvite.id == inv.id, BotShareInvite.used_by.is_(None))
               .update({"used_by": user_id, "used_at": datetime.utcnow()}, synchronize_session=False))
    if claimed != 1:
        db.rollback()
        return {"error": "invalid_or_used_code"}, 404
    share = db.query(BotShare).filter_by(bot_key=key, owner_id=owner_id, user_id=user_id).one_or_none()
    if share is None:
        db.add(BotShare(bot_key=key, owner_id=owner_id, user_id=user_id, role=role))
    else:
        share.role = role
    name = label(db, key)
    access.notify(db, owner_id, "Team invite redeemed", f"Your code for all servers of {name} was used.", "info")
    db.commit()
    count = _servers(db, owner_id, key).count()
    return {"ok": True, "scope": "bot", "role": role, "server_count": count,
            "guild": {"name": f"all servers of {name}"}}, 200


def _owns(db, user_id: int, key: str) -> bool:
    if key == OFFICIAL:
        return True         # it covers only servers this person manages
    if not key.startswith("bot:") or not key[4:].isdigit() or len(key) > 13:
        return False
    bot = db.get(CustomBot, int(key[4:]))
    return bot is not None and bot.owner_user_id == user_id


def _open_codes(db, owner_id: int, key: str):
    return db.query(BotShareInvite).filter(
        BotShareInvite.bot_key == key, BotShareInvite.owner_id == owner_id,
        BotShareInvite.used_by.is_(None), BotShareInvite.expires_at > datetime.utcnow())


def _people(db, owner_id: int, key: str):
    return db.query(BotShare).filter(BotShare.bot_key == key, BotShare.owner_id == owner_id)


# ── Routes ───────────────────────────────────────────────────────────────────

def _err(message, status):
    return jsonify(error=message, message=message), status


def _refuse(key=None):
    if not enabled():
        return _err("Sharing a whole bot is paused right now.", 503)
    if key is not None and not _owns(g.db, g.user_id, key):
        return _err("Bot not found", 404)
    return None


@bot_sharing_bp.get("/api/bot-team/bots")
@login_required
def list_bots():
    if (no := _refuse()):
        return no
    out = []
    keys = [OFFICIAL] + [f"bot:{b}" for (b,) in g.db.query(CustomBot.id).filter(
        CustomBot.owner_user_id == g.user_id).order_by(CustomBot.id)]
    for key in keys:
        count = _servers(g.db, g.user_id, key).count()
        if key == OFFICIAL and not count:
            continue        # nothing to share yet
        out.append({"key": key, "label": label(g.db, key), "kind": "official" if key == OFFICIAL else "custom",
                    "group_count": count, "people": _people(g.db, g.user_id, key).count()})
    return jsonify(bots=out)


@bot_sharing_bp.get("/api/bot-team/mine")
@login_required
def mine():
    if not enabled():
        return jsonify(bots=[])
    out = []
    for s in g.db.query(BotShare).filter(BotShare.user_id == g.user_id).all():
        owner = g.db.get(User, s.owner_id)
        out.append({"bot_key": s.id, "role": s.role, "label": label(g.db, s.bot_key),
                    "group_count": _servers(g.db, s.owner_id, s.bot_key).count(),
                    "owner_name": (owner.global_name or owner.username) if owner else None})
    return jsonify(bots=out)


@bot_sharing_bp.delete("/api/bot-team/shares/<int:share_id>")
@login_required
def leave(share_id: int):
    n = g.db.query(BotShare).filter(BotShare.id == share_id, BotShare.user_id == g.user_id).delete(
        synchronize_session=False)
    g.db.commit()
    return jsonify(ok=True) if n else _err("Not found", 404)


@bot_sharing_bp.get("/api/bot-team/bots/<key>/team")
@login_required
def team(key: str):
    if (no := _refuse(key)):
        return no
    return jsonify(members=[_person(s) for s in _people(g.db, g.user_id, key).order_by(BotShare.id)],
                   invites=[i.to_dict() for i in _open_codes(g.db, g.user_id, key).order_by(BotShareInvite.id)],
                   max_members=MAX_PEOPLE, group_count=_servers(g.db, g.user_id, key).count(),
                   label=label(g.db, key))


def _person(share: BotShare) -> dict:
    user = g.db.get(User, share.user_id)
    return {"user_id": str(share.user_id), "role": share.role, "email": None,
            "full_name": (user.global_name or user.username) if user else f"User {share.user_id}",
            "avatar_url": user.avatar_url() if user else None}


def _role():
    role = (request.get_json(silent=True) or {}).get("role", "manager")
    return role if role in ROLES else None


@bot_sharing_bp.post("/api/bot-team/bots/<key>/team/invites")
@login_required
def create_code(key: str):
    if (no := _refuse(key)):
        return no
    role = _role()
    if role is None:
        return _err("Choose manager or viewer.", 400)
    if _people(g.db, g.user_id, key).count() + _open_codes(g.db, g.user_id, key).count() >= MAX_PEOPLE:
        return _err(f"A bot can be shared with up to {MAX_PEOPLE} people, open codes included.", 403)
    inv = BotShareInvite(bot_key=key, owner_id=g.user_id, role=role, code=secrets.token_urlsafe(12),
                         expires_at=datetime.utcnow() + timedelta(days=CODE_DAYS))
    g.db.add(inv)
    g.db.commit()
    return jsonify(invite=inv.to_dict()), 201


@bot_sharing_bp.delete("/api/bot-team/bots/<key>/team/invites/<int:invite_id>")
@login_required
def cancel_code(key: str, invite_id: int):
    if (no := _refuse(key)):
        return no
    n = _open_codes(g.db, g.user_id, key).filter(BotShareInvite.id == invite_id).delete(synchronize_session=False)
    g.db.commit()
    return jsonify(ok=True) if n else _err("Code not found", 404)


@bot_sharing_bp.put("/api/bot-team/bots/<key>/team/members/<int:user_id>")
@login_required
def set_role(key: str, user_id: int):
    if (no := _refuse(key)):
        return no
    role = _role()
    share = _people(g.db, g.user_id, key).filter(BotShare.user_id == user_id).one_or_none()
    if role is None or share is None:
        return _err("Member not found" if role else "Choose manager or viewer.", 404 if role else 400)
    share.role = role
    g.db.commit()
    return jsonify(member=_person(share))


@bot_sharing_bp.delete("/api/bot-team/bots/<key>/team/members/<int:user_id>")
@login_required
def remove(key: str, user_id: int):
    import access
    # Ending access must work even while sharing is paused, so only ownership is checked.
    if not _owns(g.db, g.user_id, key):
        return _err("Bot not found", 404)
    n = _people(g.db, g.user_id, key).filter(BotShare.user_id == user_id).delete(synchronize_session=False)
    if n:
        access.notify(g.db, user_id, "Team access removed",
                      f"Your access to all servers of {label(g.db, key)} was removed.", "warning")
    g.db.commit()
    return jsonify(ok=True) if n else _err("Member not found", 404)
