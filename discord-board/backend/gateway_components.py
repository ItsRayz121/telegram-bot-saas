"""Gateway-only Discord components. Dashboard routes can use the same business logic
without loading discord.py, its HTTP stack, or its command decorators.
"""
from __future__ import annotations

import asyncio
import calendar

import discord
from discord import app_commands

import appeals
import birthdays
import giveaways
import quizzes
import rewards
import role_apps
import suggestions
import temp_roles
from database import SessionLocal
from models import GuildSettings


class AppealModal(discord.ui.Modal, title="Appeal your ban"):
    def __init__(self, gid: int, question: str = "") -> None:
        super().__init__()
        self.gid = gid
        self.box = discord.ui.TextInput(
            label=(question or "Why should the ban be lifted?")[:45], style=discord.TextStyle.paragraph,
            min_length=appeals.TEXT_MIN, max_length=appeals.TEXT_MAX)
        self.add_item(self.box)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        st = await asyncio.to_thread(appeals._in_session, appeals._submit_for, self.gid, interaction.user.id,
                                     str(interaction.user), self.box.value)
        text = appeals.describe(st)
        if st["state"] == "open":
            text += " Press the button again later to see the answer."
        await interaction.followup.send(text, ephemeral=True)


class AppealButton(discord.ui.DynamicItem[discord.ui.Button], template=r"gz:appeal:(?P<gid>\d+)"):
    LABEL = appeals.APPEAL_LABEL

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
                asyncio.to_thread(appeals._in_session, appeals._state_for, self.gid, interaction.user.id), timeout=2)
        except Exception:  # noqa: BLE001
            st = {"state": "unavailable"}
        if st["state"] == "can":
            await interaction.response.send_modal(AppealModal(self.gid, st.get("question") or ""))
        else:
            await interaction.response.send_message(appeals.describe(st), ephemeral=True)


class GiveawayButton(discord.ui.DynamicItem[discord.ui.Button], template=r"gz:gw:(?P<gid>\d+)"):
    """The Enter button. Only answers the person who pressed it, so any bot identity may run it."""

    def __init__(self, gid: int) -> None:
        super().__init__(discord.ui.Button(label="Enter giveaway", style=discord.ButtonStyle.primary, custom_id=f"gz:gw:{gid}"))
        self.gid = gid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["gid"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        user = interaction.user
        text = await asyncio.to_thread(giveaways.enter, self.gid, interaction.guild_id or 0, user.id, user.name,
                                       [r.id for r in getattr(user, "roles", [])])
        await interaction.followup.send(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


class QuizButton(discord.ui.DynamicItem[discord.ui.Button], template=r"gz:qz:(?P<rid>\d+):(?P<i>\d)"):
    """An answer button. Only answers the person who pressed it, so any bot identity may run it."""

    def __init__(self, rid: int, i: int) -> None:
        super().__init__(discord.ui.Button(label=quizzes.LETTERS[i] if i < len(quizzes.LETTERS) else "?",
                                           style=discord.ButtonStyle.secondary, custom_id=f"gz:qz:{rid}:{i}"))
        self.rid, self.i = rid, i

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["rid"]), int(match["i"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        user = interaction.user
        text = await asyncio.to_thread(quizzes.answer, self.rid, interaction.guild_id or 0, user.id,
                                       getattr(user, "display_name", None) or user.name, self.i)
        await interaction.followup.send(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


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
        text, can_buy = await asyncio.to_thread(rewards.preview, interaction.guild_id or 0, rid, interaction.user.id)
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
        text = await asyncio.to_thread(rewards.buy, interaction.guild_id or 0, self.rid, user.id,
                                       getattr(user, "display_name", None) or user.name,
                                       [r.id for r in getattr(user, "roles", [])])
        await interaction.followup.send(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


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
        body = await asyncio.to_thread(suggestions.vote, self.sid, interaction.guild_id or 0, interaction.user.id, self.value)
        if body is None:
            await interaction.followup.send("That suggestion doesn't exist any more.", ephemeral=True)
            return
        view = discord.ui.View(timeout=None)
        for b in (body["components"][0]["components"] if body["components"] else []):
            view.add_item(discord.ui.Button(label=b["label"], style=discord.ButtonStyle.secondary, custom_id=b["custom_id"]))
        await interaction.edit_original_response(embed=discord.Embed.from_dict(body["embeds"][0]), view=view)
        view.stop()                     # presses are handled by this class, not by the view


def attach_suggestions(client) -> None:
    @client.tree.command(name="suggest", description="Suggest something for this server.")
    @app_commands.describe(idea="Your idea, without links")
    async def suggest(interaction: discord.Interaction, idea: app_commands.Range[str, 1, suggestions.TEXT_MAX]) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this in a server.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        answer = await asyncio.to_thread(suggestions.submit, interaction.guild.id, interaction.user.id, interaction.user.name, idea)
        await interaction.followup.send(answer, ephemeral=True)


def attach_birthdays(client) -> None:
    months = [app_commands.Choice(name=calendar.month_name[m], value=m) for m in range(1, 13)]

    @client.tree.command(name="birthday", description="Save, show or remove your birthday in this server.")
    @app_commands.describe(day="Day of the month", month="Month", remove="Remove your saved birthday")
    @app_commands.choices(month=months)
    async def birthday(interaction: discord.Interaction, day: app_commands.Range[int, 1, 31] | None = None,
                       month: app_commands.Choice[int] | None = None, remove: bool = False) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this in a server.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        answer = await asyncio.to_thread(birthdays.save, interaction.guild.id, interaction.user.id, interaction.user.name,
                                         day, month.value if month else None, remove)
        await interaction.followup.send(answer, ephemeral=True)


def attach_temp_roles(client) -> None:
    @client.tree.command(name="temprole", description="Give a member a role for a limited time. e.g. /temprole @user @VIP 7d")
    @app_commands.describe(member="Who", role="Which role", duration="30m, 12h, 7d… (max 1 year)", reason="Why")
    @app_commands.default_permissions(manage_roles=True)
    async def temprole(interaction: discord.Interaction, member: discord.Member, role: discord.Role,
                       duration: str, reason: str = "No reason given") -> None:
        import assistant
        import mod_commands as mc
        if interaction.guild is None or not mc._has(interaction, manage_roles=True):
            return await mc._deny(interaction, "You need the Manage Roles permission.")
        if not temp_roles.enabled():
            return await mc._deny(interaction, "Temporary roles are paused for maintenance.")
        problem = temp_roles.refusal(interaction, role)
        if problem:
            return await mc._deny(interaction, problem)
        seconds = assistant.parse_duration(duration)
        if not seconds or not temp_roles.MIN_SECONDS <= seconds <= temp_roles.MAX_SECONDS:
            return await mc._deny(interaction, "I couldn't use that duration. Try `30m`, `12h` or `7d`, up to one year.")
        await interaction.response.defer(ephemeral=True)
        gid, has = interaction.guild.id, role in member.roles
        problem = await asyncio.to_thread(temp_roles._start, gid, member, role.id, has, seconds, reason)
        if problem:
            return await mc._deny(interaction, problem)
        if not has:
            try:
                await member.add_roles(role, reason=f"Temporary, {duration} ({interaction.user}): {reason}"[:400])
            except discord.HTTPException:
                await asyncio.to_thread(temp_roles._forget, gid, member.id, role.id)
                return await mc._deny(interaction, "Discord refused that. Check my role position and permissions.")
        detail = f"{role.name}, {duration}: {reason}"
        await asyncio.to_thread(mc._log_event, gid, "moderation", "temprole", member.id, str(member), detail[:300])
        await mc._post_mod_log(interaction, "temprole", member, detail)
        ends = int(discord.utils.utcnow().timestamp()) + seconds
        await interaction.followup.send(f"{member.mention} has {role.mention} until <t:{ends}:f>.", ephemeral=True,
                                        allowed_mentions=discord.AllowedMentions.none())


def attach_role_apps(client) -> None:
    tree = client.tree

    async def _role_choices(interaction: discord.Interaction, current: str):
        def load():
            db = SessionLocal()
            try:
                row = db.get(GuildSettings, interaction.guild_id)
                return role_apps.configured_roles(row.extra if row else None)
            finally:
                db.close()
                SessionLocal.remove()
        offered = await asyncio.to_thread(load)
        out = []
        for r in offered:
            role = interaction.guild.get_role(int(r["role_id"])) if interaction.guild else None
            if role is None:
                continue
            name = r["label"] or role.name
            if current.lower() in name.lower():
                out.append(app_commands.Choice(name=name[:100], value=r["role_id"]))
        return out[:25]

    @tree.command(name="applyrole", description="Apply for a special role (staff review your evidence).")
    @app_commands.describe(role="The role you are applying for", evidence="Links or notes that support your application")
    @app_commands.autocomplete(role=_role_choices)
    async def applyrole(interaction: discord.Interaction, role: str, evidence: str) -> None:
        if interaction.guild is None or not role.isdigit():
            return await interaction.response.send_message("Use this in a server.", ephemeral=True)
        target = interaction.guild.get_role(int(role))
        if target is None:
            return await interaction.response.send_message("That role no longer exists.", ephemeral=True)
        member = interaction.user
        if isinstance(member, discord.Member) and target in member.roles:
            return await interaction.response.send_message(f"You already have **{target.name}**.", ephemeral=True)

        def run():
            db = SessionLocal()
            try:
                res = role_apps.submit(db, interaction.guild_id, interaction.user.id, str(interaction.user), int(role), evidence)
                db.commit()
                return res[0]
            except Exception:  # noqa: BLE001
                db.rollback()
                role_apps.log.exception("role application failed")
                return "error"
            finally:
                db.close()
                SessionLocal.remove()
        status = await asyncio.to_thread(run)
        text = {
            "ok": f"✅ Application for **{target.name}** sent. Staff will review it.",
            "already_pending": f"You already have a pending application for **{target.name}**.",
            "not_offered": "That role isn't open for applications.",
            "unsafe": "That role can't be applied for.",
        }.get(status, "Couldn't record your application — try again later.")
        await interaction.response.send_message(text, ephemeral=True)
