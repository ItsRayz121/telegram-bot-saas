"""Rewards shop: members spend the XP they earned on rewards the admins list.
Works for the official bot and custom bots: messages go out over REST with the token of the
bot that serves the server. Same rules as the Telegram board's backend/rewards.py (a copy,
not an import).

There is no second currency. A member's balance is their XP minus what they have spent in
this server (RewardWallet.spent), so spending never lowers their XP, level or rank.

Kinds: custom (an admin hands it over), role (given at once, optionally for N days), whitelist
(the member's saved /wallet is attached) and giveaway (an entry into a running giveaway).
Roles with staff permissions are refused, as everywhere members can get a role themselves.

The shop is a message in a channel with one button per reward. A press shows the price and a
Buy button, only to that member. Spending is one conditional update (spent + cost <= XP), and
stock is another, so two quick presses can't overspend or oversell. A reward that needs
approval holds the points until an admin approves it; a decline gives them back.

Kill switch: REWARDS_ENABLED=0 stops buying (the dashboard still works).
"""
from __future__ import annotations

import asyncio
import csv
import io
import logging
import os
from datetime import datetime, timedelta

import discord
import requests
from sqlalchemy.exc import IntegrityError

import discord_api
import plan_limits
from database import SessionLocal
from models import Giveaway, GiveawayEntry, Guild, Member, Reward, RewardRedemption, RewardShop, RewardWallet
from social_alerts import AlertError as RewardError, _channel
from team_direct import bot_token_for

log = logging.getLogger(__name__)

KINDS = ("custom", "role", "whitelist", "giveaway")
PENDING, DONE, DECLINED = "pending", "done", "declined"
NAME_MAX, DETAILS_MAX = 80, 300
COST_MAX = 1_000_000


def enabled() -> bool:
    return os.environ.get("REWARDS_ENABLED", "1").strip().lower() not in ("0", "false", "off", "no")


def _rewards(db, guild_id):
    return db.query(Reward).filter(Reward.guild_id == guild_id, Reward.deleted.is_(False))


# ── Points ───────────────────────────────────────────────────────────────────

def balance(db, guild_id, user_id) -> tuple[int, int, int]:
    """(points to spend, XP earned, spent)."""
    m = db.get(Member, (guild_id, user_id))
    xp = (m.xp or 0) if m else 0
    w = db.get(RewardWallet, (guild_id, user_id))
    spent = (w.spent or 0) if w else 0
    return max(0, xp - spent), xp, spent


def _wallet(db, guild_id, user_id):
    if db.get(RewardWallet, (guild_id, user_id)) is None:
        db.add(RewardWallet(guild_id=guild_id, user_id=user_id, spent=0))
        try:
            db.commit()
        except IntegrityError:          # made at the same moment by another press
            db.rollback()


# ── Dashboard: rewards ───────────────────────────────────────────────────────

def _number(value, lo, hi, what, optional=False):
    if optional and value in (None, ""):
        return None
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = None
    if n is None or not lo <= n <= hi:
        raise RewardError(f"{what} must be between {lo} and {hi}.")
    return n


def _check_role(db, guild, role_id) -> int:
    """Members buy this role themselves, so it must never carry power."""
    import role_policy
    if not str(role_id or "").isdigit() or int(role_id) == guild.id:
        raise RewardError("Choose a role.")
    try:
        roles = discord_api.get_guild_roles(guild.id, bot_token_for(db, guild))
    except requests.RequestException:
        raise RewardError("Discord didn't answer. Try again in a minute.", 502, "discord")
    role = next((r for r in roles if str(r.get("id")) == str(role_id)), None)
    if role is None or role.get("managed"):
        raise RewardError("The bot can't give that role.")
    if role_policy.dangerous_perms(role.get("permissions")):
        raise RewardError("That role has staff permissions. Members buy it themselves, so pick a role without them.")
    return int(role_id)


def _clean(db, guild, body, current=None) -> dict:
    def get(k, d=None):
        return body.get(k, getattr(current, k) if current else d)
    name = str(get("name") or "").strip()[:NAME_MAX]
    if not name:
        raise RewardError("Name the reward.")
    kind = get("kind", "custom")
    if kind not in KINDS:
        raise RewardError("Choose what kind of reward it is.")
    out = {"name": name, "details": str(get("details") or "").strip()[:DETAILS_MAX] or None, "kind": kind,
           "cost": _number(get("cost"), 1, COST_MAX, "The price"),
           "stock": _number(get("stock"), 0, 100_000, "Stock", optional=True),
           "per_member": _number(get("per_member"), 1, 1000, "The limit per member", optional=True),
           "needs_approval": bool(get("needs_approval", False)), "active": bool(get("active", True)),
           "role_id": None, "role_days": None, "giveaway_id": None}
    if kind == "role":
        role = get("role_id")
        same = current is not None and str(current.role_id or "") == str(role or "")
        out["role_id"] = int(role) if same else _check_role(db, guild, role)
        out["role_days"] = _number(get("role_days"), 1, 365, "Days", optional=True)
    if kind == "giveaway":
        gid = get("giveaway_id")
        g = (db.query(Giveaway).filter_by(id=int(gid), guild_id=guild.id).first() if str(gid or "").isdigit() else None)
        if g is None or g.status != "active":
            raise RewardError("Choose a running giveaway.")
        out["giveaway_id"] = g.id
    return out


def get_reward(db, guild_id, reward_id) -> Reward:
    r = _rewards(db, guild_id).filter(Reward.id == reward_id).first()
    if r is None:
        raise RewardError("That reward doesn't exist.", 404, "not_found")
    return r


def create_reward(db, guild, body) -> Reward:
    fields = _clean(db, guild, body)
    cap = plan_limits.limit(db, guild.id, "rewards")
    if _rewards(db, guild.id).count() >= cap:
        raise RewardError(f"Your plan allows {cap} rewards per server. Delete one or upgrade.", 402, "plan_limit_reached")
    r = Reward(guild_id=guild.id, position=_rewards(db, guild.id).count(), deleted=False, **fields)
    db.add(r)
    db.commit()
    refresh_shop(db, guild)
    return r


def update_reward(db, guild, r, body) -> Reward:
    for k, v in _clean(db, guild, body, r).items():
        setattr(r, k, v)
    db.commit()
    refresh_shop(db, guild)
    return r


def delete_reward(db, guild, r):
    """Hidden, not removed: redemptions still point at it."""
    r.deleted, r.active = True, False
    db.commit()
    refresh_shop(db, guild)


# ── Dashboard: redemptions ───────────────────────────────────────────────────

def get_redemption(db, guild_id, redemption_id) -> RewardRedemption:
    x = db.query(RewardRedemption).filter_by(id=redemption_id, guild_id=guild_id).first()
    if x is None:
        raise RewardError("That request doesn't exist.", 404, "not_found")
    return x


def _give_back(db, x):
    """Return the points and the stock of a declined request. The caller commits."""
    db.query(RewardWallet).filter_by(guild_id=x.guild_id, user_id=x.user_id).update(
        {"spent": RewardWallet.spent - x.cost}, synchronize_session=False)
    db.query(Reward).filter(Reward.id == x.reward_id, Reward.stock.isnot(None)).update(
        {"stock": Reward.stock + 1}, synchronize_session=False)


def decide(db, guild, x, approve, user_id) -> str | None:
    """Approve (and deliver) or decline a pending request. Returns a warning or None."""
    new = DONE if approve else DECLINED
    if not db.query(RewardRedemption).filter_by(id=x.id, status=PENDING).update(
            {"status": new, "decided_by": user_id, "decided_at": datetime.utcnow()}, synchronize_session=False):
        db.rollback()
        raise RewardError("Someone already answered that request.", 409, "decided")
    warning = None
    if approve:
        r = db.get(Reward, x.reward_id)
        problem = _deliver(db, guild, r, x.user_id, x.name) if r else None
        if problem:                     # couldn't hand it over: decline and give the points back
            db.query(RewardRedemption).filter_by(id=x.id).update({"status": DECLINED}, synchronize_session=False)
            _give_back(db, x)
            warning = f"{problem} The points were given back."
    else:
        _give_back(db, x)
    db.commit()
    refresh_shop(db, guild)
    return warning


def overview(db, guild) -> dict:
    rows = (db.query(RewardRedemption).filter_by(guild_id=guild.id)
            .order_by(RewardRedemption.status != PENDING, RewardRedemption.id.desc()).limit(200).all())
    shop = db.get(RewardShop, guild.id)
    running = db.query(Giveaway).filter_by(guild_id=guild.id, status="active").order_by(Giveaway.ends_at).all()
    return {"rewards": [r.to_dict() for r in _rewards(db, guild.id).order_by(Reward.position, Reward.id).all()],
            "redemptions": [x.to_dict() for x in rows],
            "pending": sum(1 for x in rows if x.status == PENDING),
            "shop": {"posted": bool(shop and shop.message_id),
                     "channel_id": str(shop.channel_id) if shop and shop.channel_id else "",
                     "posted_at": shop.posted_at.isoformat() + "Z" if shop and shop.posted_at else None},
            "giveaways": [{"id": g.id, "name": g.prize} for g in running],
            "kinds": list(KINDS), "limit": plan_limits.limit(db, guild.id, "rewards"), "kill_switch": not enabled()}


def _cell(value) -> str:
    """Text a spreadsheet won't run as a formula."""
    text = str(value or "")
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def export_csv(db, guild_id) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Date (UTC)", "Member", "Discord ID", "Reward", "Points", "Wallet", "Status"])
    for x in db.query(RewardRedemption).filter_by(guild_id=guild_id).order_by(RewardRedemption.id.desc()).limit(5000):
        w.writerow([f"{x.created_at:%Y-%m-%d %H:%M}", _cell(x.name), str(x.user_id), _cell(x.reward_name), x.cost,
                    _cell(x.wallet), x.status])
    return out.getvalue()


# ── The shop message ─────────────────────────────────────────────────────────

def _shown(db, guild_id) -> list:
    return (_rewards(db, guild_id).filter(Reward.active.is_(True)).order_by(Reward.position, Reward.id).limit(20).all())


def _plain(text) -> str:
    return discord.utils.escape_markdown(text or "")


def shop_embed(rewards) -> dict:
    lines = ["Spend the XP you earned. Spending never lowers your level.", ""]
    if not rewards:
        lines.append("Nothing to buy right now.")
    for r in rewards:
        left = "" if r.stock is None else (" · sold out" if r.stock <= 0 else f" · {r.stock} left")
        lines.append(f"**{_plain(r.name)}** — {r.cost:,} points{left}")
        if r.details:
            lines.append(_plain(r.details))
    return {"title": "🛍 Rewards shop", "description": "\n".join(lines)[:4000], "color": 0x4A9EF5}


def _buttons(rewards) -> list:
    buttons = [{"type": 2, "style": 1, "label": f"{r.name[:60]} · {r.cost:,}", "custom_id": f"gz:rw:{r.id}"} for r in rewards]
    buttons.append({"type": 2, "style": 2, "label": "My points", "custom_id": "gz:rw:me"})
    return [{"type": 1, "components": buttons[i:i + 5]} for i in range(0, len(buttons), 5)]


def post_shop(db, guild, body) -> RewardShop:
    """Post the shop message (replacing the old one)."""
    channel = _channel(db, guild, body.get("channel_id"))
    rewards = _shown(db, guild.id)
    if not rewards:
        raise RewardError("Add a reward first.", 409, "empty")
    token = bot_token_for(db, guild)
    try:
        sent = discord_api.post_message(channel, token, "", _buttons(rewards), embeds=[shop_embed(rewards)])
    except requests.RequestException as exc:
        from giveaways import _problem
        raise RewardError(_problem(exc)[0], 502, "discord")
    shop = db.get(RewardShop, guild.id) or RewardShop(guild_id=guild.id)
    if shop.message_id and shop.channel_id:
        try:
            discord_api.delete_message(shop.channel_id, shop.message_id, token)
        except requests.RequestException:
            pass
    shop.channel_id, shop.message_id, shop.posted_at = channel, int(sent["id"]), datetime.utcnow()
    db.add(shop)
    db.commit()
    return shop


def refresh_shop(db, guild):
    """Bring the shop message up to date. Best effort: somebody may have deleted it."""
    shop = db.get(RewardShop, guild.id)
    if not shop or not shop.message_id:
        return
    rewards = _shown(db, guild.id)
    try:
        discord_api.edit_message(shop.channel_id, shop.message_id, bot_token_for(db, guild),
                                 {"embeds": [shop_embed(rewards)], "components": _buttons(rewards)})
    except requests.RequestException as exc:
        log.info("shop in %s not refreshed: %s", guild.id, exc.__class__.__name__)


# ── Buying ───────────────────────────────────────────────────────────────────

def _deliver(db, guild, r, user_id, name) -> str | None:
    """Hand over what can be handed over automatically. Returns a problem or None. The caller commits."""
    if r.kind == "giveaway":
        g = db.get(Giveaway, r.giveaway_id) if r.giveaway_id else None
        if g is None or g.status != "active" or g.ends_at <= datetime.utcnow():
            return "That giveaway is over."
        if db.query(GiveawayEntry).filter_by(giveaway_id=g.id, user_id=user_id).first():
            return "They're already in that giveaway."
        db.add(GiveawayEntry(giveaway_id=g.id, user_id=user_id, name=(name or "")[:120]))
        return None
    if r.kind == "role":
        import role_policy
        import temp_roles
        if role_policy.check_roles(db, guild.id, [r.role_id]):
            return "That role can't be given any more."
        try:
            discord_api.set_member_role(guild.id, user_id, r.role_id, True, bot_token_for(db, guild), f"Reward: {r.name}")
        except requests.RequestException:
            return "The bot couldn't give the role."
        if r.role_days and temp_roles.enabled():
            temp_roles.remember(db, guild.id, user_id, r.role_id, r.role_days * 86400, f"Reward: {r.name}", name)
    return None


def preview(guild_id: int, reward_id: int, user_id: int) -> tuple[str, bool]:
    """(text, can buy) for the member who pressed a reward. Sync; opens its own session."""
    db = SessionLocal()
    try:
        if not enabled():
            return "The shop is closed right now. Try again later.", False
        points, xp, spent = balance(db, guild_id, user_id)
        if reward_id == 0:
            return f"You have {points:,} points to spend.\nEarned: {xp:,} XP · Spent: {spent:,}", False
        r = _rewards(db, guild_id).filter(Reward.id == reward_id, Reward.active.is_(True)).first()
        if r is None:
            return "That reward isn't for sale any more.", False
        text = f"**{_plain(r.name)}** costs {r.cost:,} points. You have {points:,}."
        if r.role_days and r.kind == "role":
            text += f"\nYou keep the role for {r.role_days} day{'' if r.role_days == 1 else 's'}."
        return text, points >= r.cost and (r.stock is None or r.stock > 0)
    finally:
        db.close()
        SessionLocal.remove()



def _raced(db, r, user_id):
    """After the wallet lock: the per-member limit, and the same role bought a moment ago."""
    mine = db.query(RewardRedemption).filter(RewardRedemption.reward_id == r.id, RewardRedemption.user_id == user_id,
                                            RewardRedemption.status != DECLINED)
    if r.per_member and mine.count() >= r.per_member:
        return f"You can buy {r.name} {r.per_member} time{'' if r.per_member == 1 else 's'} at most."
    if r.kind == "role" and mine.filter(RewardRedemption.created_at >= datetime.utcnow() - timedelta(minutes=1)).first():
        return "You already have that role."
    return None

def buy(guild_id: int, reward_id: int, user_id: int, name: str, role_ids=()) -> str:
    """The text for the member. Sync; opens its own session."""
    db = SessionLocal()
    try:
        if not enabled():
            return "The shop is closed right now. Try again later."
        guild = db.get(Guild, guild_id)
        r = _rewards(db, guild_id).filter(Reward.id == reward_id, Reward.active.is_(True)).first()
        if r is None or guild is None:
            return "That reward isn't for sale any more."
        points, xp, _ = balance(db, guild_id, user_id)
        if r.stock is not None and r.stock <= 0:
            return f"{r.name} is sold out."
        if r.per_member:
            had = (db.query(RewardRedemption).filter(RewardRedemption.reward_id == r.id, RewardRedemption.user_id == user_id,
                                                     RewardRedemption.status != DECLINED).count())
            if had >= r.per_member:
                return f"You can buy {r.name} {r.per_member} time{'' if r.per_member == 1 else 's'} at most."
        if points < r.cost:
            return f"{r.name} costs {r.cost:,} points. You have {points:,}."
        wallet = None
        if r.kind == "whitelist":
            m = db.get(Member, (guild_id, user_id))
            wallet = (m.wallet or "").strip() if m else ""
            if not wallet:
                return "Save your wallet first with /wallet."
        if r.kind == "role" and r.role_id in set(role_ids or ()):
            return "You already have that role."
        if r.kind == "giveaway":
            g = db.get(Giveaway, r.giveaway_id) if r.giveaway_id else None
            if g is None or g.status != "active" or g.ends_at <= datetime.utcnow():
                return "That giveaway is over."
            if db.query(GiveawayEntry).filter_by(giveaway_id=g.id, user_id=user_id).first():
                return "You're already in that giveaway."
        _wallet(db, guild_id, user_id)
        if not db.query(RewardWallet).filter(RewardWallet.guild_id == guild_id, RewardWallet.user_id == user_id,
                                             RewardWallet.spent + r.cost <= xp).update(
                {"spent": RewardWallet.spent + r.cost}, synchronize_session=False):
            db.rollback()
            return f"{r.name} costs {r.cost:,} points. You have {balance(db, guild_id, user_id)[0]:,}."
        # The wallet row is locked now, so a double press waits here: check again what it raced.
        if again := _raced(db, r, user_id):
            db.rollback()
            return again
        if r.stock is not None and not db.query(Reward).filter(Reward.id == r.id, Reward.stock > 0).update(
                {"stock": Reward.stock - 1}, synchronize_session=False):
            db.rollback()
            return f"{r.name} just sold out."
        status = PENDING if r.needs_approval else DONE
        if status == DONE:
            problem = _deliver(db, guild, r, user_id, name)
            if problem:
                db.rollback()
                return problem.replace("They're", "You're")
        first_pending = status == PENDING and not db.query(RewardRedemption).filter_by(guild_id=guild_id, status=PENDING).first()
        db.add(RewardRedemption(reward_id=r.id, guild_id=guild_id, user_id=user_id, name=(name or "")[:120],
                                reward_name=r.name, cost=r.cost, wallet=wallet, status=status))
        if first_pending and guild.owner_id:
            import access
            access.notify(db, guild.owner_id, "A reward is waiting for approval",
                          f"{name or 'A member'} bought {r.name} in {guild.name}. Approve it in Engagement → Rewards.", "info")
        db.commit()
        if r.stock is not None:
            refresh_shop(db, guild)
        left = balance(db, guild_id, user_id)[0]
        if status == PENDING:
            return f"Done! **{_plain(r.name)}** is waiting for an admin to approve it. You have {left:,} points left."
        return f"Done! You bought **{_plain(r.name)}**. You have {left:,} points left."
    finally:
        db.close()
        SessionLocal.remove()


class ShopButton(discord.ui.DynamicItem[discord.ui.Button], template=r"gz:rw:(?P<rid>\d+|me)"):
    """A reward on the shop message: shows the price and a Buy button, only to the presser."""

    def __init__(self, rid: str) -> None:
        super().__init__(discord.ui.Button(label="Reward", custom_id=f"gz:rw:{rid}"))
        self.rid = rid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["rid"])

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        rid = 0 if self.rid == "me" else int(self.rid)
        text, can_buy = await asyncio.to_thread(preview, interaction.guild_id or 0, rid, interaction.user.id)
        view = discord.ui.View(timeout=None)
        if can_buy:
            view.add_item(BuyButton(rid))
        await interaction.followup.send(text, view=view if can_buy else discord.utils.MISSING, ephemeral=True,
                                        allowed_mentions=discord.AllowedMentions.none())


class BuyButton(discord.ui.DynamicItem[discord.ui.Button], template=r"gz:rwb:(?P<rid>\d+)"):
    def __init__(self, rid: int) -> None:
        super().__init__(discord.ui.Button(label="Buy", style=discord.ButtonStyle.success, custom_id=f"gz:rwb:{rid}"))
        self.rid = rid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["rid"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        user = interaction.user
        text = await asyncio.to_thread(buy, interaction.guild_id or 0, self.rid, user.id,
                                       getattr(user, "display_name", None) or user.name,
                                       [r.id for r in getattr(user, "roles", [])])
        await interaction.followup.send(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
