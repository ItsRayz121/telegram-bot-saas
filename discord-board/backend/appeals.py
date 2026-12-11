"""Ban appeals: a banned person explains themselves, staff accept or decline.

Off by default per server (`appeals` section of the moderation settings). Two ways in:
- The bot DMs someone it is about to ban, with an "Appeal this ban" button. The button
  keeps working after the ban and carries the bot's own name, so it suits custom bots.
- The appeal page (telegizer.com/appeal/<server id>), which the owner can share. It asks
  Discord who the person is and nothing else; no Guildizer account is made.

One open appeal per person and server; after a decline they wait `wait_days`.
Accepting lifts the ban (and, through the unban event, the shared ban).

Kill switch: BAN_APPEALS_ENABLED=0.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from collections import deque
from datetime import datetime, timedelta

import discord
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

import discord_api
import protection
from config import Config
from database import SessionLocal
from models import BanAppeal, Guild, ModerationSettings

log = logging.getLogger("guildizer.appeals")

OPEN, ACCEPTED, DECLINED = "open", "accepted", "declined"
TEXT_MIN, TEXT_MAX = 10, 1000
MAX_OPEN = 200                    # per server
TOKEN_SECONDS = 1800
DM_PER_MINUTE = 10                # a raid's worth of ban DMs would get the bot flagged as spam
_dms: dict[int, deque] = {}

MESSAGES = {
    "off": "This server doesn't take ban appeals.",
    "not_banned": "You aren't banned from this server.",
    "open": "Your appeal was sent. The server's staff will look at it.",
    "accepted": "Your appeal was accepted and the ban is lifted. You can join again.",
    "declined": "Your appeal was declined.",
    "unavailable": "Discord didn't answer. Try again in a minute.",
    "full": "This server has too many open appeals right now. Try again later.",
    "too_short": f"Write at least {TEXT_MIN} characters.",
}


def enabled() -> bool:
    return os.environ.get("BAN_APPEALS_ENABLED", "1").strip().lower() not in ("0", "off", "false", "no")


def config(db, guild_id: int) -> dict:
    row = db.get(ModerationSettings, guild_id)
    return protection._merged_extra(row)["appeals"] if row else dict(protection.EXTRA_DEFAULTS["appeals"])


def is_on(db, guild) -> bool:
    return bool(enabled() and guild is not None and guild.is_served and config(db, guild.id).get("enabled"))


def page_url(guild_id: int) -> str:
    return f"{Config.FRONTEND_URL.rstrip('/')}/appeal/{guild_id}"


# --- who is asking (appeal page) -----------------------------------------------
def _serializer():
    return URLSafeTimedSerializer(Config.SECRET_KEY, salt="guildizer-ban-appeal")


def make_token(user_id: int, name: str, guild_id: int) -> str:
    """Proof of a Discord sign-in, good for one server's appeal page only."""
    return _serializer().dumps({"u": str(user_id), "n": (name or "")[:100], "g": str(guild_id)})


def read_token(token, guild_id: int):
    """(user id, name) or None."""
    if not isinstance(token, str) or not token or len(token) > 1024:
        return None
    try:
        d = _serializer().loads(token, max_age=TOKEN_SECONDS)
        return (int(d["u"]), d.get("n") or "") if d.get("g") == str(guild_id) else None
    except (BadSignature, SignatureExpired, KeyError, ValueError, TypeError):
        return None


# --- state and submitting (blocking) -------------------------------------------
def state(db, guild, user_id: int) -> dict:
    """{"state": ..., "reply", "until"}. "can" means the person may appeal now."""
    import team_direct
    if not is_on(db, guild):
        return {"state": "off"}
    last = (db.query(BanAppeal).filter_by(guild_id=guild.id, user_id=user_id)
            .order_by(BanAppeal.id.desc()).first())
    if last is not None and last.status == OPEN:
        return {"state": "open"}
    try:
        ban = discord_api.get_ban(guild.id, user_id, team_direct.bot_token_for(db, guild))
    except Exception as exc:  # noqa: BLE001
        log.warning("ban lookup failed in %s: %s", guild.id, exc.__class__.__name__)
        return {"state": "unavailable"}
    if ban is None:
        return {"state": "accepted" if last is not None and last.status == ACCEPTED else "not_banned",
                "reply": (last.reply or "") if last is not None and last.status == ACCEPTED else ""}
    if last is not None and last.status == DECLINED:
        until = (last.decided_at or last.created_at) + timedelta(days=int(config(db, guild.id)["wait_days"]))
        if until > datetime.utcnow():
            return {"state": "declined", "reply": last.reply or "", "until": until.isoformat() + "Z"}
    return {"state": "can", "ban_reason": (ban.get("reason") or "")[:300],
            "question": config(db, guild.id).get("question") or ""}


def submit(db, guild, user_id: int, name: str, text: str) -> dict:
    """Store an appeal. Returns a state dict; "open" = saved. Commits."""
    import access
    text = (text or "").strip()[:TEXT_MAX]
    now = state(db, guild, user_id)
    if now["state"] != "can":
        return now
    if len(text) < TEXT_MIN:
        return {"state": "too_short"}
    if db.query(BanAppeal).filter_by(guild_id=guild.id, status=OPEN).count() >= MAX_OPEN:
        return {"state": "full"}
    db.add(BanAppeal(guild_id=guild.id, user_id=user_id, username=(name or "")[:120], text=text,
                     ban_reason=now["ban_reason"] or None, status=OPEN, created_at=datetime.utcnow()))
    if guild.owner_id:
        access.notify(db, guild.owner_id, f"Ban appeal in {guild.name or 'your server'}",
                      f"{name or user_id}: {text[:200]}")
    db.commit()
    _alert_channel(db, guild, name or str(user_id))
    return {"state": "open"}


def _alert_channel(db, guild, name: str) -> None:
    """One line in the critical-alerts channel, when the server uses it."""
    import team_direct
    row = db.get(ModerationSettings, guild.id)
    aa = protection._merged_extra(row)["admin_alerts"] if row else {}
    if not (aa.get("enabled") and aa.get("channel_id") and aa.get("on_appeal")):
        return
    try:
        discord_api.post_message(int(aa["channel_id"]), team_direct.bot_token_for(db, guild),
                                 f"📨 **{discord.utils.escape_markdown(name)}** appealed their ban. "
                                 "Open Moderation > Reports in the dashboard to answer.")
    except Exception as exc:  # noqa: BLE001 - the dashboard notification already went out
        log.info("appeal alert not posted in %s: %s", guild.id, exc.__class__.__name__)


def decide(db, guild, appeal, accept: bool, by: int, reply: str = "") -> str | None:
    """Accept (unban) or decline. Returns an error code, or None when done. Commits."""
    import member_presence
    import team_direct
    claimed = (db.query(BanAppeal).filter(BanAppeal.id == appeal.id, BanAppeal.status == OPEN)
               .update({"status": ACCEPTED if accept else DECLINED, "reply": (reply or "").strip()[:300] or None,
                        "decided_at": datetime.utcnow(), "decided_by": by}, synchronize_session=False))
    if not claimed:
        db.rollback()
        return "already_decided"
    if accept:
        try:
            discord_api.unban_member(guild.id, appeal.user_id, "Ban appeal accepted",
                                     team_direct.bot_token_for(db, guild))
        except Exception as exc:  # noqa: BLE001 - nothing saved, so staff can try again
            db.rollback()
            code = getattr(getattr(exc, "response", None), "status_code", None)
            return "missing_permission" if code in (401, 403) else "discord_unavailable"
        member_presence.clear(db, guild.id, appeal.user_id)
    protection.log_event(db, guild.id, "moderation", "appeal_accepted" if accept else "appeal_declined",
                         user_id=appeal.user_id, username=appeal.username,
                         detail=f"Ban appeal {'accepted' if accept else 'declined'} by dashboard user {by}")
    db.commit()
    return None


# --- the ban DM and its button -------------------------------------------------
def _room(bot_key: int) -> bool:
    now, q = time.monotonic(), _dms.setdefault(bot_key, deque())
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= DM_PER_MINUTE:
        return False
    q.append(now)
    return True


def wants_dm(cfg: dict | None) -> bool:
    ap = (cfg or {}).get("appeals") or {}
    return bool(enabled() and ap.get("enabled") and ap.get("dm_on_ban", True))


async def before_ban(client, member, cfg: dict | None, reason: str = "") -> None:
    """DM the appeal button. Must run before the ban: afterwards the bot may no longer
    message this person. Never raises and never holds a ban up for long (slash commands must
    answer within 3 seconds)."""
    if not wants_dm(cfg) or getattr(member, "bot", False) or not _room(getattr(client, "custom_bot_id", None) or 0):
        return
    view = discord.ui.View(timeout=None)
    view.add_item(AppealButton(member.guild.id))
    try:
        await asyncio.wait_for(member.send(dm_text(member.guild.name, reason), view=view,
                                           allowed_mentions=discord.AllowedMentions.none()), timeout=1.5)
    except Exception as exc:  # noqa: BLE001 - DMs closed, or slow: ban anyway
        log.debug("ban DM not sent: %s", exc.__class__.__name__)


def dm_text(server: str, reason: str) -> str:
    why = f"\nReason: {reason[:300]}" if reason else ""
    return f"You're being banned from **{discord.utils.escape_markdown(server or 'a server')}**.{why}"


def before_ban_rest(db, guild, user_id: int, reason: str = "") -> None:
    """Same DM for bans made from the dashboard. Blocking; never raises."""
    import team_direct
    row = db.get(ModerationSettings, guild.id)
    if row is None or not wants_dm(protection._merged_extra(row)) or not _room(guild.custom_bot_id or 0):
        return
    try:
        discord_api.send_dm(user_id, team_direct.bot_token_for(db, guild), dm_text(guild.name, reason), [
            {"type": 1, "components": [{"type": 2, "style": 1, "label": AppealButton.LABEL,
                                        "custom_id": f"gz:appeal:{guild.id}"}]}])
    except Exception as exc:  # noqa: BLE001
        log.debug("ban DM not sent: %s", exc.__class__.__name__)


def _in_session(fn, *args):
    db = SessionLocal()
    try:
        return fn(db, *args)
    finally:
        db.close()
        SessionLocal.remove()


def _state_for(db, gid, uid):
    return state(db, db.get(Guild, gid), uid)


def _submit_for(db, gid, uid, name, text):
    return submit(db, db.get(Guild, gid), uid, name, text)


def describe(st: dict) -> str:
    text = MESSAGES.get(st["state"], MESSAGES["unavailable"])
    if st.get("reply"):
        text += f"\nStaff wrote: {st['reply']}"
    if st.get("until"):
        until = datetime.fromisoformat(st["until"].rstrip("Z") + "+00:00")
        text += f"\nYou can appeal again {discord.utils.format_dt(until, 'R')}."
    return text


class AppealModal(discord.ui.Modal, title="Appeal your ban"):
    def __init__(self, gid: int, question: str = "") -> None:
        super().__init__()
        self.gid = gid
        self.box = discord.ui.TextInput(
            label=(question or "Why should the ban be lifted?")[:45], style=discord.TextStyle.paragraph,
            min_length=TEXT_MIN, max_length=TEXT_MAX)
        self.add_item(self.box)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        st = await asyncio.to_thread(_in_session, _submit_for, self.gid, interaction.user.id,
                                     str(interaction.user), self.box.value)
        text = describe(st)
        if st["state"] == "open":
            text += " Press the button again later to see the answer."
        await interaction.followup.send(text, ephemeral=True)


class AppealButton(discord.ui.DynamicItem[discord.ui.Button], template=r"gz:appeal:(?P<gid>\d+)"):
    LABEL = "Appeal this ban"

    def __init__(self, gid: int) -> None:
        super().__init__(discord.ui.Button(label=self.LABEL, style=discord.ButtonStyle.primary,
                                           custom_id=f"gz:appeal:{gid}"))
        self.gid = gid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["gid"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        # A modal has to be the first answer, within 3 seconds, so don't wait longer than that.
        try:
            st = await asyncio.wait_for(
                asyncio.to_thread(_in_session, _state_for, self.gid, interaction.user.id), timeout=2)
        except Exception:  # noqa: BLE001
            st = {"state": "unavailable"}
        if st["state"] == "can":
            await interaction.response.send_modal(AppealModal(self.gid, st.get("question") or ""))
        else:
            await interaction.response.send_message(describe(st), ephemeral=True)
