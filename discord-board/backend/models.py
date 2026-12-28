"""Guildizer data models. Grows per phase; never references Telegram models.

Phase 1 adds Discord OAuth + server-onboarding shape:
  User (with OAuth tokens) ─< UserGuild >─ Guild ─< Channel
                                              └────< Role
"""
from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import load_only, relationship

from database import Base


class User(Base):
    """A dashboard user, identified by their Discord account (snowflake id)."""

    __tablename__ = "users"

    id = Column(BigInteger, primary_key=True)          # Discord user id (snowflake)
    username = Column(String(120))
    global_name = Column(String(120))                  # Discord display name
    avatar = Column(String(255))

    # access_token / token_expires_at: legacy, never written (nulled on login).
    # refresh_token: Discord refresh token, Fernet-ENCRYPTED (crypto.encrypt_token),
    # scopes identify+guilds only. Used to re-read the server list so a linked
    # Telegizer account never has to reconnect Discord (see account_link.py).
    access_token = Column(String(255))
    refresh_token = Column(String(255))
    token_expires_at = Column(DateTime)
    # The Telegizer account this Discord user is linked to (one-to-one).
    telegizer_user_id = Column(BigInteger, nullable=True, index=True)
    # session_epoch at link time; a later "log out everywhere" (epoch bump) ends the link.
    telegizer_link_epoch = Column(Integer, nullable=True)
    telegizer_linked_at = Column(DateTime, nullable=True)   # newest link is shown by default
    # When the server list (UserGuild rows) was last read from Discord.
    guilds_synced_at = Column(DateTime, nullable=True)
    # Last attempt to re-read it, successful or not (account_link: one at a time, pause after a failure).
    guilds_tried_at = Column(DateTime, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    last_login_at = Column(DateTime, default=datetime.utcnow)
    admin_notes = Column(Text, nullable=True)          # platform-admin private notes
    # Bumped on logout: every session token minted before it stops working (server-side revocation).
    session_epoch = Column(Integer, nullable=True, default=0)
    # Last time a paid Telegizer plan (unified subscription) was seen for this user,
    # pushed forward by a grace window. Lets background jobs, which have no request
    # token, treat the owner as Pro for custom bots. See custom_bot_lifecycle.
    unified_pro_until = Column(DateTime, nullable=True)
    # Notification preferences (in-app sound + per-category toggles + web push opt-in).
    # {"sound": bool, "push": bool, "categories": {"moderation": bool, ...}}
    notification_prefs = Column(JSON, nullable=True)
    # Per-user UI prefs. {"cards": {"<card_id>": bool}} — open/closed state of each
    # collapsible settings card. Absent/None = closed by default. See ui_prefs_api.py.
    ui_preferences = Column(JSON, nullable=True)
    # Account-level bring-your-own twitterapi.io key (Fernet-encrypted, crypto.py) for
    # X raid auto-verify — one key covers all the user's guilds. NULL = use platform key.
    twitter_api_key_encrypted = Column(Text, nullable=True)

    # Guilds this user personally owns (owner_id on Guild). Distinct from the
    # broader membership/manage relationship captured by UserGuild.
    owned_guilds = relationship("Guild", back_populates="owner")
    memberships = relationship(
        "UserGuild", back_populates="user", cascade="all, delete-orphan"
    )

    def avatar_url(self) -> str | None:
        if not self.avatar:
            return None
        return f"https://cdn.discordapp.com/avatars/{self.id}/{self.avatar}.png"

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "username": self.username,
            "global_name": self.global_name,
            "avatar_url": self.avatar_url(),
        }


class Guild(Base):
    """A Discord server ('guild'). Created either from a user's OAuth guild list
    or from the bot's gateway sync; bot_present is only ever set true by the bot."""

    __tablename__ = "guilds"

    id = Column(BigInteger, primary_key=True)          # Discord guild id (snowflake)
    name = Column(String(200))
    icon = Column(String(255))
    owner_id = Column(BigInteger, ForeignKey("users.id"), nullable=True)
    bot_present = Column(Boolean, default=False)
    # Which bot identity serves this guild. NULL = the official Guildizer bot.
    # Set when a white-label custom bot joins (auto-link) or via the dashboard.
    custom_bot_id = Column(Integer, nullable=True)
    member_count = Column(Integer, default=0)
    plan = Column(String(16), default="free")          # free | pro (set by billing)
    plan_expires_at = Column(DateTime, nullable=True)  # null = no expiry

    added_at = Column(DateTime, default=datetime.utcnow)
    synced_at = Column(DateTime)                       # last bot gateway sync
    # Outcome of the last sync: ok | partial | failed (NULL = never recorded).
    # sync_error_code is a GS-xxx code from sync_errors.py.
    sync_status = Column(String(12), nullable=True)
    sync_error_code = Column(String(12), nullable=True)
    sync_error_detail = Column(String(300), nullable=True)
    # Owner alerts (removal_alerts.py): when the official bot was removed (red badge),
    # the server permissions last reported missing, and the last permission DM.
    bot_removed_at = Column(DateTime, nullable=True)
    perm_alert_missing = Column(String(300), nullable=True)
    perm_alert_dm_at = Column(DateTime, nullable=True)
    # Optional own OpenAI key (encrypted, crypto.py) and model choice for this server's
    # text AI (ai_settings_api.py). NULL = platform key / default model.
    ai_key_encrypted = Column(Text, nullable=True)
    ai_model = Column(String(64), nullable=True)

    owner = relationship("User", back_populates="owned_guilds")
    memberships = relationship(
        "UserGuild", back_populates="guild", cascade="all, delete-orphan"
    )
    channels = relationship(
        "Channel", back_populates="guild", cascade="all, delete-orphan"
    )
    roles = relationship(
        "Role", back_populates="guild", cascade="all, delete-orphan"
    )
    settings = relationship(
        "GuildSettings",
        back_populates="guild",
        uselist=False,
        cascade="all, delete-orphan",
    )
    commands = relationship(
        "CustomCommand", back_populates="guild", cascade="all, delete-orphan"
    )
    moderation = relationship(
        "ModerationSettings",
        back_populates="guild",
        uselist=False,
        cascade="all, delete-orphan",
    )
    protection_events = relationship(
        "ProtectionEvent", back_populates="guild", cascade="all, delete-orphan"
    )

    def icon_url(self) -> str | None:
        if not self.icon:
            return None
        return f"https://cdn.discordapp.com/icons/{self.id}/{self.icon}.png"

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "name": self.name,
            "icon_url": self.icon_url(),
            "bot_present": self.is_served,
            "custom_bot_id": self.custom_bot_id,
            "member_count": self.member_count or 0,
            "plan": self.plan or "free",
            "is_pro": self.is_pro,
            "plan_expires_at": self.plan_expires_at.isoformat() + "Z" if self.plan_expires_at else None,
            "sync": self.sync_info(),
            "bot_removed_at": self._removed_badge(),
            "missing_permissions": [n for n in (self.perm_alert_missing or "").split(",") if n]
            if self.is_served else [],
        }

    def _removed_badge(self):
        import removal_alerts
        return removal_alerts.removed_badge(self)

    def sync_info(self) -> dict:
        import sync_errors
        info = {
            "status": self.sync_status or "unknown",
            "code": self.sync_error_code,
            "detail": self.sync_error_detail,
            "at": self.synced_at.isoformat() + "Z" if self.synced_at else None,
        }
        info.update(sync_errors.describe(self.sync_error_code))
        return info

    @property
    def is_served(self) -> bool:
        """A bot looks after this server: the official bot is in it, or it is linked to
        one of the owner's custom bots (which does not always flip bot_present)."""
        return bool(self.bot_present) or self.custom_bot_id is not None

    @property
    def is_pro(self) -> bool:
        if (self.plan or "free") != "pro":
            return False
        if self.plan_expires_at and self.plan_expires_at < datetime.utcnow():
            return False
        return True


class UserGuild(Base):
    """A user's relationship to a guild, derived from their OAuth guild list:
    their permission bits there, whether they own it, and whether they can
    manage it (i.e. are allowed to add/configure the bot)."""

    __tablename__ = "user_guilds"

    user_id = Column(BigInteger, ForeignKey("users.id"), primary_key=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), primary_key=True)
    permissions = Column(String(32), default="0")      # bitfield as string (64-bit safe)
    is_owner = Column(Boolean, default=False)
    can_manage = Column(Boolean, default=False)        # has MANAGE_GUILD or owns it
    updated_at = Column(DateTime, default=datetime.utcnow)

    user = relationship("User", back_populates="memberships")
    guild = relationship("Guild", back_populates="memberships")


class Channel(Base):
    """A channel within a guild, synced from the bot's gateway cache."""

    __tablename__ = "channels"

    id = Column(BigInteger, primary_key=True)          # Discord channel id (snowflake)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False)
    name = Column(String(120))
    type = Column(Integer, default=0)                  # Discord channel type enum
    position = Column(Integer, default=0)
    parent_id = Column(BigInteger, nullable=True)      # category id, if any
    synced_at = Column(DateTime, default=datetime.utcnow)

    guild = relationship("Guild", back_populates="channels")

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "name": self.name,
            "type": self.type,
            "position": self.position,
            "parent_id": str(self.parent_id) if self.parent_id else None,
        }


class Role(Base):
    """A role within a guild, synced from the bot's gateway cache."""

    __tablename__ = "roles"

    id = Column(BigInteger, primary_key=True)          # Discord role id (snowflake)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False)
    name = Column(String(120))
    color = Column(Integer, default=0)                 # integer RGB
    position = Column(Integer, default=0)
    permissions = Column(String(32), default="0")      # bitfield as string
    managed = Column(Boolean, default=False)           # managed by an integration
    mentionable = Column(Boolean, default=False)
    synced_at = Column(DateTime, default=datetime.utcnow)

    guild = relationship("Guild", back_populates="roles")

    def color_hex(self) -> str | None:
        if not self.color:
            return None
        return f"#{self.color:06x}"

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "name": self.name,
            "color": self.color_hex(),
            "position": self.position,
            "managed": bool(self.managed),
            "mentionable": bool(self.mentionable),
        }


class GuildSettings(Base):
    """Per-server configuration: welcome/leave messages + auto-roles. One row per
    guild, created/self-healed on bot startup (see settings.py)."""

    __tablename__ = "guild_settings"

    guild_id = Column(BigInteger, ForeignKey("guilds.id"), primary_key=True)

    # Welcome
    welcome_enabled = Column(Boolean, default=False)
    welcome_channel_id = Column(BigInteger, nullable=True)
    welcome_message = Column(Text, default="")

    # Leave
    leave_enabled = Column(Boolean, default=False)
    leave_channel_id = Column(BigInteger, nullable=True)
    leave_message = Column(Text, default="")

    # Auto-roles assigned on join (list of role-id strings)
    autorole_enabled = Column(Boolean, default=False)
    autorole_ids = Column(JSON, default=list)

    # Leveling / XP
    levels_enabled = Column(Boolean, default=False)
    xp_per_message = Column(Integer, default=10)
    xp_cooldown_seconds = Column(Integer, default=60)
    announce_level_up = Column(Boolean, default=True)
    levelup_channel_id = Column(BigInteger, nullable=True)   # null = post in-channel
    levelup_message = Column(Text, default="")

    # Set true by the API when custom commands change; the bot's resync loop
    # re-registers that guild's slash commands and clears the flag.
    commands_dirty = Column(Boolean, default=False)

    # Forward-compat bag so new settings self-heal without a migration.
    extra = Column(JSON, default=dict)

    updated_at = Column(DateTime, default=datetime.utcnow)

    guild = relationship("Guild", back_populates="settings")

    def to_dict(self) -> dict:
        return {
            "welcome_enabled": bool(self.welcome_enabled),
            "welcome_channel_id": str(self.welcome_channel_id) if self.welcome_channel_id else None,
            "welcome_message": self.welcome_message or "",
            "leave_enabled": bool(self.leave_enabled),
            "leave_channel_id": str(self.leave_channel_id) if self.leave_channel_id else None,
            "leave_message": self.leave_message or "",
            "autorole_enabled": bool(self.autorole_enabled),
            "autorole_ids": [str(r) for r in (self.autorole_ids or [])],
        }

    def levels_to_dict(self) -> dict:
        return {
            "levels_enabled": bool(self.levels_enabled),
            "xp_per_message": self.xp_per_message or 10,
            "xp_cooldown_seconds": self.xp_cooldown_seconds or 60,
            "announce_level_up": bool(self.announce_level_up),
            "levelup_channel_id": str(self.levelup_channel_id) if self.levelup_channel_id else None,
            "levelup_message": self.levelup_message or "",
        }


class CommandCleanupJob(Base):
    """A scheduled deletion of one slash-command reply. Persisted so it survives restarts; claimed
    with an atomic UPDATE so two workers never run the same job. bot_ref = the application id of the
    bot that answered (official or a customer's own bot)."""

    __tablename__ = "command_cleanup_jobs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    bot_ref = Column(String(32), nullable=False, index=True)
    guild_id = Column(BigInteger, nullable=False, index=True)
    command = Column(String(64), nullable=False, default="")
    application_id = Column(String(32), nullable=False)
    token = Column(String(256), nullable=True)          # interaction token (valid 15 min); cleared when done
    deliver_at = Column(DateTime, nullable=False, index=True)
    status = Column(String(12), nullable=False, default="pending", index=True)   # pending|claimed|done|failed
    attempts = Column(Integer, nullable=False, default=0)
    claimed_until = Column(DateTime, nullable=True)
    last_error = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class CustomCommand(Base):
    """A dashboard-defined slash command: `/name` -> a stored text response.
    The bot registers these as per-guild slash commands."""

    __tablename__ = "custom_commands"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False)
    name = Column(String(32), nullable=False)          # slash command name (no slash)
    description = Column(String(100), default="Custom command")
    response = Column(Text, default="")
    enabled = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)

    guild = relationship("Guild", back_populates="commands")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description or "",
            "response": self.response or "",
            "enabled": bool(self.enabled),
        }


class ModerationSettings(Base):
    """Per-server moderation config: content filter + raid guard + join gate.
    One row per guild, created/self-healed on startup (see settings.py)."""

    __tablename__ = "moderation_settings"

    guild_id = Column(BigInteger, ForeignKey("guilds.id"), primary_key=True)

    # Content filter
    cf_enabled = Column(Boolean, default=False)
    cf_action = Column(String(16), default="delete")   # delete|warn|timeout|kick|ban
    cf_nsfw = Column(Boolean, default=True)
    cf_invites = Column(Boolean, default=True)          # block foreign Discord invites
    cf_links = Column(Boolean, default=False)           # block shortener/scam-TLD links
    cf_custom_words = Column(JSON, default=list)        # admin-added terms

    # Raid guard (behavior-based — distinct accounts tripping filters / dup-flooding)
    rg_enabled = Column(Boolean, default=False)
    rg_window_seconds = Column(Integer, default=60)
    rg_trigger_violators = Column(Integer, default=5)
    rg_duplicate_threshold = Column(Integer, default=5)
    rg_lockdown_minutes = Column(Integer, default=10)
    rg_lockdown_action = Column(String(16), default="timeout")  # timeout|kick
    rg_notify = Column(Boolean, default=True)
    rg_notify_channel_id = Column(BigInteger, nullable=True)
    manual_lockdown_until = Column(DateTime, nullable=True)      # admin panic button

    # Join gate
    jg_min_account_age_days = Column(Integer, default=0)         # 0 = off

    extra = Column(JSON, default=dict)
    updated_at = Column(DateTime, default=datetime.utcnow)

    guild = relationship("Guild", back_populates="moderation")

    def to_dict(self) -> dict:
        from datetime import datetime as _dt

        locked = bool(self.manual_lockdown_until and self.manual_lockdown_until > _dt.utcnow())
        return {
            "cf_enabled": bool(self.cf_enabled),
            "cf_action": self.cf_action or "delete",
            "cf_nsfw": bool(self.cf_nsfw),
            "cf_invites": bool(self.cf_invites),
            "cf_links": bool(self.cf_links),
            "cf_custom_words": list(self.cf_custom_words or []),
            "rg_enabled": bool(self.rg_enabled),
            "rg_window_seconds": self.rg_window_seconds or 60,
            "rg_trigger_violators": self.rg_trigger_violators or 5,
            "rg_duplicate_threshold": self.rg_duplicate_threshold or 5,
            "rg_lockdown_minutes": self.rg_lockdown_minutes or 10,
            "rg_lockdown_action": self.rg_lockdown_action or "timeout",
            "rg_notify": bool(self.rg_notify),
            "rg_notify_channel_id": str(self.rg_notify_channel_id) if self.rg_notify_channel_id else None,
            "jg_min_account_age_days": self.jg_min_account_age_days or 0,
            "manual_lockdown_active": locked,
            "manual_lockdown_until": self.manual_lockdown_until.isoformat() + "Z" if self.manual_lockdown_until else None,
        }


class ProtectionEvent(Base):
    """An audit record of a moderation/protection action, shown in the
    Protection Activity feed."""

    __tablename__ = "protection_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False)
    category = Column(String(24))    # nsfw|csam|invite|link|custom|spam|raid|lockdown_join|join_gate|manual_lockdown
    action = Column(String(16))      # deleted|warned|timeout|kick|ban|restricted|none
    user_id = Column(BigInteger, nullable=True)
    username = Column(String(120), nullable=True)
    channel_id = Column(BigInteger, nullable=True)
    detail = Column(String(255), nullable=True)
    meta = Column(JSON(none_as_null=True), nullable=True)   # raid alarms: {"raid": why, "verdict", "raised"}
    created_at = Column(DateTime, default=datetime.utcnow)

    guild = relationship("Guild", back_populates="protection_events")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "category": self.category,
            "action": self.action,
            "user_id": str(self.user_id) if self.user_id else None,
            "username": self.username,
            "channel_id": str(self.channel_id) if self.channel_id else None,
            "detail": self.detail,
            "metadata": self.meta,
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
        }


class Member(Base):
    """A guild member's XP/level state. Composite-keyed per (guild, user)."""

    __tablename__ = "members"

    guild_id = Column(BigInteger, ForeignKey("guilds.id"), primary_key=True)
    user_id = Column(BigInteger, primary_key=True)        # Discord user id
    username = Column(String(120))
    xp = Column(Integer, default=0)
    level = Column(Integer, default=1)
    messages = Column(Integer, default=0)
    last_xp_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow)
    # Phase 15 CRM fields (healed via database._HEAL_COLUMNS on live DBs)
    last_seen = Column(DateTime, nullable=True)
    wallet = Column(String(120), nullable=True)
    admin_notes = Column(Text, nullable=True)
    # Voice XP (healed): total minutes counted by the voice loop
    voice_minutes = Column(Integer, nullable=True)
    # First-message verification (healed): set once the member passes the captcha,
    # so verify_on="first_message" challenges each member only once.
    verified = Column(Boolean, nullable=True)
    # Left / removed from the server (healed columns, display only): 'left' | 'kicked' | 'banned'
    removed_at = Column(DateTime, nullable=True)
    removed_reason = Column(String(20), nullable=True)
    # Discord avatar hash (healed column), kept fresh by message XP; None = default avatar
    avatar_hash = Column(String(64), nullable=True)

    def avatar_url(self, size: int = 64) -> str:
        """Discord CDN URL for this member's avatar (the default one when none is known)."""
        uid = int(self.user_id or 0)
        if self.avatar_hash:
            ext = "gif" if self.avatar_hash.startswith("a_") else "png"
            return f"https://cdn.discordapp.com/avatars/{uid}/{self.avatar_hash}.{ext}?size={size}"
        return f"https://cdn.discordapp.com/embed/avatars/{(uid >> 22) % 6}.png"

    def removed_info(self):
        """{status, at} while the member is out of the server, else None. Activity after
        the removal means they came back."""
        at = self.removed_at
        if at is None or (self.last_seen is not None and self.last_seen > at):
            return None
        return {"status": self.removed_reason or "left", "at": at.isoformat() + "Z"}

    def to_dict(self) -> dict:
        return {
            "user_id": str(self.user_id),
            "username": self.username,
            "removed": self.removed_info(),
            "xp": self.xp or 0,
            "level": self.level or 1,
            "messages": self.messages or 0,
            "last_seen": self.last_seen.isoformat() + "Z" if self.last_seen else None,
            "wallet": self.wallet,
            "admin_notes": self.admin_notes,
            "voice_minutes": self.voice_minutes or 0,
            "avatar_url": self.avatar_url(),
        }


def with_avatars(db, guild_id: int, rows: list[dict], key: str = "user_id") -> list[dict]:
    """Add avatar_url to rows about people of one server, with a single query. People we have
    no member row for get none, and the dashboard shows their first letter."""
    ids = {int(r[key]) for r in rows if str(r.get(key) or "").isdigit()}
    if ids:
        pics = {str(m.user_id): m.avatar_url() for m in
                db.query(Member).options(load_only(Member.user_id, Member.avatar_hash))
                .filter(Member.guild_id == guild_id, Member.user_id.in_(ids)).all()}
        for r in rows:
            r["avatar_url"] = r.get("avatar_url") or pics.get(str(r.get(key)))
    return rows


class XpEvent(Base):
    """Append-only XP ledger: every grant (message, campaign, manual) recorded."""

    __tablename__ = "xp_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False)
    user_id = Column(BigInteger, nullable=False)
    amount = Column(Integer, default=0)
    reason = Column(String(64))                           # message | campaign:<id> | manual
    created_at = Column(DateTime, default=datetime.utcnow)


class XpMonthly(Base):
    """Permanent monthly XP history — the archive that lets xp_events be pruned.

    xp_events is append-only and nothing reads it beyond a 30-day window
    (member_stats.PERIOD_DAYS), yet it grows by one row per XP grant forever.
    Retention (backend/retention.py) folds each expiring row into this table before
    deleting it, so month-by-month history survives at one row per member per month.

    NOT the source of lifetime XP — that stays on Member.xp / Member.level, which
    retention never touches. This exists so old history is still *reportable* once
    the raw rows are gone.
    """

    __tablename__ = "xp_monthly"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, nullable=False)
    user_id = Column(BigInteger, nullable=False)
    period = Column(String(7), nullable=False)            # 'YYYY-MM'
    total_xp = Column(BigInteger, nullable=False, default=0)
    event_count = Column(Integer, nullable=False, default=0)

    __table_args__ = (
        # The upsert target — retention adds into an existing bucket instead of
        # inserting a duplicate, which is what makes the sweep safe to re-run.
        UniqueConstraint("guild_id", "user_id", "period", name="uq_xp_monthly_guild_user_period"),
        Index("ix_xp_monthly_guild_user", "guild_id", "user_id"),
    )


CAMPAIGN_TYPES = ("proof_collection", "content_submission", "social_task", "raid", "giveaway")
# 1:1 with Telegizer's VERIFICATION_MODES. "auto" verifies server membership
# (Telegizer's equivalent verifies a Telegram channel join).
CAMPAIGN_VERIFICATION_MODES = ("manual", "honor", "screenshot", "link", "auto", "x_api")
CAMPAIGN_STATUSES = ("draft", "active", "paused", "closed", "archived")
SUBMISSION_STATUSES = ("pending", "verified", "rejected")
# Proof field types, 1:1 with Telegizer's FIELD_TYPES.
CAMPAIGN_FIELD_TYPES = ("text", "url", "uid", "wallet", "screenshot", "tx_hash", "username")


class Campaign(Base):
    """An engagement campaign created from the dashboard. Belongs to one guild.
    A campaign with tasks is multi-task; tasks carry their own reward + proof."""

    __tablename__ = "campaigns"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False, index=True)
    type = Column(String(32), default="proof_collection")
    platform = Column(String(40), nullable=True)          # x | youtube | discord | <free text>
    title = Column(String(200), nullable=False)
    description = Column(Text, default="")
    task_url = Column(String(2000), nullable=True)
    verification_mode = Column(String(20), default="manual")  # manual|honor|screenshot|link|auto
    reward_xp = Column(Integer, default=0)
    reward_label = Column(String(200), nullable=True)

    status = Column(String(20), default="draft", index=True)
    starts_at = Column(DateTime, nullable=True)
    ends_at = Column(DateTime, nullable=True)
    one_per_user = Column(Boolean, default=True)
    max_participants = Column(Integer, nullable=True)
    pin_message = Column(Boolean, default=False)          # pin the channel announcement

    # Discord post tracking + coordination flag the bot's post loop watches.
    channel_id = Column(BigInteger, nullable=True)        # where to announce
    message_id = Column(BigInteger, nullable=True)        # posted announcement
    # Where message_id actually lives. Differs from channel_id the moment an admin
    # re-points the campaign, and is what we delete the old announcement from.
    posted_channel_id = Column(BigInteger, nullable=True)
    needs_post = Column(Boolean, default=False)           # API asked the bot to (re)post
    needs_unpost = Column(Boolean, default=False)         # API asked the bot to delete the post
    post_status = Column(String(16), default="none")      # none|posted|failed
    post_error = Column(String(255), nullable=True)
    posted_at = Column(DateTime, nullable=True)

    settings = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.utcnow)

    tasks = relationship(
        "CampaignTask", back_populates="campaign",
        cascade="all, delete-orphan", order_by="CampaignTask.order",
    )
    submissions = relationship(
        "CampaignSubmission", back_populates="campaign", cascade="all, delete-orphan"
    )
    custom_fields = relationship(
        "CampaignCustomField", back_populates="campaign",
        cascade="all, delete-orphan", order_by="CampaignCustomField.position",
    )

    @property
    def is_open(self) -> bool:
        if self.status != "active":
            return False
        now = datetime.utcnow()
        if self.starts_at and now < self.starts_at:
            return False
        if self.ends_at and now >= self.ends_at:
            return False
        return True

    def to_dict(self, include_tasks=True, include_counts=False) -> dict:
        d = {
            "id": self.id,
            "guild_id": str(self.guild_id),
            "type": self.type,
            "platform": self.platform,
            "title": self.title,
            "description": self.description or "",
            "task_url": self.task_url,
            "verification_mode": self.verification_mode,
            "reward_xp": self.reward_xp or 0,
            "reward_label": self.reward_label,
            "status": self.status,
            "is_open": self.is_open,
            "starts_at": self.starts_at.isoformat() + "Z" if self.starts_at else None,
            "ends_at": self.ends_at.isoformat() + "Z" if self.ends_at else None,
            "one_per_user": bool(self.one_per_user),
            "max_participants": self.max_participants,
            "pin_message": bool(self.pin_message),
            "channel_id": str(self.channel_id) if self.channel_id else None,
            "message_id": str(self.message_id) if self.message_id else None,
            "post_status": self.post_status or "none",
            "post_error": self.post_error,
            "posted_at": self.posted_at.isoformat() + "Z" if self.posted_at else None,
            "settings": self.settings or {},
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
            # Campaign-level proof fields only; task-level ones ride on their task.
            "custom_fields": [f.to_dict() for f in self.custom_fields if not f.task_id],
        }
        if include_tasks:
            d["tasks"] = [t.to_dict() for t in self.tasks]
            d["is_multitask"] = len(self.tasks) > 0
        return d


class CampaignTask(Base):
    """One sub-task of a multi-task campaign, with its own reward + proof button."""

    __tablename__ = "campaign_tasks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    campaign_id = Column(Integer, ForeignKey("campaigns.id"), nullable=False, index=True)
    order = Column(Integer, default=0)
    title = Column(String(200), nullable=False)
    description = Column(Text, default="")
    type = Column(String(32), default="social_task")
    platform = Column(String(40), nullable=True)
    task_url = Column(String(2000), nullable=True)
    verification_mode = Column(String(20), default="manual")
    reward_xp = Column(Integer, default=0)
    reward_label = Column(String(200), nullable=True)
    # Per-task X options (healed column): {"auto_verify_x": bool, "raid_goals": {...}}
    settings = Column(JSON, default=dict)

    campaign = relationship("Campaign", back_populates="tasks")
    # No delete-orphan here: a task-level field is also in Campaign.custom_fields,
    # which owns the orphan cascade. Deleting a task removes its fields explicitly.
    custom_fields = relationship(
        "CampaignCustomField", back_populates="task",
        order_by="CampaignCustomField.position",
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "campaign_id": self.campaign_id,
            "order": self.order,
            "title": self.title,
            "description": self.description or "",
            "type": self.type,
            "platform": self.platform,
            "task_url": self.task_url,
            "verification_mode": self.verification_mode,
            "reward_xp": self.reward_xp or 0,
            "reward_label": self.reward_label,
            "settings": self.settings or {},
            "custom_fields": [f.to_dict() for f in self.custom_fields],
        }


class CampaignSubmission(Base):
    """A user's proof submission for a campaign (or one of its tasks)."""

    __tablename__ = "campaign_submissions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    campaign_id = Column(Integer, ForeignKey("campaigns.id"), nullable=False, index=True)
    task_id = Column(Integer, ForeignKey("campaign_tasks.id"), nullable=True, index=True)
    user_id = Column(BigInteger, nullable=False)
    username = Column(String(120))
    status = Column(String(16), default="pending")        # pending|verified|rejected
    proof = Column(JSON, default=dict)                    # {"value": "...url/text"}
    file_url = Column(String(500), nullable=True)         # Discord CDN url of a screenshot
    reward_granted = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)
    reviewed_at = Column(DateTime, nullable=True)
    reviewer_id = Column(BigInteger, nullable=True)
    reviewer_name = Column(String(120), nullable=True)
    review_reason = Column(String(500), nullable=True)    # shown to the member on reject
    # Cross-campaign duplicate detection (same UID / wallet / handle reused).
    flagged = Column(Boolean, default=False)
    flag_reason = Column(String(255), nullable=True)
    # Review-outcome DM outbox, drained by the bot (the web process has no gateway).
    notify_status = Column(String(16), default="none")    # none|pending|sent|failed
    notify_error = Column(String(255), nullable=True)
    # Campaign reward role (campaign_roles.py): set once the role was granted (or closed out).
    role_granted_at = Column(DateTime, nullable=True)
    role_note = Column(String(60), nullable=True)         # why it was closed out without a grant

    campaign = relationship("Campaign", back_populates="submissions")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "campaign_id": self.campaign_id,
            "task_id": self.task_id,
            "user_id": str(self.user_id),
            "username": self.username,
            "status": self.status,
            "proof": self.proof or {},
            "file_url": self.file_url,
            "reward_granted": self.reward_granted or 0,
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
            "reviewed_at": self.reviewed_at.isoformat() + "Z" if self.reviewed_at else None,
            "reviewed_by": self.reviewer_name,
            "review_reason": self.review_reason,
            "flagged": bool(self.flagged),
            "flag_reason": self.flag_reason,
            "notify_status": self.notify_status or "none",
            "notify_error": self.notify_error,
        }


class Subscription(Base):
    """A Pro upgrade purchase for a guild, paid via NOWPayments. The IPN webhook
    flips the row to active and sets the guild's plan + expiry."""

    __tablename__ = "subscriptions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False, index=True)
    user_id = Column(BigInteger, nullable=True)           # who initiated checkout
    plan = Column(String(16), default="pro")
    status = Column(String(16), default="pending")        # pending|active|expired|failed
    provider = Column(String(24), default="nowpayments")
    order_id = Column(String(80), unique=True, index=True)  # our id, sent to provider
    invoice_id = Column(String(80), nullable=True)        # provider invoice id
    payment_id = Column(String(80), nullable=True)        # provider payment id
    amount = Column(Integer, default=0)                   # price in whole USD
    currency = Column(String(8), default="usd")
    period_days = Column(Integer, default=30)
    created_at = Column(DateTime, default=datetime.utcnow)
    activated_at = Column(DateTime, nullable=True)
    expires_at = Column(DateTime, nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "plan": self.plan,
            "status": self.status,
            "order_id": self.order_id,
            "amount": self.amount,
            "currency": self.currency,
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
            "expires_at": self.expires_at.isoformat() + "Z" if self.expires_at else None,
        }


class Reminder(Base):
    """A user reminder set via /remind. The due loop DMs the user when due."""

    __tablename__ = "reminders"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, nullable=True)          # where it was set (context)
    user_id = Column(BigInteger, nullable=False, index=True)
    text = Column(String(500))
    due_at = Column(DateTime, nullable=False, index=True)
    delivered = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "text": self.text,
            "due_at": self.due_at.isoformat() + "Z" if self.due_at else None,
            "delivered": bool(self.delivered),
        }


class Note(Base):
    """A personal note saved via /note."""

    __tablename__ = "notes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger, nullable=False, index=True)
    guild_id = Column(BigInteger, nullable=True)
    content = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "content": self.content or "",
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
        }


class AITokenUsage(Base):
    """Append-only ledger of AI token consumption (cost/usage analytics)."""

    __tablename__ = "ai_token_usage"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, nullable=True)
    user_id = Column(BigInteger, nullable=True)
    model = Column(String(64))
    input_tokens = Column(Integer, default=0)
    output_tokens = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)


class CustomBot(Base):
    """A white-label ("bring your own token") Discord bot powered by the
    Guildizer engine. The token is Fernet-encrypted at rest (crypto.py) and is
    only ever decrypted inside the bot worker; it is never returned to the
    frontend after save and never logged.

    Status: active   — fleet worker should run a gateway client for it
            disabled — owner turned it off (kept for re-enable)
            error    — token rejected (401) or decrypt failed; needs a new token
    """

    __tablename__ = "custom_bots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    owner_user_id = Column(BigInteger, ForeignKey("users.id"), nullable=False, index=True)
    application_id = Column(BigInteger, nullable=False)      # Discord app id (client_id for invites)
    bot_user_id = Column(BigInteger, nullable=False, unique=True)
    bot_username = Column(String(120))
    bot_avatar = Column(String(255))
    token_encrypted = Column(Text, nullable=False)
    status = Column(String(16), default="active", nullable=False)
    error_detail = Column(String(300))
    # Privileged-intent toggles read from the app's flags at validation time.
    # Both must be on in the owner's Developer Portal or the gateway login fails.
    intents_members = Column(Boolean, default=False)
    intents_message_content = Column(Boolean, default=False)
    # Dirty flag: API -> worker. Set on token change / re-enable; worker restarts
    # the client and clears it.
    needs_restart = Column(Boolean, default=False)
    # Lifecycle (see custom_bot_lifecycle.py): when the owner's Pro lapse was first
    # seen, and when/why the bot was paused. NULL for a bot whose owner has Pro.
    lapse_started_at = Column(DateTime, nullable=True)
    paused_at = Column(DateTime, nullable=True)
    pause_reason = Column(String(40), nullable=True)
    last_online_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    owner = relationship("User")

    def avatar_url(self) -> str | None:
        if not self.bot_avatar:
            return None
        return f"https://cdn.discordapp.com/avatars/{self.bot_user_id}/{self.bot_avatar}.png"

    @property
    def intents_ok(self) -> bool:
        return bool(self.intents_members and self.intents_message_content)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "application_id": str(self.application_id),
            "bot_user_id": str(self.bot_user_id),
            "bot_username": self.bot_username,
            "avatar_url": self.avatar_url(),
            "status": self.status,
            "error_detail": self.error_detail,
            "intents_members": bool(self.intents_members),
            "intents_message_content": bool(self.intents_message_content),
            "intents_ok": self.intents_ok,
            "paused_at": self.paused_at.isoformat() + "Z" if self.paused_at else None,
            "pause_reason": self.pause_reason,
            "lapse_started_at": self.lapse_started_at.isoformat() + "Z" if self.lapse_started_at else None,
            "last_online_at": self.last_online_at.isoformat() + "Z" if self.last_online_at else None,
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
        }


class CustomBotLifecycleStage(Base):
    """One row per (custom bot, lifecycle stage) that already ran. Inserting the row
    is how a stage is claimed, so each stage fires at most once per bot even across
    redeploys and a second worker."""

    __tablename__ = "custom_bot_lifecycle_stages"

    bot_id = Column(Integer, primary_key=True)
    stage = Column(String(24), primary_key=True)
    at = Column(DateTime, nullable=False, default=datetime.utcnow)


class BotHealthEvent(Base):
    """Connect/disconnect/error history per bot identity, for the dashboard and
    the admin fleet view. custom_bot_id NULL = the official bot."""

    __tablename__ = "bot_health_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    custom_bot_id = Column(Integer, nullable=True, index=True)
    event = Column(String(20), nullable=False)   # connect | disconnect | error | auth_failed
    detail = Column(String(300))
    created_at = Column(DateTime, default=datetime.utcnow, index=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "custom_bot_id": self.custom_bot_id,
            "event": self.event,
            "detail": self.detail,
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
        }


class MemberWarning(Base):
    """A moderator-issued warning. Counted toward the guild's warning ladder
    (max warnings -> escalation action, configured in ModerationSettings.extra)."""

    __tablename__ = "warnings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False, index=True)
    user_id = Column(BigInteger, nullable=False, index=True)
    username = Column(String(120))
    moderator_id = Column(BigInteger, nullable=True)    # NULL = automod
    moderator_name = Column(String(120))
    reason = Column(String(300))
    created_at = Column(DateTime, default=datetime.utcnow, index=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": str(self.user_id),
            "username": self.username,
            "moderator_id": str(self.moderator_id) if self.moderator_id else None,
            "moderator_name": self.moderator_name,
            "reason": self.reason,
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
        }


class ModReport(Base):
    """A member-filed report (/report or right-click message -> Report) feeding
    the dashboard review queue."""

    __tablename__ = "mod_reports"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False, index=True)
    reporter_id = Column(BigInteger, nullable=False)
    reporter_name = Column(String(120))
    target_id = Column(BigInteger, nullable=True)
    target_name = Column(String(120))
    channel_id = Column(BigInteger, nullable=True)
    message_id = Column(BigInteger, nullable=True)
    message_excerpt = Column(String(500))
    reason = Column(String(300))
    status = Column(String(16), default="open", nullable=False)  # open|actioned|dismissed
    # {"messages": [...], "link"} (report_review.py); emptied after 30 days.
    details = Column(JSON(none_as_null=True), nullable=True)
    reward_xp = Column(Integer, nullable=True)      # XP given to the reporter
    penalty_xp = Column(Integer, nullable=True)     # XP taken from the reported member
    reviewed_by = Column(BigInteger, nullable=True)
    reviewed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "reporter_id": str(self.reporter_id),
            "reporter_name": self.reporter_name,
            "target_id": str(self.target_id) if self.target_id else None,
            "target_name": self.target_name,
            "channel_id": str(self.channel_id) if self.channel_id else None,
            "message_id": str(self.message_id) if self.message_id else None,
            "message_excerpt": self.message_excerpt,
            "reason": self.reason,
            "status": self.status,
            "reward_xp": self.reward_xp,
            "penalty_xp": self.penalty_xp,
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
        }


class ScheduledModAction(Base):
    """Deferred moderation work the bot executes when due — today: tempban
    expiry (unban). Timeouts expire natively on Discord, so they need no row."""

    __tablename__ = "scheduled_mod_actions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False, index=True)
    user_id = Column(BigInteger, nullable=False)
    username = Column(String(120))
    action = Column(String(16), nullable=False)          # unban
    reason = Column(String(300))
    due_at = Column(DateTime, nullable=False, index=True)
    done = Column(Boolean, default=False)
    attempts = Column(Integer, default=0)                # failed tries (retry_policy.py)
    created_at = Column(DateTime, default=datetime.utcnow)


class SharedBan(Base):
    """One person on an owner's shared ban list (shared_bans.py). Kept after an
    unban (lifted_at set) so the list has a history."""

    __tablename__ = "shared_bans"
    __table_args__ = (UniqueConstraint("owner_id", "user_id", name="uq_shared_ban_owner_user"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    owner_id = Column(BigInteger, nullable=False, index=True)      # Discord owner of the servers
    user_id = Column(BigInteger, nullable=False, index=True)
    username = Column(String(120))
    reason = Column(String(300))
    source_guild_id = Column(BigInteger, nullable=True)            # NULL = added from the dashboard
    applied_guilds = Column(JSON, default=list)                    # servers where the list banned them
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    lifted_at = Column(DateTime, nullable=True)

    def to_dict(self, names=None) -> dict:
        return {"id": self.id, "user_id": str(self.user_id), "name": self.username or "",
                "reason": self.reason or "", "created_at": self.created_at.isoformat() + "Z",
                "source": (names or {}).get(self.source_guild_id) or "",
                "applied_count": len(self.applied_guilds or [])}


class BanAppeal(Base):
    """A banned person's appeal (appeals.py)."""

    __tablename__ = "ban_appeals"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, nullable=False, index=True)
    user_id = Column(BigInteger, nullable=False, index=True)
    username = Column(String(120))
    text = Column(Text, nullable=False)
    ban_reason = Column(String(300))
    status = Column(String(16), nullable=False, default="open")     # open | accepted | declined
    reply = Column(String(300))
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    decided_at = Column(DateTime)
    decided_by = Column(BigInteger)

    def to_dict(self) -> dict:
        def iso(ts):
            return ts.isoformat() + "Z" if ts else None
        return {"id": self.id, "user_id": str(self.user_id), "name": self.username or "", "text": self.text,
                "ban_reason": self.ban_reason or "", "status": self.status, "reply": self.reply or "",
                "created_at": iso(self.created_at), "decided_at": iso(self.decided_at)}


class SocialAlert(Base):
    """"Post here when this source has something new" (social_alerts.py)."""

    __tablename__ = "social_alerts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, nullable=False, index=True)
    created_by = Column(BigInteger)
    kind = Column(String(16), nullable=False)              # youtube | rss | x
    source_key = Column(String(500), nullable=False)       # channel id, feed URL, handle or login
    name = Column(String(120), nullable=False)
    channel_id = Column(BigInteger, nullable=False)
    role_id = Column(BigInteger)                           # mentioned with each alert
    template = Column(String(500))                         # empty = the default text
    active = Column(Boolean, default=True, nullable=False)
    seen = Column(JSON)                                    # post ids dealt with; NULL = not checked yet
    next_check_at = Column(DateTime, nullable=False, index=True)
    failures = Column(Integer, default=0, nullable=False)  # in a row
    last_error = Column(String(300))
    last_posted_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    def to_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind, "source": self.source_key, "name": self.name,
                "channel_id": str(self.channel_id), "role_id": str(self.role_id) if self.role_id else "",
                "template": self.template or "", "active": self.active,
                "last_error": self.last_error, "failures": self.failures or 0,
                "last_posted_at": self.last_posted_at.isoformat() + "Z" if self.last_posted_at else None}


class Giveaway(Base):
    """A giveaway with an Enter button and a timer (giveaways.py)."""

    __tablename__ = "giveaways"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, nullable=False, index=True)
    created_by = Column(BigInteger)
    prize = Column(String(200), nullable=False)
    details = Column(String(500))
    winner_count = Column(Integer, default=1, nullable=False)
    min_level = Column(Integer, default=0, nullable=False)
    role_id = Column(BigInteger)                           # only members with this role can enter
    channel_id = Column(BigInteger, nullable=False)
    message_id = Column(BigInteger)
    status = Column(String(16), default="active", nullable=False)   # active | ended | cancelled
    ends_at = Column(DateTime, nullable=False, index=True)
    ended_at = Column(DateTime)
    winners = Column(JSON)                                 # [{id, name}]
    passed = Column(JSON)                                  # ids swapped out by a reroll
    shown_entries = Column(Integer, default=0, nullable=False)      # count on the server's message
    announce_at = Column(DateTime)                         # when to try posting the result
    announce_tries = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    def to_dict(self) -> dict:
        def iso(ts):
            return ts.isoformat() + "Z" if ts else None
        return {"id": self.id, "prize": self.prize, "details": self.details or "", "winner_count": self.winner_count,
                "min_level": self.min_level, "role_id": str(self.role_id) if self.role_id else "",
                "channel_id": str(self.channel_id), "status": self.status,
                "ends_at": iso(self.ends_at), "ended_at": iso(self.ended_at), "winners": self.winners or []}


class GiveawayEntry(Base):
    __tablename__ = "giveaway_entries"
    __table_args__ = (UniqueConstraint("giveaway_id", "user_id", name="uq_giveaway_entry"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    giveaway_id = Column(Integer, nullable=False)
    user_id = Column(BigInteger, nullable=False, index=True)
    name = Column(String(120))
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class QuizConfig(Base):
    """One server's quiz settings and its automatic schedule (quizzes.py)."""

    __tablename__ = "quiz_configs"

    guild_id = Column(BigInteger, primary_key=True)
    auto = Column(Boolean, default=False, nullable=False)        # post on a schedule
    every_hours = Column(Integer, default=24, nullable=False)
    open_minutes = Column(Integer, default=10, nullable=False)
    xp_first = Column(Integer, default=20, nullable=False)
    xp_correct = Column(Integer, default=5, nullable=False)
    channel_id = Column(BigInteger)
    ai_fill = Column(Boolean, default=False, nullable=False)     # AI tops up the bank when it runs low
    review = Column(Boolean, default=True, nullable=False)       # AI questions wait for approval
    use_files = Column(Boolean, default=True, nullable=False)
    use_sources = Column(Boolean, default=True, nullable=False)
    use_replies = Column(Boolean, default=True, nullable=False)
    next_at = Column(DateTime, index=True)                       # next automatic quiz
    ai_day = Column(String(10))                                  # UTC date of the counter below
    ai_batches = Column(Integer, default=0, nullable=False)
    failures = Column(Integer, default=0, nullable=False)
    last_error = Column(String(300))


class QuizQuestion(Base):
    """A question in a server's bank. pending = waiting for approval, ready = can be asked."""

    __tablename__ = "quiz_questions"
    __table_args__ = (Index("idx_quiz_questions_guild", "guild_id", "status"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, nullable=False)
    question = Column(String(300), nullable=False)
    options = Column(JSON, nullable=False)                       # 2 to 4 strings
    correct = Column(Integer, nullable=False)                    # index into options
    explanation = Column(String(300))
    origin = Column(String(10), default="manual", nullable=False)  # manual | ai
    source = Column(String(160))                                 # where AI found it
    status = Column(String(10), default="ready", nullable=False)   # pending | ready
    times_asked = Column(Integer, default=0, nullable=False)
    created_by = Column(BigInteger)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    def to_dict(self) -> dict:
        return {"id": self.id, "question": self.question, "options": list(self.options or []),
                "correct": self.correct, "explanation": self.explanation or "", "origin": self.origin,
                "source": self.source or "", "status": self.status, "times_asked": self.times_asked or 0}


class QuizRound(Base):
    """One question posted to a channel. The question is copied, so editing the bank never changes a round."""

    __tablename__ = "quiz_rounds"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, nullable=False, index=True)
    question_id = Column(Integer)
    question = Column(String(300), nullable=False)
    options = Column(JSON, nullable=False)
    correct = Column(Integer, nullable=False)
    explanation = Column(String(300))
    channel_id = Column(BigInteger, nullable=False)
    message_id = Column(BigInteger)
    status = Column(String(12), default="scheduled", nullable=False)  # scheduled | live | ended | cancelled
    automatic = Column(Boolean, default=False, nullable=False)
    post_at = Column(DateTime, nullable=False, index=True)
    open_minutes = Column(Integer, default=10, nullable=False)
    ends_at = Column(DateTime, index=True)
    xp_first = Column(Integer, default=0, nullable=False)
    xp_correct = Column(Integer, default=0, nullable=False)
    first_user_id = Column(BigInteger)                           # the first correct answer
    first_name = Column(String(120))
    correct_count = Column(Integer, default=0, nullable=False)
    answer_count = Column(Integer, default=0, nullable=False)
    shown_answers = Column(Integer, default=0, nullable=False)
    tries = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    def to_dict(self) -> dict:
        def iso(ts):
            return ts.isoformat() + "Z" if ts else None
        return {"id": self.id, "question": self.question, "options": list(self.options or []), "correct": self.correct,
                "explanation": self.explanation or "", "channel_id": str(self.channel_id), "status": self.status,
                "automatic": bool(self.automatic), "post_at": iso(self.post_at), "ends_at": iso(self.ends_at),
                "open_minutes": self.open_minutes,
                "first": {"id": str(self.first_user_id), "name": self.first_name or "Member"} if self.first_user_id else None,
                "xp_first": self.xp_first, "xp_correct": self.xp_correct,
                "correct_count": self.correct_count or 0, "answer_count": self.answer_count or 0}


class QuizAnswer(Base):
    __tablename__ = "quiz_answers"
    __table_args__ = (UniqueConstraint("round_id", "user_id", name="uq_quiz_answer"),
                      Index("idx_quiz_answers_guild", "guild_id", "created_at"))

    id = Column(Integer, primary_key=True, autoincrement=True)
    round_id = Column(Integer, nullable=False, index=True)
    guild_id = Column(BigInteger, nullable=False)
    user_id = Column(BigInteger, nullable=False)
    name = Column(String(120))
    choice = Column(Integer, nullable=False)
    is_correct = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class ActivityStreak(Base):
    """Days in a row a member wrote in a server (streaks.py). One row per member per server."""
    __tablename__ = "activity_streaks"
    __table_args__ = (UniqueConstraint("guild_id", "user_id", name="uq_activity_streak"),
                      Index("idx_activity_streaks_board", "guild_id", "last_day"))

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, nullable=False)
    user_id = Column(BigInteger, nullable=False)
    name = Column(String(120))
    current = Column(Integer, default=0, nullable=False)
    best = Column(Integer, default=0, nullable=False)
    last_day = Column(Date)                                 # in the server's streak time zone
    updated_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class SpamSignal(Base):
    """One server owner's word on one Discord account for the Guildizer-wide spam list
    (spam_list.py): a spam ban, a report, or "not a spammer" (vouch). One row per owner and
    account, so an owner counts once however many servers they run."""
    __tablename__ = "spam_signals"
    __table_args__ = (UniqueConstraint("user_id", "owner_id", name="uq_spam_signal_owner"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger, nullable=False, index=True)
    owner_id = Column(BigInteger, nullable=False)
    guild_id = Column(BigInteger, nullable=True)
    kind = Column(String(10), nullable=False)          # automod | admin | report | vouch
    reason = Column(String(300))
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class SpamListEntry(Base):
    """A Discord account on the Guildizer-wide spam list. suspected and reported come from
    owners; only a platform admin makes someone confirmed or cleared."""
    __tablename__ = "spam_list"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger, nullable=False, unique=True)
    name = Column(String(120))
    status = Column(String(20), nullable=False, index=True)   # reported | suspected | confirmed | cleared
    owner_count = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    last_signal_at = Column(DateTime, nullable=True)
    reviewed_by = Column(BigInteger, nullable=True)
    reviewed_at = Column(DateTime, nullable=True)
    review_note = Column(String(500))

    def to_dict(self) -> dict:
        def iso(d):
            return d.isoformat() + "Z" if d else None
        return {"id": self.id, "user_id": str(self.user_id), "name": self.name or "", "status": self.status,
                "owner_count": self.owner_count, "created_at": iso(self.created_at),
                "last_signal_at": iso(self.last_signal_at), "reviewed_at": iso(self.reviewed_at),
                "review_note": self.review_note or ""}


class GameRound(Base):
    """One skill mini-game in a server channel (games.py): unscramble or guess the number."""
    __tablename__ = "game_rounds"
    __table_args__ = (Index("idx_game_rounds_live", "channel_id", "status"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, nullable=False, index=True)
    channel_id = Column(BigInteger, nullable=False)
    kind = Column(String(12), nullable=False)
    answer = Column(String(40), nullable=False)
    xp = Column(Integer, default=0, nullable=False)
    status = Column(String(10), default="live", nullable=False)     # live | won | ended | cancelled
    message_id = Column(BigInteger, nullable=True)
    ends_at = Column(DateTime, nullable=False, index=True)
    ended_at = Column(DateTime, nullable=True)
    winner_id = Column(BigInteger, nullable=True)
    winner_name = Column(String(120))
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    def to_dict(self) -> dict:
        def iso(d):
            return d.isoformat() + "Z" if d else None
        return {"id": self.id, "kind": self.kind, "answer": None if self.status == "live" else self.answer,
                "xp": self.xp, "status": self.status, "channel_id": str(self.channel_id), "ends_at": iso(self.ends_at),
                "ended_at": iso(self.ended_at), "winner_name": self.winner_name or "", "created_at": iso(self.created_at)}


class GameGuess(Base):
    __tablename__ = "game_guesses"

    id = Column(Integer, primary_key=True, autoincrement=True)
    round_id = Column(Integer, nullable=False, index=True)
    user_id = Column(BigInteger, nullable=False)
    name = Column(String(120))
    value = Column(Integer, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class NightLock(Base):
    """Night mode state for one server (night_mode.py). A row exists while night mode is used
    or something is still locked. `saved` maps channel id -> the @everyone overwrite it had
    before we locked it ({"allow", "deny"}, or null for none)."""
    __tablename__ = "night_locks"

    guild_id = Column(BigInteger, primary_key=True, autoincrement=False)
    saved = Column(JSON, nullable=True)
    closed_channels = Column(JSON, nullable=True)
    state = Column(String(10), default="open", nullable=False)       # open | closed | skipped
    attempts = Column(Integer, default=0, nullable=False)
    next_try_at = Column(DateTime, nullable=True)
    closed_at = Column(DateTime, nullable=True)


class Reward(Base):
    """Something members can buy with the XP they earned (rewards.py)."""

    __tablename__ = "rewards"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, nullable=False, index=True)
    name = Column(String(80), nullable=False)
    details = Column(String(300))
    kind = Column(String(12), default="custom", nullable=False)  # custom | role | whitelist | giveaway
    cost = Column(Integer, nullable=False)
    stock = Column(Integer)                                      # None = unlimited
    per_member = Column(Integer)                                 # None = no limit
    needs_approval = Column(Boolean, default=False, nullable=False)
    role_id = Column(BigInteger)                                 # kind "role"
    role_days = Column(Integer)                                  # None = keep the role
    giveaway_id = Column(Integer)                                # kind "giveaway"
    active = Column(Boolean, default=True, nullable=False)
    deleted = Column(Boolean, default=False, nullable=False)
    position = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "details": self.details or "", "kind": self.kind, "cost": self.cost,
                "stock": self.stock, "per_member": self.per_member, "needs_approval": self.needs_approval,
                "role_id": str(self.role_id) if self.role_id else "", "role_days": self.role_days,
                "giveaway_id": self.giveaway_id, "active": self.active}


class RewardRedemption(Base):
    __tablename__ = "reward_redemptions"
    __table_args__ = (Index("idx_reward_redemptions_guild", "guild_id", "created_at"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    reward_id = Column(Integer, nullable=False, index=True)
    guild_id = Column(BigInteger, nullable=False)
    user_id = Column(BigInteger, nullable=False)
    name = Column(String(120))
    reward_name = Column(String(80), nullable=False)             # copied: the reward may be renamed or deleted
    cost = Column(Integer, nullable=False)
    wallet = Column(String(120))                                 # whitelist rewards: the member's saved wallet
    status = Column(String(10), default="done", nullable=False)  # pending | done | declined
    decided_by = Column(BigInteger)
    decided_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    def to_dict(self) -> dict:
        def iso(t):
            return t.isoformat() + "Z" if t else None
        return {"id": self.id, "reward_id": self.reward_id, "reward": self.reward_name, "user_id": str(self.user_id),
                "name": self.name or "Member", "cost": self.cost, "wallet": self.wallet or "", "status": self.status,
                "created_at": iso(self.created_at), "decided_at": iso(self.decided_at)}


class RewardWallet(Base):
    """XP a member has spent in one server. Spending never lowers XP or level: balance = XP - spent."""

    __tablename__ = "reward_wallets"

    guild_id = Column(BigInteger, primary_key=True)
    user_id = Column(BigInteger, primary_key=True)
    spent = Column(Integer, default=0, nullable=False)


class RewardShop(Base):
    """Where a server's shop message is (rewards.py)."""

    __tablename__ = "reward_shops"

    guild_id = Column(BigInteger, primary_key=True)
    channel_id = Column(BigInteger)
    message_id = Column(BigInteger)
    posted_at = Column(DateTime)


class Suggestion(Base):
    """A member's idea from /suggest, posted with vote buttons (suggestions.py)."""

    __tablename__ = "suggestions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, nullable=False, index=True)
    user_id = Column(BigInteger, nullable=False, index=True)
    name = Column(String(120))
    text = Column(Text, nullable=False)
    status = Column(String(16), default="open", nullable=False)     # open | approved | declined
    reply = Column(String(300))
    channel_id = Column(BigInteger, nullable=False)
    message_id = Column(BigInteger)
    decided_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name or "", "text": self.text, "status": self.status,
                "reply": self.reply or "", "created_at": self.created_at.isoformat() + "Z"}


class SuggestionVote(Base):
    __tablename__ = "suggestion_votes"
    __table_args__ = (UniqueConstraint("suggestion_id", "user_id", name="uq_suggestion_vote"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    suggestion_id = Column(Integer, nullable=False)
    user_id = Column(BigInteger, nullable=False, index=True)
    value = Column(Integer, nullable=False)                         # 1 | -1
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class Birthday(Base):
    """Day and month only, saved by the member (birthdays.py)."""

    __tablename__ = "birthdays"
    __table_args__ = (UniqueConstraint("guild_id", "user_id", name="uq_birthday_guild_user"),
                      Index("idx_birthdays_month_day", "month", "day"))

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, nullable=False)
    user_id = Column(BigInteger, nullable=False, index=True)
    name = Column(String(120))
    day = Column(Integer, nullable=False)
    month = Column(Integer, nullable=False)
    greeted_year = Column(Integer)
    tries = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class TempRole(Base):
    """A role the bot takes back at ends_at (temp_roles.py)."""

    __tablename__ = "temp_roles"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, nullable=False, index=True)
    user_id = Column(BigInteger, nullable=False)
    name = Column(String(120))
    role_id = Column(BigInteger, nullable=False)
    reason = Column(String(300))
    status = Column(String(16), default="active", nullable=False)   # active | ended | failed
    ends_at = Column(DateTime, nullable=False, index=True)          # also the time of the next try
    attempts = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class ServerCounter(Base):
    """A locked voice channel whose name shows a live number (counters.py)."""

    __tablename__ = "server_counters"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, nullable=False, index=True)
    kind = Column(String(16), nullable=False)                       # members | online | boosts | role
    role_id = Column(BigInteger)
    label = Column(String(100), nullable=False)
    channel_id = Column(BigInteger, nullable=False)
    value = Column(Integer)
    checked_at = Column(DateTime, index=True)
    tries = Column(Integer, default=0, nullable=False)
    problem = Column(String(300))                                   # set: stopped, with the reason
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    def to_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind, "role_id": str(self.role_id) if self.role_id else "",
                "label": self.label, "value": self.value, "problem": self.problem or ""}


class PendingVerification(Base):
    """A join-captcha challenge awaiting the member's response (Phase 11).
    Expired rows are swept by the bot loop (kick/keep per config)."""

    __tablename__ = "pending_verifications"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False, index=True)
    user_id = Column(BigInteger, nullable=False, index=True)
    username = Column(String(120))
    method = Column(String(10), default="button")     # button | math | word
    answer = Column(String(40))                       # expected modal answer (math/word)
    prompt = Column(String(120))                      # shown in the modal (question/word)
    attempts = Column(Integer, default=0)
    channel_id = Column(BigInteger, nullable=True)    # where the challenge was posted
    message_id = Column(BigInteger, nullable=True)    # the challenge message
    expires_at = Column(DateTime, nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class ScheduledMessage(Base):
    """A dashboard-scheduled message the bot posts when due, with optional
    recurrence (Phase 12). Bot/API coordinate via next_run_at only."""

    __tablename__ = "scheduled_messages"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False, index=True)
    channel_id = Column(BigInteger, nullable=False)
    content = Column(Text, default="")
    # Optional rich embed: {title, description, color, image_url, thumbnail_url,
    # footer} — sanitized by the API, rendered by the bot (Phase 4 native).
    embed = Column(JSON, nullable=True)
    recurrence = Column(String(10), default="none")    # none | hourly | daily | weekly
    next_run_at = Column(DateTime, nullable=False, index=True)
    last_sent_at = Column(DateTime, nullable=True)
    last_error = Column(String(120), nullable=True)      # why the last send attempt failed (cleared on success)
    enabled = Column(Boolean, default=True)
    created_by = Column(BigInteger, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "channel_id": str(self.channel_id),
            "content": self.content or "",
            "embed": dict(self.embed) if self.embed else None,
            "recurrence": self.recurrence or "none",
            "next_run_at": self.next_run_at.isoformat() + "Z" if self.next_run_at else None,
            "last_sent_at": self.last_sent_at.isoformat() + "Z" if self.last_sent_at else None,
            "last_error": self.last_error,
            "enabled": bool(self.enabled),
        }


class Poll(Base):
    """A native Discord poll created from the dashboard (Phase 12). The bot
    posts it (needs_post), then finalizes the vote counts after it closes."""

    __tablename__ = "polls"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False, index=True)
    channel_id = Column(BigInteger, nullable=False)
    question = Column(String(300), nullable=False)
    answers = Column(JSON, default=list)               # list[str] (2-10)
    duration_hours = Column(Integer, default=24)       # 1-768 (Discord cap: 32 days)
    multiselect = Column(Boolean, default=False)
    needs_post = Column(Boolean, default=True)
    message_id = Column(BigInteger, nullable=True)
    status = Column(String(12), default="pending")     # draft | pending | scheduled | open | ended | failed
    scheduled_at = Column(DateTime, nullable=True)      # post-later time (UTC); None = post asap
    ends_at = Column(DateTime, nullable=True)
    results = Column(JSON, default=dict)               # {answer_text: votes}
    created_by = Column(BigInteger, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "channel_id": str(self.channel_id),
            "question": self.question,
            "answers": list(self.answers or []),
            "duration_hours": self.duration_hours or 24,
            "multiselect": bool(self.multiselect),
            "status": self.status,
            "scheduled_at": self.scheduled_at.isoformat() + "Z" if self.scheduled_at else None,
            "ends_at": self.ends_at.isoformat() + "Z" if self.ends_at else None,
            "results": dict(self.results or {}),
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
        }


class GuildEvent(Base):
    """A Discord scheduled event created from the dashboard (Phase 4 native).
    The bot creates it on Discord (needs_create), optionally posts a channel
    reminder shortly before start, and deletes it on dashboard cancel
    (needs_delete). Bot/API coordinate only through this row."""

    __tablename__ = "guild_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False, index=True)
    name = Column(String(100), nullable=False)
    description = Column(String(1000), default="")
    entity_type = Column(String(10), default="external")  # external | voice | stage
    channel_id = Column(BigInteger, nullable=True)         # voice/stage channel
    location = Column(String(200), nullable=True)          # external events
    start_at = Column(DateTime, nullable=False, index=True)
    end_at = Column(DateTime, nullable=True)               # required for external
    remind_minutes = Column(Integer, default=15)           # 0 = no reminder
    reminder_channel_id = Column(BigInteger, nullable=True)
    needs_create = Column(Boolean, default=True)
    needs_delete = Column(Boolean, default=False)
    reminded = Column(Boolean, default=False)
    discord_event_id = Column(BigInteger, nullable=True)
    status = Column(String(12), default="pending")  # pending | created | done | failed | cancelled
    error = Column(String(200), nullable=True)
    created_by = Column(BigInteger, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description or "",
            "entity_type": self.entity_type or "external",
            "channel_id": str(self.channel_id) if self.channel_id else None,
            "location": self.location,
            "start_at": self.start_at.isoformat() + "Z" if self.start_at else None,
            "end_at": self.end_at.isoformat() + "Z" if self.end_at else None,
            "remind_minutes": self.remind_minutes or 0,
            "reminder_channel_id": str(self.reminder_channel_id) if self.reminder_channel_id else None,
            "discord_event_id": str(self.discord_event_id) if self.discord_event_id else None,
            "status": self.status,
            "error": self.error,
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
        }


class GuildBackup(Base):
    """A snapshot of the server's roles/channels/permission overwrites (Phase 4
    native). The bot fills `data` from its cache (needs_snapshot) and re-applies
    it on restore (needs_restore) — restore edits drifted items and recreates
    missing ones by stored id/name, but never deletes anything."""

    __tablename__ = "guild_backups"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False, index=True)
    label = Column(String(100), default="")
    data = Column(JSON, nullable=True)        # {everyone, roles: [...], channels: [...]}
    # pending | done | failed | restoring | restored | restore_failed
    status = Column(String(16), default="pending")
    needs_snapshot = Column(Boolean, default=True)
    needs_restore = Column(Boolean, default=False)
    error = Column(String(200), nullable=True)
    roles_count = Column(Integer, default=0)
    channels_count = Column(Integer, default=0)
    created_by = Column(BigInteger, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    restored_at = Column(DateTime, nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "label": self.label or "",
            "status": self.status,
            "error": self.error,
            "roles_count": self.roles_count or 0,
            "channels_count": self.channels_count or 0,
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
            "restored_at": self.restored_at.isoformat() + "Z" if self.restored_at else None,
        }


class AutoResponse(Base):
    """Keyword trigger -> bot reply (Phase 12). Cooldown is enforced in-memory
    by the bot (per guild+trigger)."""

    __tablename__ = "auto_responses"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False, index=True)
    trigger = Column(String(120), nullable=False)
    match_type = Column(String(10), default="contains")  # contains | exact
    response = Column(Text, default="")
    cooldown_seconds = Column(Integer, default=30)
    enabled = Column(Boolean, default=True)
    # When on, the trigger+reply pair is also fed to the AI knowledge base so /ask
    # can answer related questions phrased differently than the keyword.
    use_as_ai_knowledge = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "trigger": self.trigger,
            "match_type": self.match_type or "contains",
            "response": self.response or "",
            "cooldown_seconds": self.cooldown_seconds or 30,
            "enabled": bool(self.enabled),
            "use_as_ai_knowledge": bool(self.use_as_ai_knowledge),
        }


class AutomationWorkflow(Base):
    """Trigger -> actions automation (Phase 13). Actions is an ordered JSON list
    of {type, ...} steps the bot executes when the trigger fires."""

    __tablename__ = "automation_workflows"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False, index=True)
    name = Column(String(120), nullable=False)
    enabled = Column(Boolean, default=True)
    # message_contains | member_join | member_leave | reaction_add
    trigger_type = Column(String(20), nullable=False)
    trigger_value = Column(String(120))                # keyword / emoji, where applicable
    channel_filter = Column(BigInteger, nullable=True)  # only fire in this channel
    # [{type: send_message, channel_id?, text} | {type: add_role|remove_role, role_id}
    #  | {type: timeout, minutes} | {type: webhook, url}]
    actions = Column(JSON, default=list)
    cooldown_seconds = Column(Integer, default=0)
    runs_count = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "enabled": bool(self.enabled),
            "trigger_type": self.trigger_type,
            "trigger_value": self.trigger_value or "",
            "channel_filter": str(self.channel_filter) if self.channel_filter else None,
            "actions": list(self.actions or []),
            "cooldown_seconds": self.cooldown_seconds or 0,
            "runs_count": self.runs_count or 0,
        }


class AutomationExecution(Base):
    """One workflow run (audit trail for the dashboard)."""

    __tablename__ = "automation_executions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    workflow_id = Column(Integer, ForeignKey("automation_workflows.id"), nullable=False, index=True)
    guild_id = Column(BigInteger, nullable=False, index=True)
    status = Column(String(10), default="ok")          # ok | error
    detail = Column(String(300))
    created_at = Column(DateTime, default=datetime.utcnow, index=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "workflow_id": self.workflow_id,
            "status": self.status,
            "detail": self.detail,
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
        }


class MirrorRule(Base):
    """Mirror messages from a source channel to a destination channel via a
    Discord webhook with author name/avatar impersonation (Phase 13). The
    destination may be in another server; the bot creates the webhook once and
    caches its URL here."""

    __tablename__ = "mirror_rules"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False, index=True)  # source guild
    source_channel_id = Column(BigInteger, nullable=False, index=True)
    dest_channel_id = Column(BigInteger, nullable=False)
    webhook_url = Column(Text)                          # cached after first creation
    enabled = Column(Boolean, default=True)
    mirrored_count = Column(Integer, default=0)
    last_error = Column(String(200))
    created_at = Column(DateTime, default=datetime.utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "source_channel_id": str(self.source_channel_id),
            "dest_channel_id": str(self.dest_channel_id),
            "enabled": bool(self.enabled),
            "mirrored_count": self.mirrored_count or 0,
            "last_error": self.last_error,
            "has_webhook": bool(self.webhook_url),
        }


class InboundWebhook(Base):
    """A secret URL outsiders can POST to; the bot relays the payload into a
    channel (Phase 13). The token in the URL is the credential."""

    __tablename__ = "inbound_webhooks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False, index=True)
    channel_id = Column(BigInteger, nullable=False)
    name = Column(String(120))
    token = Column(String(64), unique=True, nullable=False, index=True)
    enabled = Column(Boolean, default=True)
    received_count = Column(Integer, default=0)
    last_used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "channel_id": str(self.channel_id),
            "token": self.token,
            "enabled": bool(self.enabled),
            "received_count": self.received_count or 0,
            "last_used_at": self.last_used_at.isoformat() + "Z" if self.last_used_at else None,
        }


class OutboundWebhook(Base):
    """Server events POSTed to an external URL (Phase 13): member_join,
    member_leave, moderation_action, raid_activated. Optional HMAC secret."""

    __tablename__ = "outbound_webhooks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False, index=True)
    url = Column(String(500), nullable=False)
    events = Column(JSON, default=list)                 # subset of OUTBOUND_EVENTS
    secret = Column(String(120))
    enabled = Column(Boolean, default=True)
    delivered_count = Column(Integer, default=0)
    last_error = Column(String(200))
    created_at = Column(DateTime, default=datetime.utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "url": self.url,
            "events": list(self.events or []),
            "has_secret": bool(self.secret),
            "enabled": bool(self.enabled),
            "delivered_count": self.delivered_count or 0,
            "last_error": self.last_error,
        }


class InviteLink(Base):
    """A tracked server invite (created via /invitelink or synced from the
    guild) used for referral attribution (Phase 14)."""

    __tablename__ = "invite_links"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False, index=True)
    code = Column(String(20), unique=True, nullable=False, index=True)
    creator_id = Column(BigInteger, nullable=True)
    creator_name = Column(String(120))
    uses = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "code": self.code,
            "url": f"https://discord.gg/{self.code}",
            "creator_id": str(self.creator_id) if self.creator_id else None,
            "creator_name": self.creator_name,
            "uses": self.uses or 0,
        }


class InviteJoin(Base):
    """One attributed join: which invite (and inviter) brought the member in."""

    __tablename__ = "invite_joins"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False, index=True)
    code = Column(String(20), index=True)
    inviter_id = Column(BigInteger, nullable=True, index=True)
    inviter_name = Column(String(120))
    joiner_id = Column(BigInteger, nullable=False)
    joiner_name = Column(String(120))
    created_at = Column(DateTime, default=datetime.utcnow, index=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "code": self.code,
            "inviter_id": str(self.inviter_id) if self.inviter_id else None,
            "inviter_name": self.inviter_name,
            "joiner_id": str(self.joiner_id),
            "joiner_name": self.joiner_name,
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
        }


class CampaignCustomField(Base):
    """An extra input collected in the proof modal (Phase 14). Up to 4 per
    campaign (Discord modals cap at 5 components incl. the proof field).

    A field belongs to a campaign, and optionally to one of its tasks — task-level
    fields are asked only when that task's proof button is used (Telegizer parity)."""

    __tablename__ = "campaign_custom_fields"

    id = Column(Integer, primary_key=True, autoincrement=True)
    campaign_id = Column(Integer, ForeignKey("campaigns.id"), nullable=False, index=True)
    task_id = Column(Integer, ForeignKey("campaign_tasks.id"), nullable=True, index=True)
    # Stable slug the submission payload is keyed by (labels can be edited/renamed).
    key = Column(String(64), nullable=True)
    label = Column(String(45), nullable=False)
    # Typed proof input (Telegizer parity): text/url/uid/wallet/screenshot/tx_hash/username.
    field_type = Column(String(20), default="text")
    required = Column(Boolean, default=True)
    example = Column(String(200), nullable=True)          # format hint shown to members
    position = Column(Integer, default=0)

    campaign = relationship("Campaign", back_populates="custom_fields")
    task = relationship("CampaignTask", back_populates="custom_fields")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "task_id": self.task_id,
            "key": self.key or self.label,
            "label": self.label,
            "field_type": self.field_type or "text",
            "required": bool(self.required),
            "example": self.example,
            "position": self.position or 0,
        }


class GuildDailyStat(Base):
    """Per-day activity rollup (Phase 15): message/join/leave counts buffered
    in the bot and flushed every minute. day = 'YYYY-MM-DD' (UTC)."""

    __tablename__ = "guild_daily_stats"

    guild_id = Column(BigInteger, ForeignKey("guilds.id"), primary_key=True)
    day = Column(String(10), primary_key=True)
    messages = Column(Integer, default=0)
    joins = Column(Integer, default=0)
    leaves = Column(Integer, default=0)

    def to_dict(self) -> dict:
        return {
            "day": self.day,
            "messages": self.messages or 0,
            "joins": self.joins or 0,
            "leaves": self.leaves or 0,
        }


class FeatureUsageEvent(Base):
    """One feature interaction (Phase 15 usage spine) — today: every completed
    slash command. Feeds the admin usage analytics later."""

    __tablename__ = "feature_usage_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, nullable=True, index=True)
    user_id = Column(BigInteger, nullable=True)
    feature = Column(String(40), nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class KnowledgeDocument(Base):
    """Per-server knowledge base content that grounds /ask answers (Phase 16)."""

    __tablename__ = "knowledge_documents"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False, index=True)
    title = Column(String(200), nullable=False)
    content = Column(Text, default="")
    enabled = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    # Uploaded-document parity (Phase: KB file ingestion). Manual FAQ entries keep
    # file_type "text" with empty chunks; uploaded files store extracted text +
    # embedded chunks for semantic /ask retrieval.
    file_type = Column(String(10), default="text")     # text | pdf | docx | txt | md
    content_text = Column(Text, default="")            # full extracted text (capped)
    chunks = Column(JSON, default=list)                # [{"text": str, "embedding": [float]|None}]
    # Set for the single document that holds an external KnowledgeSource's active
    # version (website / X / YouTube). NULL for manual entries and uploads.
    source_id = Column(Integer, nullable=True, index=True)

    @property
    def chunk_count(self) -> int:
        return len(self.chunks or [])

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            # `filename` mirrors `title` so the upload UI and the manual-doc UI
            # can share one list row shape.
            "filename": self.title,
            "content": self.content or "",
            "enabled": bool(self.enabled),
            "file_type": self.file_type or "text",
            "source_id": self.source_id,
            "chunk_count": self.chunk_count,
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
            "updated_at": self.updated_at.isoformat() + "Z" if self.updated_at else None,
        }


class KnowledgeSource(Base):
    """An external page the AI knowledge base learns from: a website, an X handle
    or a YouTube channel. Fetched only on an explicit "Sync now" click or on an
    opt-in per-source schedule, never in response to a member's question. The
    extracted text lives in the source's one KnowledgeDocument (source_id)."""

    __tablename__ = "knowledge_sources"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False, index=True)
    source_type = Column(String(12), nullable=False)          # website | twitter | youtube
    url = Column(String(500), nullable=False)
    label = Column(String(120), nullable=True)
    enabled = Column(Boolean, nullable=False, default=True)
    # manual | daily | every_3_days | weekly. New sources start Manual.
    sync_schedule = Column(String(20), nullable=False, default="manual")
    next_sync_at = Column(DateTime, nullable=True, index=True)
    last_synced_at = Column(DateTime, nullable=True)           # last ATTEMPT
    last_success_at = Column(DateTime, nullable=True)          # last successful FETCH
    last_sync_status = Column(String(12), nullable=True)       # success | partial | error
    last_sync_error = Column(String(500), nullable=True)
    last_sync_chars = Column(Integer, nullable=True)
    published_at = Column(DateTime, nullable=True)             # newest content date the provider reported (None = unknown)
    sync_state = Column(JSON, nullable=True)                   # connector state (X: cursor, high-water id, retained posts)
    active_version_id = Column(Integer, nullable=True)
    consecutive_failures = Column(Integer, nullable=False, default=0)
    schedule_paused_reason = Column(String(200), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    def to_dict(self) -> dict:
        def iso(dt):
            return dt.isoformat() + "Z" if dt else None
        return {
            "id": self.id, "source_type": self.source_type, "url": self.url,
            "label": self.label, "enabled": bool(self.enabled) if self.enabled is not None else True,
            "sync_schedule": self.sync_schedule or "manual",
            "next_sync_at": iso(self.next_sync_at),
            "last_synced_at": iso(self.last_synced_at),
            "last_success_at": iso(self.last_success_at),
            "last_sync_status": self.last_sync_status,
            "last_sync_error": self.last_sync_error,
            "last_sync_chars": self.last_sync_chars,
            "published_at": iso(self.published_at),
            "active_version_id": self.active_version_id,
            "schedule_paused_reason": self.schedule_paused_reason,
            "created_at": iso(self.created_at),
        }


class KnowledgeSourceVersion(Base):
    """One extracted snapshot of a KnowledgeSource. Only the ACTIVE version is
    indexed for answers; older versions keep their text for audit and rollback.
    Dates are kept apart on purpose: published_at = what the provider says about
    the content (None when it does not say), fetched_at = when we downloaded it,
    indexed_at = when it became searchable."""

    __tablename__ = "knowledge_source_versions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    source_id = Column(Integer, nullable=False, index=True)
    version_no = Column(Integer, nullable=False)
    status = Column(String(20), nullable=False, default="active")   # active | superseded
    content_hash = Column(String(64), nullable=False)
    text = Column(Text, nullable=False)                          # exactly what was chunked and embedded
    char_count = Column(Integer, nullable=False, default=0)
    chunk_count = Column(Integer, nullable=False, default=0)
    is_partial = Column(Boolean, nullable=False, default=False)  # capped / incomplete import
    published_at = Column(DateTime, nullable=True)
    fetched_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    indexed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    def to_dict(self, with_text: bool = False) -> dict:
        def iso(dt):
            return dt.isoformat() + "Z" if dt else None
        d = {
            "id": self.id, "source_id": self.source_id, "version_no": self.version_no,
            "status": self.status, "char_count": self.char_count, "chunk_count": self.chunk_count,
            "is_partial": bool(self.is_partial), "published_at": iso(self.published_at),
            "fetched_at": iso(self.fetched_at), "indexed_at": iso(self.indexed_at),
        }
        if with_text:
            d["text"] = self.text
        return d


class KnowledgeSyncLedger(Base):
    """Usage ledger for paid / rate-limited provider calls (X). One row per sync
    attempt, written BEFORE the fetch (reservation) and corrected afterwards, so
    a crash or retry still counts. Budgets are sums over a rolling window."""

    __tablename__ = "knowledge_sync_ledger"

    id = Column(Integer, primary_key=True, autoincrement=True)
    source_id = Column(Integer, nullable=False, index=True)
    workspace_user_id = Column(BigInteger, nullable=True, index=True)   # the guild owner
    credential_key = Column(String(64), nullable=False, index=True)
    trigger = Column(String(12), nullable=False, default="manual")      # manual | scheduled
    pages_reserved = Column(Integer, nullable=False, default=0)
    pages_used = Column(Integer, nullable=False, default=0)
    resources_returned = Column(Integer, nullable=False, default=0)
    status = Column(String(16), nullable=False, default="reserved")     # reserved | ok | failed | rate_limited
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)


class KnowledgeSyncCooldown(Base):
    """Shared rolling cooldown keyed by credential + owner + canonical handle, so
    manual clicks, schedules and a second source on the same handle draw from ONE
    24h window. Claimed atomically before any fetch."""

    __tablename__ = "knowledge_sync_cooldowns"

    key = Column(String(160), primary_key=True)
    next_eligible_at = Column(DateTime, nullable=False)


class Task(Base):
    """A personal task managed via /task /tasks /done or the DM assistant
    (Phase 17). Personal scope like reminders/notes; guild_id is context only."""

    __tablename__ = "tasks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger, nullable=False, index=True)
    guild_id = Column(BigInteger, nullable=True)
    text = Column(String(500), nullable=False)
    done = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    done_at = Column(DateTime, nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "text": self.text,
            "done": bool(self.done),
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
        }


class GuildTeamMember(Base):
    """Dashboard access granted to a user who lacks Manage Server on Discord
    (Phase 18). Redeeming a TeamInvite creates one of these; access checks
    treat it like UserGuild.can_manage."""

    __tablename__ = "guild_team_members"

    guild_id = Column(BigInteger, ForeignKey("guilds.id"), primary_key=True)
    user_id = Column(BigInteger, primary_key=True)
    username = Column(String(120))
    role = Column(String(12), default="manager")    # manager (viewer reserved)
    invited_by = Column(BigInteger, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    def to_dict(self) -> dict:
        return {
            "user_id": str(self.user_id),
            "username": self.username,
            "role": self.role or "manager",
            "invited_by": str(self.invited_by) if self.invited_by else None,
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
        }


class BotShare(Base):
    """Whole-bot access (bot_sharing.py): `user_id` sees every server `bot_key` serves for `owner_id`."""

    __tablename__ = "bot_shares"
    __table_args__ = (UniqueConstraint("bot_key", "owner_id", "user_id", name="uq_bot_share"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    bot_key = Column(String(20), nullable=False)          # official | bot:<custom_bots.id>
    owner_id = Column(BigInteger, nullable=False, index=True)
    user_id = Column(BigInteger, nullable=False, index=True)
    role = Column(String(12), default="manager", nullable=False)    # manager | viewer
    created_at = Column(DateTime, default=datetime.utcnow)


class BotShareBlock(Base):
    """`user_id` was removed from this one server: whole-bot shares don't open it for them."""

    __tablename__ = "bot_share_blocks"

    guild_id = Column(BigInteger, primary_key=True, autoincrement=False)
    user_id = Column(BigInteger, primary_key=True, autoincrement=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class BotShareInvite(Base):
    """One-use code for a whole-bot share."""

    __tablename__ = "bot_share_invites"

    id = Column(Integer, primary_key=True, autoincrement=True)
    bot_key = Column(String(20), nullable=False)
    owner_id = Column(BigInteger, nullable=False, index=True)
    code = Column(String(32), unique=True, nullable=False, index=True)
    role = Column(String(12), default="manager", nullable=False)
    expires_at = Column(DateTime, nullable=False)
    used_by = Column(BigInteger, nullable=True)
    used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    def is_open(self) -> bool:
        return self.used_by is None and self.expires_at > datetime.utcnow()

    def to_dict(self) -> dict:
        return {"id": self.id, "code": self.code, "role": self.role,
                "expires_at": self.expires_at.isoformat() + "Z"}


class TeamInvite(Base):
    """A one-use code that grants dashboard access to a guild (Phase 18)."""

    __tablename__ = "team_invites"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False, index=True)
    code = Column(String(32), unique=True, nullable=False, index=True)
    role = Column(String(12), default="manager")
    created_by = Column(BigInteger, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    used_by = Column(BigInteger, nullable=True)
    used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    # Direct invite (no code): addressed to one server member, who accepts or declines in a bot
    # DM. NULL = an ordinary access code. A direct invite's code is never shown or redeemable.
    invitee_discord_id = Column(BigInteger, nullable=True, index=True)
    invitee_name = Column(String(120), nullable=True)
    declined_at = Column(DateTime, nullable=True)

    def status(self) -> str:
        if self.used_by is not None:
            return "accepted"
        if self.declined_at is not None:
            return "declined"
        if self.expires_at and self.expires_at <= datetime.utcnow():
            return "expired"
        return "pending"

    def to_dict(self) -> dict:
        direct = self.invitee_discord_id is not None
        return {
            "id": self.id,
            "code": None if direct else self.code,
            "role": self.role or "manager",
            "direct": direct,
            "invitee_name": self.invitee_name,
            "invitee_discord_id": str(self.invitee_discord_id) if direct else None,
            "status": self.status(),
            "expires_at": self.expires_at.isoformat() + "Z" if self.expires_at else None,
            "used_by": str(self.used_by) if self.used_by else None,
        }


class UserNotification(Base):
    """Dashboard notification for a user (Phase 18): bot health problems,
    team changes, billing events."""

    __tablename__ = "user_notifications"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger, nullable=False, index=True)
    kind = Column(String(20), default="info")       # info | warning | error
    title = Column(String(120), nullable=False)
    body = Column(String(500))
    read = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind or "info",
            "title": self.title,
            "body": self.body or "",
            "read": bool(self.read),
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
        }


class PushSubscription(Base):
    """A browser Web Push subscription for a user. Mirrors the Telegizer model
    so the Guildizer dashboard can deliver OS-level push via VAPID. NOTE: the
    Guildizer UI shares the telegizer.com origin (one service worker), so this
    MUST use the SAME VAPID keypair as Telegizer — set identical
    VAPID_PUBLIC_KEY / VAPID_PRIVATE_KEY env on both Railway services."""

    __tablename__ = "push_subscriptions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger, nullable=False, index=True)   # Discord snowflake
    endpoint = Column(Text, nullable=False, unique=True)
    p256dh = Column(String(255), nullable=False)
    auth = Column(String(255), nullable=False)
    user_agent = Column(String(300), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    last_used_at = Column(DateTime, default=datetime.utcnow)

    def to_subscription_info(self) -> dict:
        return {"endpoint": self.endpoint, "keys": {"p256dh": self.p256dh, "auth": self.auth}}


class PromoCode(Base):
    """A promo code granting free Pro days to a guild (Phase 18). Created by
    platform admins; redeemed on the Billing tab."""

    __tablename__ = "promo_codes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(40), unique=True, nullable=False, index=True)
    days_free = Column(Integer, default=30)
    max_uses = Column(Integer, default=1)
    used_count = Column(Integer, default=0)
    enabled = Column(Boolean, default=True)
    expires_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "code": self.code,
            "days_free": self.days_free or 0,
            "max_uses": self.max_uses or 1,
            "used_count": self.used_count or 0,
            "enabled": bool(self.enabled),
            "expires_at": self.expires_at.isoformat() + "Z" if self.expires_at else None,
        }


class PromoCodeUsage(Base):
    """One redemption of a promo code (per guild, prevents re-use)."""

    __tablename__ = "promo_code_usages"

    id = Column(Integer, primary_key=True, autoincrement=True)
    promo_code_id = Column(Integer, ForeignKey("promo_codes.id"), nullable=False, index=True)
    guild_id = Column(BigInteger, nullable=False, index=True)
    user_id = Column(BigInteger, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class AdminRole(Base):
    """A DB-granted platform-admin seat (Phase 19). ADMIN_USER_IDS env stays the
    super-admin bootstrap; rows here add support staff without redeploys."""

    __tablename__ = "admin_roles"

    user_id = Column(BigInteger, primary_key=True)
    username = Column(String(120))
    role = Column(String(12), default="support")    # support | super
    granted_by = Column(BigInteger, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    def to_dict(self) -> dict:
        return {
            "user_id": str(self.user_id),
            "username": self.username,
            "role": self.role or "support",
            "granted_by": str(self.granted_by) if self.granted_by else None,
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
        }


class AdminAuditLog(Base):
    """Every mutating platform-admin action (Phase 19)."""

    __tablename__ = "admin_audit_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    admin_id = Column(BigInteger, nullable=False, index=True)
    action = Column(String(40), nullable=False)
    target = Column(String(80))
    detail = Column(String(300))
    created_at = Column(DateTime, default=datetime.utcnow, index=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "admin_id": str(self.admin_id),
            "action": self.action,
            "target": self.target,
            "detail": self.detail,
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
        }


class AdminAnnouncement(Base):
    """A platform notice authored in the admin panel (Compliance & Comms). Stored
    + togglable; consumers (dashboard banner) read the active ones."""

    __tablename__ = "admin_announcements"

    id = Column(Integer, primary_key=True, autoincrement=True)
    title = Column(String(200), nullable=False)
    body = Column(Text, default="")
    level = Column(String(16), default="info")   # info | warning | critical
    active = Column(Boolean, default=True, nullable=False)
    # Audience: all | free | pro (tier of the guilds the user manages).
    audience = Column(String(50), default="all")
    # Multi-channel CSV of: banner | inapp.
    channels = Column(String(120), nullable=True)
    delivered_count = Column(Integer, default=0)
    failed_count = Column(Integer, default=0)
    reach_count = Column(Integer, default=0)
    sent_at = Column(DateTime, nullable=True)
    created_by = Column(BigInteger, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)

    def channel_list(self) -> list:
        if self.channels:
            return [c for c in (self.channels or "").split(",") if c]
        return ["banner"]  # legacy rows were banner-only

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "body": self.body or "",
            "level": self.level or "info",
            "active": bool(self.active),
            "audience": self.audience or "all",
            "channels": self.channel_list(),
            "delivered_count": self.delivered_count or 0,
            "failed_count": self.failed_count or 0,
            "reach_count": self.reach_count or 0,
            "sent_at": self.sent_at.isoformat() + "Z" if self.sent_at else None,
            "created_by": str(self.created_by) if self.created_by else None,
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
        }


class RoleApplication(Base):
    """A member's request for an application-gated role (e.g. Official Creator).
    Created from Discord (/applyrole), reviewed from the dashboard. A pending
    request is unique per (guild, user, role); a review is final (409 on repeat)."""

    __tablename__ = "role_applications"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False, index=True)
    user_id = Column(BigInteger, nullable=False, index=True)
    username = Column(String(120))
    role_id = Column(BigInteger, nullable=False)
    evidence = Column(String(1000))
    status = Column(String(12), default="pending", index=True)   # pending | approved | rejected
    reviewer_id = Column(BigInteger, nullable=True)
    review_note = Column(String(300))
    grant_error = Column(String(40), nullable=True)               # set when approval couldn't reach Discord
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    reviewed_at = Column(DateTime, nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "user_id": str(self.user_id), "username": self.username,
            "role_id": str(self.role_id), "evidence": self.evidence, "status": self.status,
            "reviewer_id": str(self.reviewer_id) if self.reviewer_id else None,
            "review_note": self.review_note, "grant_error": self.grant_error,
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
            "reviewed_at": self.reviewed_at.isoformat() + "Z" if self.reviewed_at else None,
        }


class ModApproval(Base):
    """An action held for staff approval: a severe warning-ladder step (kick/ban/timeout)
    or a level rank role. Created by the bot, reviewed in the dashboard; a review is final."""

    __tablename__ = "mod_approvals"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False, index=True)
    user_id = Column(BigInteger, nullable=False, index=True)
    username = Column(String(120))
    kind = Column(String(12), nullable=False)          # kick | ban | timeout | rank
    role_id = Column(BigInteger, nullable=True)        # rank approvals only
    minutes = Column(Integer, nullable=True)           # timeout only
    reason = Column(String(300))
    status = Column(String(12), default="pending", index=True)   # pending | reviewing | done | rejected
    reviewer_id = Column(BigInteger, nullable=True)
    result_error = Column(String(40), nullable=True)   # last failed attempt (stays pending so it can be retried)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    reviewed_at = Column(DateTime, nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "user_id": str(self.user_id), "username": self.username, "kind": self.kind,
            "role_id": str(self.role_id) if self.role_id else None, "minutes": self.minutes,
            "reason": self.reason, "status": self.status, "result_error": self.result_error,
            "reviewer_id": str(self.reviewer_id) if self.reviewer_id else None,
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
            "reviewed_at": self.reviewed_at.isoformat() + "Z" if self.reviewed_at else None,
        }


class SocialIdentity(Base):
    """A member's social handle, saved once and reused by every campaign (see
    social_handles.py). Keyed on the Discord user id; shared across servers.
    Honor-based: there is no cheap ownership proof on X, so a wrong handle only
    means that member's checks never verify."""

    __tablename__ = "social_identities"

    user_id = Column(BigInteger, primary_key=True)        # Discord user id
    platform = Column(String(32), primary_key=True, default="x")
    handle = Column(String(64), nullable=False)           # bare username, no @
    handle_lc = Column(String(64), nullable=False, index=True)   # for the one-handle rule
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class RaidAutomation(Base):
    """"Continuous raid" (see raid_auto.py): a new original tweet from the owner's X account
    starts a raid in `channel_id`. One row per server. Created by init_db()."""

    __tablename__ = "raid_automations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, ForeignKey("guilds.id"), nullable=False, unique=True, index=True)
    user_id = Column(BigInteger, nullable=False, index=True)          # who set it up (one X account per person)
    channel_id = Column(BigInteger, nullable=False)
    x_handle = Column(String(32), nullable=False, index=True)          # lower-case, no @
    enabled = Column(Boolean, nullable=False, default=True)
    template = Column(JSON, default=dict)
    last_tweet_id = Column(String(32), nullable=True)
    last_polled_at = Column(DateTime, nullable=True)
    next_poll_at = Column(DateTime, nullable=True, index=True)
    last_checked_manually_at = Column(DateTime, nullable=True)
    last_error = Column(String(300), nullable=True)
    raids_started = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)


class BotHeartbeat(Base):
    """Last "I'm alive" stamp per bot identity (0 = the official bot, else the custom
    bot id), written every minute by the bot worker. Powers the dashboard's online dot."""

    __tablename__ = "bot_heartbeats"

    identity = Column(Integer, primary_key=True, autoincrement=False)
    beat_at = Column(DateTime, nullable=False)


class AIOptOut(Base):
    """A member who chose (via /privacy) to stop the AI assistant reading their
    messages. One row per Discord user, across every server. Moderation still runs."""

    __tablename__ = "ai_opt_outs"

    user_id = Column(BigInteger, primary_key=True, autoincrement=False)   # Discord user id
    created_at = Column(DateTime, default=datetime.utcnow)


class SupportChat(Base):
    """A "Talk to support" session in the official bot's DMs (dm_support.py). AI answers
    only while one is open; it closes on "End chat", when it goes quiet (dm_idle.py), or when a
    limit is hit. Shown in the admin panel with its messages."""

    __tablename__ = "support_chats"

    id = Column(Integer, primary_key=True, autoincrement=True)
    discord_user_id = Column(BigInteger, nullable=False, index=True)
    username = Column(String(64), nullable=True)
    telegizer_user_id = Column(BigInteger, nullable=True)
    status = Column(String(12), nullable=False, default="open")   # open | closed | capped | idle
    ai_replies = Column(Integer, nullable=False, default=0)
    input_tokens = Column(Integer, nullable=False, default=0)
    output_tokens = Column(Integer, nullable=False, default=0)
    started_at = Column(DateTime, default=datetime.utcnow, index=True)
    last_at = Column(DateTime, default=datetime.utcnow)
    ended_at = Column(DateTime, nullable=True)


class SupportMessage(Base):
    """Every message in the official bot's DMs, both ways, for the admin panel: what
    people ask and what they got (a menu, an FAQ answer, an AI reply, a fallback).
    Pruned after RETENTION_SUPPORT_DAYS (retention.py). Text is capped at 1500 chars."""

    __tablename__ = "support_messages"

    id = Column(Integer, primary_key=True, autoincrement=True)
    discord_user_id = Column(BigInteger, nullable=False, index=True)
    chat_id = Column(Integer, nullable=True, index=True)        # SupportChat while one is open
    direction = Column(String(3), nullable=False)               # in | out
    source = Column(String(40), nullable=False, default="")     # user | menu | faq:<key> | ai | fallback | ...
    text = Column(Text, nullable=True)
    input_tokens = Column(Integer, nullable=True)
    output_tokens = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class BotDm(Base):
    """DM outbox for the official bot (dm_outbox.py). The API process has no gateway,
    so it queues a DM here and the bot sends it. `dedupe_key` is unique: each message
    goes to a person once at most."""

    __tablename__ = "bot_dms"

    id = Column(Integer, primary_key=True, autoincrement=True)
    discord_user_id = Column(BigInteger, nullable=False, index=True)
    kind = Column(String(32), nullable=False)
    dedupe_key = Column(String(80), nullable=False, unique=True)
    status = Column(String(12), nullable=False, default="pending", index=True)  # pending|sending|sent|skipped|failed
    attempts = Column(Integer, nullable=False, default=0)
    next_try_at = Column(DateTime, default=datetime.utcnow)
    last_error = Column(String(200), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    sent_at = Column(DateTime, nullable=True)
