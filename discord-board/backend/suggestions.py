"""Suggestions: members use /suggest, the bot posts it with vote buttons in the chosen
channel, and staff approve or decline it in the dashboard. Official and custom bots; off
by default. Same rules as the Telegram board's backend/suggestions.py (a copy).

Config: GuildSettings.extra["suggestions"]. Kill switch: SUGGESTIONS_ENABLED=0.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
from datetime import datetime, timedelta

import discord
import requests
from discord import app_commands
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

import discord_api
import settings as settings_mod
from database import SessionLocal
from models import Guild, GuildSettings, Suggestion, SuggestionVote
from social_alerts import AlertError as SuggestionError, _channel
from team_direct import bot_token_for

log = logging.getLogger(__name__)

KEY = "suggestions"
OPEN, APPROVED, DECLINED = "open", "approved", "declined"
TEXT_MIN, TEXT_MAX = 10, 1000
PER_DAY = 5                     # per person and server
# The bot reposts what people write, and slash commands skip AutoMod, so no links at all.
LINK = re.compile(r"(?i)https?://|www\.|\b(?:t|telegram)\.me/|discord\.(?:gg|com)|"
                  r"\b[\w-]{2,}\.(?:com|net|org|io|xyz|me|gg|ru|app|co|info|link|site|online|top|shop|club|finance)\b")


def enabled() -> bool:
    return os.environ.get("SUGGESTIONS_ENABLED", "1").strip().lower() not in ("0", "false", "off", "no")


def config(extra) -> dict:
    raw = (extra or {}).get(KEY) or {}
    return {"enabled": bool(raw.get("enabled")), "channel_id": str(raw.get("channel_id") or "")}


def load(db, guild_id) -> dict:
    row = db.get(GuildSettings, guild_id)
    return config(row.extra if row else None)


def problem_with(text: str) -> str | None:
    if len(text) < TEXT_MIN:
        return "Write a little more about your idea."
    if len(text) > TEXT_MAX:
        return f"Keep it under {TEXT_MAX} characters."
    if LINK.search(text):
        return "Suggestions can't contain links."
    return None


def votes(db, suggestion_id) -> tuple[int, int]:
    rows = dict(db.query(SuggestionVote.value, func.count()).filter_by(suggestion_id=suggestion_id)
                .group_by(SuggestionVote.value).all())
    return rows.get(1, 0), rows.get(-1, 0)


def body_of(s, up=0, down=0) -> dict:
    """The message: an embed, and vote buttons while it is open."""
    embed = {"title": "Suggestion", "description": discord.utils.escape_markdown(s.text),
             "footer": {"text": f"From {s.name or 'a member'}"},
             "color": {OPEN: 0x4A9EF5, APPROVED: 0x22C55E}.get(s.status, 0x6B7280)}
    if s.status != OPEN:
        embed["fields"] = [{"name": "Approved" if s.status == APPROVED else "Declined",
                            "value": f"👍 {up}  👎 {down}" + (f"\n{discord.utils.escape_markdown(s.reply)}" if s.reply else "")}]
        return {"embeds": [embed], "components": []}
    return {"embeds": [embed], "components": [{"type": 1, "components": [
        {"type": 2, "style": 2, "label": f"👍 {up}", "custom_id": f"gz:sg:{s.id}:1"},
        {"type": 2, "style": 2, "label": f"👎 {down}", "custom_id": f"gz:sg:{s.id}:-1"}]}]}


def submit(guild_id: int, user_id: int, name: str, text: str) -> str:
    """Post one suggestion. Returns the answer for the person. Opens its own session."""
    db = SessionLocal()
    try:
        guild, cfg = db.get(Guild, guild_id), load(db, guild_id)
        if guild is None or not enabled() or not cfg["enabled"] or not cfg["channel_id"]:
            return "This server doesn't take suggestions right now."
        text = (text or "").strip()
        no = problem_with(text)
        if no:
            return no
        if (db.query(Suggestion).filter(Suggestion.guild_id == guild_id, Suggestion.user_id == user_id,
                                        Suggestion.created_at > datetime.utcnow() - timedelta(days=1)).count()) >= PER_DAY:
            return f"You can send {PER_DAY} suggestions a day. Try again tomorrow."
        s = Suggestion(guild_id=guild_id, user_id=user_id, name=(name or "")[:120], text=text, status=OPEN,
                       channel_id=int(cfg["channel_id"]))
        db.add(s)
        db.commit()                     # the buttons carry the id, so the row comes first
        body = body_of(s)
        try:
            sent = discord_api.post_message(s.channel_id, bot_token_for(db, guild), "", body["components"], embeds=body["embeds"])
        except requests.RequestException as exc:
            log.info("suggestion not posted in %s: %s", guild_id, exc.__class__.__name__)
            db.delete(s)
            db.commit()
            return "The bot couldn't post your suggestion. Tell an admin."
        s.message_id = int(sent["id"])
        db.commit()
        return f"Thanks! Your suggestion is in <#{s.channel_id}>."
    finally:
        db.close()
        SessionLocal.remove()


def vote(suggestion_id: int, guild_id: int, user_id: int, value: int) -> dict | None:
    """Add, switch or take back a vote. Returns the redrawn message, or None when it's gone."""
    db = SessionLocal()
    try:
        s = db.get(Suggestion, suggestion_id)
        if s is None or s.guild_id != guild_id:
            return None
        if s.status == OPEN and enabled():
            mine = db.query(SuggestionVote).filter_by(suggestion_id=s.id, user_id=user_id).first()
            if mine and mine.value == value:
                db.delete(mine)
            elif mine:
                mine.value = value
            else:
                db.add(SuggestionVote(suggestion_id=s.id, user_id=user_id, value=value))
            try:
                db.commit()
            except IntegrityError:      # pressed twice at once
                db.rollback()
        return body_of(s, *votes(db, s.id))
    finally:
        db.close()
        SessionLocal.remove()


class VoteButton(discord.ui.DynamicItem[discord.ui.Button], template=r"gz:sg:(?P<sid>\d+):(?P<value>-?1)"):
    """Answers by redrawing the message itself, so counts are always current and no extra call is made."""

    def __init__(self, sid: int, value: int, label: str = "Vote") -> None:
        super().__init__(discord.ui.Button(label=label, style=discord.ButtonStyle.secondary, custom_id=f"gz:sg:{sid}:{value}"))
        self.sid, self.value = sid, value

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["sid"]), int(match["value"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        body = await asyncio.to_thread(vote, self.sid, interaction.guild_id or 0, interaction.user.id, self.value)
        if body is None:
            await interaction.followup.send("That suggestion doesn't exist any more.", ephemeral=True)
            return
        view = discord.ui.View(timeout=None)
        for b in (body["components"][0]["components"] if body["components"] else []):
            view.add_item(discord.ui.Button(label=b["label"], style=discord.ButtonStyle.secondary, custom_id=b["custom_id"]))
        await interaction.edit_original_response(embed=discord.Embed.from_dict(body["embeds"][0]), view=view)
        view.stop()                     # presses are handled by this class, not by the view


def attach_command(client) -> None:
    @client.tree.command(name="suggest", description="Suggest something for this server.")
    @app_commands.describe(idea="Your idea, without links")
    async def suggest(interaction: discord.Interaction, idea: app_commands.Range[str, 1, TEXT_MAX]) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this in a server.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        answer = await asyncio.to_thread(submit, interaction.guild.id, interaction.user.id, interaction.user.name, idea)
        await interaction.followup.send(answer, ephemeral=True)


# ── Dashboard ────────────────────────────────────────────────────────────────

def overview(db, guild) -> dict:
    q = db.query(Suggestion).filter(Suggestion.guild_id == guild.id)
    rows = (q.filter(Suggestion.status == OPEN).order_by(Suggestion.id.desc()).limit(100).all()
            + q.filter(Suggestion.status != OPEN).order_by(Suggestion.decided_at.desc()).limit(20).all())
    out = []
    for s in rows:
        up, down = votes(db, s.id)
        out.append({**s.to_dict(), "up": up, "down": down})
    return {"settings": load(db, guild.id), "suggestions": out, "kill_switch": not enabled()}


def save_settings(db, guild, body) -> dict:
    on = bool(body.get("enabled"))
    old = load(db, guild.id)
    channel = str(body.get("channel_id") or "")
    if (on or channel) and channel != old["channel_id"] or (on and not channel):
        channel = str(_channel(db, guild, channel))
    return settings_mod.save_extra(db, guild.id, KEY, {"enabled": on, "channel_id": channel})


def decide(db, guild, suggestion_id, approve, reply="") -> None:
    s = db.query(Suggestion).filter_by(id=suggestion_id, guild_id=guild.id).first()
    if s is None:
        raise SuggestionError("That suggestion doesn't exist any more.", 404, "not_found")
    if not (db.query(Suggestion).filter_by(id=s.id, status=OPEN)
            .update({"status": APPROVED if approve else DECLINED, "reply": (reply or "").strip()[:300] or None,
                     "decided_at": datetime.utcnow()}, synchronize_session=False)):
        db.rollback()
        raise SuggestionError("Somebody already answered this suggestion.", 409, "already_decided")
    db.commit()
    if s.message_id:
        try:
            discord_api.edit_message(s.channel_id, s.message_id, bot_token_for(db, guild), body_of(s, *votes(db, s.id)))
        except requests.RequestException as exc:
            log.info("suggestion %s not redrawn: %s", s.id, exc.__class__.__name__)
