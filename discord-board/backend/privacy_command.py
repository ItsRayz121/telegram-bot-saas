"""The /privacy slash command: shows a member what Guildizer stores about them,
lets them delete it, and lets them turn the AI assistant off for themselves.
Every reply is ephemeral (only the member sees it). Data logic is in privacy.py."""
import asyncio

import discord

import privacy
from config import Config


def _site(path: str) -> str:
    return f"{Config.FRONTEND_URL.rstrip('/')}{path}"


def build_text(s: dict) -> str:
    """The /privacy message body. Pure, for tests."""
    lines = ["🔒 **Your data in Guildizer**", ""]
    here = s.get("here")
    if here is not None:
        lines += [
            "**In this server**",
            f"• Level {here['level']} · {here['xp']} XP · {here['messages']} messages counted",
            f"• Warnings: {here['warnings']} · Reports about you: {here['reports']}",
            f"• Campaign submissions: {here['submissions']} · Role applications: {here['role_applications']}",
            "",
        ]
    lines += [
        "**Everywhere you use Guildizer**",
        f"• XP and levels in {s['servers_with_xp']} server(s), wallets saved in {s['wallets']}",
        f"• {s['notes']} notes · {s['reminders']} reminders · {s['tasks']} tasks",
        f"• Saved X handle: {'yes' if s['x_handle'] else 'no'}",
        f"• AI assistant reads your messages: {'**off**' if s['ai_opted_out'] else 'on'}",
        "",
        "The bot reads messages as they arrive to moderate, count XP and answer questions. "
        "It doesn't keep a copy of your chat. Short excerpts are saved only in moderation "
        "records, for example when a message is reported or a question is passed to the mods.",
        f"Full details: {_site('/privacy#guildizer')}",
    ]
    return "\n".join(lines)


class _OwnedView(discord.ui.View):
    """Buttons only the member who ran /privacy can press."""

    def __init__(self, owner_id: int):
        super().__init__(timeout=300)
        self.owner_id = owner_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "These buttons are for the person who ran /privacy.", ephemeral=True)
            return False
        return True


class PrivacyView(_OwnedView):
    def __init__(self, owner_id: int, opted_out: bool, after_delete=None):
        super().__init__(owner_id)
        self.after_delete = after_delete
        self.toggle = discord.ui.Button(label=self._toggle_label(opted_out), style=discord.ButtonStyle.secondary)
        self.toggle.callback = self._toggle
        self.add_item(self.toggle)
        if Config.privacy_delete_enabled():
            delete = discord.ui.Button(label="Delete my data", style=discord.ButtonStyle.danger)
            delete.callback = self._ask_delete
            self.add_item(delete)
        else:
            self.add_item(discord.ui.Button(label="Ask us to delete your data",
                                            url=_site("/contact")))
        self.opted_out = opted_out

    @staticmethod
    def _toggle_label(opted_out: bool) -> str:
        return "Turn the AI assistant back on" if opted_out else "Stop the AI assistant reading my messages"

    async def _toggle(self, interaction: discord.Interaction) -> None:
        new = await asyncio.to_thread(privacy.set_opt_out, self.owner_id, not self.opted_out)
        self.opted_out = new          # a second press flips it back, not the same way again
        self.toggle.label = self._toggle_label(new)   # the button says what the next press does
        msg = ("Done. The AI assistant won't read or answer your messages anymore, in any "
               "server or in DMs. Moderation still checks every message. Press the button again "
               "or run /privacy to turn it back on."
               if new else "Done. The AI assistant can answer your messages again.")
        await interaction.response.edit_message(view=self)
        await interaction.followup.send(msg, ephemeral=True)

    async def _ask_delete(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(
            "**Delete your data?** This removes, in every server: your XP and levels, "
            "XP history, saved wallets, notes, reminders, tasks and saved X handle. "
            "If a server made you pass a verification check, it may ask again.\n\n"
            "Kept, because the servers need them: warnings, reports, bans and campaign "
            "submissions. Ask a server's admins about those.\n\n"
            "**This can't be undone.** Roles you already have stay on your account.",
            view=ConfirmDeleteView(self.owner_id, self.after_delete), ephemeral=True,
        )


class ConfirmDeleteView(_OwnedView):
    def __init__(self, owner_id: int, after_delete=None):
        super().__init__(owner_id)
        self.after_delete = after_delete

    @discord.ui.button(label="Yes, delete it", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not Config.privacy_delete_enabled():
            await interaction.response.edit_message(
                content=f"Deleting from Discord is paused. Ask us here: {_site('/contact')}", view=None)
            return
        # Take the buttons away first: no second press, no stale "Yes, delete it" afterwards.
        self.stop()
        await interaction.response.edit_message(content="Deleting your data…", view=None)
        if self.after_delete:
            self.after_delete(self.owner_id)
        try:
            await asyncio.to_thread(privacy.delete_user_data, self.owner_id)
        except Exception:  # noqa: BLE001
            await interaction.edit_original_response(
                content=f"Something went wrong and nothing was deleted. Run /privacy to try again, "
                        f"or ask us: {_site('/contact')}")
            return
        await interaction.edit_original_response(content="Your data has been deleted.")

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.stop()
        await interaction.response.edit_message(content="Nothing was deleted.", view=None)


def attach_privacy_command(client, after_delete=None) -> None:
    """after_delete(user_id) runs just before the delete, to drop any in-memory
    activity the bot hasn't written yet (so it can't recreate rows)."""

    @client.tree.command(name="privacy",
                         description="See what Guildizer stores about you, delete it, or turn the AI off.")
    async def privacy_cmd(interaction: discord.Interaction) -> None:
        s = await asyncio.to_thread(privacy.summary, interaction.user.id, interaction.guild_id)
        await interaction.response.send_message(
            build_text(s),
            view=PrivacyView(interaction.user.id, s["ai_opted_out"], after_delete),
            ephemeral=True,
        )
