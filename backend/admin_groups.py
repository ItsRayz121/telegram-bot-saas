"""Every Telegram group a bot runs, official and custom, for the admin pages.

Groups live in two places: ``telegram_groups`` (official bot, plus custom-bot groups that
were linked there) and the custom bots' own ``bots``/``groups`` tables. A custom bot always
writes the second and often never gets a row in the first, so admin pages that read only
``telegram_groups`` miss it. This module adds the missing ones, one entry per Telegram chat.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import and_, case, exists, func, literal, or_, select, union_all

from .models import AuditLog, Bot, CustomBot, FeatureUsageEvent, Group, Member, TelegramGroup, User, db

INACTIVE_AFTER = timedelta(days=14)


def _iso(dt):
    return dt.isoformat() if dt else None


LEFT = ("removed", "pending")


def taken_over():
    """telegram_groups rows of the official bot where it is gone (or was never linked) and a
    custom bot runs the chat now. The custom bot's record is the one to show."""
    g, b = db.aliased(Group), db.aliased(Bot)
    return and_(func.coalesce(TelegramGroup.linked_via_bot_type, "") == "official",
                func.coalesce(TelegramGroup.bot_status, "").in_(LEFT),
                exists().where(g.telegram_group_id == TelegramGroup.telegram_group_id,
                               b.id == g.bot_id, b.is_active.is_(True)))


def _legacy_only():
    """One row per chat to show from the custom bot's own record: no telegram_groups row, or
    one that was taken over. Several bots may know the chat: a running one first, then the
    newest."""
    rank = func.row_number().over(
        partition_by=Group.telegram_group_id,
        order_by=(case((Bot.is_active.is_(True), 0), else_=1), Group.id.desc()),
    )
    ranked = (
        select(Group.id, Group.telegram_group_id, Group.group_name, Group.chat_username,
               Group.telegram_member_count, Group.created_at,
               Bot.is_active.label("bot_active"), Bot.user_id.label("owner_id"), rank.label("rank"))
        .join(Bot, Bot.id == Group.bot_id)
        .where(func.coalesce(Group.chat_type, "group") != "private",
               ~exists().where(TelegramGroup.telegram_group_id == Group.telegram_group_id, ~taken_over()))
        .subquery()
    )
    return select(ranked).where(ranked.c.rank == 1).subquery()


def _custom_active_since(chat_col, cutoff):
    """Someone wrote in this chat after `cutoff`, as seen by a custom bot."""
    g = db.aliased(Group)
    return exists().where(g.telegram_group_id == chat_col, Member.group_id == g.id,
                          Member.last_message_at >= cutoff)


def list_groups(*, page=1, per_page=50, search="", status="", bot_type="", visibility="",
                min_members=None, recent=False, health=""):
    """One page of all groups, newest first: ``(rows, total)``."""
    now = datetime.utcnow()
    tg, lg = TelegramGroup, _legacy_only()
    a, b = [~taken_over()], []        # conditions for telegram_groups / custom-bot-only groups
    if search:
        like = f"%{search}%"
        a.append(or_(tg.title.ilike(like), tg.telegram_group_id.ilike(like), tg.username.ilike(like)))
        b.append(or_(lg.c.group_name.ilike(like), lg.c.telegram_group_id.ilike(like), lg.c.chat_username.ilike(like)))
    if status == "inactive":
        cutoff = now - INACTIVE_AFTER
        a.append(and_(or_(tg.last_activity.is_(None), tg.last_activity < cutoff),
                      ~_custom_active_since(tg.telegram_group_id, cutoff)))
        b.append(or_(lg.c.bot_active.isnot(True), ~_custom_active_since(lg.c.telegram_group_id, cutoff)))
    elif status:
        a.append(tg.bot_status == status)
        b.append(lg.c.bot_active.is_(True) if status == "active" else literal(False))
    if bot_type == "official":
        a.append(tg.linked_via_bot_type == "official")
        b.append(literal(False))
    elif bot_type == "custom":
        a.append(tg.linked_via_bot_type == "custom")
    if visibility == "public":
        a.append(func.coalesce(tg.username, "") != "")
        b.append(func.coalesce(lg.c.chat_username, "") != "")
    elif visibility == "private":
        a.append(func.coalesce(tg.username, "") == "")
        b.append(func.coalesce(lg.c.chat_username, "") == "")
    if min_members:
        a.append(tg.member_count >= min_members)
        b.append(lg.c.telegram_member_count >= min_members)
    if recent:
        a.append(tg.created_at >= now - timedelta(days=7))
        b.append(lg.c.created_at >= now - timedelta(days=7))
    if health == "disabled":
        a.append(tg.is_disabled.is_(True))
        b.append(literal(False))
    elif health == "warning":
        a.append(tg.bot_status.in_(("removed", "disabled")))
        b.append(lg.c.bot_active.isnot(True))

    u = union_all(
        select(literal(0).label("kind"), tg.id.label("id"), tg.created_at.label("created_at")).where(*a),
        select(literal(1).label("kind"), lg.c.id.label("id"), lg.c.created_at.label("created_at")).where(*b),
    ).subquery()
    total = db.session.execute(select(func.count()).select_from(u)).scalar() or 0
    page = max(1, page or 1)
    per_page = max(1, per_page or 50)
    keys = db.session.execute(
        select(u.c.kind, u.c.id).order_by(u.c.created_at.desc(), u.c.kind, u.c.id.desc())
        .offset((page - 1) * per_page).limit(per_page)).all()

    tgs = {t.id: t for t in tg.query.filter(tg.id.in_([i for k, i in keys if k == 0])).all()} if keys else {}
    legacy = {g.id: g for g in Group.query.filter(Group.id.in_([i for k, i in keys if k == 1])).all()} if keys else {}
    names = _custom_names(legacy.values(), tgs.values())
    owners = _owners({t.owner_user_id for t in tgs.values()} | {g.bot.user_id for g in legacy.values()})
    seen = _last_messages([t.telegram_group_id for t in tgs.values() if t.linked_via_bot_type == "custom"]
                          + [g.telegram_group_id for g in legacy.values()])
    rows = []
    for kind, i in keys:
        row = tgs.get(i) if kind == 0 else legacy.get(i)
        if row is None:
            continue
        if kind == 0:
            d = row.to_dict()
            d["source"] = "telegram_groups"
            d["bot_username"] = names["linked"].get(row.linked_bot_id) or names["chat"].get(row.telegram_group_id) \
                if row.linked_via_bot_type == "custom" else None
            d["command_count"] = len(row.custom_commands)
        else:
            d = legacy_dict(row, names["twin"])
        last = seen.get(row.telegram_group_id)
        if last and (not d["last_activity"] or last.isoformat() > d["last_activity"]):
            d["last_activity"] = last.isoformat()
        owner = owners.get(d["owner_user_id"])
        d["owner_email"] = owner.email if owner else None
        d["owner_name"] = owner.full_name if owner else None
        rows.append(d)
    return rows, total


def connected():
    """(id, created_at) of every listed group, for counting over time."""
    lg = _legacy_only()
    return union_all(
        select(TelegramGroup.id.label("id"), TelegramGroup.created_at.label("created_at")).where(~taken_over()),
        select(lg.c.id.label("id"), lg.c.created_at.label("created_at"))).subquery().c


def running_bots() -> int:
    """Bots at work in groups: every running custom bot once, plus the official bot."""
    names = {(u or "").lstrip("@").lower() for (u,) in
             db.session.query(Bot.bot_username).filter(Bot.is_active.is_(True)).all()}
    names |= {(u or "").lstrip("@").lower() for (u,) in
              db.session.query(CustomBot.bot_username).filter(CustomBot.status == "active").all()}
    return len(names - {""}) + 1


def counts() -> dict:
    """Totals over both places."""
    lg = _legacy_only()
    n, running, public = db.session.execute(
        select(func.count(), func.coalesce(func.sum(case((lg.c.bot_active.is_(True), 1), else_=0)), 0),
               func.coalesce(func.sum(case((func.coalesce(lg.c.chat_username, "") != "", 1), else_=0)), 0))
        .select_from(lg)).one()
    public += TelegramGroup.query.filter(~taken_over(), func.coalesce(TelegramGroup.username, "") != "").count()
    by_type = dict(db.session.query(TelegramGroup.linked_via_bot_type, func.count(TelegramGroup.id)).filter(~taken_over())
                   .group_by(TelegramGroup.linked_via_bot_type).all())
    custom = int(by_type.pop("custom", 0)) + int(n)
    owners = union_all(
        select(TelegramGroup.owner_user_id.label("uid")).where(TelegramGroup.owner_user_id.isnot(None)),
        select(lg.c.owner_id.label("uid"))).subquery()
    return {"legacy": int(n), "legacy_running": int(running), "custom": custom, "public": int(public),
            "official": int(sum(by_type.values())),
            "owners": db.session.execute(select(func.count(func.distinct(owners.c.uid)))).scalar() or 0}


def _owners(ids) -> dict:
    ids = {i for i in ids if i}
    return {u.id: u for u in User.query.filter(User.id.in_(ids)).all()} if ids else {}


def _twins(names) -> dict:
    """bot username (lowercase) -> its custom_bots row."""
    names = {(n or "").lstrip("@").lower() for n in names} - {""}
    if not names:
        return {}
    return {c.bot_username.lstrip("@").lower(): c
            for c in CustomBot.query.filter(func.lower(CustomBot.bot_username).in_(
                names | {"@" + n for n in names})).all()}


def _custom_names(legacy, tgs) -> dict:
    from .bot_links import custom_bot_labels_for_tgids
    tgs = [t for t in tgs if t.linked_via_bot_type == "custom"]
    ids = {t.linked_bot_id for t in tgs if t.linked_bot_id}
    linked = {c.id: (c.bot_username or "").lstrip("@") for c in CustomBot.query.filter(CustomBot.id.in_(ids)).all()} if ids else {}
    chat = {k: v.lstrip("@") for k, v in custom_bot_labels_for_tgids(
        [t.telegram_group_id for t in tgs if t.linked_bot_id not in linked]).items()}
    return {"linked": linked, "chat": chat, "twin": _twins(g.bot.bot_username for g in legacy)}


def _last_messages(chat_ids) -> dict:
    """chat id -> when a custom bot last saw a message there."""
    if not chat_ids:
        return {}
    return {c: t for c, t in db.session.query(Group.telegram_group_id, func.max(Member.last_message_at))
            .join(Member, Member.group_id == Group.id)
            .filter(Group.telegram_group_id.in_(set(chat_ids)))
            .group_by(Group.telegram_group_id).all() if t}


def legacy_dict(g, twins=None) -> dict:
    """A custom bot's own group record in the shape of TelegramGroup.to_dict()."""
    name = (g.bot.bot_username or "").lstrip("@")
    twin = (_twins([name]) if twins is None else twins).get(name.lower())
    return {
        "id": None, "source": "custom_bot", "telegram_group_id": g.telegram_group_id,
        "title": g.group_name or g.telegram_group_id, "username": g.chat_username or None, "invite_link": None,
        "owner_user_id": g.bot.user_id, "linked_via_bot_type": "custom",
        "linked_bot_id": twin.id if twin else None, "legacy_bot_id": g.bot_id, "bot_username": name or None,
        "bot_status": "active" if g.bot.is_active else "inactive", "bot_permissions": None,
        "linked_at": _iso(g.created_at), "last_activity": None, "is_disabled": False,
        "created_at": _iso(g.created_at), "updated_at": None, "member_count": g.telegram_member_count or 0,
        "member_count_synced_at": None, "description": None, "group_context": "group_management",
        "command_count": 0,
    }


def custom_records(chat_id) -> list:
    """The custom bots' own records of this chat: a running bot first, then the newest."""
    return (Group.query.join(Bot, Bot.id == Group.bot_id)
            .filter(Group.telegram_group_id == str(chat_id), func.coalesce(Group.chat_type, "group") != "private")
            .order_by(case((Bot.is_active.is_(True), 0), else_=1), Group.id.desc()).all())


def refs_filter(model, chat_id, records):
    """Rows of a usage table for this chat: official rows use the chat id, custom-bot rows
    use the id of the bot's own group record."""
    cond = model.group_ref == str(chat_id)
    if records:
        cond = or_(cond, and_(model.scope == "custom", model.group_ref.in_([str(g.id) for g in records])))
    return cond


def activity(chat_id, records, last_activity=None, running=True) -> dict:
    """Is a bot really working in this chat."""
    now = datetime.utcnow()
    mine = refs_filter(FeatureUsageEvent, chat_id, records)
    week, last_action = db.session.query(
        func.coalesce(func.sum(case((FeatureUsageEvent.created_at >= now - timedelta(days=7),
                                     FeatureUsageEvent.count), else_=0)), 0),
        func.max(FeatureUsageEvent.created_at)).filter(mine).one()
    last_seen = max([t for t in (last_activity, last_action, _last_messages([str(chat_id)]).get(str(chat_id))) if t],
                    default=None)
    return {
        "bot_running": bool(running), "actions_7d": int(week or 0), "last_action_at": _iso(last_action),
        "last_seen_at": _iso(last_seen),
        "state": "off" if not running else
                 "working" if last_seen and last_seen >= now - timedelta(days=7) else "quiet",
    }


def recent_audit(records, limit=15) -> list:
    """The custom bot's own log, in the shape of BotEvent.to_dict()."""
    if not records:
        return []
    rows = (AuditLog.query.filter(AuditLog.group_id.in_([g.id for g in records]))
            .order_by(AuditLog.timestamp.desc()).limit(limit).all())
    return [{"id": f"a{r.id}", "event_type": r.action_type,
             "message": " · ".join(x for x in (r.target_username or r.target_user_id, r.reason) if x),
             "created_at": _iso(r.timestamp)} for r in rows]


def resolve_refs(refs) -> dict:
    """group_ref (a chat id, or a custom bot's group record id) -> {title, telegram_group_id}."""
    refs = {str(r) for r in refs if r}
    if not refs:
        return {}
    out = {t.telegram_group_id: {"title": t.title, "telegram_group_id": t.telegram_group_id}
           for t in TelegramGroup.query.filter(TelegramGroup.telegram_group_id.in_(refs)).all()}
    left = refs - set(out)
    ids = [int(r) for r in left if r.isascii() and r.isdigit() and int(r) < 2**31]
    if left:
        for g in Group.query.filter(or_(Group.id.in_(ids), Group.telegram_group_id.in_(left))).all():
            hit = {"title": g.group_name or g.telegram_group_id, "telegram_group_id": g.telegram_group_id}
            for key in {str(g.id), g.telegram_group_id} & left:
                out.setdefault(key, hit)
    return out
