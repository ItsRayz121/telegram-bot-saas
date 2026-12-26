import os

# Importing backend.app runs its module body, which calls create_app() — and that
# starts the Telegram bots and the scheduler thread. A migration container has no
# business polling Telegram, so opt out before the import happens.
os.environ.setdefault("DISABLE_BACKGROUND_THREADS", "1")
# Same 10s as below: the pre-deploy can wait longer for a busy table than the web start.
os.environ.setdefault("STARTUP_LOCK_TIMEOUT_MS", "10000")
# The pre-deploy runs while the live app still holds its connections, and Supabase's
# Session pooler caps the project at 15 clients. Migrations run one statement at a
# time, so 1 + 2 overflow is plenty. That leaves room for the live and new instance.
os.environ.setdefault("DB_POOL_SIZE", "1")
os.environ.setdefault("DB_MAX_OVERFLOW", "2")

from sqlalchemy import event  # noqa: E402
from sqlalchemy.engine import Engine  # noqa: E402


@event.listens_for(Engine, "connect")
def _migration_lock_timeout(dbapi_conn, _record):
    """Importing backend.app runs create_all() plus dozens of startup DDL migrations on
    their own connections. Without a lock timeout, one ALTER queued behind a live-app
    transaction hangs the pre-deploy forever. Registered before the import so it covers
    every connection in this (migration-only) process; statements are idempotent and
    retried on the next deploy."""
    try:
        if "psycopg" in type(dbapi_conn).__module__:
            cur = dbapi_conn.cursor()
            cur.execute("SET lock_timeout = '10s'")
            cur.close()
            try:
                dbapi_conn.commit()
            except Exception:
                pass
    except Exception:
        pass


from .app import create_app  # noqa: E402
from .models import db  # noqa: E402


def _run_alter(engine, sql, description):
    """Run a single DDL statement in its own transaction so one failure cannot
    abort subsequent migrations."""
    try:
        with engine.begin() as conn:
            # Never hang a deploy waiting on a lock held by the live app's connections:
            # give up after 10s (the statement is idempotent and retried next deploy).
            if engine.dialect.name == "postgresql":
                conn.execute(db.text("SET LOCAL lock_timeout = '10s'"))
            conn.execute(db.text(sql))
        print(f"  ✓ {description}")
    except Exception as e:
        msg = str(e).lower()
        if "already exists" in msg or "duplicate column" in msg:
            print(f"  – {description} (already exists, skipped)")
        else:
            print(f"  ✗ {description}: {e}")


def _migrate_proof_landing_keys():
    """One-shot: the landing counters now follow the admin's Public/Private switches.

    If an admin already saved a custom public list, the three metrics that back the
    counters that were always visible would default to hidden, silently removing them.
    Add them once, using scheduled_job_runs as the run-once marker. Admins can hide
    them again afterwards and this will not re-add them.
    """
    import json
    marker = "migrate_proof_landing_keys_v2"
    try:
        with db.engine.begin() as conn:
            won = conn.execute(db.text(
                "INSERT INTO scheduled_job_runs (job_name, last_run_at) VALUES (:n, NOW()) "
                "ON CONFLICT (job_name) DO NOTHING RETURNING job_name"), {"n": marker}).first()
            if won is None:
                print("  – proof landing keys (already migrated)")
                return
            row = conn.execute(db.text(
                "SELECT value_json FROM platform_settings WHERE key = 'proof_public_metrics'")).first()
            if row is None:
                print("  – proof landing keys (no saved list; defaults already include them)")
                return
            keys = json.loads(row[0]) if row[0] else []
            merged = list(keys) + [k for k in ("official_groups", "new_members_week", "custom_bots_created", "groups_ever")
                                   if k not in keys]
            conn.execute(db.text(
                "UPDATE platform_settings SET value_json = :v WHERE key = 'proof_public_metrics'"),
                {"v": json.dumps(merged)})
            print(f"  ✓ proof landing keys added to saved public list ({len(merged) - len(keys)} new)")
    except Exception as e:
        print(f"  ✗ proof landing keys migration: {e}")


def init_db():
    app = create_app()
    with app.app_context():
        db.create_all()
        print("Database tables created (new tables only).")

        print("Applying schema additions…")
        _run_alter(
            db.engine,
            "CREATE TABLE IF NOT EXISTS scheduled_job_runs ("
            "  job_name    VARCHAR(120) PRIMARY KEY,"
            "  last_run_at TIMESTAMP NOT NULL"
            ")",
            "scheduled_job_runs (in-process scheduler run ledger)",
        )
        for col, ddl in (("invitee_telegram_id", "VARCHAR(64)"), ("invitee_name", "VARCHAR(255)"),
                         ("declined_at", "TIMESTAMP")):
            _run_alter(db.engine,
                       f"ALTER TABLE telegram_group_invites ADD COLUMN IF NOT EXISTS {col} {ddl}",
                       f"telegram_group_invites.{col}")
        _run_alter(db.engine,
                   "CREATE INDEX IF NOT EXISTS ix_telegram_group_invites_invitee_telegram_id "
                   "ON telegram_group_invites(invitee_telegram_id)",
                   "telegram_group_invites invitee index")
        # One unanswered direct invitation per person per group. Older duplicates (and expired
        # never-answered rows that sit next to a newer invite) are removed first so the index can be built.
        _run_alter(
            db.engine,
            "DELETE FROM telegram_group_invites a USING telegram_group_invites b "
            "WHERE a.invitee_telegram_id IS NOT NULL AND a.used_at IS NULL AND a.declined_at IS NULL "
            "AND b.used_at IS NULL AND b.declined_at IS NULL "
            "AND a.telegram_group_id = b.telegram_group_id AND a.invitee_telegram_id = b.invitee_telegram_id "
            "AND a.id < b.id",
            "telegram_group_invites duplicate pending cleanup",
        )
        _run_alter(
            db.engine,
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_tg_group_invite_one_pending "
            "ON telegram_group_invites(telegram_group_id, invitee_telegram_id) "
            "WHERE invitee_telegram_id IS NOT NULL AND used_at IS NULL AND declined_at IS NULL",
            "telegram_group_invites one-pending-per-person index",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE bots ADD COLUMN IF NOT EXISTS webhook_secret VARCHAR(64)",
            "bots.webhook_secret",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS onboarding_tour_completed BOOLEAN NOT NULL DEFAULT FALSE",
            "users.onboarding_tour_completed",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE payment_history ADD COLUMN IF NOT EXISTS billing_period VARCHAR(10) DEFAULT 'monthly'",
            "payment_history.billing_period",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE telegram_groups ADD COLUMN IF NOT EXISTS member_count INTEGER NOT NULL DEFAULT 0",
            "telegram_groups.member_count",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE telegram_groups ADD COLUMN IF NOT EXISTS description TEXT",
            "telegram_groups.description",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE telegram_groups ADD COLUMN IF NOT EXISTS member_count_synced_at TIMESTAMP",
            "telegram_groups.member_count_synced_at",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS admin_notes TEXT",
            "users.admin_notes",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS notification_prefs JSON",
            "users.notification_prefs",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS ui_preferences JSON",
            "users.ui_preferences",
        )
        # "Continue with Google": the Google account ID, one account per Google identity.
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS google_sub VARCHAR(64)",
            "users.google_sub",
        )
        _run_alter(
            db.engine,
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_google_sub ON users (google_sub)",
            "ix_users_google_sub",
        )
        # "Continue with Discord": the Discord user ID behind a Discord-made account.
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS discord_user_id VARCHAR(32)",
            "users.discord_user_id",
        )
        _run_alter(
            db.engine,
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_discord_user_id ON users (discord_user_id)",
            "ix_users_discord_user_id",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS sessions_valid_after TIMESTAMP",
            "users.sessions_valid_after",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE user_api_keys ADD COLUMN IF NOT EXISTS scope VARCHAR(20) NOT NULL DEFAULT 'group'",
            "user_api_keys.scope",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS workspace_ai_tokens_today INTEGER NOT NULL DEFAULT 0",
            "users.workspace_ai_tokens_today",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS workspace_ai_tokens_reset_at TIMESTAMP",
            "users.workspace_ai_tokens_reset_at",
        )
        # DigestLog table is created by db.create_all() above; add any missing columns here
        _run_alter(
            db.engine,
            "ALTER TABLE digest_logs ADD COLUMN IF NOT EXISTS tokens_used INTEGER",
            "digest_logs.tokens_used",
        )
        # pending_invoices is created by db.create_all(); add any future columns here
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_pending_invoices_user_id ON pending_invoices (user_id)",
            "pending_invoices.user_id index",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE webhook_integrations ADD COLUMN IF NOT EXISTS signing_secret VARCHAR(64)",
            "webhook_integrations.signing_secret",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE password_reset_tokens ADD COLUMN IF NOT EXISTS token_hash VARCHAR(64)",
            "password_reset_tokens.token_hash",
        )
        _run_alter(
            db.engine,
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_prt_token_hash ON password_reset_tokens (token_hash)",
            "password_reset_tokens.token_hash index",
        )
        # FK indexes for hot-path query columns (P1-08)
        for table, col in [
            ("bots", "user_id"),
            ("members", "group_id"),
            ("audit_logs", "group_id"),
            ("scheduled_messages", "group_id"),
            ("raids", "group_id"),
            ("knowledge_documents", "group_id"),
            ("webhook_integrations", "group_id"),
            ("user_api_keys", "group_id"),
            ("reported_messages", "group_id"),
            ("polls", "group_id"),
        ]:
            _run_alter(
                db.engine,
                f"CREATE INDEX IF NOT EXISTS ix_{table}_{col} ON {table} ({col})",
                f"{table}.{col} index",
            )
        # admin_audit_logs is created by db.create_all(); add any future columns here
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_admin_audit_logs_admin_id ON admin_audit_logs (admin_id)",
            "admin_audit_logs.admin_id index",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS timezone VARCHAR(64) NOT NULL DEFAULT 'UTC'",
            "users.timezone",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE directory_listings ADD COLUMN IF NOT EXISTS moderation_status VARCHAR(16) NOT NULL DEFAULT 'approved'",
            "directory_listings.moderation_status (existing rows → approved)",
        )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_directory_listings_moderation_status ON directory_listings (moderation_status)",
            "directory_listings.moderation_status index",
        )

        # ── Phase 5: pgvector embedding columns (TEXT fallback — no pgvector ext required) ──
        _run_alter(
            db.engine,
            "ALTER TABLE notes ADD COLUMN IF NOT EXISTS embedding TEXT",
            "notes.embedding",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE knowledge_documents ADD COLUMN IF NOT EXISTS embedding TEXT",
            "knowledge_documents.embedding",
        )
        # ── Controlled knowledge-source sync: columns on the existing table.
        # Every column is nullable or defaulted, so existing sources stay Manual,
        # enabled, and untouched. (The new tables are created by db.create_all.)
        for _col, _ddl in (
            ("enabled", "BOOLEAN NOT NULL DEFAULT TRUE"),
            ("sync_schedule", "VARCHAR(20) NOT NULL DEFAULT 'manual'"),
            ("next_sync_at", "TIMESTAMP"),
            ("last_success_at", "TIMESTAMP"),
            ("published_at", "TIMESTAMP"),
            ("sync_state", "JSON"),
            ("active_version_id", "INTEGER"),
            ("consecutive_failures", "INTEGER NOT NULL DEFAULT 0"),
            ("schedule_paused_reason", "VARCHAR(200)"),
        ):
            _run_alter(
                db.engine,
                f"ALTER TABLE knowledge_sources ADD COLUMN IF NOT EXISTS {_col} {_ddl}",
                f"knowledge_sources.{_col}",
            )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_knowledge_sources_next_sync_at ON knowledge_sources (next_sync_at)",
            "knowledge_sources.next_sync_at index",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE workspace_knowledge_documents ADD COLUMN IF NOT EXISTS embedding TEXT",
            "workspace_knowledge_documents.embedding",
        )

        # ── Phase 6.3: BotDMMessage extra columns ────────────────────────────
        _run_alter(
            db.engine,
            "ALTER TABLE bot_dm_messages ADD COLUMN IF NOT EXISTS session_id VARCHAR(64)",
            "bot_dm_messages.session_id",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE bot_dm_messages ADD COLUMN IF NOT EXISTS feedback VARCHAR(16)",
            "bot_dm_messages.feedback",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE bot_dm_messages ADD COLUMN IF NOT EXISTS intent_confidence FLOAT",
            "bot_dm_messages.intent_confidence",
        )

        # ── Phase 3: GroupDailySignal table (db.create_all handles new table; ──
        # ── add any extra columns here if the table already existed) ──────────
        _run_alter(
            db.engine,
            "ALTER TABLE group_daily_signals ADD COLUMN IF NOT EXISTS ai_summary TEXT",
            "group_daily_signals.ai_summary",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE group_daily_signals ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP",
            "group_daily_signals.updated_at",
        )

        # ── AI usage ledger (Phase 5 admin overhaul) ──────────────────────────
        # The ai_token_usage table + its indexes are created by db.create_all()
        # above (model: AITokenUsage). No ALTER needed — new table. Noted here so
        # the migration intent is documented alongside the other analytics tables.

        # ── Bot Health Center: error classification columns (Part 6) ──────────
        # bot_health_events / ai_activity tables are created by db.create_all();
        # these ALTERs add the new columns when the table already existed.
        _run_alter(
            db.engine,
            "ALTER TABLE bot_health_events ADD COLUMN IF NOT EXISTS severity VARCHAR(10)",
            "bot_health_events.severity",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE bot_health_events ADD COLUMN IF NOT EXISTS error_class VARCHAR(40)",
            "bot_health_events.error_class",
        )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_bot_health_events_severity ON bot_health_events (severity)",
            "bot_health_events.severity index",
        )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_ai_activity_group_created ON ai_activity (scope, group_ref, created_at)",
            "ai_activity composite index",
        )

        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS custom_bot_trial_ends_at TIMESTAMP",
            "users.custom_bot_trial_ends_at",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS custom_bot_reminded_at TIMESTAMP",
            "users.custom_bot_reminded_at",
        )
        _run_alter(
            db.engine,
            "CREATE TABLE IF NOT EXISTS platform_daily_stats ("
            "  day DATE PRIMARY KEY,"
            "  managed_members INTEGER NOT NULL DEFAULT 0,"
            "  verified_members INTEGER NOT NULL DEFAULT 0,"
            "  groups_total INTEGER NOT NULL DEFAULT 0,"
            "  groups_official INTEGER NOT NULL DEFAULT 0,"
            "  groups_custom INTEGER NOT NULL DEFAULT 0,"
            "  users_total INTEGER NOT NULL DEFAULT 0,"
            "  users_free INTEGER NOT NULL DEFAULT 0,"
            "  users_trial INTEGER NOT NULL DEFAULT 0,"
            "  users_paid INTEGER NOT NULL DEFAULT 0,"
            "  custom_bots_total INTEGER NOT NULL DEFAULT 0,"
            "  custom_bots_active INTEGER NOT NULL DEFAULT 0"
            ")",
            "platform_daily_stats (daily snapshot for admin charts)",
        )

        # Admin growth analytics range-scan created_at (see /api/admin/growth).
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_users_created_at ON users (created_at)",
            "users.created_at index",
        )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_telegram_groups_created_at ON telegram_groups (created_at)",
            "telegram_groups.created_at index",
        )

        # ── UserAssistantProfile table (new — db.create_all handles creation) ─
        # ── Index for fast per-user lookup ────────────────────────────────────
        _run_alter(
            db.engine,
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_user_assistant_profiles_user_id ON user_assistant_profiles (user_id)",
            "user_assistant_profiles.user_id index",
        )

        # ── pending_verifications: add forum topic + auto-delete columns ────────
        _run_alter(
            db.engine,
            "ALTER TABLE pending_verifications ADD COLUMN IF NOT EXISTS message_thread_id INTEGER",
            "pending_verifications.message_thread_id",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE pending_verifications ADD COLUMN IF NOT EXISTS auto_delete_on_timeout BOOLEAN DEFAULT TRUE",
            "pending_verifications.auto_delete_on_timeout",
        )

        # ── 1-A-01: Subscription lifecycle fields ────────────────────────────────
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS subscription_expires_at TIMESTAMPTZ",
            "users.subscription_expires_at",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS subscription_grace_until TIMESTAMPTZ",
            "users.subscription_grace_until",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS subscription_interval VARCHAR(20)",
            "users.subscription_interval",
        )
        # ── 1-D-05: ToS acceptance tracking ──────────────────────────────────────
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS tos_version_accepted VARCHAR(20)",
            "users.tos_version_accepted",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS tos_accepted_at TIMESTAMP",
            "users.tos_accepted_at",
        )

        # ── 1-C-01: PendingUnban table (db.create_all handles creation) ─────────
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_pending_unbans_unban_at ON pending_unbans (unban_at) WHERE success = FALSE",
            "pending_unbans.unban_at index",
        )

        # ── 1-B-01: TelegramGroupLinkCode — dashboard-generated flow columns ────
        _run_alter(
            db.engine,
            "ALTER TABLE telegram_group_link_codes ADD COLUMN IF NOT EXISTS user_id INTEGER REFERENCES users(id)",
            "telegram_group_link_codes.user_id",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE telegram_group_link_codes ADD COLUMN IF NOT EXISTS bot_id INTEGER REFERENCES bots(id)",
            "telegram_group_link_codes.bot_id",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE telegram_group_link_codes ALTER COLUMN telegram_group_id DROP NOT NULL",
            "telegram_group_link_codes.telegram_group_id nullable",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE telegram_group_link_codes ALTER COLUMN created_by_telegram_user_id DROP NOT NULL",
            "telegram_group_link_codes.created_by_telegram_user_id nullable",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE telegram_group_link_codes ADD COLUMN IF NOT EXISTS used BOOLEAN NOT NULL DEFAULT FALSE",
            "telegram_group_link_codes.used",
        )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_tglc_user_id ON telegram_group_link_codes (user_id)",
            "telegram_group_link_codes.user_id index",
        )

        # ── 1-A-02: SubscriptionRenewal table (db.create_all handles creation) ─
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_subscription_renewals_user_id ON subscription_renewals (user_id)",
            "subscription_renewals.user_id index",
        )

        # ── members.last_name ─────────────────────────────────────────────────────
        _run_alter(
            db.engine,
            "ALTER TABLE members ADD COLUMN IF NOT EXISTS last_name VARCHAR(255)",
            "members.last_name",
        )

        # ── 2-D-01: 14-day Pro trial columns ─────────────────────────────────────
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS trial_ends_at TIMESTAMP",
            "users.trial_ends_at",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS trial_used BOOLEAN DEFAULT FALSE",
            "users.trial_used",
        )
        # ── 2-B-01: Onboarding completed steps ───────────────────────────────────
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS onboarding_completed_steps JSONB",
            "users.onboarding_completed_steps",
        )
        # ── 1-G-04: AI cost tracking columns ─────────────────────────────────────
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS ai_cost_usd_today NUMERIC(10,6) DEFAULT 0",
            "users.ai_cost_usd_today",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS ai_cost_reset_at TIMESTAMP",
            "users.ai_cost_reset_at",
        )

        # ── auto_replies as AI knowledge ──────────────────────────────────────────
        _run_alter(
            db.engine,
            "ALTER TABLE auto_responses ADD COLUMN IF NOT EXISTS use_as_ai_knowledge BOOLEAN NOT NULL DEFAULT FALSE",
            "auto_responses.use_as_ai_knowledge",
        )

        # ── Context separation: group_context column on telegram_groups ──────────
        # All existing rows (Group Management groups) default to 'group_management'.
        # Assistant Hub groups are stored in hub_connected_groups (separate table).
        _run_alter(
            db.engine,
            "ALTER TABLE telegram_groups ADD COLUMN IF NOT EXISTS group_context VARCHAR(20) NOT NULL DEFAULT 'group_management'",
            "telegram_groups.group_context (pillar separation — default group_management)",
        )
        # Ensure any rows with NULL context are backfilled (shouldn't happen given
        # server_default, but safe to run idempotently).
        _run_alter(
            db.engine,
            "UPDATE telegram_groups SET group_context = 'group_management' WHERE group_context IS NULL",
            "telegram_groups.group_context backfill NULL rows",
        )

        # ── Dual-side bot mirroring: cross-reference columns ─────────────────────
        _run_alter(
            db.engine,
            "ALTER TABLE custom_bots ADD COLUMN IF NOT EXISTS hub_bot_id VARCHAR(36) REFERENCES hub_bot_identities(id) ON DELETE SET NULL",
            "custom_bots.hub_bot_id (link to hub identity)",
        )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_custom_bots_hub_bot_id ON custom_bots (hub_bot_id)",
            "custom_bots.hub_bot_id index",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE hub_bot_identities ADD COLUMN IF NOT EXISTS custom_bot_id INTEGER",
            "hub_bot_identities.custom_bot_id (link to group-management bot)",
        )
        _run_alter(
            db.engine,
            "DO $$ BEGIN "
            "IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_hub_bot_custom_bot') THEN "
            "ALTER TABLE hub_bot_identities ADD CONSTRAINT fk_hub_bot_custom_bot "
            "FOREIGN KEY (custom_bot_id) REFERENCES custom_bots(id) ON DELETE SET NULL; "
            "END IF; END $$",
            "hub_bot_identities.custom_bot_id FK constraint",
        )

        _backfill_bot_mirror_links(app)

        # ── Forum topic cache table ───────────────────────────────────────────────
        # db.create_all() above handles the new table; add indexes idempotently.
        _run_alter(
            db.engine,
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_forum_topic_group_thread "
            "ON group_forum_topics (telegram_group_id, thread_id)",
            "group_forum_topics unique index",
        )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_group_forum_topics_group "
            "ON group_forum_topics (telegram_group_id)",
            "group_forum_topics.telegram_group_id index",
        )

        # ── groups.chat_type column ───────────────────────────────────────────────
        # Stores the Telegram chat type (group|supergroup|channel|private).
        # Existing rows default to 'group' which is safe — they were all created
        # from real group/supergroup events before this column existed.
        _run_alter(
            db.engine,
            "ALTER TABLE groups ADD COLUMN IF NOT EXISTS chat_type VARCHAR(20) NOT NULL DEFAULT 'group'",
            "groups.chat_type column",
        )

        # ── groups.chat_username column ──────────────────────────────────────────
        # NULL = not yet resolved (old records).
        # ""   = confirmed private (no @username).
        # Non-empty = public group with @username.
        _run_alter(
            db.engine,
            "ALTER TABLE groups ADD COLUMN IF NOT EXISTS chat_username VARCHAR(255)",
            "groups.chat_username column",
        )

        # ── Global escalation events table ────────────────────────────────────────
        # db.create_all() creates the table; add indexes idempotently.
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_escalation_events_group_id "
            "ON escalation_events (group_id)",
            "escalation_events.group_id index",
        )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_escalation_events_telegram_group_id "
            "ON escalation_events (telegram_group_id)",
            "escalation_events.telegram_group_id index",
        )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_escalation_events_status "
            "ON escalation_events (status)",
            "escalation_events.status index",
        )

        # ── GDPR: account soft-delete and suspension columns ─────────────────────
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMP",
            "users.deleted_at (soft-delete for GDPR)",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_suspended BOOLEAN NOT NULL DEFAULT FALSE",
            "users.is_suspended",
        )

        # ── AUP: Acceptable Use Policy acceptance tracking ────────────────────────
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS aup_accepted_at TIMESTAMP",
            "users.aup_accepted_at",
        )

        # ── KB isolation: enforce NOT NULL on workspace_knowledge_documents.user_id ─
        # Safe to run — all existing rows must have a user_id (FK required at insert).
        _run_alter(
            db.engine,
            "ALTER TABLE workspace_knowledge_documents ALTER COLUMN user_id SET NOT NULL",
            "workspace_knowledge_documents.user_id NOT NULL",
        )

        # ── Payment abuse tracking ────────────────────────────────────────────────
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS chargeback_count INTEGER NOT NULL DEFAULT 0",
            "users.chargeback_count",
        )

        # ── Phase 4: Auto-knowledge capture columns ───────────────────────────────
        _run_alter(
            db.engine,
            "ALTER TABLE hub_connected_groups ADD COLUMN IF NOT EXISTS is_knowledge_channel BOOLEAN NOT NULL DEFAULT FALSE",
            "hub_connected_groups.is_knowledge_channel",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE hub_knowledge_cards ADD COLUMN IF NOT EXISTS embedding TEXT",
            "hub_knowledge_cards.embedding",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE hub_knowledge_cards ADD COLUMN IF NOT EXISTS source VARCHAR(20) NOT NULL DEFAULT 'manual'",
            "hub_knowledge_cards.source",
        )

        # ── Phase 3: Community reply settings on hub_bot_settings ────────────────
        _run_alter(
            db.engine,
            "ALTER TABLE hub_bot_settings ADD COLUMN IF NOT EXISTS reply_sensitivity VARCHAR(10) DEFAULT 'medium'",
            "hub_bot_settings.reply_sensitivity",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE hub_bot_settings ADD COLUMN IF NOT EXISTS escalation_contact BIGINT",
            "hub_bot_settings.escalation_contact",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE hub_bot_settings ADD COLUMN IF NOT EXISTS tone VARCHAR(20) DEFAULT 'friendly'",
            "hub_bot_settings.tone",
        )

        # ── Member CRM fields (custom-bot group parity) ───────────────────────
        _run_alter(
            db.engine,
            "ALTER TABLE members ADD COLUMN IF NOT EXISTS crm_tags JSONB",
            "members.crm_tags",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE members ADD COLUMN IF NOT EXISTS crm_notes TEXT",
            "members.crm_notes",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE members ADD COLUMN IF NOT EXISTS engagement_score INTEGER",
            "members.engagement_score",
        )

        # ── official_warnings.message_text — store the offending message text ──
        _run_alter(
            db.engine,
            "ALTER TABLE official_warnings ADD COLUMN IF NOT EXISTS message_text TEXT",
            "official_warnings.message_text",
        )

        # ── P3-3: Google Calendar — token table (db.create_all handles creation) ─
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_google_calendar_tokens_user_id ON google_calendar_tokens (user_id)",
            "google_calendar_tokens.user_id index",
        )

        # ── P3-1: Semantic search — embedding column on hub_notes ────────────────
        _run_alter(
            db.engine,
            "ALTER TABLE hub_notes ADD COLUMN IF NOT EXISTS embedding TEXT",
            "hub_notes.embedding (semantic search)",
        )

        # ── P2-7: Meeting URL column on hub_meetings ──────────────────────────────
        _run_alter(
            db.engine,
            "ALTER TABLE hub_meetings ADD COLUMN IF NOT EXISTS meeting_url VARCHAR(500)",
            "hub_meetings.meeting_url",
        )

        # ── Promo codes (db.create_all handles table creation) ────────────────────
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_promo_codes_code ON promo_codes (code)",
            "promo_codes.code index",
        )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_promo_code_usages_promo_code_id ON promo_code_usages (promo_code_id)",
            "promo_code_usages.promo_code_id index",
        )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_promo_code_usages_user_id ON promo_code_usages (user_id)",
            "promo_code_usages.user_id index",
        )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_promo_code_usages_order_id ON promo_code_usages (order_id)",
            "promo_code_usages.order_id index",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE promo_code_usages ADD COLUMN IF NOT EXISTS confirmed BOOLEAN NOT NULL DEFAULT FALSE",
            "promo_code_usages.confirmed",
        )

        # ── L7: Mirror legacy AssistantBot rows into HubBotIdentity ──────────────
        # Registers each AssistantBot token under the new hub routing system so
        # custom bots benefit from hub handlers going forward.
        # AssistantBot rows are kept active for backward compatibility — the old
        # assistant_bot_handler path still fires first for existing rows.
        _migrate_assistant_bots_to_hub(app)

        # ── Telegram-first auth: make email/password optional ─────────────────────
        # Pre-flight check: abort if any user has BOTH email=NULL AND
        # telegram_user_id=NULL — that would violate the identity constraint.
        # (Should be zero rows on a clean DB.)
        _run_alter(
            db.engine,
            "DO $$ BEGIN "
            "  IF EXISTS (SELECT 1 FROM users WHERE email IS NULL AND telegram_user_id IS NULL) THEN "
            "    RAISE EXCEPTION 'Aborting: found users with neither email nor telegram_user_id. Fix these rows first.'; "
            "  END IF; "
            "END $$",
            "users: pre-flight identity check (email OR telegram_user_id required)",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE users ALTER COLUMN email DROP NOT NULL",
            "users.email nullable (Telegram-first auth)",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE users ALTER COLUMN password_hash DROP NOT NULL",
            "users.password_hash nullable (Telegram-first auth)",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE users ALTER COLUMN full_name DROP NOT NULL",
            "users.full_name nullable (Telegram-first auth)",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS auth_provider VARCHAR(20) NOT NULL DEFAULT 'email'",
            "users.auth_provider ('email' | 'telegram' | 'both')",
        )
        # Backfill auth_provider for any existing users with Telegram already linked
        _run_alter(
            db.engine,
            "UPDATE users SET auth_provider = 'both' "
            "WHERE telegram_user_id IS NOT NULL AND email IS NOT NULL AND auth_provider = 'email'",
            "users.auth_provider backfill → 'both' for existing linked accounts",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS email_link_pending VARCHAR(255)",
            "users.email_link_pending (Mini App OTP flow)",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS email_link_otp_hash VARCHAR(64)",
            "users.email_link_otp_hash",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS email_link_otp_expires TIMESTAMP",
            "users.email_link_otp_expires",
        )
        # Safety constraint: every row must have email OR telegram_user_id (not both NULL)
        _run_alter(
            db.engine,
            "ALTER TABLE users DROP CONSTRAINT IF EXISTS chk_one_identity",
            "users: drop old identity constraint if exists",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD CONSTRAINT chk_one_identity "
            "CHECK (email IS NOT NULL OR telegram_user_id IS NOT NULL)",
            "users: chk_one_identity constraint (email OR telegram_user_id required)",
        )

        # Telegram referral capture: ref code stashed at `/start ref_<code>` until
        # the Mini App auto-creates the user (telegram_bot_started.pending_referral_code).
        _run_alter(
            db.engine,
            "ALTER TABLE telegram_bot_started ADD COLUMN IF NOT EXISTS pending_referral_code VARCHAR(16)",
            "telegram_bot_started.pending_referral_code (Telegram referral attribution)",
        )

        # ── Engagement Campaigns engine (db.create_all handles table creation) ───
        # New tables: engagement_campaigns / engagement_custom_fields /
        # engagement_submissions. Indexes are created with the tables on a fresh
        # DB; these run idempotently in case a table already existed.
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_engagement_campaigns_group_id "
            "ON engagement_campaigns (group_id)",
            "engagement_campaigns.group_id index",
        )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_engagement_campaigns_telegram_group_id "
            "ON engagement_campaigns (telegram_group_id)",
            "engagement_campaigns.telegram_group_id index",
        )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_engagement_campaigns_owner_user_id "
            "ON engagement_campaigns (owner_user_id)",
            "engagement_campaigns.owner_user_id index",
        )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_engagement_campaigns_status "
            "ON engagement_campaigns (status)",
            "engagement_campaigns.status index",
        )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_engagement_custom_fields_campaign_id "
            "ON engagement_custom_fields (campaign_id)",
            "engagement_custom_fields.campaign_id index",
        )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_engagement_submissions_campaign_user "
            "ON engagement_submissions (campaign_id, telegram_user_id)",
            "engagement_submissions (campaign_id, telegram_user_id) index",
        )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_engagement_submissions_campaign_status "
            "ON engagement_submissions (campaign_id, status)",
            "engagement_submissions (campaign_id, status) index",
        )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_engagement_submissions_file_hash "
            "ON engagement_submissions (file_hash)",
            "engagement_submissions.file_hash index",
        )
        # Phase 6: anti-fraud flag columns
        _run_alter(
            db.engine,
            "ALTER TABLE engagement_submissions ADD COLUMN IF NOT EXISTS flagged BOOLEAN NOT NULL DEFAULT FALSE",
            "engagement_submissions.flagged",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE engagement_submissions ADD COLUMN IF NOT EXISTS flag_reason VARCHAR(255)",
            "engagement_submissions.flag_reason",
        )
        # Group-post delivery tracking + proof examples + review-notify result.
        _run_alter(
            db.engine,
            "ALTER TABLE engagement_campaigns ADD COLUMN IF NOT EXISTS post_status VARCHAR(16) NOT NULL DEFAULT 'none'",
            "engagement_campaigns.post_status",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE engagement_campaigns ADD COLUMN IF NOT EXISTS post_error TEXT",
            "engagement_campaigns.post_error",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE engagement_campaigns ADD COLUMN IF NOT EXISTS posted_at TIMESTAMP",
            "engagement_campaigns.posted_at",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE engagement_custom_fields ADD COLUMN IF NOT EXISTS example VARCHAR(255)",
            "engagement_custom_fields.example",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE engagement_submissions ADD COLUMN IF NOT EXISTS notify_status VARCHAR(16) NOT NULL DEFAULT 'none'",
            "engagement_submissions.notify_status",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE engagement_submissions ADD COLUMN IF NOT EXISTS notify_error VARCHAR(255)",
            "engagement_submissions.notify_error",
        )

        # ── V2: Multi-task campaigns (engagement_tasks created by create_all) ────
        # A proof field now belongs to EITHER a campaign or a task, so campaign_id
        # must be nullable; submissions/fields gain task_id.
        _run_alter(
            db.engine,
            "ALTER TABLE engagement_custom_fields ALTER COLUMN campaign_id DROP NOT NULL",
            "engagement_custom_fields.campaign_id nullable (multi-task)",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE engagement_custom_fields ADD COLUMN IF NOT EXISTS task_id INTEGER "
            "REFERENCES engagement_tasks(id) ON DELETE CASCADE",
            "engagement_custom_fields.task_id",
        )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_engagement_custom_fields_task_id "
            "ON engagement_custom_fields (task_id)",
            "engagement_custom_fields.task_id index",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE engagement_submissions ADD COLUMN IF NOT EXISTS task_id INTEGER "
            "REFERENCES engagement_tasks(id) ON DELETE CASCADE",
            "engagement_submissions.task_id",
        )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_engagement_submissions_task_id "
            "ON engagement_submissions (task_id)",
            "engagement_submissions.task_id index",
        )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_engagement_submissions_campaign_task_user "
            "ON engagement_submissions (campaign_id, task_id, telegram_user_id)",
            "engagement_submissions (campaign_id, task_id, telegram_user_id) index",
        )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_engagement_tasks_campaign_id "
            "ON engagement_tasks (campaign_id)",
            "engagement_tasks.campaign_id index",
        )

        # ── Automation Consolidation: forwarding many→many + topics (Phase 0) ──
        # forward_sources / forward_destinations tables are created by
        # db.create_all() above; here we add the new legacy columns and backfill
        # one source/destination child row per existing rule.
        _run_alter(
            db.engine,
            "ALTER TABLE forward_rules ADD COLUMN IF NOT EXISTS source_topic_id INTEGER",
            "forward_rules.source_topic_id",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE forward_logs ADD COLUMN IF NOT EXISTS destination_topic_id INTEGER",
            "forward_logs.destination_topic_id",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE forward_destinations ADD COLUMN IF NOT EXISTS fail_count INTEGER NOT NULL DEFAULT 0",
            "forward_destinations.fail_count",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE forward_logs ADD COLUMN IF NOT EXISTS bot_id INTEGER",
            "forward_logs.bot_id",
        )
        _run_alter(
            db.engine,
            """
            INSERT INTO forward_sources (rule_id, source_chat_id, source_topic_id, created_at)
            SELECT id, source_group_id, source_topic_id, created_at FROM forward_rules fr
            WHERE NOT EXISTS (
                SELECT 1 FROM forward_sources fs WHERE fs.rule_id = fr.id
            )
            """,
            "forward_sources backfill",
        )
        _run_alter(
            db.engine,
            """
            INSERT INTO forward_destinations
                (rule_id, destination_id, topic_id, is_paused, forward_count, created_at)
            SELECT id, destination_id, NULL, FALSE, forward_count, created_at FROM forward_rules fr
            WHERE NOT EXISTS (
                SELECT 1 FROM forward_destinations fd WHERE fd.rule_id = fr.id
            )
            """,
            "forward_destinations backfill",
        )

        # ── Admin RBAC (Phase 1 admin-panel overhaul) ──
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS admin_role VARCHAR(20)",
            "users.admin_role",
        )
        for col, ddl in (
            ("severity", "VARCHAR(10)"),
            ("target_type", "VARCHAR(40)"),
            ("target_id", "VARCHAR(64)"),
            ("old_value", "TEXT"),
            ("new_value", "TEXT"),
            # Phase 8 — critical-action resolution tracking.
            ("resolved_at", "TIMESTAMP"),
            ("resolved_by", "INTEGER"),
        ):
            _run_alter(
                db.engine,
                f"ALTER TABLE admin_audit_logs ADD COLUMN IF NOT EXISTS {col} {ddl}",
                f"admin_audit_logs.{col}",
            )
        _run_alter(
            db.engine,
            "CREATE INDEX IF NOT EXISTS ix_admin_audit_sev_resolved ON admin_audit_logs (severity, resolved_at)",
            "admin_audit_logs (severity, resolved_at) index",
        )

        # Google Calendar auto-sync toggle for Echo meetings.
        _run_alter(
            db.engine,
            "ALTER TABLE google_calendar_tokens ADD COLUMN IF NOT EXISTS auto_sync_meetings BOOLEAN NOT NULL DEFAULT FALSE",
            "google_calendar_tokens.auto_sync_meetings",
        )
        # Tracks whether an Echo meeting has been pushed to Google Calendar.
        # hub_meetings predates this column, so create_all() never adds it — the
        # auto-sync job filters on it and would otherwise crash on every tick.
        _run_alter(
            db.engine,
            "ALTER TABLE hub_meetings ADD COLUMN IF NOT EXISTS calendar_pushed BOOLEAN NOT NULL DEFAULT FALSE",
            "hub_meetings.calendar_pushed",
        )
        # Last Google Calendar sync error per token, so the Meetings tab can show
        # why auto-sync stalled (e.g. expired grant) and prompt a reconnect.
        _run_alter(
            db.engine,
            "ALTER TABLE google_calendar_tokens ADD COLUMN IF NOT EXISTS last_sync_error TEXT",
            "google_calendar_tokens.last_sync_error",
        )
        # Two-way calendar sync: store the Google event id so edits/deletes in Echo
        # propagate to the event; tag origin so reverse-synced events don't loop.
        _run_alter(
            db.engine,
            "ALTER TABLE hub_meetings ADD COLUMN IF NOT EXISTS calendar_event_id VARCHAR(255)",
            "hub_meetings.calendar_event_id",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE hub_meetings ADD COLUMN IF NOT EXISTS source VARCHAR(20) NOT NULL DEFAULT 'extracted'",
            "hub_meetings.source",
        )
        # Reverse calendar sync (Google Calendar -> Echo): toggle + window marker.
        _run_alter(
            db.engine,
            "ALTER TABLE google_calendar_tokens ADD COLUMN IF NOT EXISTS pull_events BOOLEAN NOT NULL DEFAULT FALSE",
            "google_calendar_tokens.pull_events",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE google_calendar_tokens ADD COLUMN IF NOT EXISTS last_pull_at TIMESTAMP",
            "google_calendar_tokens.last_pull_at",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE google_calendar_tokens ADD COLUMN IF NOT EXISTS pull_scope VARCHAR(20) NOT NULL DEFAULT 'all'",
            "google_calendar_tokens.pull_scope",
        )
        # Links meeting reminders to their HubMeeting so edits/deletes rebuild the ladder.
        _run_alter(
            db.engine,
            "ALTER TABLE hub_reminders ADD COLUMN IF NOT EXISTS meeting_id VARCHAR(36)",
            "hub_reminders.meeting_id",
        )
        # Backfill: link legacy (pre-link) meeting-reminder rows to their meeting so
        # dismissing/editing those meetings cleans up the ladder too. Safe + idempotent:
        # only touches unlinked, meeting-shaped reminders ("(starts ...)") in a batch
        # that has exactly ONE meeting (so the mapping is unambiguous); leaves
        # follow-up/manual reminders and ambiguous multi-meeting batches alone.
        _run_alter(
            db.engine,
            """
            UPDATE hub_reminders r
            SET meeting_id = m.id
            FROM hub_meetings m
            WHERE r.source_batch_id = m.source_batch_id
              AND r.meeting_id IS NULL
              AND r.content LIKE '%(starts %'
              AND r.source_batch_id IN (
                  SELECT source_batch_id FROM hub_meetings
                  WHERE source_batch_id IS NOT NULL
                  GROUP BY source_batch_id HAVING COUNT(*) = 1
              )
            """,
            "backfill hub_reminders.meeting_id (legacy meeting reminders)",
        )

        # ── Notification & announcement system ────────────────────────────────────
        # users.bot_blocked: persistent flag set when a proactive bot DM is rejected
        # with 403 (user blocked the bot). Cleared when they re-/start the bot.
        _run_alter(
            db.engine,
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS bot_blocked BOOLEAN NOT NULL DEFAULT FALSE",
            "users.bot_blocked",
        )
        # admin_announcements: multi-channel + delivery-stats + retire-able banner.
        _run_alter(
            db.engine,
            "ALTER TABLE admin_announcements ADD COLUMN IF NOT EXISTS channels VARCHAR(120)",
            "admin_announcements.channels",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE admin_announcements ADD COLUMN IF NOT EXISTS failed_count INTEGER NOT NULL DEFAULT 0",
            "admin_announcements.failed_count",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE admin_announcements ADD COLUMN IF NOT EXISTS reach_count INTEGER NOT NULL DEFAULT 0",
            "admin_announcements.reach_count",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE admin_announcements ADD COLUMN IF NOT EXISTS active BOOLEAN NOT NULL DEFAULT TRUE",
            "admin_announcements.active",
        )

        # ── Live-chat support: per-episode product tag ───────────────────────────
        # The support_* tables may have been created (db.create_all) BEFORE the
        # product columns were added to the models. create_all never adds columns
        # to existing tables, so on those deployments posting a message would 500
        # (INSERT/UPDATE referencing a missing column) — the widget then rolled the
        # optimistic bubble back, looking like the message "un-sent" itself.
        _run_alter(
            db.engine,
            "ALTER TABLE support_conversations ADD COLUMN IF NOT EXISTS last_product VARCHAR(20)",
            "support_conversations.last_product",
        )
        _run_alter(
            db.engine,
            "ALTER TABLE support_sessions ADD COLUMN IF NOT EXISTS product VARCHAR(20)",
            "support_sessions.product",
        )

        # ── Backfill: create UserTelegramAccount rows for legacy User.telegram_user_id ──
        # Must run AFTER all users-table ALTER statements (including auth_provider)
        # so SQLAlchemy's User model doesn't query columns that don't exist yet.
        _backfill_telegram_accounts(app)

        _migrate_proof_landing_keys()

        print("Migration complete.")

    # One-shot Telegram account backfill (see above).
    # One-shot TOTP secret encryption migration.
    # Run with: MIGRATE_ENCRYPT_TOTP=1 python -m backend.migrate
    import os as _os
    if _os.environ.get("MIGRATE_ENCRYPT_TOTP") == "1":
        _migrate_encrypt_totp(app)


def _migrate_encrypt_totp(app):
    """Re-encrypt any plaintext TOTP secrets in the database under the current key.

    Detects plaintext by attempting to decrypt — if decryption raises DecryptionError
    the stored value is treated as plaintext (legacy pre-encryption row) and encrypted.
    Already-encrypted rows are left untouched (idempotent).

    Enable with: MIGRATE_ENCRYPT_TOTP=1 python -m backend.migrate
    """
    from .models import db, User
    from .utils.encryption import encrypt_value, DecryptionError

    with app.app_context():
        users = User.query.filter(User._totp_secret_enc.isnot(None)).all()
        updated = 0
        for user in users:
            raw = user._totp_secret_enc
            # Try to decrypt — success means already encrypted, skip
            try:
                from .utils.encryption import decrypt_value
                decrypt_value(raw)
                continue
            except DecryptionError:
                pass
            # Value looks like plaintext — validate it's a base32 TOTP secret
            import re
            if re.match(r'^[A-Z2-7]{16,64}$', raw):
                user._totp_secret_enc = encrypt_value(raw)
                updated += 1
            else:
                print(f"  ⚠ User {user.id} has unrecognisable totp_secret — skipping")
        if updated:
            db.session.commit()
            print(f"  ✓ Encrypted {updated} plaintext TOTP secrets")
        else:
            print("  – No plaintext TOTP secrets found (already encrypted or none set)")


def _backfill_telegram_accounts(app):
    """Create UserTelegramAccount rows for any User that has telegram_user_id but no junction row.

    Idempotent — safe to run multiple times.
    """
    from .models import db, User, UserTelegramAccount
    with app.app_context():
        legacy_users = User.query.filter(User.telegram_user_id.isnot(None)).all()
        created = 0
        for user in legacy_users:
            exists = UserTelegramAccount.query.filter_by(
                user_id=user.id,
                telegram_user_id=user.telegram_user_id,
            ).first()
            if not exists:
                acct = UserTelegramAccount(
                    user_id=user.id,
                    telegram_user_id=user.telegram_user_id,
                    telegram_username=user.telegram_username,
                    telegram_first_name=getattr(user, "telegram_first_name", None),
                    is_primary=True,
                    linked_at=getattr(user, "telegram_connected_at", None),
                )
                db.session.add(acct)
                created += 1
        if created:
            db.session.commit()
            print(f"  ✓ Backfilled {created} UserTelegramAccount rows from legacy telegram_user_id")
        else:
            print("  – UserTelegramAccount backfill: all rows already present")


def _backfill_bot_mirror_links(app):
    """Link existing CustomBot ↔ HubBotIdentity records that predate the dual-side feature.

    Matches on (user_id, bot_username) — safe to run multiple times (skips already-linked rows).
    """
    from .models import db, CustomBot
    from .assistant.hub_models import HubBotIdentity
    with app.app_context():
        unlinked = CustomBot.query.filter(CustomBot.hub_bot_id.is_(None)).all()
        linked = 0
        for cb in unlinked:
            hub = HubBotIdentity.query.filter_by(
                user_id=cb.owner_user_id,
                telegram_bot_username=cb.bot_username,
                bot_type="custom",
                is_active=True,
            ).first()
            if hub:
                cb.hub_bot_id = hub.id
                hub.custom_bot_id = cb.id
                linked += 1
        if linked:
            db.session.commit()
            print(f"  ✓ Backfilled {linked} CustomBot ↔ HubBotIdentity links")
        else:
            print("  – Bot mirror backfill: no unlinked pairs found")


def _migrate_assistant_bots_to_hub(app):
    """Mirror each active AssistantBot row into HubBotIdentity (bot_type='custom').

    Idempotent — skips any bot whose token is already registered as a HubBotIdentity.
    AssistantBot rows are NOT deactivated so the legacy assistant_bot_handler path
    continues to work for existing users. The HubBotIdentity row ensures the same
    token is also visible to the hub routing path once the AssistantBot path is retired.
    """
    import uuid as _uuid
    from .models import db, AssistantBot
    from .assistant.hub_models import HubBotIdentity, HubBotSettings

    with app.app_context():
        bots = AssistantBot.query.filter_by(is_active=True).all()
        created = 0
        for ab in bots:
            token = ab.bot_token  # decrypted via property
            if not token:
                continue
            # Check by username first (token may be re-encrypted between runs)
            existing = HubBotIdentity.query.filter_by(
                user_id=ab.user_id,
                bot_type="custom",
                telegram_bot_username=ab.bot_username,
            ).first()
            if existing:
                continue
            hub = HubBotIdentity(
                id=str(_uuid.uuid4()),
                user_id=ab.user_id,
                bot_type="custom",
                display_name=ab.bot_name or ab.bot_username or "My Bot",
                telegram_bot_token=token,
                telegram_bot_username=ab.bot_username,
                is_active=True,
            )
            db.session.add(hub)
            db.session.flush()
            settings = HubBotSettings(
                id=str(_uuid.uuid4()),
                bot_id=hub.id,
                user_id=ab.user_id,
            )
            db.session.add(settings)
            created += 1

        if created:
            db.session.commit()
            print(f"  ✓ Mirrored {created} AssistantBot row(s) → HubBotIdentity")
        else:
            print("  – AssistantBot → HubBotIdentity: all already mirrored or none exist")


def init_hub_db():
    """Apply Sprint 1 Assistant Hub schema — idempotent, safe to re-run."""
    app = create_app()
    with app.app_context():
        # Import hub models so SQLAlchemy knows about them before create_all
        from .assistant import hub_models  # noqa: F401

        db.create_all()
        print("Assistant Hub tables created (new tables only).")

        # Report review (report_review.py)
        for table in ("reported_messages", "official_reported_messages"):
            for col, ddl in (("details", "JSON"), ("outcome", "VARCHAR(10)"), ("reward_xp", "INTEGER"),
                             ("penalty_xp", "INTEGER"), ("reviewed_by", "INTEGER"), ("reviewed_at", "TIMESTAMP"),
                             ("reported_message_id", "BIGINT")):
                _run_alter(db.engine, f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col} {ddl}", f"{table}.{col}")

        # Column additions (P2-7 meeting URL capture)
        _run_alter(
            db.engine,
            "ALTER TABLE hub_meetings ADD COLUMN IF NOT EXISTS meeting_url VARCHAR(500)",
            "hub_meetings.meeting_url",
        )

        # Indexes — created via CREATE INDEX IF NOT EXISTS
        hub_indexes = [
            ("CREATE INDEX IF NOT EXISTS idx_hub_bot_identities_user ON hub_bot_identities(user_id, is_active)",
             "idx_hub_bot_identities_user"),
            ("CREATE INDEX IF NOT EXISTS idx_hub_connected_groups_bot ON hub_connected_groups(bot_id, is_active)",
             "idx_hub_connected_groups_bot"),
            ("CREATE INDEX IF NOT EXISTS idx_hub_connected_groups_user ON hub_connected_groups(user_id)",
             "idx_hub_connected_groups_user"),
            ("CREATE INDEX IF NOT EXISTS idx_hub_tasks_user_bot_status ON hub_tasks(user_id, bot_id, status)",
             "idx_hub_tasks_user_bot_status"),
            ("CREATE INDEX IF NOT EXISTS idx_hub_tasks_user_group ON hub_tasks(user_id, source_group_id)",
             "idx_hub_tasks_user_group"),
            ("CREATE INDEX IF NOT EXISTS idx_hub_reminders_bot_remind_at ON hub_reminders(bot_id, remind_at) WHERE delivered_at IS NULL",
             "idx_hub_reminders_bot_remind_at"),
            ("CREATE INDEX IF NOT EXISTS idx_hub_decisions_user_bot ON hub_decisions(user_id, bot_id)",
             "idx_hub_decisions_user_bot"),
            ("CREATE INDEX IF NOT EXISTS idx_hub_meetings_bot_scheduled ON hub_meetings(bot_id, scheduled_at)",
             "idx_hub_meetings_bot_scheduled"),
            ("CREATE INDEX IF NOT EXISTS idx_hub_inbox_user_bot_new ON hub_inbox_items(user_id, bot_id, is_new) WHERE dismissed_at IS NULL",
             "idx_hub_inbox_user_bot_new"),
            ("CREATE INDEX IF NOT EXISTS idx_hub_templates_bot ON hub_templates(bot_id)",
             "idx_hub_templates_bot"),
            ("CREATE INDEX IF NOT EXISTS idx_hub_knowledge_cards_bot ON hub_knowledge_cards(bot_id)",
             "idx_hub_knowledge_cards_bot"),
            ("CREATE INDEX IF NOT EXISTS idx_hub_extraction_batches_bot_group ON hub_extraction_batches(bot_id, group_id, started_at DESC)",
             "idx_hub_extraction_batches_bot_group"),
            ("CREATE INDEX IF NOT EXISTS idx_hub_memory_people_user ON hub_memory_people(user_id)",
             "idx_hub_memory_people_user"),
            ("CREATE INDEX IF NOT EXISTS idx_hub_memory_suggestions_pending ON hub_memory_suggestions(user_id, status) WHERE status = 'pending'",
             "idx_hub_memory_suggestions_pending"),
            ("CREATE INDEX IF NOT EXISTS idx_hub_followups_user_bot_status ON hub_follow_ups(user_id, bot_id, status)",
             "idx_hub_followups_user_bot_status"),
        ]

        print("Applying Assistant Hub indexes…")
        for sql, desc in hub_indexes:
            _run_alter(db.engine, sql, desc)

        print("Assistant Hub migration complete.")


if __name__ == "__main__":
    init_db()
    init_hub_db()
