"""Ways into the dashboard from inside Discord (official bot only).

- A welcome message when the bot joins a server. Someone who added the bot from
  its Discord profile or the App Directory has never seen telegizer.com, so this
  is how they find the dashboard.
- `/dashboard`: the same two buttons on demand, visible only to the caller.
- "Open in Discord": answers the click with interaction callback type 12
  (LAUNCH_ACTIVITY), which opens the dashboard as a Discord Activity in that
  channel. discord.py 2.4 has no helper for it, so it is sent raw.

White-label custom bots never get these: they must not point at Telegizer.
Kill switches: GUILDIZER_WELCOME_ENABLED=0 (no welcome message),
GUILDIZER_ACTIVITY_ENABLED=0 (no "Open in Discord" button; old buttons reply
with the web link instead).
"""
from __future__ import annotations

import logging

import discord
from discord.http import Route

from config import Config

log = logging.getLogger("guildizer.onboarding")

LAUNCH_ACTIVITY = 12
LAUNCH_ID = "gz:launch"


def dashboard_url(guild_id: int) -> str:
    return f"{Config.FRONTEND_URL.rstrip('/')}{Config.GUILDIZER_FRONTEND_PATH}/servers/{guild_id}"


def _can_post(channel, me) -> bool:
    try:
        p = channel.permissions_for(me)
        return bool(p.view_channel and p.send_messages and p.embed_links)
    except Exception:  # noqa: BLE001
        return False


def pick_welcome_channel(guild):
    """The system channel if the bot can post there, else the top-most text channel it can."""
    me = guild.me
    if guild.system_channel is not None and _can_post(guild.system_channel, me):
        return guild.system_channel
    for ch in sorted(guild.text_channels, key=lambda c: c.position):
        if _can_post(ch, me):
            return ch
    return None


class LaunchActivityButton(discord.ui.DynamicItem[discord.ui.Button], template=r"gz:launch"):
    """Persistent: still works on welcome messages posted before a restart."""

    def __init__(self) -> None:
        super().__init__(discord.ui.Button(
            label="Open in Discord", style=discord.ButtonStyle.primary, custom_id=LAUNCH_ID,
        ))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        await launch_activity(interaction)


def build_view(guild_id: int) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    if Config.activity_enabled():
        # A plain button with LaunchActivityButton's custom_id, NOT a LaunchActivityButton
        # instance. Clicks still reach LaunchActivityButton (registered once in setup_hook).
        # discord.py gives ephemeral views a 15-minute timeout, and when a view that holds
        # a DynamicItem expires it un-registers that item for the whole bot. Every
        # "Open in Discord" button would then fail after one /dashboard reply expired.
        view.add_item(discord.ui.Button(
            label="Open in Discord", style=discord.ButtonStyle.primary, custom_id=LAUNCH_ID,
        ))
    view.add_item(discord.ui.Button(label="Open on the web", url=dashboard_url(guild_id)))
    return view


def welcome_embed(guild) -> discord.Embed:
    return discord.Embed(
        title=f"Guildizer is now in {guild.name}",
        description=(
            "Moderation, XP and levels, campaigns, tickets and the rest are set up from the "
            "dashboard. Anyone with the Manage Server permission can open it.\n\n"
            "Type `/dashboard` any time to get back to it."
        ),
        colour=discord.Colour.blurple(),
    )


async def send_welcome(client, guild) -> None:
    """Post the welcome message. Never raises: it runs inside on_guild_join."""
    if client.custom_bot_id is not None or not Config.welcome_enabled():
        return
    try:
        channel = pick_welcome_channel(guild)
        if channel is None:
            log.info("No channel to welcome in for guild %s", guild.id)
            return
        await channel.send(embed=welcome_embed(guild), view=build_view(guild.id))
    except Exception:  # noqa: BLE001 - a welcome must never break the join sync
        log.warning("Welcome message failed for guild %s", guild.id, exc_info=True)


async def launch_activity(interaction) -> None:
    """Open the dashboard Activity for whoever clicked or typed."""
    if not Config.activity_enabled():
        await interaction.response.send_message(
            "Opening the dashboard inside Discord isn't available right now. "
            "Use the \"Open on the web\" button instead.",
            ephemeral=True,
        )
        return
    route = Route("POST", "/interactions/{interaction_id}/{interaction_token}/callback",
                  interaction_id=interaction.id, interaction_token=interaction.token)
    try:
        await interaction._state.http.request(route, json={"type": LAUNCH_ACTIVITY})
    except discord.HTTPException:
        # Discord refused the launch (Activities not enabled for the app yet, or a
        # client that can't run them). The interaction is still unanswered, so
        # reply with the web link instead of leaving "This interaction failed".
        log.warning("LAUNCH_ACTIVITY refused in guild %s", getattr(interaction, "guild_id", None), exc_info=True)
        link = dashboard_url(interaction.guild_id) if getattr(interaction, "guild_id", None) else \
            f"{Config.FRONTEND_URL.rstrip('/')}{Config.GUILDIZER_FRONTEND_PATH}"
        await interaction.response.send_message(
            f"Couldn't open the dashboard inside Discord here. Open it on the web: {link}",
            ephemeral=True,
        )


def attach_dashboard_command(client) -> None:
    @client.tree.command(name="dashboard", description="Open the Guildizer dashboard for this server.")
    async def dashboard(interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this in a server.", ephemeral=True)
            return
        await interaction.response.send_message(
            f"Manage **{interaction.guild.name}** from the dashboard. "
            "You need the Manage Server permission to change settings.",
            view=build_view(interaction.guild.id),
            ephemeral=True,
        )
