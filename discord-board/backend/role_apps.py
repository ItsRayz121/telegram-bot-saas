"""Role applications: members apply on Discord (/applyrole), staff review in the
dashboard. DB helpers are pure (testable); the slash command is a thin wrapper.

Config lives in GuildSettings.extra["role_apps"] = {"roles": [{"role_id", "label"}]}.
Only roles an admin listed can be applied for, and a role that carries moderation or
management permissions can never be listed - the application path is not a way to
become staff.
"""
from __future__ import annotations

import logging

from sqlalchemy.exc import IntegrityError

import role_policy
from database import SessionLocal
from models import GuildSettings, RoleApplication

log = logging.getLogger("guildizer.roleapps")
MAX_ROLES = 10


def configured_roles(extra) -> list[dict]:
    out = []
    for r in ((extra or {}).get("role_apps") or {}).get("roles") or []:
        if str(r.get("role_id", "")).isdigit():
            out.append({"role_id": str(r["role_id"]), "label": str(r.get("label") or "")[:60]})
    return out[:MAX_ROLES]


def submit(db, guild_id: int, user_id: int, username: str | None, role_id: int, evidence: str):
    """(status, application). status: ok | not_offered | already_pending | unsafe."""
    row = db.get(GuildSettings, guild_id)
    offered = {r["role_id"] for r in configured_roles(row.extra if row else None)}
    if str(role_id) not in offered:
        return "not_offered", None
    if role_policy.check_roles(db, guild_id, [role_id]):
        return "unsafe", None
    q = db.query(RoleApplication).filter_by(guild_id=guild_id, user_id=user_id, role_id=role_id, status="pending")
    dup = q.first()
    if dup is not None:
        return "already_pending", dup
    app = RoleApplication(guild_id=guild_id, user_id=user_id, username=(username or "")[:120] or None,
                          role_id=role_id, evidence=(evidence or "").strip()[:1000] or None)
    try:
        with db.begin_nested():                 # savepoint: a unique-index race rolls back only this insert
            db.add(app)
            db.flush()
    except IntegrityError:
        return "already_pending", q.first()
    return "ok", app


def attach_role_app_commands(client) -> None:
    from gateway_components import attach_role_apps
    attach_role_apps(client)
