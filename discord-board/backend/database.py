"""SQLAlchemy engine/session for Guildizer. Self-contained — no Telegizer imports."""
import os
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker, scoped_session

import db_ping
from config import Config

# Normalize Railway's "postgres://" to the SQLAlchemy-friendly "postgresql://".
_url = Config.DATABASE_URL
if _url.startswith("postgres://"):
    _url = _url.replace("postgres://", "postgresql://", 1)

# Ensure the local sqlite instance folder exists for dev.
if _url.startswith("sqlite:///"):
    os.makedirs("instance", exist_ok=True)

# Postgres: db_ping tests only connections that sat idle, not every use (Supabase bills each reply).
_idle_ping = _url.startswith("postgresql") and db_ping.idle_seconds() > 0
engine = create_engine(_url, pool_pre_ping=not _idle_ping, future=True)
db_ping.install(engine)
SessionLocal = scoped_session(sessionmaker(bind=engine, autoflush=False, future=True))
Base = declarative_base()


def init_db() -> None:
    """Create tables. Import models so they register on Base before create_all."""
    import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    _self_heal_columns()
    _heal_indexes()
    _close_to_public_api()


def _close_to_public_api() -> None:
    """Row security on tables added after the move to Supabase, like the rest: its public API
    can't read them. This app connects as the owner and isn't affected. Never raises."""
    if engine.dialect.name != "postgresql":
        return
    for table in ("bot_shares", "bot_share_invites", "bot_share_blocks"):
        try:
            with engine.begin() as conn:
                # Only while still open: ALTER TABLE locks the table.
                if not conn.execute(text(f"SELECT relrowsecurity FROM pg_class WHERE oid = '{table}'::regclass")).scalar():
                    conn.execute(text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
        except Exception as exc:  # noqa: BLE001
            import logging
            logging.getLogger("guildizer.db").warning("row security on %s not set: %s", table, exc.__class__.__name__)


# Columns added to EXISTING tables after their first release. create_all only
# creates missing tables, so these are healed with additive ALTERs (the same
# self-heal pattern the settings layer uses for rows). Additive-only, idempotent.
_HEAL_COLUMNS = [
    # Report and raid review (report_review.py, raid_review.py)
    ("mod_reports", "details", "JSON"),
    ("mod_reports", "reward_xp", "INTEGER"),
    ("mod_reports", "penalty_xp", "INTEGER"),
    ("protection_events", "meta", "JSON"),
    ("guilds", "custom_bot_id", "INTEGER"),
    # Last-sync outcome (GS-xxx codes, see sync_errors.py)
    ("guilds", "sync_status", "VARCHAR(12)"),
    ("guilds", "sync_error_code", "VARCHAR(12)"),
    ("guilds", "sync_error_detail", "VARCHAR(300)"),
    # Owner alerts when the bot is removed or loses permissions (removal_alerts.py)
    ("guilds", "bot_removed_at", "TIMESTAMP"),
    ("guilds", "perm_alert_missing", "VARCHAR(300)"),
    ("guilds", "perm_alert_dm_at", "TIMESTAMP"),
    ("guilds", "ai_key_encrypted", "TEXT"),
    ("guilds", "ai_model", "VARCHAR(64)"),
    # Custom-bot lifecycle after Pro lapses
    ("custom_bots", "lapse_started_at", "TIMESTAMP"),
    ("custom_bots", "paused_at", "TIMESTAMP"),
    ("custom_bots", "pause_reason", "VARCHAR(40)"),
    # Admin parity: platform-admin private notes on a user
    ("users", "admin_notes", "TEXT"),
    # Unified Telegizer plan seen for this user (custom-bot entitlement)
    ("users", "unified_pro_until", "TIMESTAMP"),
    # Discord servers stay on the Telegizer account (account_link.py)
    ("users", "telegizer_user_id", "BIGINT"),
    ("users", "guilds_synced_at", "TIMESTAMP"),
    ("users", "guilds_tried_at", "TIMESTAMP"),
    ("users", "telegizer_link_epoch", "INTEGER"),
    ("users", "telegizer_linked_at", "TIMESTAMP"),
    # Direct team invites (bot DM Accept / Decline instead of a code)
    ("team_invites", "invitee_discord_id", "BIGINT"),
    ("team_invites", "invitee_name", "VARCHAR(120)"),
    ("team_invites", "declined_at", "TIMESTAMP"),
    # Phase 15 CRM columns on members
    ("members", "last_seen", "TIMESTAMP"),
    ("members", "wallet", "VARCHAR(120)"),
    ("members", "admin_notes", "TEXT"),
    # Voice XP (Discord-native phase 2)
    ("members", "voice_minutes", "INTEGER"),
    # Left / removed from the server (display-only badge)
    ("members", "removed_at", "TIMESTAMP"),
    ("members", "removed_reason", "VARCHAR(20)"),
    # Scheduler embed builder (Discord-native phase 4)
    ("scheduled_messages", "embed", "JSON"),
    # Polls: post-later scheduling (draft / scheduled support)
    ("polls", "scheduled_at", "TIMESTAMP"),
    # KB file ingestion: extracted text + embedded chunks for semantic /ask
    ("knowledge_documents", "file_type", "VARCHAR(10)"),
    ("knowledge_documents", "content_text", "TEXT"),
    ("knowledge_documents", "chunks", "JSON"),
    # KB external sources: the document that holds a source's active version
    ("knowledge_documents", "source_id", "INTEGER"),
    # Auto-responses can double as AI knowledge for /ask
    ("auto_responses", "use_as_ai_knowledge", "BOOLEAN"),
    # Typed proof fields (Telegizer parity): text / url / uid / wallet / screenshot / …
    ("campaign_custom_fields", "field_type", "VARCHAR(20)"),
    # Campaign parity with Telegizer's CampaignManager: platform, caps, pinning,
    # post lifecycle, per-task proof fields, review reasons and dup flagging.
    ("campaign_custom_fields", "task_id", "INTEGER"),
    ("campaign_custom_fields", "example", "VARCHAR(200)"),
    ("campaign_custom_fields", "key", "VARCHAR(64)"),
    ("campaigns", "platform", "VARCHAR(40)"),
    ("campaigns", "max_participants", "INTEGER"),
    ("campaigns", "pin_message", "BOOLEAN"),
    ("campaigns", "needs_unpost", "BOOLEAN"),
    ("campaigns", "posted_at", "TIMESTAMP"),
    ("campaigns", "posted_channel_id", "BIGINT"),
    ("campaign_tasks", "platform", "VARCHAR(40)"),
    ("campaign_tasks", "reward_label", "VARCHAR(200)"),
    ("campaign_tasks", "settings", "JSON"),
    ("campaign_submissions", "file_url", "VARCHAR(500)"),
    ("campaign_submissions", "reviewer_name", "VARCHAR(120)"),
    ("campaign_submissions", "review_reason", "VARCHAR(500)"),
    ("campaign_submissions", "flagged", "BOOLEAN"),
    ("campaign_submissions", "flag_reason", "VARCHAR(255)"),
    ("campaign_submissions", "notify_status", "VARCHAR(16)"),
    ("campaign_submissions", "notify_error", "VARCHAR(255)"),
    # First-message verification: member passed the captcha once
    ("members", "verified", "BOOLEAN"),
    # Discord avatar hash, refreshed when the member earns message XP (members list / leaderboard)
    ("members", "avatar_hash", "VARCHAR(64)"),
    # Notification preferences (sound / web push opt-in / per-category mute)
    ("users", "notification_prefs", "JSON"),
    ("users", "session_epoch", "INTEGER"),
    ("campaign_submissions", "role_granted_at", "TIMESTAMP"),
    ("campaign_submissions", "role_note", "VARCHAR(60)"),
    ("scheduled_messages", "last_error", "VARCHAR(120)"),
    # Per-user UI prefs: open/closed state of collapsible settings cards
    ("users", "ui_preferences", "JSON"),
    # Account-level bring-your-own twitterapi.io key (X raid auto-verify), encrypted
    ("users", "twitter_api_key_encrypted", "TEXT"),
    # Notification & announcement system: multi-channel broadcast + delivery stats.
    ("admin_announcements", "channels", "VARCHAR(120)"),
    ("admin_announcements", "audience", "VARCHAR(50)"),
    ("admin_announcements", "delivered_count", "INTEGER"),
    ("admin_announcements", "failed_count", "INTEGER"),
    ("admin_announcements", "reach_count", "INTEGER"),
    ("admin_announcements", "sent_at", "TIMESTAMP"),
    # Retry cap (retry_policy.py): failed tries of a scheduled tempban unban.
    ("scheduled_mod_actions", "attempts", "INTEGER DEFAULT 0"),
]


# Partial unique indexes that make "one pending item per member" a DATABASE guarantee
# (not just a check-then-insert). Each entry: (name, dedupe SQL run first, CREATE INDEX).
# Idempotent; existing duplicate pending rows are closed out (never deleted) so the index can build.
_HEAL_INDEXES = [
    ("uq_role_app_pending",
     "UPDATE role_applications SET status='rejected', review_note='duplicate of an earlier pending application' "
     "WHERE status='pending' AND id NOT IN (SELECT MIN(id) FROM role_applications WHERE status='pending' "
     "GROUP BY guild_id, user_id, role_id)",
     "CREATE UNIQUE INDEX IF NOT EXISTS uq_role_app_pending ON role_applications (guild_id, user_id, role_id) "
     "WHERE status = 'pending'"),
    ("uq_mod_approval_open",
     "UPDATE mod_approvals SET status='rejected' WHERE kind <> 'rank' AND status IN ('pending','reviewing') "
     "AND id NOT IN (SELECT MIN(id) FROM mod_approvals WHERE kind <> 'rank' AND status IN ('pending','reviewing') "
     "GROUP BY guild_id, user_id, kind)",
     "CREATE UNIQUE INDEX IF NOT EXISTS uq_mod_approval_open ON mod_approvals (guild_id, user_id, kind) "
     "WHERE kind <> 'rank' AND status IN ('pending','reviewing')"),
    ("uq_mod_approval_rank",
     "DELETE FROM mod_approvals WHERE kind = 'rank' AND id NOT IN (SELECT MIN(id) FROM mod_approvals "
     "WHERE kind = 'rank' GROUP BY guild_id, user_id, role_id)",
     "CREATE UNIQUE INDEX IF NOT EXISTS uq_mod_approval_rank ON mod_approvals (guild_id, user_id, role_id) "
     "WHERE kind = 'rank'"),
    # Lookup of the Discord user linked to a Telegizer account (every website request).
    ("ix_users_telegizer_user_id",
     "SELECT 1",
     "CREATE INDEX IF NOT EXISTS ix_users_telegizer_user_id ON users (telegizer_user_id)"),
]


def _heal_indexes() -> None:
    insp = inspect(engine)
    for name, dedupe, create in _HEAL_INDEXES:
        table = create.split(" ON ")[1].split(" ")[0]
        if not insp.has_table(table):
            continue
        try:
            with engine.begin() as conn:
                conn.execute(text(dedupe))
                conn.execute(text(create))
        except Exception:  # noqa: BLE001 - never block startup on an index; the code path also handles races
            import logging
            logging.getLogger("guildizer.db").exception("could not create index %s", name)


def _self_heal_columns() -> None:
    insp = inspect(engine)
    for table, column, ddl_type in _HEAL_COLUMNS:
        if not insp.has_table(table):
            continue
        existing = {c["name"] for c in insp.get_columns(table)}
        if column not in existing:
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type}"))
