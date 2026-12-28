# REVERT — how to undo anything we ship

**Purpose.** Every risky change gets an entry here **before** it ships, with the exact
command to undo it. If something breaks in production at 3am, you should not have to
read code or think — you should be able to open this file, find the change, and run one
line.

**Rule for future work:** any commit that touches money, data deletion, the bot hot
path, or a live plan limit **must** add a section here in the same commit.

## Two ways to undo, and when to use each

| | Speed | Use when |
|---|---|---|
| **Kill switch** (env var) | **~30 seconds**, no deploy, no code | Something is misbehaving *right now*. Always try this first. |
| **Git revert** | ~3 min (rebuild + deploy) | The change is fundamentally wrong and must go. |

**Kill switches beat git reverts.** They are instant and reversible. Reach for the git
revert only when a kill switch cannot fix it.

## Telegizer database reads — 28 December 2026

The minute scheduler checks for possible work in one read. A failed, timed-out or stale check leaves the individual jobs enabled. Each job retains its own deadlines, claims and retry rules. Commands fetch only cleanup, routing and status settings. Night mode, cleanup recovery and quiz scans select fewer columns.

### Kill switches
- Set `SCHEDULER_WORK_CHECK=0` on the Telegram service to run all the individual checks every tick again.
- Set `COMMAND_SETTINGS_LIGHT=0` to read the entire settings JSON for command handling again.
- Remove either override to re-enable its optimization. No database changes are needed.

### What revert restores, and what it does not
Revert this change as a unit to restore the previous scheduler and command, quiz and night-mode reads. This increases traffic. It cannot undo notifications, messages, deletions or bandwidth already used.

### Safety checks
Local tests cover empty and active queues, due times, failed and stale checks, bot isolation, roles, topics and cleanup. After any future rollout, compare complete days of Supabase egress for the shared project against 80 MB/day and check Railway memory and scheduler failures.

## Telegram and Discord process memory - 28 December 2026

Telegram loads pgvector on first use and blog editing dependencies on demand. Note and document lists skip unused data. Discord keeps gateway components separate from dashboard queries and loads request helpers only where needed.

### Rollback
- Set `EAGER_PGVECTOR=1` on Telegram and restart to load the original vector type at startup. Remove the override to resume lazy loading.
- For a full rollback after shipping, run `git revert <RAM-change-commit>` with the actual commit ID. Keep the gateway module, shared settings and their callers together. A combined commit would also revert any database read optimizations included in it.
- No schema changes or data backfill are required. A rollback cannot undo messages, moderation actions or previously billed usage.

### Checks
Compare resident memory before and after vector search and document listing. Check both Discord services, slash commands and persistent buttons. A real gateway session or an API request using Discord formatting can load additional libraries.

## Emergency kill switches (no deploy needed)

Set these in **Railway → service → Variables**. The service restarts and picks them up.

| Variable | Set to | Effect |
|---|---|---|
| `DB_PING_IDLE_SECONDS` | `0` | **Telegizer and both Discord services.** Tests the database connection before every use again (the old way). Try this first if "server closed the connection" errors appear. |
| `COMMAND_CLEANUP_SWEEP_SECONDS` | `15` (Discord: `30`) | Looks for missed command clean-ups as often as before. |
| `JOB_CLAIM_MEMORY_ENABLED` | `0` | **Telegizer.** Asks the database about every scheduled job each minute again. |
| `WORK_PULSE_SECONDS` | `0` | **Discord Bot worker.** Reads every queue (campaigns, notices, backups, reminders, messages, polls, events, DMs, giveaways, quizzes, games...) on every pass again. |
| `SETTINGS_SCAN_FINGERPRINT` | `0` | **Discord Bot worker.** Re-reads all server settings on every pass again. |
| `NIGHT_MODE_SCAN_LIGHT` | `0` | **Telegizer.** Night mode loads whole group records again. |
| `FAKE_TOPIC_CLEANUP_ENABLED` | `0` | **Telegizer.** Stops the daily removal of fake "Topic 12345" entries. |
| `BLOG_AUTODRAFT_ENABLED` | `0` | **Telegizer.** Stops the weekly AI blog draft (Mondays, up to 3 tries). The "Write a draft now" button keeps working. Drafts already saved stay. |
| `BLOG_INDEXNOW_ENABLED` | `0` | **Telegizer.** Stops telling Bing and other IndexNow search engines when an article is published or changed. |
| `RETENTION_ENABLED` | `0` | **Stops all data deletion instantly.** Nothing is pruned or archived. |
| `RETENTION_DRY_RUN` | `1` | Sweep still runs and reports, but **deletes nothing**. This is the default. |
| `CUSTOM_BOT_LIFECYCLE_ENABLED` | `0` | (Telegizer web service and, separately, the Guildizer **Discord Bot (worker)**.) Stops the custom-bot pause/retain/delete lifecycle instantly. Nothing gets warned, paused, or deleted. |
| `CUSTOM_BOT_LIFECYCLE_DRY_RUN` | `1` | Lifecycle tick still runs and logs what it would do, but **sends nothing and pauses/deletes nothing**. This is the default, but it is **set to `0` (live) on the Telegizer web service since 2026-12-25**; put it back to `1` to stop reminders and pauses. |
| `CUSTOM_BOT_MOVE_ENABLED` | `0` | **Telegizer.** Hides "Move to @telegizer_bot" and stops new moves. Groups already moved stay with the official bot. |
| `CUSTOM_BOT_TRIAL_GATE_ENABLED` | `1` | **Telegizer** (production has `0`). `1` takes custom bots out of the 14-day signup trial completely. With `0` a trial includes one custom bot, once. |
| `CUSTOM_BOT_TRIAL_ONE_BOT` | `0` | **Telegizer.** Gives trials the full Pro limit (3 custom bots) again, with no record of bots already tried. Only affects new connections. |
| `MEMBER_LEAVE_TRACKING` | `0` | Stops the bots from recording who left / was removed (the "Removed / Left" badge). The group service-message handlers go back to doing exactly what they did before. Badges already stored stay. |
| `RAID_AUTO_ENABLED` | `0` | (Telegizer service and Discord Bot worker.) Stops continuous raids: no X account is checked and no raid is started. Raids already started keep running; saved setups stay. |
| `TASK_X_AUTOVERIFY_ENABLED` | `0` | (Telegizer web/bot **and** the Guildizer Discord bot.) Per-task "Auto-verify on X" stops calling the X API; those task submissions go to manual review like before. Campaign-level raid auto-verify is a separate path and is not affected. |
| `SOCIAL_HANDLE_UNIQUE` | `0` | Lets one X handle be saved by several Telegram accounts again (turns off the one-handle-one-account rule). |
| `MAX_DAILY_AI_SPEND_USD` | any number | Hard ceiling on platform AI spend per day. Set `0` to stop all platform AI. |
| Admin panel flag `group_team_access_enabled` (or env `GROUP_TEAM_ACCESS_ENABLED`) | off / `0` | Locks out everyone who was given access to someone else's group; owners unaffected. Flag applies in ~30s with no deploy; the env var is the fallback and wins. |
| `GROUP_TEAM_DIRECT_INVITES_ENABLED` | `0` | Stops direct Telegram-DM team invitations: no new ones can be sent and pending Accept buttons answer "paused". Access codes and already-accepted access are unaffected. Env var only, needs the ~30s restart. |
| Admin panel flag `bot_slow_mode_enabled` | on | **Re-enables** the old bot-enforced slow mode for groups that still have it saved. It ships OFF and hidden; turning it on does not bring the settings UI back. |
| `GUILDIZER_SUPPORT_IDLE_ENABLED` | `0` | **Guildizer (Discord Bot worker).** The bot stops asking "Do you have any more questions?" and stops closing quiet support chats with a message. A chat still ends quietly after 30 idle minutes, as before. |
| `GUILDIZER_ACCOUNT_PLAN_ENABLED` | `0` | **Guildizer (set on both Discord services).** Discord campaigns and continuous raids look only at the server's own Pro again, not at the owner's Telegizer plan. |
| `BOT_TOKEN_AUTO_OFFLINE` | `0` | Stops a bot with a rejected Telegram token from being flagged offline in the database. It still stops polling after 6 rejections in a row (waits 10s, 1m, 5m, 30m, 12h), but the watchdog may restart it, as before. Env var only, needs the ~30s restart. |
| `GUILDIZER_BYOK_ENABLED` | `0` | (Guildizer web **and** Discord Bot worker.) Every Discord server uses the platform AI key again; servers' own OpenAI keys are ignored (kept, not deleted). The platform key always uses its default model. |
| `MODERATION_PROMO_CONTEXT_GUARD` | `0` | **Discord Bot (worker) only for Guildizer; also Telegizer's web service.** Smart Moderation Layer 2 goes back to removing on any matching promo phrase (no question/warning/link checks). |
| `KNOWLEDGE_SOURCES_ENABLED` / `KNOWLEDGE_SCHEDULED_SYNC_ENABLED` / `KNOWLEDGE_X_SYNC_ENABLED` | `0` | Guildizer (set on both Discord services) as well as Telegizer: stops all source syncing / only scheduled syncs / only X syncs. See the Guildizer phase 2 entry. |
| `GUILDIZER_PRIVATE_LOG_CHANNEL_ENABLED` | `0` | **Guildizer (Discord API service).** Hides "Create a private channel for me" and refuses the request. Channels already created stay in their servers and keep working. |
| `GUILDIZER_FULL_ACCESS_INVITE_ENABLED` | `0` | **Guildizer (Discord API service).** Every add link (official and custom bots, including the default one, which now asks for Administrator) asks for the normal limited permissions again, and the dashboard shows a plain "Add" button. Servers that already granted Administrator keep it until their owner removes it. |
| `CUSTOM_BOT_LIFECYCLE_DELETE_ENABLED` | `1` | **Guildizer (Discord Bot worker) and Telegizer (backend), set per service.** Turns automatic deletion of lapsed custom bots back ON (retention reminder + day-22 delete). **Default OFF**: a lapsed custom bot is only paused and stays connected. |
| `GUILDIZER_PRIVACY_DELETE_ENABLED` | `0` | **Guildizer (Discord Bot worker).** Hides the "Delete my data" button on `/privacy`, and a confirm button already on screen answers "paused". `/privacy` still shows the data and links to the contact page. Data already deleted does not come back. |
| `GUILDIZER_AI_OPTOUT_ENABLED` | `0` | **Guildizer (Discord Bot worker).** Stops checking `/privacy` AI opt-outs: opted-out members get AI replies again. Their choice stays saved and applies again when the switch is back on. |
| `REPORT_ADMIN_DMS` | `off` | **Telegizer (official and custom bots).** `/report` stops DMing admins. The group notice and the dashboard report still happen. |
| `INACTIVE_GROUP_NUDGES` | `off` | **Telegizer (official and custom-linked groups).** Stops every "your group has been quiet" DM. `INACTIVE_NUDGE_AI=off` keeps the reminders but uses the fixed text instead of AI; `INACTIVE_NUDGE_MAX` (1–5, default 3) and `INACTIVE_NUDGE_GAP_DAYS` (default 7) tune the cap and spacing. |
| `OFFICIAL_MENU_BUTTON` | `commands` / `off` | **Telegizer official bot.** At startup the bot sets its chat menu button to "Open App" (`FRONTEND_URL/mini-app`). `commands` shows Telegram's plain "/" menu instead; `off` leaves whatever BotFather has. Needs the ~30s restart. |
| `OFFICIAL_WEBHOOKS` | `off` | **Telegizer.** Webhook URLs of official-bot groups answer 503 and post nothing. Custom-bot webhooks are not affected. |
| `ESCALATION_GROUP_REPLY_LEARN` | `0` | **Telegizer (official and custom bots).** An admin replying in the group to an escalated question no longer resolves it or teaches the bot; the message is handled like any other. Answering by DM or from the dashboard still works. |
| `MENTION_LINKIFY_ENABLED` | `0` | **Guildizer.** `#channel`, `@Role` and `/command` names in welcome/leave messages, scheduled posts and campaign cards are posted as plain text again instead of clickable mentions. |
| `GUILD_BOT_SHARING` | `0` | **Guildizer.** Whole-bot shares stop giving access to any server. Single-server team seats are not affected. |
| `TELEGRAM_PHOTOS` | `0` | The dashboard shows letters instead of Telegram pictures, and the web service stops asking Telegram for them. |
| `REPORT_MESSAGES` | `0` | The bots stop keeping members' last messages for reports; a report shows only who, by whom and why. Set on the Telegizer and Guildizer services. |
| `REPORT_XP` | `0` | Marking a report good no longer moves any XP. |
| `RAID_LEARNING` | `0` | What "False alarm" taught a group is ignored; the raid limits are the ones on the page again. |
| `GUILDIZER_BOT_OWNER_PLAN_ENABLED` | `0` | **Guildizer (set on both Discord services).** A custom bot owner's paid plan stops covering the servers that bot runs; only the server owner's plan counts. |
| `DM_WELCOME_ENABLED` | `0` | **Guildizer.** The bot stops sending its welcome card (app / add-to-server / support buttons) in DMs; DM replies work as before. |
| `TICKET_AUTO_CLOSE_ENABLED` | `0` | **Guildizer.** Tickets stop closing on their own after the quiet period an admin set; members and staff can still close them with the button. |
| `EDIT_MODERATION_ENABLED` | `0` | **Telegizer (telegram-bot-saas) and Guildizer (Discord Bot worker), set per service.** AutoMod stops checking edited messages. New messages are still checked. |
| `SHARED_BANS_ENABLED` | `0` | **Telegizer (telegram-bot-saas) and Guildizer (worker + web API), set per service.** Bans stay in their own group; joins aren't checked against the shared list. People already banned stay banned. |
| `SPAM_LIST_ENABLED` | `0` | **Telegizer (telegram-bot-saas).** The Telegizer-wide spam list stops: no spam bans are recorded, joins aren't checked, nothing is banned or flagged. People it already banned stay banned. `SPAM_LIST_MIN_OWNERS` (default 3) sets how many separate owners make someone "suspected". |
| `JOIN_REQUESTS_ENABLED` | `0` | **Telegizer.** The bot stops answering join requests; they wait for an admin in Telegram. |
| `QUIZZES_ENABLED` / `QUIZ_AI_ENABLED` | `0` | **Telegizer (telegram-bot-saas) and Guildizer (worker + web API), set per service.** `QUIZZES_ENABLED=0` stops quizzes: nothing is posted, answer buttons say "paused", no XP is given; rounds that end meanwhile close when it's back on. `QUIZ_AI_ENABLED=0` stops only the AI writing questions. |
| `REWARDS_ENABLED` | `0` | **Telegizer (telegram-bot-saas) and Guildizer (worker + web API), set per service.** Stops buying in the rewards shop: shop buttons say "closed", no points are spent. The dashboard (rewards, approvals, CSV) still works. |
| `STREAKS_ENABLED` | `0` | **Telegizer (telegram-bot-saas) and Guildizer (worker), set per service.** Stops counting activity streaks: no milestone posts, no streak XP. Streaks are not reset; days missed while it is off break streaks as usual. |
| `TICKETS_ENABLED` | `0` | **Telegizer (telegram-bot-saas).** Stops taking ticket messages: the ticket link and Reply button answer "doesn't take messages". Admins can still read, answer and close existing tickets from the dashboard. |
| `GAMES_ENABLED` | `0` | **Telegizer (telegram-bot-saas) and Guildizer (worker + web API), set per service.** No new mini-games; live ones end at their time without XP, and answers are no longer read. |
| `STARBOARD_ENABLED` | `0` | **Telegizer (telegram-bot-saas).** Reactions aren't counted and nothing is forwarded to the Hall of Fame. Posts already forwarded stay. |
| `BOOST_REWARDS_ENABLED` | `0` | **Telegizer (telegram-bot-saas).** Boosts give no XP and no thank-you. XP already given stays. |
| `LEAVE_MESSAGES_ENABLED` | `0` | **Telegizer (telegram-bot-saas).** No note when someone leaves. Notes already posted still delete themselves on time (until a restart). |
| `NIGHT_MODE` | `off` | **Guildizer (worker).** Same name as Telegizer's, set per service. Discord night mode never closes channels, but still opens every channel it closed, exactly as it was. |
| `SPAM_LIST_ENABLED` | `0` | **Guildizer (worker + web API).** The Guildizer spam list stops: no spam bans recorded, joins not checked, nobody auto-banned. People it already banned stay banned. `SPAM_LIST_MIN_OWNERS` (default 3) works the same as on Telegizer. |
| `MESSAGE_LOG_ENABLED` | `0` | **Guildizer + Telegizer.** Deleted and edited messages are no longer logged. |
| `BAN_APPEALS_ENABLED` | `0` | **Guildizer + Telegizer.** No new appeals and no ban messages. Bans work as before. |
| `SOCIAL_ALERTS_ENABLED` | `0` | **Guildizer + Telegizer.** Social alerts stop checking and posting. Alerts are kept. |
| `GIVEAWAYS_ENABLED` | `0` | **Guildizer + Telegizer.** No new entries and no draws. Running giveaways wait. |
| `SUGGESTIONS_ENABLED` | `0` | **Guildizer + Telegizer.** No new suggestions or votes. Saved ones are kept. |
| `BIRTHDAYS_ENABLED` | `0` | **Guildizer + Telegizer.** No birthday greetings. Saved dates are kept. |
| `TEMP_ROLES_ENABLED` | `0` | **Guildizer.** `/temprole` is refused. Roles already given are still taken back on time. |
| `COUNTERS_ENABLED` | `0` | **Guildizer.** Live counter channels stop updating, and none can be added. |
| `AUTOMOD_COMMAND_LINKS` | `0` | **Telegizer.** Commands that carry a link skip AutoMod again. |
| `RETENTION_XP_DAYS` | e.g. `3650` | Effectively stops XP pruning without disabling the rest. |
| `ENGAGEMENT_ACTION_XP_ENABLED` | `0` | Twitter raids stop using per-action XP; every raid pays its flat XP Reward again (settings are kept, just ignored). Applies to the group post line, the DM message and the XP actually granted. |
| `CAMPAIGN_ACTION_XP_ENABLED` | `0` | **Guildizer** (set on both the Discord API and the **Discord Bot (worker)** services). Raids stop using per-action XP; every campaign pays its flat XP Reward again. Settings are kept, just ignored. Already-paid XP is not touched. |
| `ENGAGEMENT_LIKE_DIRECT_LINK` | `0` | Raid DM Like button goes back to the tap-then-"Open the post on X" message. |
| `ENGAGEMENT_PROMO` | `false` | Turns off the promo footer. |
| `USE_CELERY` | `1` | Re-enables Celery dispatch (see `railway.worker.toml` for the full 4 steps). |
| `STARTUP_LOCK_TIMEOUT_MS` | `0` | Web start waits without limit for a busy database table again (default `3000`). Use a higher number, e.g. `10000`, if startup logs say "startup step skipped". |
| `RETRY_CAPS` | `off` | Every capped job, including custom-bot scheduled messages and polls, goes back to retrying without limit. |
| `GUNICORN_MAX_REQUESTS` | `0` | Stops the web worker from recycling itself. |
| `SCHEDULER_SHARED_POOL` | `0` | Scheduler goes back to a fresh thread pool per job per tick. |
| `MALLOC_ARENA_MAX` | `8` | Restores glibc's default per-thread malloc arenas. |
| `DATABASE_URL` (telegram-bot-saas) | `${{Postgres.DATABASE_URL}}` | Reverts Telegizer's DB from Neon back to Railway Postgres. Requires a redeploy (~1-2 min). Loses anything written to Neon after the revert — see the migration entry below before using this on live data. |

---

# Change log — newest first

### `76b01ca` — raid verify: retry once, then manual review (no more hard "failed")
**Date:** 2026-10-29 · **Risk:** medium · **Touches:** bot hot path (raid verify flow), XP eligibility

#### What changed
- A retweet/comment/quote/follow that X can't confirm now gets one retry after the 30s cooldown; a second miss sends that action to manual review instead of failing the member (setting `action_max_attempts`, default 2).
- Comment check first does one targeted search (`from:user conversation_id:tweet`), then falls back to the paged replies scan.

#### To revert
```bash
git revert b73eb77
git push origin main
```

#### What revert restores, and what it does NOT
- ✅ Old behaviour: every miss shows "failed" and the member retries forever.
- ⚠️ Actions already sent to manual review stay in the review queue; approvals already made are not undone.

#### Kill switch
None (set `settings.action_max_attempts` very high per campaign to effectively keep members on retry). Use a git revert.

---

### `75fc8ff` — approval pays per-action XP only for passed actions (with later top-up)
**Date:** 2026-10-29 · **Risk:** medium · **Touches:** money-adjacent (XP granted)

#### What changed
- For raids with per-action XP, approving a submission pays only the actions that passed (verified, or manual accepted by approval). Failed/undone actions pay nothing yet.
- If the member later passes a failed action, that action's XP is paid then (once per action, tracked in `payload.xp_awarded`).
- Raids without per-action XP are unchanged (flat reward, paid once).
- Submissions already paid in full before this change (no `xp_awarded` yet) are treated as fully paid and never topped up. Their extra XP is NOT clawed back.
- Results page and the Submissions list show what each member actually earned; the DM panel shows a short wait-before-Verify note.

#### To revert
```bash
git revert <sha>
git push origin main
```

#### What revert restores, and what it does NOT
- ✅ Approval pays the full summed XP again.
- ⚠️ XP already paid stays; `payload.xp_awarded` stays in submissions and is ignored.

#### Kill switch
`ENGAGEMENT_ACTION_XP_ENABLED=0` puts raids back on the flat XP Reward (same switch as the per-action XP feature).

---

### `ce70f9a` — raid Like opens X directly; goals count per action
**Date:** 2026-10-29 · **Risk:** medium · **Touches:** bot hot path (raid DM panel, group post edits)

#### What changed
- The Like button in the raid DM is now a direct link (X like intent) like Repost/Comment/Quote/Follow, instead of a button that sent a second "Open the post on X" message. The like soak timer now starts when the panel is first shown.
- The group post goals (e.g. 3/50 Likes · 1/20 Follows) now count people per action instead of one shared "finished everything" number, and the post updates after each verified action (throttled to once per 4s).

#### To revert
```bash
git revert <sha>
git push origin main
```

#### What revert restores, and what it does NOT
- ✅ Old Like callback button and the old shared goal counter.
- ⚠️ Likes already accepted stay accepted; edited group posts are not rolled back until the next refresh.

#### Kill switch
`ENGAGEMENT_LIKE_DIRECT_LINK=0` in Railway restores the old Like button (~30s restart). The goals counter has no switch; use a git revert.

---

### `8f466e3` — per-action XP for Twitter raids
**Date:** 2026-10-29 · **Risk:** medium · **Touches:** money-adjacent (XP granted) / bot hot path (raid DM flow)

#### What changed
- A raid can now set XP per action (Like, Retweet, Comment, Quote, Follow) in `settings.action_xp`.
- On completing the raid, the member gets the SUM of the XP for the actions the raid targets. If none is set, the flat XP Reward is used exactly as before.
- The group post shows the per-action XP; the DM "All done" message and review DM show the new total.

#### To revert
```bash
git revert <sha>
git push origin main
```

#### What revert restores, and what it does NOT
- ✅ Raids pay the flat XP Reward again.
- ⚠️ XP already granted under per-action amounts stays in members' balances and the XP ledger.
- ⚠️ `settings.action_xp` stays saved on campaigns; it is simply ignored.

#### Kill switch
`ENGAGEMENT_ACTION_XP_ENABLED=0` in Railway → web service. Takes effect after the ~30s restart.

#### Safety properties (verified, not assumed)
- `backend/tests/test_action_xp.py` covers sum, untargeted actions ignored, fallback to flat reward, kill switch.
- XP is still granted once per submission (existing `submission.rewarded` guard), so no double pay.

---


---

## Phase 2 — dependency security bumps + stricter CSP (all products' shared backend, frontend)
**Date:** 2026-10-12 · **Risk:** medium · **Touches:** bot hot path (shared Python runtime)

### What changed
- `requirements.txt`: flask 3.0.0→3.1.3, flask-cors 4.0.0→4.0.2, cryptography 42.0.5→42.0.8, pillow 10.1.0→10.4.0, requests 2.31.0→2.32.4, gunicorn 21.2.0→22.0.0, python-dotenv 1.0.0→1.2.2, bleach 6.1.0→6.4.0 (clears known CVEs).
- `frontend/package-lock.json`: axios, react-router-dom, posthog-js refreshed within their existing ranges.
- `frontend/vercel.json`: main-app CSP gains `object-src 'none'; base-uri 'self'`.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Old pinned versions and the old CSP come back on the next Railway/Vercel deploy.
- ⚠️ Reverting re-opens the known CVEs those versions carry.
- ⚠️ Nothing is stored by this change, so no data is affected either way.

### Kill switch (if any)
None. Fastest undo is Railway "Redeploy" on the previous deployment (backend) or Vercel "Promote" of the previous deployment (frontend).

### Safety properties (verified, not assumed)
- Full backend suite (191 tests) passes on the new pins in a clean Python 3.12 venv, the same major as production.
- Frontend production build succeeds; the built bundle contains no secret-shaped strings.
- Not verified: behaviour under live Telegram traffic after the Flask 3.1 / gunicorn 22 upgrade. Watch the first deploy's logs and `/health`.

---

## Phase 2 (part 2) — CSRF exemptions narrowed, Guildizer API hardening, Pillow 12 / pypdf 6
**Date:** 2026-10-12 · **Risk:** medium · **Touches:** hot path (shared Python runtime), user-facing settings routes

### What changed
- `backend/app.py`: CSRF exemption `/api/telegram/` narrowed to `/api/telegram/custom/` and `/api/integrations/` removed. `/api/telegram/disconnect`, `/api/telegram/generate-connect-code` and `/api/integrations/webhooks*` now require the CSRF header like every other cookie-authenticated write. The frontend already sends it.
- `discord-board/backend`: security headers on every response; OAuth `error` value is URL-encoded; OAuth `state` compared in constant time; loud log if `FLASK_SECRET_KEY` is the public default.
- Requirements: Pillow 10.4→12.2 (both backends), Guildizer flask 3.1.3, flask-cors 4.0.2, requests 2.32.4, python-dotenv 1.2.2, pypdf 4.3.1→6.9.2.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Old exemptions, headers and pins come back on the next deploy.
- ⚠️ Reverting re-opens the CSRF gap on the routes above and the known CVEs in the old pins.
- ⚠️ No data is written by this change.

### Kill switch (if any)
None. Fast undo is Railway "Redeploy" on the previous deployment.

### Safety properties (verified, not assumed)
- New `backend/tests/test_csrf_exemptions.py` boots the real app: on the old code 6 of its 10 cases fail, on the new code all pass. Webhook receivers (`/api/telegram/custom/*`, `/api/tg-update/*`, `/api/official-bot-update`) are asserted to stay exempt.
- Main suite and Guildizer suite (146 tests) pass on the new pins; a pypdf 6 round-trip and Pillow 12 `LANCZOS` use were checked directly.
- Not verified: a real PDF upload and a real rank-card render on Railway, and the Telegram webhook path with live traffic.

---

## Phase 3 — AI token quota actually enforced, per-group AI burst cap, admin sweep single-flight
**Date:** 2026-10-12 · **Risk:** medium · **Touches:** live plan limit (platform-AI daily tokens), bot hot path (join/level-up AI text), admin jobs

### What changed
- `assistant/ai_key_resolver.py`: the per-user daily platform-AI limit (Pro 200,000 / Enterprise 500,000 tokens) was only compared against a *request* counter when Redis was up, so it never tripped. It now also checks the real token ledger. **Users already above their limit today will be blocked until their 24h window resets** (they get the existing "Daily AI token limit reached" message and can add their own key).
- `bot_features/ai_burst_guard.py` (new), `welcome.py`, `levels.py`: AI welcome / AI level-up text is capped at 20 AI calls per group per hour; past that the group's own template is used. The OpenAI call now runs off the event loop with an 8s timeout and no retries.
- `utils/single_flight.py` (new), `routes/admin.py`: member-sync sweeps (2 endpoints), bot-health sweep and AI self-test answer `409 ALREADY_RUNNING` if one is already running. The sweep `limit` is clamped to 1–1000 (default 500 per click; the 6h background job is unchanged).

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Old behaviour on next deploy (quota ignored while Redis is up; unbounded AI welcome calls).
- ⚠️ Nothing stored or sent is affected; AI calls already made and tokens already spent are not undone.

### Kill switch (no deploy; set in Railway, service restarts in ~30s)
- `AI_TOKEN_QUOTA_ENFORCE=0` — token-ledger quota back to the old request-count-only behaviour.
- `AI_BURST_GUARD=0` — removes the per-group AI welcome / level-up cap. `AI_BURST_LIMIT_PER_HOUR=<n>` changes it.

### Safety properties (verified, not assumed)
- `test_ai_token_quota.py`: over-limit user is blocked with Redis "up" (fails on old code); under-limit still resolves the platform key; kill switch restores old behaviour; free tier keeps its upgrade message.
- `test_ai_burst_guard.py`: cap per group/feature, window expiry, kill switch, bounded memory, provider not called past the cap, timeout/no-retry passed to the client.
- `test_single_flight.py`: concurrent second call gets 409, lock released after success and after an exception.
- Not verified: real OpenAI/OpenRouter calls, and how many current users are over their limit right now (needs prod DB access).

---

## Double-invite guard — one pending team invitation per person per group
**Date:** 2026-10-12 · **Risk:** medium · **Touches:** data deletion (migration removes duplicate/expired invitation rows), bot hot path (invite creation)

### What changed
- New partial unique index `uq_tg_group_invite_one_pending` on `telegram_group_invites (telegram_group_id, invitee_telegram_id)` for unanswered direct invitations. Two simultaneous invite requests can no longer both succeed; the loser gets "already pending" and **no DM is sent**.
- `migrate.py` first deletes older duplicate unanswered invitation rows for the same person and group (keeping the newest), then builds the index. This also removes an old expired, never-answered row that sits next to a newer one.
- Inviting someone again after their invitation expired now deletes the dead expired row (it could never be accepted) before creating the new one. A per-group lock makes invite requests for the same group queue up.
- No new columns. Code deployed before the migration runs still works (the lock and the existing check apply; only the database guarantee is missing).

### To revert
```bash
git revert <sha>
git push origin main
```
Optional, to drop the index at once: `DROP INDEX IF EXISTS uq_tg_group_invite_one_pending;` (reverting the code alone leaves it in place; it only blocks duplicate pending invites, which the old code also refused).

### What revert restores, and what it does NOT
- ✅ The previous invite code path (check-then-create without a lock).
- ⚠️ Duplicate and expired-unanswered invitation rows deleted by the migration or by re-inviting are NOT restored. They were unanswerable, so no access is lost.
- ⚠️ Invitations already sent stay in people's Telegram.

### Kill switch (if any)
`GROUP_TEAM_DIRECT_INVITES_ENABLED=0` (existing) stops all direct invitations.

### Safety properties (verified, not assumed)
- 6 new SQLite tests (full backend suite: 187 pass), including two real threads firing the same invite at once against a file database (10 of 10 runs: exactly one 201, one 409, one DM, one row): the database rejects a second pending row but allows other people, other groups, declined and accepted rows; a simulated race past the check returns 409 and sends nothing; re-inviting after expiry replaces the dead row; a failed send leaves no row; one lock per group.
- Not verified: the migration SQL on a real Postgres (standard `DELETE ... USING` and partial `CREATE UNIQUE INDEX IF NOT EXISTS`; a failure is logged and skipped by `_run_alter`, leaving the code safe without the index), and parallel requests on Postgres (threads were tested on SQLite only).

---

## Team Access dashboard — one unified table, detail drawer, invitation history, resend (Telegram groups)
**Date:** 2026-10-12 · **Risk:** low · **Touches:** bot hot path (one new owner-only endpoint that sends a Telegram DM)

### What changed
- Settings → Team Access is now a single dashboard: four overview numbers, a searchable/filterable table of the group's Telegram admins and team members, a right-side detail drawer, and access codes in a modal. Every status is derived from backend rows (bot started, invitation pending/accepted/declined/expired, access active/revoked); nothing is assumed.
- Backend, additive only (no schema change): `GET .../team` adds `invitations` (direct invites of the last 90 days, every state) and each invite dict gains `status`, `used_at`, `used_by`, `declined_at`, `invitee_telegram_id`; `GET .../team/admins` adds `member_user_id` / `member_role`; new `POST .../team/invites/<id>/resend`; cancelling an already-accepted invitation now returns 409 (it used to delete the history row).
- Resend re-sends the same Accept / Reject DM for a still-pending invitation, only to someone who has started the bot, at most once a minute per invitation. It creates nothing and changes no expiry.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The previous Team Access panel (invite list, codes, members) and the previous API payloads.
- ⚠️ Resend DMs already sent stay in people's Telegram; their buttons keep working until the invitation expires or is answered.
- ⚠️ Invitations accepted, declined, cancelled or revoked while this was live are not undone.

### Kill switch (if any)
Resend follows the existing `GROUP_TEAM_DIRECT_INVITES_ENABLED=0` (and `GROUP_TEAM_ACCESS_ENABLED=0` / admin flag `group_team_access_enabled`). The dashboard itself is display-only on top of the same endpoints.

### Safety properties (verified, not assumed)
- 8 new SQLite tests plus the 42 existing group tests pass (50 total): every lifecycle state is reported from the rows; revoke keeps the accepted invitation as history; resend sends once, is throttled, refuses finished/foreign/unknown invites, needs the owner, respects the kill switch, fails cleanly when Telegram errors and never messages someone who has not started the bot; accepted invitations cannot be deleted.
- 20 Jest tests for the state derivation; production build compiles; the dashboard was exercised in Chrome against the real routes on SQLite with a faked Telegram (invite, resend, accept shown in the open drawer, revoke with confirmation, declined/revoked rows, Telegram-down banner, 390px layout with no horizontal overflow).
- Not verified: the real Telegram API, Postgres, and the full Settings page around the dashboard (the dashboard was rendered on its own).

---

## Guildizer parity, cross-check fixes — Postgres-tested, browser-tested (Discord)
**Date:** 2026-10-12 · **Risk:** low-medium · **Touches:** the Discord web service start command (gunicorn), the bot hot path (duplicate-event memory, level-role sweep), knowledge retrieval window
**Commit:** find it with `git log --oneline --grep="guildizer parity cross-check"`. Follow-up to phases 1 to 6 after running the whole suite on a real PostgreSQL 16, upgrading an old-schema Postgres database with the new code, and driving the real dashboard in a browser against a real local API.

### What was found and fixed
- **Web service could stall on a long source sync.** gunicorn ran one sync worker with the default 30 s timeout, so a source sync (page fetch plus embeddings) could be killed mid-way and, while it ran, every other dashboard request waited. The start command is now `gunicorn app:app --bind 0.0.0.0:$PORT --timeout 120 --worker-class gthread --threads 4` (in `Procfile` and `railway.web.json`). **If the Railway service has its own start command set in the dashboard it overrides these files; make the same change there.**
- **Level-role sweep could never catch up on a busy server** (one page of 100 members per 5 minutes while the window kept growing). It now drains up to 20 pages per tick and continues from a cursor.
- **Knowledge retrieval window was 50 documents**, but a Pro server can hold 50 documents plus 10 sources; some were silently never searched. Now 70, ordered by id.
- **Re-enabling a scheduled source** could trigger a fetch within minutes (its old due time had passed while it was off). It now starts a fresh interval.
- **Duplicate-event memory** now has a hard cap even when nothing has expired yet.
- **Members "level buckets"** came back as 1-4, 10-19, 20-49, 5-9, 50+ (JSON objects are sorted by key). Now an ordered list.
- **Activity charts** collapsed to a sliver instead of spanning the card.
- `has_warnings` filter uses an explicit `select()` subquery; two unused imports removed; a hooks-dependency lint warning in the digest preview fixed.

### To revert
```bash
git revert <the commit found with the grep above>
git push origin main
```
Nothing is stored by this change, so there is nothing to restore. Reverting also restores the old gunicorn command.

### Kill switch
None needed. (To undo only the gunicorn change without a deploy, set the Railway service start command back to `gunicorn app:app --bind 0.0.0.0:$PORT`.)

### What was verified
- Full suite on **real PostgreSQL 16**: 142 pass (the other 4 are an older SQLite-only file); on SQLite 146 pass. Fixing foreign-key-ordered test data that SQLite had been hiding.
- **Upgrade path:** an old-schema Postgres database (built from the commit before phase 1) with a legacy knowledge document and custom bot, started on the new code: new columns and tables added, legacy rows intact and still searchable, second boot is a no-op, lifecycle dry run reads the legacy bot.
- **Real local API over HTTP** with a session cookie: all 18 new endpoints returned correct data.
- **Production build** compiles (`react-scripts build`). **Real browser** at desktop and phone width against the real API: Paused and lapse banners, Workspace overview and review queue, stale-review 409 handled with a toast and refresh, knowledge source row and extracted-text drawer, source documents hidden from the document list, "Try a question", Members summary strip and warnings filter, Audit log strip, Digest preview, and the Reactivate button (status, database fields and restart flag all updated).
- Not verified: real Discord, real AI / twitterapi.io, `gunicorn` itself (not available on Windows), iOS/Android hardware.

---

## Guildizer parity, phase 6 — "Try a question" sample answer for the knowledge base (Discord)
**Date:** 2026-10-12 · **Risk:** low · **Touches:** money (one paid AI call per click)
**Commit:** find it with `git log --oneline --grep="guildizer parity phase 6"`. Ported from Telegizer's AI sample endpoints (`8a272e4`). Deliberately not ported: Telegizer's admin proof charts, landing-page counters and signup-trial visibility. They belong to the telegizer.com site and its admin console; Guildizer has no landing counters, no signup trial and nothing for them to read.

### What changed
- New `POST /api/guilds/<id>/knowledge/ask-sample {question}` and a "Try a question" box in Knowledge base. It builds the answer with the same knowledge, labels and prompt rules the bot uses, makes ONE AI request, and shows the result, including "would not answer" and "sources disagree" outcomes.
- It writes nothing: no AI usage ledger row, no XP, no member, no event, no Discord message (tested). Limits: 1 sample per 10 seconds per admin and 20 per server per day (in memory, reset on restart).

### To revert
```bash
git revert <the commit found with the grep above>
git push origin main
```
Nothing is stored, so there is nothing to restore. AI requests already made cannot be refunded.

### Kill switch
`AI_SAMPLES_ENABLED=0` on **Discord Board (web API)** (~30 s, no deploy): the endpoint answers 503 and the box shows a message.

### Safety properties (verified, not assumed)
- `discord-board/backend/tests/test_ask_sample.py` (6 tests): uses the bot's real prompt, writes nothing, no-answer and conflict are reported not posted, access (403 for someone else's server), too-short question, both switches, cooldown and daily limit stop the call before the provider, provider failure is a clean 502.
- Not verified: a real provider call, the dashboard in a browser.

---

## Guildizer parity, phase 5b — level roles follow the level, long AI answers are not cut off, rank card hardened (Discord)
**Date:** 2026-10-12 · **Risk:** low-medium · **Touches:** live member data (Discord roles are added), the bot hot path (AI answer delivery, `/rank`)
**Commit:** find it with `git log --oneline --grep="guildizer parity phase 5b"`. Ported from Telegizer `12200cc`, `a0d3e97`, `7171105`/`b4c51c7` and `c257f45` (reply sender). Checked and left alone because they already match: the dashboard role column (already derived from level and the current ladder), mobile text/touch-target CSS (one shared stylesheet), and bot deletion (nothing references `custom_bots`).

### What changed
- **Level roles follow the level.** Reward roles used to be granted only at the moment of a message or voice level-up. XP from campaign rewards (approved in the dashboard), invite bonuses and boosts never produced the role, and neither did a reward added to the ladder after members already had the level. A sweep (`level_role_loop`, every 5 minutes on the official bot) now grants any reward a member has reached but does not hold. It checks members changed since the last sweep, plus a **full resync** whenever the ladder is edited or "Sync roles for existing members" is pressed (one page of 100 per server per tick).
- **Grant-only, on purpose.** It never removes a role, so a level lost to a moderation penalty keeps the roles already earned and a role an admin gave by hand is never taken away.
- **AI answers are no longer truncated.** Replies over Discord's limit were cut at 1950 characters (sometimes mid-sentence). They are now split at paragraph, line or sentence boundaries into up to 3 messages, with a "…" marker if an answer is longer than that. Applies to the knowledge-base auto-reply and `/ask`.
- **`/rank` card:** the level is derived from XP (it can no longer disagree with it), long names and huge numbers shrink to fit or end with "…" instead of running off the card, and at most 2 cards render at once; if the renderer is busy for 4 seconds `/rank` answers in plain text.

### To revert
```bash
git revert <the commit found with the grep above>
git push origin main
```

### What a revert does NOT undo
Roles the sweep already granted stay on the members (nothing removes them). Messages already split stay sent. The `roles_resync_at` flag may remain in a server's saved leveling settings (ignored by the old code).

### Kill switch
No variable. To stop the sweep without a deploy, empty the server's role ladder in Levels, or turn Levels off for that server. Reverting the commit removes it everywhere.

### Safety properties (verified, not assumed)
- `discord-board/backend/tests/test_level_roles_and_replies.py` (16 tests): ladder cleaning and cumulative maths, candidate query (this server only, level, recency, cursor), sweep grants only what is missing, never removes a role, incremental window ignores old rows while a full resync covers everyone and then clears its flag, servers with no ladder are skipped, editing the ladder flags one resync and an identical save does not, the manual endpoint (403 for someone else's server), reply splitting (paragraphs kept whole, nothing lost, sentence-end cuts, over-long marked), rank card renders extreme values at the fixed size, text fitting, busy renderer returns None.
- Not verified: real Discord role hierarchy errors (handled by the existing safe-call wrapper, which logs and skips), a real rank card in Discord.
- Known limit: the sweep only sees members the bot has cached (`guild.get_member`); members not in cache are picked up the next time they are active.

---

## Guildizer parity, phase 5 — custom bots pause and are removed after Pro lapses (Discord)
**Date:** 2026-10-12 · **Risk:** high · **Touches:** data deletion (a custom bot row and its token), the bot fleet (a bot is stopped), a plan limit (custom bots need a Pro server)
**Commit:** find it with `git log --oneline --grep="guildizer parity phase 5"`. Ported from Telegizer `31769de`.

### SHIPS IN DRY RUN. Nothing is sent, paused or deleted until you flip it.
`CUSTOM_BOT_LIFECYCLE_DRY_RUN` defaults to **1**: every day the worker logs `[custom_bot_lifecycle][DRY_RUN]` lines saying what it WOULD do and changes nothing. Read a day or two of those lines on the **Discord Bot (worker)** service, check the bots listed really are ones whose owners have no Pro server, then set `CUSTOM_BOT_LIFECYCLE_DRY_RUN=0`. Forgetting this step means the feature silently does nothing (same gotcha as `RETENTION_DRY_RUN`).

### What changed
- Until now, when the owner's Pro ended, the custom bot kept running forever. White-label bots need the owner to manage at least one Pro server to be connected; this enforces the same rule afterwards.
- **Timeline** (days after the lapse is first seen, each stage at most once per bot): notice 0, reminder 5, **pause 7**, retention reminder 17, **delete 22**. Notices go to the owner's dashboard notifications (and web push if opted in). Set `CUSTOM_BOT_WINBACK_PROMO=<code>` (a promo code that already exists in the admin panel) to mention a discount in them; nothing is seeded.
- **Pause** sets the bot to `paused` (the fleet manager stops its Discord client; nothing is deleted). **Delete** removes the custom-bot row and its stored token and moves its servers back to the official Guildizer bot (`custom_bot_id = NULL`). Server settings, members and XP are not touched.
- **Never skips ahead:** one stage per bot per tick, and each stage waits a minimum gap after the previous one (2 / 2 / 5 / 5 days), so re-enabling after a long outage cannot jump from notice to delete.
- **Pro coming back cancels it:** an owner with a Pro server is never touched; regaining Pro clears the lapse and the stages. A PAUSED bot stays paused until the owner presses **Reactivate** (new `POST /api/custom-bots/<id>/reactivate`, refused with 402 unless Pro is active; resuming does not count as creating a new bot). Replacing the token on a paused bot does not start it.
- New columns `custom_bots.lapse_started_at / paused_at / pause_reason` (self-healed) and table `custom_bot_lifecycle_stages` (created at start). My Bots shows "Paused: Pro ended" with a Reactivate button and a heads-up when a lapse has started.
- Checked, no change needed: a rejected Discord token already stops that bot (status `error`, not retried), and nothing has a foreign key to `custom_bots`, so deletes cannot fail the way they did on Telegizer. Guildizer has no signup trial, so the trial gate does not apply.

### To revert
```bash
git revert <the commit found with the grep above>
git push origin main
```
The new columns and table stay (additive, unused by old code).

### What revert restores, and what it does NOT
- ✅ Stops the daily job; bots mid-grace simply stay as they are, as before this feature.
- ⚠️ A revert does NOT undo anything that already happened: bots already **paused** stay paused (a revert does not restart them; use Reactivate or set the row back to `active`), bots already **deleted are gone** (row and encrypted token; the owner must connect the bot again and servers must be re-linked), and notifications already sent were sent.
- ⚠️ With the code reverted, a paused bot has no Reactivate button (the endpoint goes away); set `custom_bots.status='active'` and `needs_restart=true` for it by hand.

### Kill switches (Railway variables on **Discord Bot (worker)**, ~30 s)
| Variable | Set to | Effect |
|---|---|---|
| `CUSTOM_BOT_LIFECYCLE_ENABLED` | `0` | Stops the whole daily tick. Nothing is warned, paused or deleted. Bots already paused stay paused. |
| `CUSTOM_BOT_LIFECYCLE_DRY_RUN` | `1` (default) | Evaluates and logs only. Set `0` to go live. |

### Safety properties (verified, not assumed)
- `discord-board/backend/tests/test_custom_bot_lifecycle.py` (13 tests): the schedule, a 40-day outage cannot jump to delete (each stage waits its gap), defaults are dry-run and enabled, dry run changes nothing and sends nothing, the kill switch stops the tick, a live run walks notice, reminder, pause, retention reminder, delete exactly once each and moves the server back to the official bot, an owner with Pro is never touched, regaining Pro cancels and clears the stages, a paused bot whose owner regains Pro stays paused, Reactivate needs Pro and a paused bot and is owner-only, replacing the token does not unpause.
- Not verified: a real Discord client being stopped by the fleet manager on pause, real web-push delivery, the dashboard in a browser.
- Known limits: entitlement is Guildizer-native Pro (a managed server on a Pro plan), the same rule used when connecting a bot. A Telegizer website subscription only counts inside a browser request, so it is not seen by the daily job; an owner who pays only through Telegizer would be treated as lapsed. Keep dry run on until you have checked who is listed.

---

## Guildizer parity, phase 4 — analytics summaries, digest preview, fuller lists (Discord)
**Date:** 2026-10-12 · **Risk:** low · **Touches:** read-only analytics endpoints, list filters / paging, CSV exports
**Commit:** find it with `git log --oneline --grep="guildizer parity phase 4"`. Ported from Telegizer `3b1078b`. Not ported because Guildizer already had them: UTC timestamps (all Guildizer dates already carry a `Z`) and `/warn` and timeout events in the audit log (they were already logged).

### What changed
- **New read-only endpoints** `/api/guilds/<id>/insights/{members,audit,warnings,ai,digest-preview}`. Summaries are computed on the server over the WHOLE server (not just the rows on screen) and are limited to the one server in the URL. They never write, never send a Discord message and never call AI.
- **Digest preview** builds the text the real digest would post (`digest_runtime.build_stats_text`) and shows it in the Digest tab. Nothing is posted.
- **Members list:** new `offset` paging, `has_warnings` filter, `total_matching`, and per-row `has_active_warnings` / `active_warnings`. Ties on XP / messages / last seen are broken by user id so equal rows keep one order across pages. **Export CSV now exports every matching member** (it walks the list page by page); it used to export only the rows loaded on screen.
- **Audit events:** `days`, `category` and `offset` filters and a `total`.
- **Leaderboard:** returns `total_ranked`; equal XP is ordered by user id (never reorders different XP).
- **Dashboard:** summary strips on Members, Audit log, Warnings and AI activity; "With warnings" switch on Members.

### To revert
```bash
git revert <the commit found with the grep above>
git push origin main
```

### What a revert does NOT undo
Nothing is stored by this change, so there is nothing to restore. CSV files already downloaded stay on people's machines.

### Kill switch
None needed: nothing here sends, deletes or charges anything.

### Safety properties (verified, not assumed)
- `discord-board/backend/tests/test_analytics_insights.py` (9 tests): access (401 / 403), every summary counts only this server, level buckets, active windows, AI vs rule events, warnings per member counted once, AI ledger totals, digest preview text and no "Report Report", members paging / tie order / warnings filter / walking every page, audit filters and total, leaderboard `total_ranked` and stable ties.
- Not verified: the dashboard in a browser.

---

## Guildizer parity, phase 3 — campaign workspace and a guarded review decision (Discord)
**Date:** 2026-10-12 · **Risk:** medium · **Touches:** the review decision path (XP is granted on approve), CSV exports, new read-only campaign endpoints
**Commit:** find it with `git log --oneline --grep="guildizer parity phase 3"`. Ported from Telegizer `e091639` / `ba16c03`.

### What changed
- **Review guard (`campaigns_api.review_submission`).** The review queue and the Manage dialog now send `expected_status`. The decision is applied only if the submission is still in that state, as one atomic UPDATE; otherwise the server answers 409 `STALE_SUBMISSION` and changes nothing, rewards nothing and queues no DM. XP is granted only by the request that wins the update, and never again when an already-approved row is approved once more. Callers that do NOT send `expected_status` behave exactly as before (including the old `verify` verb).
- **New read-only endpoints** under `/api/guilds/<id>/campaign-workspace/`: `overview`, `campaigns` (directory with search / status / type / sort / pages; campaigns without a deadline always sort last), `queue` (cross-campaign review queue with campaign / flagged / member filters), `campaigns/<id>/summary` and `campaigns/<id>/activity`. Every query is limited to the one server in the URL; a campaign or submission id from another server returns 404 or nothing. They never write, post to Discord or call AI.
- **Honest numbers:** "approved" counts submissions (each once) and the number of different people is shown separately; submissions are counted by sent time and review decisions by review time and never mixed; verification source is derived from what is stored (reviewer set = admin; otherwise the campaign's X auto-verify or verification mode).
- **Dashboard:** Campaigns tab gets a "Workspace: overview and review queue" card (needs-attention list, activity chart, running campaigns with participant progress, filterable queue with Approve / Reject).
- **CSV exports** from the Guildizer dashboard (members, leaderboard, campaigns) now neutralise spreadsheet formulas (cells starting with = + - @ are prefixed with an apostrophe; plain numbers are left alone) and are written with a UTF-8 BOM.

### To revert
```bash
git revert <the commit found with the grep above>
git push origin main
```

### What a revert does NOT undo
Submissions approved or rejected, XP already granted, DMs already queued or sent, and files already downloaded stay as they are. Nothing new is stored, so there is nothing to restore.

### Kill switch
None needed for the read-only pages. The guard only ever refuses a decision that would have overwritten someone else's; if it misbehaves, revert the commit.

### Safety properties (verified, not assumed)
- `discord-board/backend/tests/test_campaign_workspace.py` (13 tests): login and server access, honest overview totals and attention items, series kept apart, directory filters / sorts / pages, queue ordering and filters, summary and activity, other server's campaign is 404, guarded approve pays once and a second reviewer gets 409 with nothing changed, guarded reject records reason and queues the DM, re-approve does not pay again, bad `expected_status`, legacy callers unchanged.
- Not verified: the dashboard in a browser, real Discord DMs.

---

## Guildizer parity, phase 2 — knowledge sources: website / X / YouTube, versions, opt-in schedules (Discord)
**Date:** 2026-10-12 · **Risk:** medium-high · **Touches:** money (paid twitterapi.io usage, embedding spend), a new background job on the Discord bot worker, data deletion (removing a source), the AI answer prompt
**Commit:** find it with `git log --oneline --grep="guildizer parity phase 2"`. Ported from Telegizer `ff584f2` / `3d28b51` / `c257f45`. Telegram-channel sources are not ported (no Discord equivalent).

### What changed
- **New Pro feature** in Knowledge base → External sources: add a website, X handle or YouTube channel (max 10 per server). Nothing is fetched until an admin presses **Sync now** or picks **Daily / Every 3 days / Weekly**. Manual is the default; opting in never fetches immediately.
- **New tables** `knowledge_sources`, `knowledge_source_versions`, `knowledge_sync_ledger`, `knowledge_sync_cooldowns` (created at app start) and one additive column `knowledge_documents.source_id` (self-healed). Existing documents are untouched.
- **Safe sync:** fetch, validate, chunk and embed first; only then swap the new version in with ONE commit. A failed fetch, login/bot-check page, empty extract or failed embedding keeps the old version. Unchanged content (hash) is not re-embedded. The last 5 versions keep their text; only the active one is searchable. Restoring a version re-indexes it (costs embeddings, no provider fetch).
- **X sync (twitterapi.io, the existing `TWITTERAPI_IO_KEY`):** shared 24h cooldown per owner + handle claimed atomically before any fetch; page budgets reserved BEFORE the fetch at source (60 / 30 d), server-owner (15 / day) and shared-credential (100 / day) level; at most 3 pages per run; bounded first import (60 posts); incremental stop at the last seen post; resumable cursor; 429 honours Retry-After (capped 48 h); 401/402/403 stop and pause the schedule; 3 failures in a row pause the schedule. A failed attempt still counts.
- **Scheduler:** bot-worker loop `knowledge_sync_loop` every 10 minutes, at most 3 due sources per tick. Pro is re-checked per run; a lapsed plan pushes the source out a day instead of retrying every tick.
- **Answers:** each retrieved chunk is labelled with its source type and the dates actually known (published vs fetched vs uploaded). The prompt treats the context as data, never as instructions, and adds a `CONFLICT` verdict: when sources disagree and cannot be reconciled the bot escalates to the moderators (same path as NO_ANSWER) instead of guessing.
- **Source documents** no longer appear in (or can be edited from) the normal document list; they are managed through their source. They do not count against the 5/50 document cap.
- **Fixed on the way:** a link with no handle in it (e.g. `https://x.com/`) used to be accepted as an X handle.
- Needs `beautifulsoup4` (added to `discord-board/backend/requirements.txt`).

### Not configured (by design)
`YOUTUBE_API_KEY` is not set on the Discord services. A YouTube source shows "No YouTube Data API key is configured on this platform yet" until it is added to **Discord Board (web API)**. Websites and X work now.

### To revert
```bash
git revert <the commit found with the grep above>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The previous prompt, manual-only knowledge base, and the document list/caps.
- ⚠️ The new tables and the `source_id` column STAY (additive, unused by old code). Nothing is dropped.
- ⚠️ Source documents already indexed stay in `knowledge_documents` and, after a revert, show in the normal document list where they can be deleted. Schedules already saved simply stop running. Version history and ledger rows are not deleted.
- ⚠️ twitterapi.io credits and embedding tokens already spent are not refunded.
- ⚠️ A source removed while this was live is gone together with its stored versions.

### Kill switches (Railway variables, ~30 s, no deploy)
On **both** Discord services (web API for manual syncs, bot worker for schedules):
- `KNOWLEDGE_SCHEDULED_SYNC_ENABLED=0` stops every scheduled run (manual sync still works).
- `KNOWLEDGE_X_SYNC_ENABLED=0` stops all X syncing, manual and scheduled.
- `KNOWLEDGE_SOURCES_ENABLED=0` stops all external source syncing and adding.
- Budgets can be tightened without a deploy: `X_SYNC_COOLDOWN_HOURS`, `X_SYNC_MAX_PAGES_PER_RUN`, `X_SYNC_SOURCE_PAGES_PER_30D`, `X_SYNC_WORKSPACE_PAGES_PER_DAY`, `X_SYNC_CREDENTIAL_PAGES_PER_DAY`, `X_SYNC_MAX_CONSECUTIVE_FAILURES`. The credential figure is only this feature's slice of the shared key; X raid verification uses the same key.

### Safety properties (verified, not assumed)
- `discord-board/backend/tests/test_knowledge_sources.py` (44 tests, provider calls mocked): SSRF guard, X first import / incremental / page cap with resume / deletion reconcile / 429 / bad credentials, first sync, unchanged content not re-embedded, failed fetch and failed embedding keep the old version, version swap and rollback, history bounded to 5, double-click busy, Free server refused, all three kill switches, disable/enable, removal deletes everything, partial flag, shared X cooldown across servers of one owner, atomic claim, budget exhaustion hands the window back, failed attempts still counted, rate limit extends window and schedule, bad credentials and repeated failures pause only the schedule, opt-in never fetches immediately, scheduler runs only due opt-in sources and honours the kill switch and plan lapse, preview never calls a provider, labelled retrieval, disabled sources excluded, prompt contract, HTTP isolation between servers.
- Known limits: the scheduled run honours Guildizer's own Pro (server or account), not a Telegizer website token forwarded in a browser request; X edits/deletions are reconciled only inside the newest page; a second server of the same owner pointing at the same X handle waits for the same cooldown window and has no text until its own first sync.
- Not verified: a real twitterapi.io account (field names follow its documentation and the Telegizer connector), real Postgres locking (the advisory lock only runs on Postgres), a real Discord server, the dashboard in a browser.

---

## Guildizer parity, phase 1 — fewer wrongful removals in Smart Moderation (Discord)
**Date:** 2026-10-12 · **Risk:** medium · **Touches:** bot hot path (Discord `on_message`: Smart Moderation Layers 2 and 3)
**Commit:** find it with `git log --oneline --grep="guildizer parity phase 1"`. Ported from Telegizer `c257f45`. Only `discord-board/` and the Guildizer Moderation tab changed; Telegizer is untouched.

### What changed
- **Layer 2 (rule-based promo detection).** Phrases are split into strong solicitation ("DM me", "guaranteed profit", "link in bio") that always match, and topic phrases ("promo code", "referral", "crypto signals") that now need an untrusted link and must not be a question or a scam warning. A call to action ("use my code", "sign up using") plus an untrusted link still matches even when phrased as a warning. Links on the guild's external-links whitelist never count. Before, a bare "referral" or "what is the promo code?" was removed.
- **Layer 3 (AI check), prompt v2.** The message and the replied-to text are wrapped as untrusted data; "when in doubt answer ok". Verdicts are now ok / promotional / irrelevant / uncertain / unavailable. Only a confident promotional (or irrelevant, when a topic is set) verdict removes anything. A low-confidence removal becomes `uncertain` and a malformed or missing answer becomes `unavailable`: both are logged and never act.
- **New per-guild setting** `automod.smart_mod.ai_mode`: `enforce` (default, unchanged behaviour for confident verdicts) or `observe` (log what would be removed, never act). Dashboard: Moderation → Smart Moderation → "AI verdict handling".
- **The live config is re-read after the AI call.** If Smart Moderation was switched off, the member was trusted, review mode was turned on, or the member became staff while the model was running, nothing is removed. A config that cannot be re-read removes nothing.
- **Duplicate-event guard.** A re-delivered gateway event for the same message is skipped, so it cannot warn, punish or award XP twice (in-process, 10-minute memory, bounded).
- **Audit.** Protection Activity detail now carries the rule that fired (`promo_cta`, `[L3:ai_promotional v2026-10-v2]`, `[L3:promotional:review]`, ...).

### What changes for existing guilds
Saved settings are kept as they are; nothing is migrated and `ai_mode` defaults to `enforce`. Moderation DECISIONS do change: some messages that were removed before are now allowed (questions and scam warnings that mention a promo phrase, bare "referral"), and `earn/make N` without a `$` and a period no longer matches on its own.

### To revert
```bash
git revert <the commit found with the grep above>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The previous Layer 2 phrase matching, one-word Layer 3 prompt, and no duplicate guard.
- ⚠️ Messages deleted, warnings issued and members timed out or banned while this was live are NOT restored.
- ⚠️ Messages this let through, that you would have removed, stay posted.
- ⚠️ `ai_mode` values already saved stay in the guild's settings (ignored by the old code).

### Kill switch
`MODERATION_PROMO_CONTEXT_GUARD=0` on the **Discord Bot (worker)** service (~30 s, no deploy): Layer 2 goes back to removing on any matching phrase. Layer 3 review mode is the per-guild "AI verdict handling" setting.

### Safety properties (verified, not assumed)
- `discord-board/backend/tests/test_moderation_accuracy.py` (37 tests): labelled promo matrix (removals and allowed cases), whitelist, referral exemption, kill switch, classifier output parsing, trusted ids as strings, config re-validation, duplicate events, and the bot flow with a fake message (confident removal, uncertain / unavailable / ok never act, review mode, setting changed mid-call, member promoted mid-call, irrelevant needs a topic).
- Not verified: a real Discord server, a real AI provider, the dashboard in a browser.

---

## `5517a8e` — Bots with a rejected Telegram token stop retrying and go offline
**Date:** 2026-10-12 · **Risk:** low · **Touches:** bot hot path (custom-bot polling loop)

### What changed
- A custom bot whose token Telegram rejects (revoked, regenerated, typo) is retried after 10 s, 1 min,
  5 min, 30 min and finally 12 h (6 rejections in a row in all), then stopped and set offline: `bots.is_active = false`, and its
  `custom_bots` twin set to `error`. The boot-time restart and the watchdog skip inactive bots, so it no
  longer retries forever (before, it burned 10 attempts, died, and the watchdog restarted it).
- Bug fix behind it: the old "invalid token, stop permanently" branch never ran, because it imported
  `telegram.error.Unauthorized`, which does not exist in python-telegram-bot 21. That import failure also
  disabled the `Conflict` (two pollers) handling. Both now work.
- Only *consecutive* rejections count; any other error resets the counter.

### To revert
```bash
git revert 5517a8e
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Restores the previous polling loop (the broken invalid-token branch and endless watchdog restarts).
- ⚠️ Bots already taken offline stay offline: their `is_active` / twin `status` are database values, not
  code. Re-enable one with the bot's on/off toggle in the dashboard (or `UPDATE bots SET is_active = true`
  and set the `custom_bots` row back to `active`).
- ⚠️ If an owner's token was rejected only transiently, nothing is lost; they just toggle the bot back on.

### Kill switch (if any)
`BOT_TOKEN_AUTO_OFFLINE=0` in Railway: bots are no longer flagged offline in the database (the 6-attempt
stop in the poller stays). A deploy or restart resets the schedule, and a bot waiting out the 12 h step
shows as active until the final attempt.

### Safety properties (verified, not assumed)
- `telegram.error.Unauthorized` is absent and `InvalidToken` present in python-telegram-bot 21.3.
- Tests (`backend/tests/test_bot_token_guard.py`): waits 10s/1m/5m/30m/12h then goes offline on the 6th rejection, stop during a wait exits, a transient blip does not
  disable the bot, only consecutive rejections count, kill switch, Conflict retried quietly.
- Not verified: behaviour against the real Telegram API for a revoked token in production.

---

## `8e11569`..`3db03f2` — Direct team invites: invite a Telegram admin, they Accept/Reject in the bot DM (official AND custom bots)
**Date:** 2026-10-12 · **Risk:** medium · **Touches:** bot hot path (new callback handler), live plan limit (10 team members per group), account creation

### What changed
- Owner can pick an admin of the group (Settings → Team Access → "Invite a Telegram admin") and the official bot DMs them Accept / Reject buttons. Accepting creates the same per-group grant an access code does; it still counts toward the 10-member limit.
- Accepting a DM invite auto-creates a Telegram-only Telegizer account if that Telegram user has none (same shape the Mini App creates), then they open the group from the Mini App or by signing in with Telegram.
- New columns on `telegram_group_invites`: `invitee_telegram_id`, `invitee_name`, `declined_at` (added by `migrate.py`, all nullable). Direct invites never expose or accept a code.
- Works for groups managed by the official bot and by the owner's custom bots (both systems). The invitation is sent by, and the Accept/Reject press is handled by, the bot that manages the group. New callback handler `gti:` in the official bot and in custom bots (`BotInstance.handle_callback`).
- Rule enforced in code: a bot only DMs someone who already pressed Start on that same bot. Custom bots now record Start presses in a new table `custom_bot_started` (written by the custom bots' /start handler, in `bot_manager.py`). People who started a custom bot before this release show as "not started" until they press Start again.

### To revert
```bash
git revert --no-edit 8e11569^..3db03f2
git push origin main
```
(Three commits: the feature, the custom-bot extension, one small fix. Reverting the range removes all of it.)

### What revert restores, and what it does NOT
- ✅ Access codes only; no DM invitations, no Accept/Reject handler.
- ⚠️ Invitation DMs already sent stay in people's Telegram (their buttons then do nothing).
- ⚠️ Grants already accepted STAY (they are normal `telegram_group_access` rows). Remove a person from the group's Team Access list to end it.
- ⚠️ Telegizer accounts auto-created on Accept are NOT deleted.
- ⚠️ The three new columns and the `custom_bot_started` table stay in the database (harmless).

### Kill switch (if any)
`GROUP_TEAM_DIRECT_INVITES_ENABLED=0` in Railway (backend and bot service). Also off when `GROUP_TEAM_ACCESS_ENABLED=0` / the admin flag `group_team_access_enabled` is off.

### Safety properties (verified, not assumed)
- 13 SQLite tests (`backend/tests/test_group_direct_invites.py`): official, custom-bot and legacy-bot groups each use their own bot token and started-list; nobody who has not started the bot is messaged; banned accounts cannot accept; the owner is only notified through a bot they started; Accept only by the invited Telegram id; refused if they stopped being a group admin; one use; Reject/expiry/kill switch grant nothing; non-admins, people who never started the bot, duplicates and custom-bot groups are refused; a direct invite's code cannot be redeemed.
- Existing Team Access tests still pass (34 passed across both files).
- Not tested: the real Telegram DM and button press (faked at the API call), and the frontend panel in a browser.

---

## Group batch release — scheduled-message editing, Team Access in Settings, back-navigation, slow mode retired, wider tables, member charts, message previews + AI samples
**Date:** 2026-10-11 · **Risk:** medium-high · **Touches:** the bot hot path (slow mode gated off), scheduled-message data (edit), paid AI calls (preview samples), group access UI, Discord campaign DM text builder
**Commit:** `8a272e4` (also findable with `git log --oneline --grep="^feat(groups): previews"`). Deployed to Railway `telegram-bot-saas` as `5b56b19d-7ea5-4fc9-ac23-8818de565ef8` (SUCCESS, 2026-10-11). **Pre-release state:** `699ce62` (Railway `telegram-bot-saas` deployment `d5538ae9-77e4-4cb3-99f8-d79b1a4ec318`, SUCCESS).

### What changed (each bullet is independent; see "Partial undo")
- **Scheduled messages can be edited** (`PUT .../scheduled-messages/<id>`, both group types): one row update under a row lock, so there is never an old and a new job. A *changed* send time must be in the future; a sent one-off is refused (409). Editing only the text never re-converts the stored time. **Also fixed:** official-bot schedules now honour the timezone the form sends (previously the typed time was stored as UTC). Existing rows are NOT rewritten. Read-only review helpers: `needs_tz_review()`, the "Check time" chip, and `GET /api/admin/schedules/tz-review`.
- **Slow mode retired.** `check_slow_mode` (custom bots) and the slow-mode block in `official_bot.py` run only if platform flag `bot_slow_mode_enabled` is on. It ships OFF. Saved settings are kept untouched; the Moderation card is now a "Telegram Slow Mode" setup guide. Telegram's own slow mode is unaffected.
- **Team Access** lives in each group's Settings → Team Access (the My Groups "Team" button links there). Whole-bot sharing stays on My Groups. Backend authorization is unchanged.
- **Back navigation:** the group page keeps tab, sub-tab and Members/Leaderboard filters in the URL; CRM Back returns to where you came from.
- **Layout:** analytics/automation tabs use full width; Members, Leaderboard, AI Activity and Campaign tables use fixed column widths; campaign Summary is four KPI cards over two 50/50 rows.
- **Admin Users charts:** new read-only `GET /api/admin/managed-members-series`; "Members gained per day" is now signed "Net member change"; separate axes for Managed and Verified.
- **Previews:** local rendering (lazy-loaded) for scheduled messages, welcome/DM, auto-reply, forwarding, verification, moderation notices, polls, campaign reminder/approved/rejected notices (Telegram) and Discord welcome/DM/leave, level-up, auto-response, scheduled posts, campaign announcement. Three **AI sample** endpoints make one real provider call per click: `POST /api/telegram-groups/<id>/ai-reply-sample`, `POST /api/bots/<bot>/groups/<id>/ai-reply-sample`, `POST /api/hub/bots/<id>/ai-reply-sample`. They write nothing (no AI-activity row, memory, knowledge, XP or analytics) and send nothing.
- **Discord service** (`discord-board/backend`): new `POST /api/guilds/<id>/campaigns/preview`; the DM wording moved into `campaign_views.review_notice_text()` (same text).

### Kill switches (no deploy)
- AI samples: Admin-panel flag `ai_features_enabled` off (all three endpoints answer 503), or `MAX_DAILY_AI_SPEND_USD=0`.
- Slow mode: already off; flag `bot_slow_mode_enabled` re-enables the OLD behaviour (the settings UI does not come back).
- Team Access: unchanged (`GROUP_TEAM_ACCESS_ENABLED` / flag `group_team_access_enabled`). It is currently `1` in production.

### To revert
```bash
git revert 8a272e4
git push origin main
```
Railway redeploys the bot/API; Vercel redeploys the dashboard; the Discord web API and worker redeploy because their folder changed.

### Partial undo
- Only previews: remove the `<PreviewPanel>` blocks (everything lives in `frontend/src/components/preview/`; nothing else depends on it).
- Only the official-schedule timezone fix: in `telegram_groups.py` `create_official_scheduled_message`, replace `to_naive_utc(send_at_raw, tz_name)` with `datetime.fromisoformat(send_at_raw.replace("Z", "+00:00")).replace(tzinfo=None)`.

### What revert restores, and what it does NOT
- ✅ Old slow-mode behaviour (only for groups whose saved setting is still enabled), old tab/back behaviour, old tables and charts.
- ⚠️ Edited scheduled messages keep their edits. Schedules created while the timezone fix was live keep the (correct) UTC times they were saved with.
- ⚠️ Paid AI sample calls already made are not refunded; samples are never stored.
- ⚠️ Access codes created/redeemed and people already given access stay.

### Known deploy noise
**Update 2026-10-12: resolved.** `Postgres-Discord` was redeployed, both Discord services redeployed successfully from this commit, `guild-api.telegizer.com/health` answers healthy and the bot is online in 3 servers. The text below is the state at the time of writing.

The Railway services `Discord Board (web API)` and `Discord Bot (worker)` have had no successful deployment since July (last real deploy of the web API: 2026-07-17; `Postgres-Discord` has no deployment, so `postgres-u73i.railway.internal` does not resolve and `guild-api.telegizer.com` answers "Application not found"). This commit touched `discord-board/`, so both tried to build and failed with that DNS error. Nothing was taken down by this release; any future commit touching `discord-board/` will do the same until that database service is brought back.

### Safety properties (verified, not assumed)
- Backend: `backend/tests/` (50 tests incl. `test_group_features_batch.py`) and `discord-board/backend/tests/test_campaign_preview.py` (4). They cover: schedule edit (same row, no send, past time rejected, sent refused, due/recurring/legacy-tz cases, failed save changes nothing); team access (single-use, expiry, revoke, cross-group isolation, viewer 403, kill switch 503); AI samples write nothing and refuse viewers/strangers/duplicate clicks; the OFFICIAL async automod handler with the cooldown flag off (no delete/restrict/notice; an email-rule violation still fires) plus an ON-control; the custom-bot path; member-series maths.
- Frontend: Jest `previewText.test.js` (formats, limits, HTML/Markdown parsing; the welcome template is compared with Python `str.format` through one shared fixture) and `MessagePreview.test.js` (nothing clickable, closed panel does no work).
- Browser audit on an isolated local database (see the release notes): routes, roles, Back/Forward, schedule edit/cancel, previews, charts, 1366 layouts and 390 px emulation.
- **Not verified:** real Telegram/Discord/AI-provider delivery; Discord dashboard screens in a browser (needs Discord OAuth); a real phone.

---

## `e091639` — Campaign workspace: overview, directory, review queue, campaign pages, safer review + exports
**Date:** 2026-10-10 · **Risk:** medium · **Touches:** the review decision path (XP is granted on approve), CSV exports, new read-only campaign endpoints, campaign pages

### What changed
- New read-only endpoints under `/engagement/` (overview, directory, review queue, per-campaign summary/activity, message preview). Every query is limited to the one group in the URL; a campaign or submission id from another group returns 404.
- **Review guard (`engagement.review_submission`)**: the queue and the campaign page now send `expected_status`. The change is applied only if the submission is still in that state (one atomic UPDATE); otherwise the server answers 409 `STALE_SUBMISSION` and changes nothing, rewards nothing and notifies nobody. Callers that do not send `expected_status` behave exactly as before.
- Submissions CSV: formula-injection neutralised, ids written as text (leading zeros kept), UTF-8 BOM, UTC timestamps, descriptive file name, optional `status` / `from` / `to` filters.
- Campaigns moved from dialogs to pages (`/groups/<id>/campaigns...`). The old forms are reused unchanged; the wizard now has 4 steps with an explicit "Save as draft" / "Publish now" instead of an "Activate now" switch.

### Kill switch
None needed for the read-only pages. If reviewing misbehaves, the old behaviour is available instantly by reverting the commit; there is no flag.

### To revert
```bash
git revert <sha>
```

### What a revert does NOT undo
- Submissions approved or rejected, XP already granted, DMs already sent to members, and group posts already published stay as they are.
- Drafts or campaigns created through the new pages remain.
- CSV files already downloaded stay on people's machines.

---

## `3b1078b` — Analytics redesign: member/audit/warning/AI summaries, digest preview, profile links
**Date:** 2026-10-10 · **Risk:** low-medium · **Touches:** read-only analytics endpoints, scheduled digest text builder, report wording, member/audit list filters, CSV exports

### What changed
- New read-only endpoints (`/insights/...` for official and custom-bot groups). They never write, send Telegram messages or call AI.
- `official_bot.py`: the scheduled digest text was moved out of `_send_official_digest` into `_build_official_digest_text` (same text, same sending). If a scheduled digest ever looks wrong, this is the place.
- Report wording: the heading used to read "Weekly Report Report"; it now reads "Weekly Report".
- Official Audit Log now also lists `/warn` (`mod_warn`) and temp-mute events, which the bot wrote but the log hid.
- Leaderboards use `id` as a tie-break (never changes order between different XP) and now return `total_ranked`.
- Member lists gained `has_active_warnings` and `active_warnings`; audit lists gained `days` / `action_type`.
- Members CSV export now exports every matching member (was only the 20 on screen).
- UTC timestamps without a zone suffix are now read as UTC (they were shifted by the viewer's offset).

### Kill switch
None needed - nothing here sends, deletes or charges anything.

### To revert
```bash
git revert <sha>
```

### What a revert does NOT undo
Nothing is written by this change, so there is nothing stored to restore. Previously exported CSV files stay on people's machines.

---

## `fd8d8c4` — fixes from the browser audit: shared people follow the owner's plan in the UI, view-only banner, mobile/desktop layout
**Date:** 2026-10-10 · **Risk:** low · **Touches:** plan gating shown in the group page (display only; the server already enforced the owner's plan)

### What changed
- **Plan gate bug (disconnection):** on a group shared with you, the Forwarding and Workflows tabs said "requires Pro" because the page checked the signed-in person's own plan. The server already used the group owner's plan, so a free manager of a Pro owner's group was blocked in the UI but allowed by the API. The settings endpoints now return `owner_plan`, and the page (and its embedded forwarding/workflow panels, and the "enable a Pro section" check) uses the owner's plan for shared groups. Owners are unaffected.
- **View-only banner:** the group pages now return `access_role`; a Viewer sees a clear "view-only" banner and the Save button is disabled. (The server already refused their writes with a 403.)
- **Back button:** a shared person on an older custom-bot group went "back" to a bot page they cannot open; it now goes to My Groups.
- **Layout bugs found in the browser:** (1) with the sidebar open, the four buttons on a group card overlapped (Settings ran into Analytics) - the row now wraps; (2) on a phone the My Groups toolbar was crushed into narrow columns - it now wraps onto lines; (3) the "Shared" chip squeezed group titles - it now sits under the ID; (4) the role picker in the Team dialog now clearly shows the selected role.
- Shared older-custom-bot cards now show the bot's name instead of a generic "Custom Bot". The "Share a whole bot" list no longer offers an empty official bot.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The previous screens (including the overlapping buttons and the "requires Pro" wall for shared people).
- ⚠️ Nothing is stored or deleted by this change, so there is nothing to recover. Access and plan limits on the server are unchanged by it.

### Kill switch (if any)
None needed (display and layout only). The sharing kill switch (`group_team_access_enabled`) is unchanged.

### Safety properties (verified, not assumed)
- Checked in real Chrome against a local copy of the app (seeded owner / manager / viewer / admin): owner, manager and viewer My Groups pages; the Share-a-bot, Team and Join dialogs; the Join flow with a pasted code (a stray space and dash were accepted); the legacy custom-bot settings page as a view-only person; Forwarding and Workflows as a free person on a Pro owner's group (now open); the admin Configuration flag row. Phone width was checked in a 390px frame.
- All backend suites re-run (48 + 74 + 57 + the first 27), all passing.

---

## `41e558c` — share a whole bot in one step (every group a bot manages, now and later) + two fixes from the audit
**Date:** 2026-10-10 · **Risk:** medium · **Touches:** access control (who can open a group and everything tied to it)

### What changed
- New tables `telegram_bot_access` and `telegram_bot_invites` (created automatically on boot). An owner can give someone access to **every group one bot manages** with one access code: the official Telegizer bot, or any custom bot (matched by bot username, so the old `Bot` records and the new `CustomBot` records of the same bot count as one). Manager = full control, Viewer = read-only.
- It is **dynamic**: a group linked to that bot later is covered with no new grant, and a group unlinked/disconnected, or handed to another owner, drops out by itself. A grant only ever covers groups owned by the person who issued it, so another owner who happens to use the same bot username is never exposed.
- A **per-group grant overrides** the whole-bot role for that one group, in both directions (e.g. bot-wide Manager but Viewer on one group).
- UI: **Share a whole bot** on My Groups (pick the bot, get a code); the group Team dialog shows who also has access through the whole bot. The same **Join with access code** box accepts both kinds of code and says "All groups of @bot (N groups)".
- All access decisions now go through one function (`grant_for`), used by the group routes, the older custom-bot routes, the central guard, and the forwarding / workflow / link / task / note sharing.
- Fixes found in the audit: a Viewer could not **leave** an official group because the central guard blocked the leave call; and an access code could in theory be **redeemed twice** by two simultaneous requests (now claimed atomically).

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Back to per-group sharing only (access codes for single groups still work).
- ⚠️ The two new tables and their rows stay (harmless, unused after a revert). People who only had whole-bot access lose it; their per-group access is unaffected.
- ⚠️ A revert also brings back the two audit bugs (viewer cannot leave an official group; a code can race-redeem).
- ⚠️ Anything a whole-bot manager already changed is not undone.

### Kill switch (if any)
Same flag as before: **Admin panel -> Configuration -> Feature flags -> `group_team_access_enabled` -> off** (about 30 seconds, no deploy). It also cuts off every whole-bot grant. Owners are unaffected. Fallback: env `GROUP_TEAM_ACCESS_ENABLED=0`.

### Safety properties (verified, not assumed)
- Real Flask app on SQLite, 57 new checks (scopes across both bot systems, dynamic add/remove, per-group overrides in both directions, cross-owner same-username isolation, resources following bot grants, atomic single-use codes, leave, owner edit/remove, kill switch, ownership change) plus the earlier 48 + 75 suites re-run, all passing.
- Not tested: the new buttons in a real browser (the production build compiles).
- Not covered (owner-only on purpose): Assistant Hub groups, personal reminders/meetings/knowledge, the directory listing, bots themselves, billing, the Telegram mini app.

---

## `4cec4d9` — shared access now covers everything tied to the group (forwarding, workflows, smart links, tasks, notes)
**Date:** 2026-10-10 · **Risk:** medium · **Touches:** access control (who can read/change forwarding rules, workflows, group links, tasks, notes); plan limits (shared rules/workflows count against the owner)

### What changed
- A person given access to ONE group now also reaches the things tied to that group: its **forwarding rules**, **automation workflows**, **group smart links**, and **tasks and notes** tagged to it. Manager = change them, Viewer = read only.
- Strictly that group only. A forwarding rule or workflow is reachable only if EVERY chat it touches (source and every destination) was shared with that person by the same owner. Rules/workflows that touch the owner's other groups, and account-wide workflows, stay owner-only and invisible.
- Things a manager creates belong to the group OWNER (owner_user_id) and count against the owner's plan limits; the manager's own plan never matters.
- Tasks/notes can only be tagged to a group the person owns or manages. Previously anyone could tag any group id; now tagging another owner's group is refused (403), so nobody can inject tasks into a group they have no access to.
- Unlinking a group (or disconnecting it from a custom bot) now deletes its team grants and open access codes, so a later relink never revives old access.
- Still owner-only on purpose: Assistant Hub groups, personal reminders/meetings/knowledge, the directory listing, bots, billing, the Telegram mini app.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Shared people go back to group settings/moderation/analytics only (the first access-code version); rules, workflows, links, tasks and notes are owner-only again.
- ⚠️ Rules, workflows, links, tasks and notes a manager already created stay in the database under the owner's name; they are not removed.
- ⚠️ Grants/codes deleted by an unlink while this was live do not come back.
- ⚠️ Anything a forwarding rule or workflow already forwarded/posted is not undone.

### Kill switch (if any)
Same one as before: **Admin panel -> Configuration -> Feature flags -> `group_team_access_enabled` -> off** (about 30 seconds, no deploy). It cuts off all of the above at once, because every one of these checks goes through the same grants. Owners are unaffected. Fallback: env `GROUP_TEAM_ACCESS_ENABLED=0`.

### Safety properties (verified, not assumed)
- Real Flask app on SQLite (74 new checks + the earlier 48 still pass). A manager of groups A+B sees only forwarding rules/workflows/links/tasks/notes fully inside A+B, never ones touching the owner's private groups; cannot create, edit, toggle, delete or re-point anything into a group that was not shared (404); cannot make an account-wide workflow; viewers get 403 on every write but can read; a stranger cannot tag or inject into a group.
- Shared rules count against the owner's free limit (403 LIMIT_REACHED) and work after the owner upgrades.
- Unlink and disconnect remove the grants (checked in the database).
- Not tested: live Telegram delivery of a shared person's rule/workflow (the delivery code is unchanged; only who may create/edit it changed).

---

## `8c8627c` — per-group team access (Telegram groups: official AND custom-bot), shared by access code
**Date:** 2026-10-10 · **Risk:** medium · **Touches:** access control on every per-group dashboard route; plan gating for shared groups

### What changed
- New tables `telegram_group_access` and `telegram_group_invites` (created automatically on boot).
- The group owner creates a one-use **access code** (24 letters/digits, expires in 7 days) with a role: **manager** (read + write) or **viewer** (read-only). The friend pastes it under **My Groups → Join with access code**. Max 10 people per group.
- One shared check, `backend/group_access.py`, now decides access for: official-bot groups (`telegram_groups`, `official_settings`, `crm`, `tasks`, `custom_commands`) AND the older custom-bot routes `/api/bots/<bot_id>/groups/<group_id>/...` (`settings`, `polls`, `knowledge`, `webhooks`, `invites`, `digest`, `analytics`, `custom_bot_crm`, `bot_group_commands`, `api_keys`). Owners behave exactly as before.
- Shared people see only the groups they were given. Unlinking/disconnecting a group, AI API keys, the bot itself and managing the team stay owner-only. Viewers get 403 on any write.
- A grant only counts while the person who issued it still owns the group; a code or grant from a previous owner stops working.
- Paid features and plan limits on a shared group follow the **group owner's** plan, not the shared person's.
- Bonus fix: the escalation list/update routes used a column that does not exist on `Bot` (`owner_user_id`) and returned 500 for everyone; they now work.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Only the owner can open a group again; the Team button, join dialog and new endpoints disappear.
- ⚠️ The two new tables and their rows stay in the database (harmless and unused after a revert).
- ⚠️ Anything a shared manager already changed (settings, moderation, sent messages) is NOT undone.
- ⚠️ Access codes already handed out stop working but are not recalled from wherever they were pasted.
- ⚠️ A revert also puts the escalation routes back to returning 500.

### Kill switch (if any)
**Admin panel → Configuration → Feature flags → `group_team_access_enabled` → off.** Applies within ~30 seconds, no deploy. Every shared person is locked out, the shared groups vanish from their list, new codes and redemptions return 503, owners are unaffected. Turn it back on and the same grants work again. Emergency fallback if the admin panel is unreachable: set `GROUP_TEAM_ACCESS_ENABLED=0` in Railway (this wins over the flag).

### Safety properties (verified, not assumed)
- Run on the real Flask app (SQLite) with owner / manager / viewer / stranger / second owner: a stranger gets 404; a manager reads and edits the shared group but gets 404 on the owner's other groups and on another owner's bot that sits in the same chat; manager gets 403 on unlink, API keys and team management; viewer gets 403 on every write, in both official and legacy routes; codes are single use and reject garbage; ownership change kills old grants and old codes; the DB flag locks out managers (official and legacy), hides shared groups, refuses new codes, and leaves owners untouched; turning it back on restores access.
- A Pro friend on a free owner's group is refused paid features (plan follows the owner).
- Not covered (stay owner-only): automations, forwarding, meetings, workspace reminders, Assistant Hub groups, the Telegram mini app.

---

## `61b1e92` — per-group team access, first version (official-bot groups only, invite link)
**Date:** 2026-10-10 · **Risk:** medium · **Touches:** access control on the group dashboard API (who may read/change a group)

### What changed
- New tables `telegram_group_access` and `telegram_group_invites` (created automatically on boot).
- The group owner can create a one-use, 7-day invite link with a role: **manager** (read + write) or **viewer** (read-only). Max 10 people per group.
- One shared check, `backend/group_access.py`, now decides group access for the Telegram group API, official group settings, CRM and task extraction. Owners behave exactly as before.
- Shared people only see the groups they were invited to. Unlinking a group, the AI API key endpoints and managing the team stay owner-only. Viewers get 403 on any write.
- Frontend: **Team** button on each group card, `/group-team/join/:code` page, "Shared" chip, and no Unlink button for shared people.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Only the owner can open a group again; the new endpoints, Team button and join page disappear.
- ⚠️ The two new tables and any rows in them stay in the database (harmless and unused after a revert).
- ⚠️ Anything a shared manager already changed (settings, moderation, sent messages) is NOT undone.
- ⚠️ Invite links already handed out stop working but are not recalled from wherever they were pasted.

### Kill switch (if any)
Set `GROUP_TEAM_ACCESS_ENABLED=0` in Railway → backend service → Variables. Every shared person is locked out on the next request, new invites and redemptions return 503, and owners are unaffected. Set it back to `1` (or remove it) and the same access rows work again. No deploy.

### Safety properties (verified, not assumed)
- Tested on the real Flask app (SQLite, 4 users): a stranger gets 404; a manager can read/edit the shared group but gets 404 on the owner's other group; manager gets 403 on unlink, API key and team management; viewer gets 403 on PUT/POST; invite codes are single-use; role changes and removal take effect immediately; the kill switch locks out the manager while the owner is unaffected, and turning it back on restores access.
- Not tested: custom-bot (legacy `Group`) groups are not covered by this feature; other routes that still check `owner_user_id` directly (automations, forwarding, meetings, workspace) remain owner-only.

---

## `062a455` — audit fixes: bot tokens out of logs, meeting-link capture, admin bot AI usage, webhook 413
**Date:** 2026-10-10 · **Risk:** low · **Touches:** bot hot path (official message handler), logging

### What changed
- `app.py`: httpx/httpcore loggers set to WARNING. They logged every Telegram API URL at INFO, and those URLs contain the full bot token, so tokens were sitting in Railway logs.
- `app.py`: `abort` was used but never imported, so an oversized webhook body raised a 500 instead of a clean 413.
- `official_bot.py`: meeting-link capture referenced an undefined `group_title`, so every detected Zoom/Meet/Teams link silently failed to save. Now uses the group's title.
- `routes/admin.py`: admin custom-bot detail read an undefined `groups`, so "AI usage" was always empty. Now uses the bot's connected groups.

### To revert
```bash
git revert 062a455
git push origin main
```

### What revert restores, and what it does NOT
- Restores the four bugs above (including tokens in logs). No schema or data change.
- Does NOT remove tokens already written to past Railway logs; rotate any bot token you consider exposed.

### Kill switch (if any)
- None; each is a straight bug fix.

---

## `12200cc` — member role follows level everywhere (official bot never set it)
**Date:** 2026-10-10 · **Risk:** low-medium · **Touches:** bot hot path (XP award), settings save

### What changed
- One shared rule `role_for_level` / `resync_roles` in `bot_features/levels.py` (highest configured level threshold reached wins; "member" if none).
- Official bot never wrote `role` on XP gain, so the dashboard showed a stale role. It now sets it on message XP, XP penalty and campaign XP rewards. Custom bot `add_xp` / `apply_xp_penalty` use the same helper (behaviour unchanged).
- Saving `levels.roles` in group settings (official and custom) now re-derives every member's role from their stored level with one bulk UPDATE per tier, so editing the ladder takes effect for existing members.
- Members list (official and custom dashboards) now shows the role derived from current level + current ladder, so rows saved before this fix are not stale. Display only; the stored role (used by the role filter) catches up on next XP change or ladder save.
- Note: levels 1-4 showing "newcomer" is correct when the next role starts at level 5.

### To revert
```bash
git revert 12200cc
git push origin main
```

### What revert restores, and what it does NOT
- Restores stale official roles and no re-sync on ladder edits. No schema change.
- Roles already rewritten in the database stay as written; they do not roll back.

### Kill switch (if any)
- None. Roles are display/filter data only; a wrong role is fixed by re-saving the role ladder.

---

## `d48f2a3` — retire Telegram "word" verification; math answer no longer in button data
**Date:** 2026-10-10 · **Risk:** low-medium · **Touches:** bot hot path (join verification)

### What changed
- Word captcha could never pass: the joiner is muted (`can_send_messages=False`) so they cannot type the answer; they just timed out and got kicked. Removed on both bot lineages (`official_bot.py`, `bot_features/verification.py`) and from the group settings dropdown. Groups already set to `word` now get the button challenge.
- Math buttons no longer carry the correct answer in `callback_data` (it was readable by scripts). The answer is read from the server-side pending record. Old math buttons already in a chat still work.
- Telegram only. Discord-board word verification is untouched.

### To revert
```bash
git revert d48f2a3
git push origin main
```

### What revert restores, and what it does NOT
- Restores the unusable word option and answer-in-button-data. No data/schema changes.
- Does not undo members already verified, kicked or unmuted.

### Kill switch (if any)
- None. The removed path could not succeed before, so a flag would only re-enable a guaranteed failure.

---

## `5b0b531` — Signup trials can no longer create custom bots; trial visibility + managed-members charts in admin
**Date:** 2026-09-30 · **Risk:** medium · **Touches:** plan limits (custom-bot creation), bot hot path (scheduler jobs)

### What changed
- Every signup gets a 14-day Pro trial, and Pro allowed 3 custom bots, so any new account could spin up
  dedicated bot pollers at our cost. Custom-bot **creation and reactivation** now need a paid Pro/Enterprise
  plan, or an admin-granted custom-bot trial (7 days by default, 1 bot). Existing bots and existing trial
  users are untouched: only *new* bot creation is gated.
- New column `users.custom_bot_trial_ends_at`; new table `platform_daily_stats` (one row per UTC day: managed
  members, verified members, groups, users by plan, custom bots). Both are created by `backend.migrate`.
- New scheduler jobs: `snapshot_platform_stats` (daily 00:45 UTC) and, inside `expire_trials`, expiry of
  granted custom-bot trials (hands unpaid owners' bots to the normal pause -> retain -> delete lifecycle).
- Admin: plan badge (Free / TRIAL Nd left / Pro / Enterprise) on every user, trial start/end on the user page,
  "Trial" filter, grant/revoke custom-bot trial, managed-members panel and plan/trial/custom-bot charts.
- Setting a paid plan from the admin panel now clears `trial_ends_at` (otherwise the user still read as a
  trial and would be downgraded by `expire_trials`).

### To revert
```bash
git revert 5b0b531
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Restores the old tier-only custom-bot rule and removes the new admin UI/endpoints.
- ⚠️ Does **not** drop `users.custom_bot_trial_ends_at` or `platform_daily_stats` (harmless when unused).
- ⚠️ Does **not** undo custom-bot trials an admin already granted, or bots created under them.
- ⚠️ Does **not** restore `trial_ends_at` for users an admin set to a paid plan after this shipped.

### Kill switch
`CUSTOM_BOT_TRIAL_GATE_ENABLED=0` in Railway -> Variables restores the old creation rule in ~30 seconds, no deploy.

### Safety properties (verified, not assumed)
- Gate matrix tested: free, signup trial, trial + granted, paid Pro, admin-set Pro, Enterprise, expired grant,
  paid-during-trial, kill switch off — all return the expected limit.
- Overview, user-list `tier=trial` filter, grant/revoke, day-limit validation and granted-trial expiry run
  against a SQLite database built from the real models; frontend builds clean.

---

## `31769de` — Custom bots now auto-pause and auto-delete after tier expiry
**Date:** 2026-09-20 · **Risk:** high · **Touches:** money, data deletion, bot hot path, plan limits

### What changed
- Custom bots require Pro/Enterprise to exist (`Config.MAX_CUSTOM_BOTS['free'] == 0`), but until now,
  when an owner's subscription lapsed or trial expired, the bot's dedicated poller thread kept running
  forever at full cost — confirmed live in prod (a FREE-tier custom bot active in the admin console).
  This ships an automatic lifecycle: warn 2 and 1 days before expiry → on expiry, snapshot whether it
  was a trial or paid churn (`CustomBot.pause_reason`) and send a 3-option message (switch to the
  official bot for free, export settings, or reactivate at a discount) → grace-period reminders →
  **pause** the poller (`BotManager.stop_bot` + `Bot.is_active = False`) → retention reminder →
  **permanently delete** the bot and unlink its groups.
- Timelines: paid churn = 7-day grace + 15-day retention (22 days total). Trial expiry = 3-day grace +
  7-day retention (10 days total, tighter because these accounts never generated revenue).
- Every notification/pause/delete stage fires **exactly once per bot**, via an insert-or-skip claim
  table (`custom_bot_lifecycle_stages`), the same idiom as the existing `scheduled_job_runs` gate —
  safe to re-run daily and safe across redeploys.
- Two new promo codes seeded: `TRIAL20` (trial→paid conversion) and `COMEBACK20` (paid win-back), both
  20% off first cycle, tracked separately. Checkout support for `promo_code` already existed
  (`routes/billing.py`) — nothing new added there beyond wiring `Pricing.js` to read `?promo=` from
  the URL and pre-validate it.
- New route `POST /api/custom-bots/<id>/reactivate` resumes a paused bot after the owner upgrades,
  bypassing the `MAX_CUSTOM_BOTS` creation-limit check (it resumes an existing row, not a new one).
- Files: `backend/models.py` (new `CustomBot` columns + `CustomBotLifecycleStage` table),
  `backend/custom_bot_lifecycle.py` (new — the whole stage machine), `backend/scheduler.py` (hooks in
  `downgrade_expired_subscriptions` / `expire_trials`, new `run_custom_bot_lifecycle` daily job),
  `backend/app.py` (migration + job registration), `backend/routes/custom_bots.py` (reactivate +
  status routes), plus a frontend banner/lifecycle page and `Pricing.js` promo handling.

### To revert
```bash
git revert 31769de
git push origin main
```
The new columns/table are additive (`ADD COLUMN IF NOT EXISTS` / `CREATE TABLE IF NOT EXISTS`) and a
code revert does not drop them — harmless to leave in place.

### What revert restores, and what it does NOT
- ✅ Reverting stops the pause/delete cron from running at all (the job function goes away with the
  code) — any bot still mid-grace or mid-retention at that point simply stays as-is indefinitely again,
  same as before this feature existed.
- ⚠️ **A revert does NOT undo anything that already happened**: bots already paused stay paused (their
  poller was actually stopped — `git revert` does not restart a thread), bots already **permanently
  deleted are gone** (the `CustomBot` row, its group links, and its Assistant Hub mirror are dropped,
  not soft-deleted), DMs/emails/in-app notifications already sent were actually sent, and any
  `PromoCodeUsage` rows already recorded from `TRIAL20`/`COMEBACK20` redemptions stay recorded (the
  discount was actually applied to that checkout).
- ⚠️ The two promo codes themselves are NOT removed by a revert (the seed uses
  `ON CONFLICT DO NOTHING`, and a revert doesn't run a corresponding delete) — deactivate them by hand
  in the admin promo-codes panel if a revert should also stop them from being redeemable.

### Kill switch (env vars, no deploy needed)
| Variable | Set to | Effect |
|---|---|---|
| `CUSTOM_BOT_LIFECYCLE_ENABLED` | `0` | Stops the entire daily tick instantly — no bot gets warned, paused, or deleted. Bots already paused stay paused; nothing auto-resumes. |
| `CUSTOM_BOT_LIFECYCLE_DRY_RUN` | `1` (**default on this ship**) | Every stage still evaluates and logs what it *would* do — notify / pause / delete — but sends nothing and touches no bot. **Flip to `0` only after reading a day or two of `[custom_bot_lifecycle][DRY_RUN]` logs and confirming the numbers look right** — this is the same gotcha as `RETENTION_DRY_RUN`: forgetting this step means the feature silently does nothing in production. |

### Safety properties (verified, not assumed)
- Exactly-once per (bot, stage): verified by reading the `INSERT ... ON CONFLICT (bot_id, stage) DO
  NOTHING RETURNING bot_id` claim — a stage's notification and any pause/delete action only run when
  this insert wins, so re-running the daily tick (redeploys, retries) cannot double-send or double-act.
- Pausing does not get silently undone: `bot_links.reconcile_custom_bots` (the self-healing startup
  reconciliation) only iterates `Bot.query.filter_by(is_active=True)` and never re-activates an existing
  row or flips an existing `CustomBot.status` back to `active` — confirmed by reading `bot_links.py`
  Pass 1. The boot-time bot restarter and the watchdog (`app.py: _restart_active_bots`,
  `_watchdog_bots`) both also gate on `Bot.is_active`, so a paused bot cannot be auto-resumed by any of
  the three restart paths this codebase has.
- Trial vs. paid churn is captured at the one moment it's still knowable: `pause_reason` is stamped
  synchronously inside `downgrade_expired_subscriptions` / `expire_trials`, before those functions clear
  the very `User` fields (`subscription_expires_at`, `trial_ends_at`) that distinguish the two paths.

### Update 2026-09-20: first deploy attempt failed healthcheck, unrelated to this feature
This commit's first deploy (bundled with the docs commit `d6aa912`) failed Railway's `/health`
healthcheck — **not a bug in this feature**: total startup (migrate.py release step + gunicorn's
own `create_app()` re-running every migration on import, against Neon's higher per-round-trip
latency than the old Railway Postgres) exceeded the 5-minute healthcheck window. Production kept
serving the prior successful deploy throughout; no outage.

While tracing it, found and fixed a real ordering bug it exposed: `reconcile_custom_bots()` in
`backend/app.py` ran *before* `_run_custom_bot_lifecycle_migration()`, so on this feature's very
first boot in any environment, the ORM's `CustomBot.pause_reason` column reference threw
`UndefinedColumn` (caught, logged as a warning, harmless — see `bot_links.py:212`) until the
migration below it added the column. Moved the reconciliation block to run after all migrations
instead. Pure reorder, no behavior change — does not affect the revert command or safety
properties above; a `git revert 31769de` still removes this feature cleanly either way.

---

## `infra-2026-09-20` — Telegizer production database migrated: Railway Postgres → Neon
**Date:** 2026-09-20 · **Risk:** high · **Touches:** data, bot hot path

### What changed
- `telegram-bot-saas`'s `DATABASE_URL` now points to a Neon Postgres project ("Telegizer",
  project id `wandering-bread-61933881`) instead of the Railway-hosted Postgres service.
  Motivation: cost reduction (Railway bills RAM per always-on service; Neon's free tier
  absorbs this database at ~$0 *if* the compute can scale to zero between requests).
  ⚠️ **That assumption doesn't fully hold**: `backend/app.py`'s `_scheduler_loop` polls the
  DB every 60s, 24/7, for scheduled messages/reminders/automations — by design, for
  near-real-time delivery. That keeps the Neon compute at its 0.25 CU floor continuously
  instead of suspending, i.e. a small but genuinely recurring compute-hour cost (~180
  CU-hours/month), not the ~$0 originally assumed. Not a leak — a known, flat baseline.
  Check it against the Neon plan's included compute-hours before relying on "~$0" again.
- Data was dumped from the Railway Postgres (`pg_dump --no-owner --no-privileges -Fc`) and
  restored into Neon (`pg_restore --clean --if-exists`) — 128 tables, ~64k rows, verified by
  table/row count before cutover.
- Start command was split because mixing this up caused two failed deployments first:
  ```
  DATABASE_URL=$DATABASE_URL_UNPOOLED python -m backend.migrate && gunicorn backend.app:app --timeout 120
  ```
  Migrations run against Neon's **direct/unpooled** connection (DDL needs a stable
  `search_path`, which Neon's pooled/PgBouncer connection doesn't reliably preserve — first
  attempt hit `no schema has been selected to create in`). The running app uses the
  **pooled** connection (`DATABASE_URL`) — running the app itself on the unpooled
  connection was the second failed attempt: BotManager startup got slow enough over
  per-connection overhead to blow gunicorn's 30s worker timeout (`WORKER TIMEOUT` →
  `SIGKILL`, repeatedly, until the healthcheck window expired). `--timeout 120` added as
  a safety margin regardless of DB backend.
- The old Railway Postgres service (`vigilant-integrity` project, service `Postgres`) is
  left running untouched — not deleted, not even paused yet — as an instant fallback.

### To revert
No code revert — this was a Railway-config-only change (env vars + start command), no
application code was touched.
1. Railway → `telegram-bot-saas` → Variables → set `DATABASE_URL` back to
   `${{Postgres.DATABASE_URL}}`.
2. Settings → Deploy → Start Command back to:
   `python -m backend.migrate && gunicorn backend.app:app`
3. Deploy.

### What revert restores, and what it does NOT
- ✅ The old Railway Postgres still has every row exactly as it was at the moment of
  cutover (2026-09-20 ~09:00 UTC) — nothing was deleted or altered on it.
- ⚠️ **Anything written to Neon after cutover is NOT in the old Railway Postgres.**
  Reverting after any real usage on Neon means losing every message/record/subscription
  change written in between. If reverting after the app has been live on Neon for a
  while, dump Neon and restore into the Railway Postgres first, then swap the variable
  back — do not flip the variable onto stale data.
- ⚠️ The two failed intermediate deployments (schema error, then worker timeout) never
  took production traffic — Railway kept serving the last successful deployment
  throughout both failures, so there was no live outage from either attempt. The false
  "all clear" that happened mid-migration was from pinging `/health` during that window,
  which was still answering from the old (still-active) deployment — not proof the new
  one was healthy. Verify the actual deployment `status` field, not just the URL, when
  checking a rollout like this in the future.

### Kill switch (if any)
The `DATABASE_URL` variable itself is the kill switch (see the emergency table above) —
not instant (requires a redeploy), but no code changes needed.

Added 2026-09-20: a Neon project-level usage quota (Console → Telegizer project →
Settings → Quota; `compute_time_seconds` 1,980,000/mo, `active_time_seconds`
2,988,000/mo, `data_transfer_bytes` 50GB/mo, `written_data_bytes` 20GB/mo) as a tripwire
against a *real* leak (e.g. a duplicate-bot-fleet bug like the past Railway/Celery
incident) — generous headroom above the known ~180 CU-hr/month baseline above, so it
should never trip under normal traffic. If it ever does trip, Neon suspends the compute
until the quota is raised or the billing period resets — that itself becomes an outage,
so raise the quota in the Neon console rather than waiting for the reset if it fires.

### Safety properties (verified, not assumed)
- Pre-cutover: verified 128/128 tables and matching row counts between the Railway dump
  and the Neon restore.
- Post-cutover: verified via the actual Railway deployment `status: SUCCESS` (not just an
  HTTP ping), and confirmed steady-state operation — `getUpdates` polling succeeding
  continuously in deploy logs for several minutes post-boot, no crash/restart loop.
- `[startup] Encryption self-check passed.` and `[startup] CustomBot token spot-check
  passed (4 bots checked).` confirm `ENCRYPTION_KEY`/`ENCRYPTION_KEY_OLD` still decrypt
  correctly against the migrated data.

---

## `2b6c0be` — audit pass: fix a real cross-lineage verification bug + SSRF + sync races
**Date:** 2026-09-15 · **Risk:** medium · **Touches:** money, bot hot path, security

### What changed
An in-depth cross-check of the last 4 commits (requested after they shipped), using an
independent 8-angle automated review plus manual verification against real
models/SQLite. Found and fixed real bugs, not just style:

1. **Cross-lineage collision in `pending_verifications` (real, serious).** `ff584f2`'s
   own predecessor made custom bots write into the same table the official bot already
   used, but never scoped either side by lineage. A group running BOTH the official bot
   and a custom bot (this platform explicitly supports that — see `507db0f`'s notes)
   could have one bot's challenge silently overwritten, or its DB row deleted out from
   under it, by the other. Fixed: `bot_type` is now part of the unique constraint
   (`chat_id, user_id, bot_type`) and every read/write in both `official_bot.py` and
   `bot_features/verification.py` filters by it. Also removed a column default that
   would have silently mislabeled official-bot rows as `"custom"` (official_bot.py never
   set the column itself), and backfills any pre-existing rows.
2. **`telegram_group_id` was silently always NULL for custom bots.** Three call sites in
   `verification.py` read `group.telegram_chat_id` — `Group` has no such attribute
   (it's `telegram_group_id`) — so `getattr(..., None)` always fell through. Fixed the
   typo, and corrected the column's type (was `BigInteger`, should be `String(255)` to
   match `Group`/`TelegramGroup.telegram_group_id`).
3. **SSRF in the new website/"any URL" scraper (security).** `knowledge_sources.py`
   fetched an admin-supplied URL server-side with no host validation — a Pro user could
   point a source at `169.254.169.254` (cloud metadata), localhost, or an internal
   Railway service and have the response reflected back through the dashboard. Fixed:
   every hostname (including each hop of a redirect chain, checked individually — not
   just the initial URL) is resolved and rejected if it's private/loopback/link-local/
   reserved/multicast. Response bodies are also now capped at 5MB via streaming instead
   of buffered in full before truncation.
4. **Sync could double-fire (real, costs money).** The 60s cooldown was a Python-level
   check-then-act in the route handler — two near-simultaneous "Sync now" clicks (or a
   double-click) both read the same `last_synced_at` and both ran, double-spending
   embeddings/YouTube/twitterapi.io calls for one click. Fixed with an atomic
   `UPDATE ... WHERE` claim inside `process_external_source` itself (so both routes get
   the fix from one place) — timestamp-only, deliberately no separate "syncing" status,
   so a crash mid-sync self-heals after the cooldown instead of locking the source out
   forever.
5. **The 100MB/group storage quota that `ff584f2`'s own writeup claimed was automatic,
   wasn't** — `process_external_source` never actually checked it. Now does, for
   custom-bot (group_id) sources; official-bot sources have no aggregate quota today
   either way (matching that lineage's existing file-upload route).
6. **Official bot's restrict-only verification-timeout branch never removed its DB row**
   (only the in-memory dict) — inconsistent with the exact same fix already applied to
   the custom-bot side in `df8da28`. Now calls `_remove_pending_verification` there too.
7. **YouTube API errors were swallowed** — a bad/quota-exhausted API key returned a 4xx
   with no `items` key, and the code reported "channel has no public uploads" instead of
   the real cause. Now checks `status_code` first, like the other fetchers already did.
8. **Consolidated the `ChatPermissions` "restore full member" block**, which was
   copy-pasted at 6 call sites platform-wide (4 touched by the verification fix, 1 in
   `routes/telegram_groups.py`, 1 more found in `routes/settings.py`) — 4 of the 6 were
   missing `can_send_polls`, meaning a "fully unmuted" member still couldn't send polls.
   Now one shared `telegram_permissions.full_member_permissions()`.
9. **Consolidated the two new `_require_paid` copies** (`routes/knowledge.py`,
   `routes/telegram_groups.py`) into `backend/utils/plan_gating.py`. Three older,
   independent copies (`polls.py`, `settings.py`, `totp.py`) are left alone — out of
   scope, higher risk to touch for a pure dedup with no bug attached to them.

### To revert
```bash
git revert 2b6c0be
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Mostly reversible — no data is deleted by reverting. The unique-constraint change
  and `bot_type` backfill are additive/corrective; reverting just stops enforcing them.
- ⚠️ Reverting brings back all 9 issues above, including the SSRF path (#3) and the
  cross-lineage collision (#1) — treat a revert of this commit as re-opening a real
  security gap, not just an inconvenience.
- ⚠️ Sync attempts already correctly blocked by the double-fire fix, or already correctly
  rejected by the SSRF guard, are not "undone" by a revert — there was nothing to undo.

### Kill switch (if any)
- `VERIFICATION_DB_PERSIST=0` — still disables the whole custom-bot DB-persistence path
  from `df8da28`/this commit at once, including the lineage-scoping fix; only use this if
  the persistence path itself is the problem, not the SSRF/race fixes.
- `KNOWLEDGE_SOURCES_ENABLED=0` — still disables sync-now on both lineages.
- No standalone kill switch for the SSRF guard or the ChatPermissions/plan-gating
  consolidation — these are corrections to code that was never safe/correct; a flag that
  disabled them would just be a flag that reintroduced the vulnerability or the bug.

### Safety properties (verified, not assumed)
No test suite in this repo. Extended the throwaway harnesses from the prior two entries:
- **Cross-lineage isolation (7 checks):** an official-bot row and a custom-bot row for
  the identical `(chat_id, user_id)` both persist independently with no collision; each
  lineage's loader restores only its own row after a simulated restart; deleting one
  lineage's row leaves the other's intact.
- **KB sources (28 checks, up from 13):** all prior checks still pass, plus new ones —
  an immediate re-sync attempt and a post-success double-click are both rejected by the
  atomic claim without creating a second document; the SSRF guard blocks 127.0.0.1,
  localhost, 169.254.169.254, two private ranges, and a non-http(s) scheme, while still
  allowing a normal public URL and following a real redirect (tested live against
  `http://github.com` → `https://github.com`); a source aimed at the metadata endpoint
  fails cleanly end-to-end with no raw exception text leaked.
- All touched Python files compile; every touched module (including the new
  `telegram_permissions.py` and `utils/plan_gating.py`) imports cleanly standalone.
- `full_member_permissions()` was confirmed to build a valid `ChatPermissions` with all
  10 fields, returning an independent object on each call (no shared-mutable-state risk).

---

## `3d28b51` — KB external sources: official-bot parity
**Date:** 2026-09-15 · **Risk:** low · **Touches:** money (AI/API spend), plan limits

### What changed
Follow-up to `ff584f2`. That commit only wired external knowledge sources up for
custom bots; a check confirmed `subscription_tier` (the Pro gate) is independent of
bot lineage — a Pro/Enterprise user can have groups on the shared official bot
instead of a custom bot, and nothing about that makes them less entitled to a paid
feature. Extended the same feature to the official-bot lineage:
- `KnowledgeSource` now dual-scoped like `KnowledgeDocument` already was:
  `group_id` is nullable, new nullable `telegram_group_id` column added. A
  custom-bot source sets one, an official-bot source sets the other — never both.
- `KnowledgeBaseSystem.process_external_source` threads `telegram_group_id`
  through to `_embed` (AI key resolution) and the upserted `KnowledgeDocument`.
- New mirrored routes in `routes/telegram_groups.py` (list/create/sync/delete),
  same Pro gate, same `KNOWLEDGE_SOURCES_ENABLED` kill switch, same 20-source cap
  and 60s sync cooldown — scoped to `telegram_group_id` instead of `group_id`.
- Frontend: `api.js` branches the 4 source calls on `botId === 'official'` (same
  pattern the existing upload/list/delete calls already used); `KnowledgeBase.js`'s
  "External Knowledge Sources" section is no longer custom-bot-only.

### To revert
```bash
git revert 3d28b51
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Fully reversible — `telegram_group_id` is a new nullable column, nothing is
  dropped. Reverting removes official-bot access to this feature; custom bots
  (shipped in `ff584f2`) are untouched.
- ⚠️ Any official-bot-lineage sources/documents already synced while this was
  live stay in the DB (harmless, just unreachable through the UI after a revert).

### Kill switch (if any)
Same as `ff584f2`: `KNOWLEDGE_SOURCES_ENABLED=0` disables sync-now on **both**
lineages at once (it's one env var checked in both route files).

### Safety properties (verified, not assumed)
Extended the same throwaway harness used for `ff584f2`: a `KnowledgeSource` with
`group_id=None, telegram_group_id=<a chat id>` syncs successfully end-to-end and
produces a `KnowledgeDocument` with `group_id IS NULL` / `telegram_group_id` set —
confirming the dual-scoping doesn't cross-contaminate the two lineages. All
touched Python files compile; the frontend changes pass this project's own
ESLint config with zero errors or warnings.

---

## `ff584f2` — AI Knowledge Base: external sources (website / Telegram / X / YouTube)
**Date:** 2026-09-15 · **Risk:** low-medium · **Touches:** money (AI/API spend), plan limits

### What changed
New opt-in capability, additive only — no existing behavior changed for anyone not using it:
- **New table `knowledge_sources`** (`backend/models.py`, migration in `app.py`) — an admin
  registers a URL (website, official Telegram channel, X/Twitter handle, YouTube channel, or
  literally any other page); a new `source_id` column on `knowledge_documents` links the
  ingested content back to it so a re-sync replaces rather than duplicates.
- **`backend/bot_features/knowledge_sources.py` (new)** — fetches a source's current content:
  a plain page scrape (new `beautifulsoup4` dependency) for websites/"any other URL", the
  public `t.me/s/<channel>` HTML preview for Telegram (public channels only — no MTProto user
  session, deliberately, per this project's Anti-Ban Rule), twitterapi.io for X (same provider
  already used for engagement verification), and the YouTube Data API for a channel's recent
  uploads. Every fetcher degrades to `(False, reason)` on any error — never raises.
- **`KnowledgeBaseSystem.process_external_source`** (`knowledge_base.py`) reuses the exact same
  chunk+embed pipeline as an uploaded file, so it shares the existing 100MB/group storage quota
  automatically (both write into `knowledge_documents`).
- **New routes** in `routes/knowledge.py`: list/create/sync-now/delete for a group's sources.
  **Gated Pro-only** (stricter than plain file upload, which has no plan gate) because a sync
  makes outbound calls to a third party or a site we don't control, and can call a paid API
  (YouTube Data API / twitterapi.io) — a materially bigger cost and abuse surface than accepting
  a file the admin already has on disk. Capped at 20 sources/group and a 60s per-source sync
  cooldown.
- **Sync is on-demand only** (an explicit "Sync now" click) — no new Celery/scheduler job, no
  new recurring load on the scheduler pool this file already flags as saturation-prone.
- Frontend: new "External Knowledge Sources" section in `KnowledgeBase.js`, custom bots only —
  there is no official-bot route for this yet (the official bot has its own separate
  `/api/telegram-groups/<id>/knowledge` file-upload routes in `telegram_groups.py`; this feature
  does not touch or extend that path).

### To revert
```bash
git revert ff584f2
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Fully reversible. `knowledge_sources` is a new table and `source_id` is a new nullable
  column — a revert just stops the code paths that read/write them; nothing is dropped.
- ⚠️ Sources and documents already synced while this was live are not deleted by a revert —
  they simply stop being reachable through the UI. Harmless; an unused table/column costs
  nothing and holds real content if this ships again later.
- ⚠️ Any AI-embedding or third-party API spend already incurred by syncs that already ran is
  not undone (it's a real API call, not a reversible write).

### Kill switch (if any)
`KNOWLEDGE_SOURCES_ENABLED=0` — disables the one endpoint that actually spends money (sync-now)
in ~30 seconds with no deploy. Adding/listing/deleting sources still works; only fetching new
content is stopped. Per-group: nothing stops it from a plan downgrade below Pro other than the
existing Pro gate itself.

### Safety properties (verified, not assumed)
No test suite in this repo, so a throwaway harness was built against a real Flask app +
in-memory SQLite using the actual models and the actual `KnowledgeBaseSystem`:
- A live fetch against a real URL (`example.com`) correctly extracts text end-to-end.
- With no AI key configured, a sync fails cleanly (`ok=False`, a clear reason, source marked
  `error`) and creates **no** `KnowledgeDocument` row — never raises.
- With a (mocked) working embedding call, a sync creates exactly one `KnowledgeDocument`
  linked by `source_id`; a **second** sync of the same source still leaves exactly one
  document (upsert, not duplicate).
- An unreachable/invalid URL fails cleanly with a specific error message, not a crash.
- `detect_source_type` correctly classifies youtube.com / t.me / x.com / everything-else URLs.
- All 5 touched/new Python files compile; the new frontend section passes this project's own
  ESLint config with zero errors or warnings.
- ⚠️ Not verified against the live YouTube Data API, twitterapi.io, or a real Telegram public
  channel — this sandbox's network blocks Telegram's domains outright, and no YouTube/X API key
  was available to test against. Each fetcher's error handling was verified via injected
  failures (missing key, bad URL, unreachable host), but the first real sync against each of
  those three providers in production is still the real proof.

---

## `df8da28` — fix join-verification: users stuck muted, "expired" on click
**Date:** 2026-09-15 · **Risk:** medium · **Touches:** bot hot path

### What changed
Reported symptom: clicking a join-verification challenge (button/math/word, either bot
lineage) says "verification completed" or "verification expired" and the user is left
unable to post — this was actively costing real members. Two independent bugs, found by
tracing the full flow end to end:

1. **`ChatPermissions(can_send_media_messages=True, ...)` — this kwarg was removed from
   python-telegram-bot in v20.5; the pinned version here is 21.3 (`requirements.txt`).
   Every call **raised `TypeError` before the user was ever unmuted**, in all 4 places that
   build this object: verification success on both bot lineages
   (`bot_features/verification.py`, `official_bot.py`) and the `/unmute` command on both
   lineages (`bot_manager.py`, `official_bot.py`). The exception was swallowed by an
   existing `except Exception` — so `query.answer(...)` was sometimes never reached, and
   Telegram's own client shows a generic "expired" toast for an unanswered callback query.
   This matches the reported symptom directly and is the more likely primary cause.
   Replaced with the 6 granular flags PTB has used since 20.5 (`can_send_audios`,
   `can_send_documents`, `can_send_photos`, `can_send_videos`, `can_send_video_notes`,
   `can_send_voice_notes`) at all 4 call sites.
2. **Custom-bot verification state was in-process-only.** `VerificationSystem.pending`
   (`bot_features/verification.py`) is a plain dict with no persistence, unlike the
   official bot's `PendingVerification` DB table. The `Procfile` recycles the single
   gunicorn worker every ~500 requests (`--max-requests`), which rebuilds every
   `BotInstance`/`VerificationSystem` with an **empty** dict. A challenge sent moments
   before a recycle reads as "already processed or expired" to a real user clicking
   within the original timeout. Custom bots now write-through to the same
   `pending_verifications` table (new columns: `bot_id`, `group_id`, `bot_type`,
   `telegram_group_id`) and reload their own rows on every (re)start, re-arming the
   timeout timer for each restored challenge — mirroring what the official bot already did.
3. **Adjacent bug in the same code, not the reported symptom:** the official bot's
   in-process timeout handler called `_fail_verification(bot, chat_id, user_id, pending,
   None)` — `None` is the `flask_app` param, not `group_id`. With no `flask_app`, the
   1-hour scheduled `PendingUnban` row was never written, so the independent 5-minute
   `expire_pending_verifications` Celery sweep found the still-present DB row and
   immediately banned+unbanned the user — undoing a temp-ban within ~5 minutes instead of
   the intended 1 hour. Fixed by threading the real `flask_app` through both call sites.

### To revert
```bash
git revert df8da28
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Fully reversible. New columns are additive (`ADD COLUMN IF NOT EXISTS`, all nullable)
  and are simply left unused by a revert — no data loss, no destructive migration.
- ⚠️ Reverting brings back all 3 bugs above: unmute crashing silently, custom-bot
  verification state lost on every worker recycle, and the official bot's temp-ban
  duration collapsing to ~5 minutes.
- ⚠️ Members already correctly unmuted or verified while this was live stay that way — a
  revert does not re-mute them.

### Kill switch (if any)
- `VERIFICATION_DB_PERSIST=0` — instantly reverts custom bots to the old in-memory-only
  behavior (bug #2 above) without touching the `ChatPermissions` fix, no deploy needed.
- `GUNICORN_MAX_REQUESTS=0` — stops the worker recycle that triggers bug #2 at all, without
  code changes, if the DB write-through itself needs to be avoided under load.
- No kill switch for the `ChatPermissions` fix or the `flask_app` threading fix — both are
  straightforward corrections to code that could not possibly have worked before; a flag
  that reintroduced them would just be a flag that reintroduced the crash.

### Safety properties (verified, not assumed)
No test suite in this repo, so a throwaway harness was built against a real Flask app +
in-memory SQLite using the actual models and the actual `VerificationSystem` class (no
mocks of the logic under test):
- A challenge write-through produces a DB row with the correct `bot_id`/`group_id` and a
  future `expires_at`.
- A brand-new `VerificationSystem` (simulating the post-recycle process) starts with an
  empty `pending` dict — reproducing the bug — and `load_pending_from_db()` restores it.
- A button click on the **restored** instance completes successfully end-to-end (was: the
  `ChatPermissions` crash prevented this even pre-recycle) and removes the DB row.
- Math-method wrong-answer attempt counts persist to the DB and survive a simulated
  restart; a correct answer on the restored instance still succeeds.
- All 5 touched Python files compile.
- ⚠️ Verified against SQLite with a hand-built minimal schema (only `pending_verifications`
  created), not the full Postgres schema — the FK/column types are plain and additive, but
  the first real verification click in production is still the real proof.

---

## `051fb13` — cut web-service RAM: one bot manager, one scheduler pool, bounded per-user caches
**Date:** 2026-09-10 · **Risk:** medium · **Touches:** bot hot path

### What changed
- **`backend/app.py` no longer constructs its own `BotManager`.** There were two
  instances: `app.py` started every bot, while every `from ..bot_manager import
  bot_manager` call site (`routes/bots.py`, `custom_bots.py`, `settings.py`, `digest.py`,
  `hub.py`, `auth.py`, `scheduler.py`) talked to a permanently empty one. Consequences
  that are now fixed: `stop_bot()` from the dashboard or bot deletion silently no-op'd,
  leaving a poller running forever with no DB row behind it; `GET /api/bots/<id>/status`
  saw `is_running()==False` and "auto-restarted" an already-running bot, giving one token
  two pollers (409 Conflict) and double its RAM; `thread_alive` was always `False`.
- **One shared scheduler thread pool** instead of a new `ThreadPoolExecutor` per job per
  tick (~15 jobs/minute, ~20k thread creations/day). Also fixes the timeout: `with
  ThreadPoolExecutor()` called `shutdown(wait=True)` on exit, so after a job "timed out"
  the loop blocked until it actually finished — one hung Telegram/OpenAI call stalled all
  19 jobs while the log claimed a timeout.
- **`MALLOC_ARENA_MAX=2`** in the `Procfile`. glibc hands each new thread its own 64 MB
  arena and does not really give it back, so thread churn grows RSS with no Python leak.
- **Per-`(chat, user)` maps are now pruned** every 10 minutes: `official_bot`'s five
  trackers, `ModerationSystem`'s four, and `VerificationSystem.pending` /
  `first_message_pending`. None of them ever shrank — one entry per member who had ever
  sent a message, for the life of the process. `first_message_pending` was the worst: it
  held a detached ORM group row, its settings JSON and a Telegram User object for every
  member who joined and never posted.
- **`knowledge_base` ranking** keeps only the top 3 chunk texts (`heapq.nlargest`) instead
  of full-sorting every chunk and holding every 1536-float embedding live across the LLM
  call, and hoists the query norm out of the per-chunk cosine (a third of the arithmetic).
- **New `GET /api/admin/memory`** (`health.view`) reports live RSS, threads by name prefix,
  pollers-vs-DB-rows, cache sizes, DB pool state and whether the retention sweep is armed
  (`retention.dry_run_effective`). Read-only; `?deep=1` adds a heap census.

### To revert
```bash
git revert 051fb13
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Fully reversible. No schema change, no migration, no deletion, no writes to user data.
- ⚠️ Reverting brings back the two-`BotManager` split — including `stop_bot()` silently
  failing and deleted bots continuing to poll Telegram. Prefer the kill switches.
- ⚠️ Cache entries already evicted by a prune are not restored. They were entries older
  than 24h that every call site already read as absent (`now - last < window`), so nothing
  depended on them, but they do not come back.
- ⚠️ A revert does **not** stop an orphan poller that is already running in the live
  process — only a restart does. Redeploy after reverting.

### Kill switch (if any)
- `SCHEDULER_SHARED_POOL=0` — back to a per-job executor, no deploy.
- `MALLOC_ARENA_MAX=8` — back to glibc defaults.
- `SCHEDULER_POOL_WORKERS=<n>` — resize the pool (floor 2, default 4).
- The cache prune and the single `BotManager` have **no** kill switch: both are corrections
  to bookkeeping, and a flag that re-enabled the split brain would be a flag that
  re-enabled duplicate pollers. Use `git revert` if they must go.

### Safety properties (verified, not assumed)
No test suite in this repo, so two harnesses were written and run:
- **Prune + ranking (30 checks).** Live cooldowns kept, stale dropped; a spam entry mixing
  stale and live timestamps survives on its newest stamp; an in-flight challenge and one
  just past expiry are both kept (10-minute grace) while a long-orphaned one goes; prune is
  idempotent and safe on empty state. For KB ranking: the hoisted-norm cosine is
  arithmetically identical to the original (max delta < 1e-12) and the new top-3 matches
  the old `sorted()` top-3 in both membership and order — including exact ties, which the
  negated index preserves in original order the way the old stable sort did.
- **Scheduler pool (14 checks), run against the real function source extracted from
  `app.py`.** The pool is a singleton; a job that overruns its timeout returns control in
  ~1s instead of blocking until it finishes; a later job still runs while that one hangs;
  errors are swallowed; `flask_app` context is pushed inside the worker thread; args are
  forwarded; and the kill-switch path also no longer blocks on a runaway job.
- All six changed Python files compile.

### Known failure mode: a saturated scheduler pool
The shared pool has **4 workers** (`SCHEDULER_POOL_WORKERS`, floor 2). A job that overruns
its timeout keeps its worker until it actually finishes — that is the whole point, it is
what stops one hung job freezing the loop. But it means four jobs hung *at the same time*
occupy every worker, and then every later job just sits in the queue until its own timeout
expires and is skipped.

**Symptom:** `[SCHEDULER] <job> timed out after 30s` for many different jobs, in a steady
drumbeat, for jobs that normally finish instantly. The log line is misleading — those jobs
did not run slowly, they **never started**. Digests, watchdog restarts and the retention
sweep all silently stop happening. Nothing crashes and health checks stay green.

**Confirm it:** `GET /api/admin/memory` → `threads.by_prefix`. Four or more live `sched`
threads with the scheduler still logging timeouts means the pool is full, not busy.

**Fix:** `SCHEDULER_POOL_WORKERS=8` (restart, ~30 s, no deploy) buys headroom and gets the
skipped jobs running again; a restart clears the hung workers outright. Then find the job
that hangs — it is a network call with no timeout, and raising the worker count only widens
the margin before it fills up again.

**This is not a regression.** Before this commit a *single* hung job blocked the loop on
`shutdown(wait=True)` and froze all 19 jobs indefinitely. It now takes four simultaneous
hangs to reach a worse-behaved version of the same state, and it self-heals the moment any
of them returns — measured, both before and after.

### Note for whoever reads this next
`GUNICORN_MAX_REQUESTS` (default 500) recycles the web worker — and because the bots run
in threads *inside* that worker, every recycle restarts the whole bot fleet and re-runs
every migration in `create_app()`. It was added to cap the RAM creep this change removes at
the source. Once `/api/admin/memory` shows RSS flat over a few hours, raise it (or set `0`)
so the fleet stops restarting; do not raise it before checking that.

---

## `3ad8dde` — recycle gunicorn worker periodically to cap memory creep
**Date:** 2026-08-12 · **Risk:** low · **Touches:** hot path

### What changed
- `Procfile`: web dyno now restarts its worker every ~500 (±50) requests via
  `gunicorn --max-requests` / `--max-requests-jitter`, so any slow RSS growth
  or allocator fragmentation gets returned to the OS instead of accumulating
  for the life of the deploy.
- Both numbers are env-overridable (`GUNICORN_MAX_REQUESTS`,
  `GUNICORN_MAX_REQUESTS_JITTER`); the Procfile values are just defaults.
- Purely a Railway memory-cost optimization — no application behavior change.

### To revert
​```bash
git revert 3ad8dde
git push origin main
​```

### What revert restores, and what it does NOT
- ✅ Web worker runs for the life of the deploy again, never self-restarting.
- ⚠️ Nothing is deleted, sent, or charged by this change either way — it only
  affects when the single worker process recycles itself.

### Kill switch (if any)
Set `GUNICORN_MAX_REQUESTS=0` in Railway → web service → Variables. Gunicorn
treats `0` as "disabled." Takes effect on the next restart (~30s), no deploy.

### Safety properties (verified, not assumed)
- `--workers 1`, so a recycle briefly drops the listener while the old worker
  finishes its in-flight request and the new one boots; `--graceful-timeout 20`
  already governs that window. Telegram retries webhook deliveries on
  failure, so a missed update is redelivered, not lost.
- 500 requests is a request-count trigger, not a timer — low-traffic periods
  won't force restarts.

---

## `7b62337` — escalations always reach a human; silent-in-group default; Guildizer sentinel
**Date:** 2026-07-17 · **Risk:** medium · **Touches:** bot hot path (both boards)

### What changed
1. **Escalations can no longer vanish.** `trigger_escalation` used to silently no-op when
   `escalation.enabled` was off or no admin_ids were set (the default!) — this is why
   "it never went to the admin". Now every unanswered question of an active type records
   an EscalationEvent AND sends an in-app dashboard notification (bell + web push) to the
   group owner. Telegram admin DMs remain the extra channel when enabled + admins picked.
   DM failures (admin never /start-ed the bot) now log at warning, not debug.
2. **Silent in the group by default** — `escalation.public_ack` default flipped to False
   per the owner's explicit preference; the professional ack is opt-in.
3. **Guildizer got the same NO_ANSWER sentinel fix** (copied, not imported): model
   escalates to the mod alert channel instead of saying "that's not covered" in-channel;
   /ask and auto-reply both covered; fallback copy professionalised.
4. Fixed stale `escalation.admins` key in settings.py (DM-eligibility indicator read the
   wrong key, so the UI could never show whether admins had started the bot).

### To revert
```bash
git revert 7b62337
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Restores the old gating (escalations skipped unless fully configured).
- ⚠️ Dashboard notifications and EscalationEvent rows already created stay (data).

### Kill switch (if any)
Per-group: turn off the escalation types in dashboard AI › Escalation, or disable AI
Auto-Reply. Global: `OFFICIAL_KB_AUTO_REPLY=0` still kills the official auto-reply path
(escalations only fire from AI paths, so this silences the main source too).

### Safety properties (verified, not assumed)
- Escalation volume is bounded: 60s per (group, user) cooldown on both TG lineages
  (TTLMap — no unbounded dict), 10-min per (guild, user, type) on Guildizer, and the
  in-app notification layer coalesces bursts within 90s into one bell item.
- In-app notification is best-effort inside try/except — a notifications failure can
  never break the escalation DM path or the message handler.

---

## `e475f2f` — AI KB: professional no-answer handling + official-bot auto-reply
**Date:** 2026-07-17 · **Risk:** medium · **Touches:** bot hot path (`on_message`, both lineages)

### What changed
1. **The AI no longer says "I don't know" in the group.** The prompt now makes the model
   return a `NO_ANSWER` sentinel when the PDFs/KB don't contain the answer; the code turns
   that into: ping the configured admins' DMs (existing Escalation system) + a professional
   "I've passed your question to the admins — you'll get an answer shortly" ack in the group
   (`escalation.public_ack`, default on; set it false for full silence). If escalation is
   not configured, the bot stays quiet (auto-reply) or gives a professional one-liner (/ask).
2. **KB answers are no longer rejected by the cosine-similarity gate.** The old
   `confidence_threshold` default (0.65) was above what real embedding matches score
   (~0.4–0.6), so correct PDF answers were being thrown away — this is why "the AI can't
   fetch answers from the PDFs". The threshold is now only a pre-LLM retrieval floor,
   capped at 0.25; the model itself decides answerability.
3. **The official (shared) bot now actually has AI Auto-Reply.** The
   `knowledge_base.auto_reply_enabled` toggle existed in Quick Settings/dashboard but no
   code read it — only `/ask` worked. Implemented in `official_bot.py` (mention-only by
   default, off by default, per-group opt-in).

### To revert
```bash
git revert e475f2f
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Restores the old behaviour (public "I don't know" replies, 0.65 gate, no official auto-reply).
- ⚠️ Escalation DMs already sent to admins are not unsent (they're just messages).
- ⚠️ Auto-learned Q&A rows (`AutoResponse` with `use_as_ai_knowledge`) created by admin
  replies stay — they're data the admin authored, keep them.

### Kill switch (if any)
`OFFICIAL_KB_AUTO_REPLY=0` — instantly disables the new official-bot auto-reply globally
(the rest of the change is prompt/copy behaviour with no switch; per-group, the dashboard
"AI Auto-Reply" toggle turns it off in seconds).

### Safety properties (verified, not assumed)
- Auto-reply is **default OFF** and **mention-only by default** — no group gets new AI
  replies without opting in. On a settings-lookup failure it does NOT run (fails closed,
  because it costs money; the paid-feature gates around it still fail open).
- Escalation DMs are throttled 60s per user per group (existing `_kb_escalation_cooldown`).
- A real answer starting with the words "No answer…" is not misclassified as the sentinel
  (underscore-token match only; unit-smoke-tested).

---

## `d098eec` — fix paid custom-bot profile description crash
**Date:** 2026-07-13 · **Risk:** low · **Touches:** custom-bot startup (cosmetic profile text)

### What changed
`bot_manager.py:3328` read `bot_rec.settings`, but the `Bot` model has no `settings` column,
so the paid-tier branch raised AttributeError on every paid custom-bot start (seen in prod as
`Bot 9/11: set_my_description failed`). Effect: paid/white-label bots never got their profile
description set, AND — because the crash skipped both calls — a bot upgraded from free kept its
"Powered by Telegizer" short description stuck forever. Fixed with a `getattr` guard; paid bots
now get a neutral default and their short description is cleared of Telegizer branding. Reads an
optional `bot_description` / `bot_short_description` if a settings dict is ever added later.

### To revert
```bash
git revert d098eec
git push origin main
```
Pure cosmetic (bot profile text). No data, billing, or deletion impact. No kill switch needed.

---

## `9af3685` — retention: make the dry-run preview visible on every deploy
**Date:** 2026-07-13 · **Risk:** low · **Touches:** scheduling only (no deletion behaviour change)

### What changed
The first deploy of `26f201e` ran the dry-run once and claimed the daily `scheduled_job_runs`
slot, so the next deploy skipped it and the preview numbers were locked out for 24h. Now,
**while in dry-run** the sweep reports on the first scheduler tick after every deploy and then
hourly (in-memory counter, read-only). **Real deletion is unchanged** — still gated to once per
day via the DB claim so a redeploy can't re-fire it.

### To revert
```bash
git revert 9af3685
git push origin main
```
Reverting only restores the buried-preview behaviour; it does not affect what gets deleted.
Kill switch is unchanged: `RETENTION_ENABLED=0`.

---

## `957dedb` — Guildizer: retention sweep + XP roll-up
**Date:** 2026-07-13 · **Risk:** medium · **Touches:** data deletion (Guildizer only)

### What changed
The same sweep as `26f201e`, ported to Guildizer (`discord-board/backend/retention.py`).
Logic **copied, not imported** — it touches only Guildizer's engine and models. Runs as a
24-hour loop on the Discord bot. Prunes `xp_events` (with roll-up into a new `xp_monthly`),
`admin_audit_logs` (365d), `protection_events`, `feature_usage_events`, `bot_health_events`.

### To revert
```bash
# INSTANT, no deploy — Railway → Guildizer bot service → Variables:
#   RETENTION_ENABLED=0

git revert 957dedb
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Removes the sweep. No further rows are deleted.
- ⚠️ Does NOT restore already-deleted rows — but XP is preserved in `Member.xp` (never
  touched) and archived in `xp_monthly`. **No member's XP or level changes.**
- ⚠️ Leaves the `xp_monthly` table in place. Harmless; it holds your archived history.
  Do not drop it.

### Two traps found while building this — do not undo these
- **`guild_events` is NOT a log.** Despite the name it's the Discord *scheduled events*
  feature (`start_at`/`end_at`) — real user content. It is deliberately **excluded** from
  the sweep. **Never add it.**
- **`member_stats.xp_by_user()` sums the WHOLE ledger when `since=None`.** That would
  under-report once the table is pruned. It is safe *only* because `crm_api.py:58` and
  `leveling_api.py:173` both guard with `period != "all"` (all-time reads `Member.xp`
  instead). **That guard is now load-bearing — do not remove it.**

---

## `26f201e` — cost audit: retention, AI limits, per-message query storm, TTL leaks
**Date:** 2026-07-13 · **Risk:** medium · **Touches:** money, data deletion, bot hot path

### What changed
1. **AI token limits** — Pro was advertised at 500k/day but *enforced* at 200k. Now 200k
   in all three places. Platform spend cap $50/day → $5/day.
2. **`backend/retention.py` (new)** — daily sweep. Rolls expiring `xp_events` into a new
   `xp_monthly` table, then prunes it plus six other append-only tables.
3. **`official_bot.on_message`** — was opening 8 Flask app contexts and re-querying the
   same group row 4+ times per message. Now reads settings once and gates on them.
4. **`backend/utils/ttl_map.py` (new)** — three module dicts leaked one entry per user
   forever; swapped for a self-pruning `TTLMap`.

### To revert
```bash
# FIRST, if the problem is data deletion — this is instant, do it before anything else:
#   Railway → web service → Variables → RETENTION_ENABLED=0

# Full revert of the commit:
git revert 26f201e
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Restores Pro to advertising 500k/day (and back to enforcing 200k — i.e. **it puts the
  customer-facing bug back**). Prefer changing the numbers over reverting this part.
- ✅ Restores the $50/day AI spend cap.
- ✅ Removes the retention sweep. **No further rows are deleted.**
- ✅ Restores the old per-message query behaviour and the plain dicts.
- ⚠️ **Does NOT bring back rows already deleted.** If the sweep already ran with
  `RETENTION_DRY_RUN=0`, those `xp_events` rows are gone — but their **XP is preserved**
  in two places: the `Member.xp` / `OfficialMember.xp` lifetime columns (never touched)
  and the `xp_monthly` archive. **Nobody's XP or level changes either way.**
- ⚠️ The `xp_monthly` and `xp_events` tables are left in place by a revert. Harmless —
  an unused table costs nothing. Do not drop them; they hold your archived history.

### Partial reverts (safer than the whole thing)
| To undo just… | Do this |
|---|---|
| the data deletion | `RETENTION_ENABLED=0` (instant, no deploy) |
| the AI limit change | edit `AI_TOKEN_LIMITS`, `PLANS['pro']`, `ai_config.AI_DEFAULTS`, `Pricing.js` — **all four, or they drift apart again** |
| the spend cap | `MAX_DAILY_AI_SPEND_USD=50` |
| the hot-path change only | `git revert 26f201e -- backend/official_bot.py` |

### Safety properties (verified, not assumed)
- Nothing in the codebase reads an `xp_event` older than **30 days**; we prune at **180**.
- The delete feeds the archive **in one transaction** — a crash rolls back both, so a
  re-run can neither double-count nor drop an unarchived row. Tested.
- Deletes are **batched at 5,000**. A single large `DELETE` would lock the table and stall
  the bots — that is the real danger here, and it is handled.
- The hot-path feature gate **fails open**: if settings can't be read, the feature still
  runs. A database blip can never silently disable something a customer paid for. Tested.

---

## `f496071` + `e972d53` + `79647f3` — Railway cost leak / celery-worker idled
**Date:** 2026-07-10 → 2026-07-12 · **Risk:** medium · **Touches:** infrastructure

### What changed
`celery-worker` was idled. Every Celery task was calling `create_app()`, which started a
duplicate set of bots and a second scheduler loop — up to 200× per worker child. All 19
jobs moved into the web service's in-process scheduler (`_scheduler_loop` in
`backend/app.py`). Bill went $34 → ~$11.

### To revert
```bash
git revert f496071    # GDPR sweep back to daily
git revert e972d53    # celery-worker back on
git push origin main
```
**Order matters** — revert `f496071` first.

### Notes
- The Celery task bodies in `backend/scheduler.py` were **never changed** and are still
  decorated. Celery can be switched back on without a revert: see the 4-step re-enable
  path written in `railway.worker.toml`.
- ⚠️ The `scheduled_job_runs` table is what stops a redeploy from re-firing daily jobs.
  If you revert and daily emails go out twice, that table is why.

---

## `507db0f` + `4963903` — bot deletion failed with "unexpected error" (FK violation)
**Date:** 2026-07-20 · **Risk:** medium · **Touches:** data deletion

### What changed
- Deleting a custom bot from the dashboard returned a 500 for any bot that had ever been
  used. `DELETE /api/bots/<id>` relied entirely on the `Bot.groups` ORM cascade, but four
  foreign keys have neither an ORM cascade nor a DB-level `ondelete`:
  `telegram_group_link_codes.bot_id`, `auto_responses.group_id`,
  `reported_messages.group_id`, `engagement_campaigns.group_id`. Postgres rejected the
  DELETE, and the generic 500 handler hid the reason.
- The cleanup lives in `purge_bot_dependents(bot)` in `backend/models.py`, mirroring the
  existing `_purge_user_data()` in `routes/auth.py`. Campaigns are removed one at a time
  through the ORM so their own cascade takes their tasks, custom fields and submissions
  with them — a bulk delete would have orphaned those.
- The whole delete is now wrapped in `try/except` with a rollback, so a failure leaves the
  bot intact instead of leaving a half-torn-down session, and the real exception is logged.
- **A follow-up cross-check found the same wall on three more paths**, all now calling the
  same helper:
  - `routes/custom_bots.py` `delete_custom_bot` — deletes the mirrored `Bot` row.
  - `routes/auth.py` `_purge_user_data` — self-serve account deletion. `User.bots` cascades
    into groups, so **GDPR right-to-erasure was broken** for any user who had ever used a
    bot. This is the most serious of the four.
  - `scheduler.py` GDPR purge job — same loop, same failure.

### To revert
This fix landed as **two commits**, and `507db0f` alone is not revertable — `4963903`
rewrote the same hunk in `bots.py` and moved the cleanup into `purge_bot_dependents()` in
`models.py`. Reverting only `507db0f` conflicts in `bots.py`; forcing that resolution
leaves `routes/bots.py` importing a helper that no longer exists, which is an ImportError
at startup for the whole bots blueprint — a worse outage than the bug.

Revert both, newest first. `REVERT.md` conflicts (both commits edited it) and is restored
untouched, since docs do not need to roll back to fix production:

```bash
git revert --no-commit 4963903 507db0f
git checkout HEAD -- REVERT.md
git commit -m "revert: bot-delete FK fix (507db0f + 4963903)"
git push origin main
```

Verified 2026-07-20: this sequence applies with **zero conflicts** in the code, and the
resulting tree compiles with no dangling `purge_bot_dependents` references.

### What revert restores, and what it does NOT
- ✅ Restores the previous code path. Bots that still have any of those four row types
  become undeletable again (the original bug) — nothing worse than that.
- ⚠️ Reverting brings back the **broken GDPR erasure path** in `routes/auth.py` and
  `scheduler.py`: account deletion fails for any user who has ever used a bot. If you
  revert for a bot-deletion problem, you have re-broken right-to-erasure — treat that as
  a live compliance issue, not a dormant one.
- ⚠️ Bots already deleted under this commit are **gone**, along with their groups, members,
  auto-responses, reported messages and engagement campaigns (including campaign
  submissions and any XP already spent proving them). A revert does not bring back a
  single row.
- ⚠️ There is no soft-delete or archive on this path. It was destructive before this
  commit and it is destructive after.

### Kill switch (if any)
None, and none is warranted — this is a bug fix on an admin-initiated, explicitly
confirmed action, not a background job. To stop deletions entirely you would have to
revert. The blast radius is one bot per deliberate click.

### Safety properties (verified, not assumed)
Verified by building a throwaway SQLite DB from the real models with `PRAGMA
foreign_keys=ON` and driving the actual endpoint through a Flask test client:
- The bug reproduces on the old code path — `sqlite3.IntegrityError: FOREIGN KEY
  constraint failed` — and the fixed endpoint returns 200 with all six row types gone.
- The four FKs are the **complete** set, established by walking the delete closure over
  `db.metadata` (every table reachable from `bots`, and every FK pointing into them),
  not by grep. That audit now reports zero unhandled FKs.
- All five delete paths pass — helper, dashboard endpoint, custom-bot delete,
  `_purge_user_data` + `delete(user)`, and the scheduler loop — leaving zero orphan rows.
- The DB-level `ondelete` clauses the closure relies on (`bot_group_commands`,
  `escalation_events`, `engagement_submissions.task_id`, `auto_reply_logs`) were checked
  against git history and `migrate.py`: each was present when its table/column was first
  created, so production's constraints match the models. `db.create_all()` never alters
  an existing table, which is what made this worth checking.
- Campaign **tasks** are removed too, confirming the per-campaign ORM delete keeps the
  campaign's own cascade working (a bulk `.delete()` here would have orphaned them).
- Deleting bot A leaves bot B fully intact — row, group, auto-response, reported message,
  campaign and link code — even under the same owner.
- Official-bot-lineage rows (`group_id IS NULL`, anchored on `telegram_group_id`) survive
  deletion of a custom bot sharing the same Telegram group. Scoping is by `group_id IN
  (this bot's groups)`, never by `telegram_group_id`.
- Ownership is still checked first (`Bot.query.filter_by(id=bot_id, user_id=user.id)`), so
  the cleanup can only ever reach the caller's own groups.
- Single commit at the end; any exception rolls the whole thing back, so a partial
  teardown cannot be left behind.

⚠️ Verified on SQLite, not Postgres. The FK topology is identical, but production is
Postgres — the first real delete is still the real proof.

### Known adjacent bug, NOT fixed here
`routes/admin.py delete_user` (`DELETE /api/admin/users/<id>`) calls `db.session.delete(user)`
without ever calling `_purge_user_data()`. It will fail on dozens of `users.id` FKs, not just
the bot ones — a broader pre-existing bug, deliberately left alone to keep this commit
scoped. Fix is likely one line (call `_purge_user_data(user)` first) but needs its own
verification pass.

---

## `8738c9b` — groups the bot is in but that never linked were invisible
**Date:** 2026-07-20 · **Risk:** low · **Touches:** bot hot path (logging only)

### What changed
- Reported symptom: a group was added to the official bot, the bot worked in it, but
  the group appeared nowhere on the website.
- Auto-link on join only fires when whoever added the bot has their Telegram connected
  to a website account (`_user_by_tg_id`). When it doesn't fire, the group is left with
  `owner_user_id = NULL` — and was then invisible in **both** places that could show it:
  - `GET /api/telegram-groups` filters on `owner_user_id == you` → no match.
  - `GET /api/telegram-groups/pending` filtered on `bot_status == "pending"`, but
    `on_my_chat_member` calls `_refresh_permissions` right after `_upsert_group`, which
    sets the status to `"active"` before linking is attempted. So the pending list could
    only ever show groups where *fetching permissions failed* — exactly backwards.
  - It wouldn't have helped anyway: `getPending()` existed in `api.js` but was never
    called anywhere in the frontend.
- `get_pending_groups` now keys off `owner_user_id IS NULL` + `bot_status != "removed"`,
  and `MyGroups.js` shows a banner listing those groups with the `/linkgroup` instruction.
- **Security fix in the same endpoint:** it previously returned *every* unlinked group on
  the platform to *any* logged-in user (titles, usernames, member counts). Harmless while
  nothing called it, a live leak the moment it was wired into the UI. Now scoped to groups
  the caller personally added the bot to, proven by the `bot_added` event in `bot_events`.
- The auto-link failure was logged at `debug`, which is why this was invisible in the
  logs. Raised to `warning` with a traceback, plus an `info` line for the common case
  (adder has no linked website account).

### To revert
```bash
git revert 8738c9b
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Fully reversible. No schema change, no data migration, no writes to existing rows —
  this only changes which rows a read endpoint returns, plus log levels and one banner.
- ⚠️ Reverting restores the information leak described above. If you revert this, do not
  wire `getPending()` into the UI.
- ⚠️ Groups linked while this was live stay linked. Reverting does not unlink them.

### Kill switch (if any)
None needed — nothing here runs in the background or touches money or data. To hide the
banner without a deploy, the endpoint can be made to return `{"groups": []}`.

### Safety properties (verified, not assumed)
Verified against a throwaway SQLite DB with the real models, driving the endpoint through
a Flask test client:
- The old filter finds **nothing** for a group in the reported state (bug reproduced), and
  the new endpoint surfaces exactly that group.
- A second user does **not** see the first user's unlinked group, and vice versa —
  each sees only their own.
- An already-linked group does **not** appear in the pending list.
- Claiming still requires a valid `/linkgroup` code; this change only makes the group
  visible. No new way to take ownership of a group was added.
- Frontend builds clean; the banner reuses the existing link dialog.

### Note for whoever reads this next
The real root cause is that `_refresh_permissions` sets `bot_status = "active"` before
linking is attempted, so `"pending"` never means what its name suggests. This commit works
around that rather than fixing it, because other code reads `bot_status`. If you touch that
field's lifecycle, revisit this endpoint.

---

## `e74dbc3` — unlinked-groups banner resurfaced groups the user had removed
**Date:** 2026-07-20 · **Risk:** low · **Touches:** dashboard reads only

### What changed
Two bugs found immediately after `8738c9b` shipped, one of them caused by it.

1. **The banner showed groups the user had deliberately removed.** `unlink_group` does not
   delete the row — it sets `owner_user_id = NULL` and `bot_status = "pending"`. That makes
   a deliberately removed group indistinguishable from one that never linked, so the new
   banner offered all 9 of them back as "waiting to be linked". `get_pending_groups` now
   compares the newest `bot_added` event against the newest `group_unlinked` event and
   suppresses the group when the removal is the more recent of the two. A group whose bot
   is added *again* after a removal still surfaces — that is a real new join.

2. **Official-bot view was missing groups (pre-existing, not from `8738c9b`).**
   `link_group` set `linked_via_bot_type = "official"` but never cleared `linked_bot_id`.
   A group re-linked to the official bot kept its stale custom-bot pointer, so it showed
   the "Official Telegizer" badge in the all-groups list (which reads `linked_via_bot_type`)
   yet was filtered out of the official view (which also required `!linked_bot_id`). Fixed
   at the source — `link_group` now clears `linked_bot_id` — and the frontend filter was
   aligned with the badge so **existing** rows display correctly with no data migration.

### To revert
```bash
git revert e74dbc3
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Fully reversible. Read-path and one write of `linked_bot_id = None` on link; no schema
  change, no migration, no deletion.
- ⚠️ Reverting brings back the banner offering removed groups, and re-hides official groups
  that carry a stale `linked_bot_id`.
- ⚠️ `linked_bot_id` values cleared by a link performed while this was live are not
  restored by a revert. They were stale pointers to a bot no longer managing the group, so
  losing them is the intended outcome, but it is not undone.

### Kill switch (if any)
None needed. To hide the banner without a deploy, make the endpoint return
`{"groups": []}`.

### Safety properties (verified, not assumed)
Driven through a Flask test client against SQLite built from the real models:
- never-linked group → shown; deliberately unlinked → hidden; unlinked-then-re-added →
  shown again; another user's group → hidden; currently linked → hidden.
- The earlier `8738c9b` test suite still passes unchanged (no regression to the privacy
  scoping).
- Frontend builds clean.

### Note for whoever reads this next
`unlink_group` deliberately keeps the row and nulls the owner. Any future "is this group
orphaned?" logic has the same trap: absence of an owner does **not** mean the user wants
the group back. Check the `group_unlinked` event before assuming.

---

## `7171105` — /rank card: 960x640 readable template, avatar, render cache
**Date:** 2026-10-10 · **Risk:** low · **Touches:** hot path (`/rank` in the official bot and custom bots)

### What changed
- `/rank` in custom bots and in the official bot (`official_bot.py::_show_rank`) now sends a 960x640 card (`backend/bot_features/rank_card.py`) with
  the caption `{name} · Rank #{rank} · Level {level}` / `{n} XP to Level {next}`.
- Fetches the member's Telegram profile photo (3s timeout, cached 1h); initials if unavailable.
- Renders off the event loop and caches PNGs in memory (key = every displayed value).
- Bundled fonts `backend/assets/fonts/` (Noto Sans + Noto Sans Arabic, SIL OFL); new deps
  `arabic-reshaper`, `python-bidi` (pure Python, used to shape Urdu/Arabic names).
- Names the bundled fonts can't draw correctly (CJK, Indic, ...) show `@username`, else
  `Member`, on the image; the caption always has the full name. Emoji are dropped from the image.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The previous 600x160 card.
- ⚠️ Cards already posted in chats stay as they are. The official bot goes back to its
  text-only `/rank` reply; the role line is not shown on the card.

### Kill switch (if any)
Set `RANK_CARD_IMAGE=off` in the Railway env of every service running bots: `/rank` then replies with
the plain-text summary (also the automatic fallback if rendering or sendPhoto fails). Restart
is automatic on variable change; no deploy needed.

### Safety properties (verified, not assumed)
- Level thresholds match `DatabaseManager._calculate_level` for XP 0..20,000 and 10^7, 10^9.
- Cache keys differ for any change in rank, XP, level, name or avatar.
- Not yet checked: rendering inside a real Telegram client.

---

## `a0d3e97` — Keep level/role in step with XP (penalties, campaign rewards, rank card)
**Date:** 2026-10-10 · **Risk:** low · **Touches:** live member data (level, role)

### What changed
- Official bot XP penalty and official campaign reward now recompute `OfficialMember.level`
  from XP (they used to change XP only, leaving a stale level).
- Custom-bot XP penalty now also recomputes `Member.role` using the same level-to-role rule
  as `add_xp`, but only when the level actually changed.
- `/rank` (text and card, both bots) now derives the level from XP instead of reading the
  stored level column.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The previous behaviour (level and role only change when XP is added).
- ⚠️ Levels and roles already changed by a penalty or reward while this was live are NOT
  restored. A custom-bot member who lost a level-based role keeps that loss until the next
  XP gain recalculates it. No existing rows were bulk-updated by this change.

### Kill switch (if any)
None. The change is three one-line recalculations; use the git revert above.

### Safety properties (verified, not assumed)
- SQLite run on the real models: a custom penalty of -200 from 250 XP moved level 3 to 1 and
  role `veteran` to `member`; a penalty that did not change the level left a manual role alone;
  an official campaign reward of +250 moved XP 90 to 340 and level 1 to 4.
- Card level and "XP to next level" are correct for a stale stored level under both rules.
- Not tested: the official-bot penalty line itself (it is async inside the message handler);
  it is the same one-line call as the tested reward path.

---

## `c257f45` — moderation accuracy, review-only AI mode, duplicate-event protection, safe AI reply sender
**Date:** 2026-10-12 · **Risk:** medium · **Touches:** bot hot path (automod Layers 2 and 3, AI answer delivery)

**Frontend for the same work:** `53be474` (UI only; reverting it hides the new controls but does not
change bot behaviour). Revert it first if only the screens misbehave:
```bash
git revert 53be474
git push origin main
```

**What changes for existing groups.** Saved configuration is kept as it is (nothing is migrated, no
threshold or punishment is reset, `ai_mode` defaults to `enforce`). Moderation DECISIONS do change: some
messages that were removed before are now allowed (questions and scam warnings that merely mention a
promo phrase), and a saved smart-moderation bypass list now actually matches (see below).

### What changed
- Layer 2 promo detection is split into strong solicitation phrases (unchanged, always a match, even
  when quoted) and ambiguous topic phrases. A call to action ("sign up using", "invest now", "use my
  code") counts as soon as the message points at an untrusted link or @handle, even if phrased as a
  question or introduced as a "scam warning". A bare topic phrase ("referral code", "presale") needs an
  untrusted link/@handle and must not be a question or warning. Links on the group's external-links
  whitelist never count. Bare "presale"/"100x" are NOT removed on their own. One shared function
  (`promo_rule_match`) serves the custom-bot and official-bot lineages.
- Layer 3 AI prompt v2 (message wrapped as data, replied-to text as context, "when in doubt answer ok").
  The model's own high/low label is the only "confidence" and it is NOT a calibrated probability: a
  low-confidence removal verdict becomes `uncertain` (logged, no action). Malformed output or a provider
  error is `unavailable` (logged as failed, no action). A confirmed-acceptable verdict is recorded as
  `acceptable` only in review mode.
- New opt-in per-group setting `automod.smart_mod.ai_mode` (`enforce` default, `observe` = log only).
- Before a delayed AI verdict is applied the live config is re-read: still enabled, observe vs enforce,
  current action and warn flag, trusted list, and whether the sender became an admin meanwhile. If the
  config cannot be re-read nothing is punished.
- Retried or re-delivered updates (same chat + message id + edit date) are moderated once; the retry
  gets the first delivery's result and sends no second warning, punishment or notice.
- Bug fix: `smart_mod.trusted_users` is saved as strings (admins API) but the bot compared an integer
  id, so a saved bypass never matched. It now compares as strings. Stored values are unchanged. The
  official bot now honours the list too (the custom bot already tried to).
- Audit rows record layer, rule, intended action, executed action and prompt version.
- AI answers are sent through one helper that keeps paragraphs, splits on paragraph boundaries and falls
  back to plain text ONLY when Telegram confirms it rejected the Markdown (never after a timeout).

### To revert
```bash
git revert c257f45
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The previous Layer 2 phrase matching, Layer 3 prompt, string-vs-int comparison, and reply sender.
- ⚠️ Messages deleted, warnings issued and members muted or banned while this was live are NOT restored.
- ⚠️ Messages that this let through, and that you would have removed, stay posted.
- ⚠️ `ai_mode` values already saved stay in group settings (ignored by the old code).

### Kill switch (if any)
- `MODERATION_PROMO_CONTEXT_GUARD=0` (Railway variable, ~30 s): Layer 2 goes back to removing on any
  matching phrase. Layer 3 review mode is the per-group "AI verdict handling" setting.

### Safety properties (verified, not assumed)
- `test_moderation_accuracy.py`, `test_moderation_hardening.py`: labelled promo matrix including
  promotional questions, misleading warnings and quoted solicitations; verdict taxonomy; stale-config
  re-validation; duplicate events; Markdown fallback; string/int trusted ids.
- Not verified: real Telegram delivery, a real AI provider, multi-process duplicate delivery (the
  de-duplication is in-process; the bots run inside the single web process).

---

## `c257f45` — knowledge sources: extracted-text preview, versions, opt-in schedules, controlled X sync
**Date:** 2026-10-12 · **Risk:** medium-high · **Touches:** money (paid X/twitterapi.io usage), a new background job, data deletion (source removal), the AI answer prompt

**One commit carries both this entry and the one above** (they share prompt and test code), so `git revert` undoes both together. To switch off only one part without a deploy, use that entry's kill switches.

**What changes for existing groups.** Every existing source stays on Manual and enabled. Nothing is
fetched automatically until an owner picks Daily / Every 3 days / Weekly. Sync of an existing source now
also records a version row; answers still come from the same KnowledgeDocument chunks. The AI answer
prompt now labels retrieved chunks with their source type and the dates actually known.

### What changed
- New columns on `knowledge_sources` (all nullable or defaulted) and new tables
  `knowledge_source_versions`, `knowledge_sync_ledger`, `knowledge_sync_cooldowns`. Added both to
  `backend/migrate.py` and to the app-start `knowledge_sources` migration; new tables come from
  `db.create_all()`.
- Sync (`KnowledgeBaseSystem.sync_external_source`): fetch, validate, chunk, embed, and only then swap
  in one commit. Failed fetch, login page, empty extract or failed embedding keep the old version.
  Unchanged content (hash) is not re-embedded. Last 5 versions keep their text; only the active one is
  searchable. Rollback re-indexes the chosen version (explicit button, costs embeddings).
- X sync (twitterapi.io, existing `TWITTERAPI_IO_KEY` credential): shared rolling 24h cooldown per
  credential + workspace + handle, claimed atomically before any fetch; budgets reserved before the
  fetch at source (60 pages / 30 d), workspace (15 pages / day) and shared credential (100 pages / day)
  level; at most 3 pages per run; bounded first import (60 posts); incremental stop at the high-water
  post id; resumable cursor when the page cap ends a run early; edits and deletions reconciled inside
  the newest page; 429 honours Retry-After (capped at 48 h); 401/402/403 stop and pause the schedule;
  3 consecutive failures pause the schedule. A failed attempt still counts.
- Schedules are opt-in per source and run from the in-process scheduler job `knowledge_source_sync`
  (every 10 min, at most 3 sources per tick). Pro is re-checked at run time.
- "View extracted text" drawer and version list read stored rows only (no provider call, no AI call).
- Retrieval: a disabled source is excluded; chunks carry a label with source type, publication date or
  "publication date unknown", and fetch/upload date. The prompt says a fetch/upload date is NOT a fact
  date and adds a `CONFLICT` verdict that takes the existing no-answer / escalation path and logs the
  conflicting sources in AI Activity.

### To revert
```bash
git revert c257f45
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The previous manual-only sync, previous prompt, previous source routes.
- ⚠️ The new columns and tables STAY (they are additive and unused by the old code). Nothing is dropped.
- ⚠️ Stored version history, ledger rows and cooldown rows are not deleted. Schedules already saved
  simply stop running. Text already indexed from a sync stays indexed.
- ⚠️ Provider usage already spent (twitterapi.io credits, embedding tokens) cannot be refunded.
- ⚠️ A source removed while this was live is gone together with its stored versions.

### Kill switch (if any)
Railway variables, ~30 s, no deploy:
- `KNOWLEDGE_SCHEDULED_SYNC_ENABLED=0` stops every scheduled run (manual sync still works).
- `KNOWLEDGE_X_SYNC_ENABLED=0` stops all X syncing, manual and scheduled.
- `KNOWLEDGE_SOURCES_ENABLED=0` stops all external source syncing (existing switch, now honoured by
  the scheduler too).
- Budgets can be tightened without a deploy: `X_SYNC_COOLDOWN_HOURS`, `X_SYNC_MAX_PAGES_PER_RUN`,
  `X_SYNC_SOURCE_PAGES_PER_30D`, `X_SYNC_WORKSPACE_PAGES_PER_DAY`, `X_SYNC_CREDENTIAL_PAGES_PER_DAY`,
  `X_SYNC_MAX_CONSECUTIVE_FAILURES`. The credential figure is only the knowledge feature's slice of the
  shared platform key; the rest stays for Campaign verification.

### Safety properties (verified, not assumed)
- `test_knowledge_sources.py` and `test_knowledge_sources_wiring.py` (provider calls mocked): fact
  replacement retires the old chunks, unchanged fetch, login page / empty extract / failed embedding
  keep the active version, rollback, disable/remove, atomic cooldown, shared window across sources,
  workspace and shared-credential budgets, failed attempts still counted, 429, invalid credentials,
  partial pagination resume, edit/delete reconciliation, Pro enforced server-side on both lineages,
  group isolation, scheduler only runs due opt-in sources, kill switch, plan lapse.
- Not verified: a real twitterapi.io account (response field names follow its documentation and
  existing connector code), real Postgres locking (the advisory lock is only exercised on Postgres),
  and how a second web worker behaves (production runs one worker; the cooldown claim is atomic in the
  database either way).
- Known limits: X edits/deletions are reconciled only inside the newest page of posts (the connector
  has no edit feed); expired-campaign claims in a feed are not auto-expired; cooldown is per workspace +
  handle, so a second group of the same owner pointing at the same handle waits for the same window
  and has no text until the first sync of its own.

---

## `b336406` — dependency bumps (cryptography 46, pypdf), landing-page speed and a11y
**Date:** 2026-10-12 · **Risk:** medium · **Touches:** hot path (bot-token decryption), UI only otherwise

### What changed
- `cryptography` 42.0.8 -> 46.0.7 (main app and Guildizer). Only `Fernet` is used (stored bot tokens and API keys).
- `PyPDF2` -> `pypdf` for knowledge-base PDF upload. Unused `stripe` pin removed (nothing imports it).
- Frontend: web font no longer blocks first paint, landing screenshot 276 KB -> 24 KB (webp, lazy), tab
  semantics and two colour-contrast fixes. Added Playwright e2e + screenshot tests (no runtime effect).

### To revert
```bash
git revert <sha>
git push origin main
```
Railway redeploys and installs the old pins. No migration is involved.

### What revert restores, and what it does NOT
- ✅ Old library versions, old font loading, old image, old colours.
- ⚠️ Nothing is written in a new format: Fernet ciphertext from 42 and 46 is interchangeable, so no stored
  secret needs re-encrypting in either direction.
- ⚠️ Revert does not remove the Playwright files unless you revert the whole commit.

### Kill switch (if any)
None. If bots suddenly fail to start with "decrypt" errors in the logs, revert immediately.

### Safety properties (verified, not assumed)
- Encrypt/decrypt round-trip on 46.0.7; 219 backend and 146 Guildizer tests pass on the new pins.
- Not verified: production traffic on the new versions (first deploy is the real test).

---

## `0f4ea06` — a paid Telegizer plan now counts as Pro for Guildizer custom bots
**Date:** 2026-11-03 · **Risk:** medium · **Touches:** data deletion (custom-bot lifecycle), plan limits

### What changed
- Connecting a custom bot used to need a Pro *Guildizer server*; a Telegizer Pro/Enterprise/Business plan alone
  was refused with `pro_required`. It now also passes if a paid Telegizer plan was seen on the user's request.
- New column `users.unified_pro_until` (added by the self-heal ALTER at startup). Each visit to the Bots page or a
  connect attempt with a paid token pushes it 35 days ahead. The lifecycle job (warn, pause, delete after a lapse)
  has no request token, so it reads this column; without it, these owners' bots would have been paused/deleted.
- The Guildizer UI shows the backend's real reason instead of "Something went wrong".

### To revert
```bash
git revert <sha>
git push origin main
```
The extra column stays in the database, unused and harmless.

### What revert restores, and what it does NOT
- ✅ Connecting needs a Pro Guildizer server again.
- ⚠️ Bots already connected via a Telegizer-only plan stay connected, but with the old rule the lifecycle job sees
  their owner as lapsed (notice day 0, pause day 7, delete day 22 once dry-run is off). Use the kill switch
  below instead, or give those owners a Pro server first.
- ⚠️ Nothing paused or deleted by the lifecycle job comes back.

### Kill switch (if any)
`UNIFIED_PRO_CUSTOM_BOTS_ENABLED=0` on the Guildizer service: Telegizer plans stop counting immediately (same
effect as a revert, same warning above about existing bots). Lifecycle itself: `CUSTOM_BOT_LIFECYCLE_ENABLED=0`
stops all warnings/pauses/deletes; `CUSTOM_BOT_LIFECYCLE_DRY_RUN` is still 1 by default.

### Safety properties (verified, not assumed)
- Unit tests: grace window honoured, expiry honoured, kill switch honoured, only a paid token stamps the user.
- Fail-closed: if the Telegizer API can't be reached nothing is stamped; an existing stamp just runs out.
- Not verified: the live Telegizer `/api/auth/me` round trip from production.

---

## `3424368` — auto-delete the bot's replies to commands (rank, leaderboard, help ...)
**Date:** 2026-11-03 · **Risk:** medium · **Touches:** bot hot path (wraps `telegram.Message.reply_*` once per process), message deletion

### What changed
- New `backend/command_cleanup.py`. After the bot answers a command in a group it can delete that reply (and the
  member's command message when `auto_clean.delete_commands` is on) after N seconds.
- Two new group settings under `auto_clean`: `rank_reply_delete_seconds` (/rank /xp /me /leaderboard) and
  `command_reply_delete_seconds` (all other commands). Both default to 0 = keep, so nothing changes until an owner sets them.
  Fields added to Group Settings -> Auto Clean. Moderation commands, /start and /linkgroup are never touched.
- The official bot now honours `delete_commands` too (before, only custom bots did).
- Guildizer (Discord): the public `/leaderboard` reply can delete itself (`leveling2.leaderboard_delete_after_seconds`, default 0 = keep,
  max 3600). `/rank` and the other commands were already private (ephemeral). Same kill switch.

### To revert
```bash
git revert 3424368
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Replies stay in the chat again; no wrapper on the reply methods.
- ⚠️ Messages already deleted are gone. The two settings stay in saved group settings, unused.
- ⚠️ Deletions waiting on a timer are lost on any restart (those replies simply stay).

### Kill switch (if any)
`COMMAND_AUTODELETE_ENABLED=0` on the backend service stops every deletion immediately, with no deploy.

### Safety properties (verified, not assumed)
- 11 unit tests (fake Message): defaults keep everything, rank vs general delay, moderation commands skipped,
  private chats ignored, kill switch, a failing settings lookup never breaks the reply, wrapper installed once.
- Not verified against real Telegram (python-telegram-bot is not installed in the local test environment).

---

## `17f7395` — Guildizer team access: viewer role, kill switches, direct DM invites (parity with Telegizer)
**Date:** 2026-11-03 · **Risk:** medium · **Touches:** access control (who can change a server), bot hot path (`on_interaction`), outbound DMs

### What changed
- `access.can_manage_guild` now honours the seat role: a **viewer** can read but every write endpoint answers 403
  (before, `role` was stored but ignored, so every team member was a full manager). Open access codes are hidden from viewers.
- Access codes can be created as manager or viewer. Owners can change a member's role (new PATCH).
- New direct invite: owner searches the server's member list, the serving bot (official or the owner's custom bot) DMs
  Accept / Decline buttons; accepting creates the seat. New `team_invites` columns `invitee_discord_id`, `invitee_name`,
  `declined_at` (added by the startup self-heal ALTER). New `team_direct.py`, `on_interaction` in `bot_core.py` (only
  reacts to `gti:` button ids, ignores everything else).
- Team tab shows role pickers, member search, invitation history and a view-only banner.

### To revert
```bash
git revert 17f7395
git push origin main
```
The three new `team_invites` columns stay in the database, unused.

### What revert restores, and what it does NOT
- ✅ Every team seat is a full manager again (viewers get write access back), no DM invites, no role picker.
- ⚠️ DMs already sent stay in people's Discord inboxes; their buttons then do nothing.
- ⚠️ Seats created from accepted invitations stay, and any viewer seat becomes a full manager seat after a revert.
  Remove those seats first if that matters.

### Kill switch (if any)
- `GUILD_TEAM_ACCESS_ENABLED=0` on the Guildizer **web** service: team seats stop granting any access and new codes /
  redemptions are refused (people with Manage Server on Discord are unaffected).
- `GUILD_TEAM_DIRECT_INVITES_ENABLED=0`: no new direct invites; pending ones can no longer be accepted. Existing seats stay.
- Set the same variables on the **bot** service too so the Accept button is refused there as well.

### Safety properties (verified, not assumed)
- 16 new tests with forged sessions: viewer read-only (incl. other endpoints), codes hidden from viewers, kill switches,
  role carried by codes, direct invite DM payload/buttons, refusal cases, failed DM leaves no row, only the invitee can answer,
  expired/used/declined handled, direct invites cannot be redeemed by code.
- Only people already in the server's member list can be invited; one pending invite per person.
- Not verified: a real Discord DM and button press (needs the live bot).

---

## Disconnecting or unlinking a custom Discord bot now also removes it from that server
**Date:** 2026-11-03 · **Risk:** medium · **Touches:** data deletion (bot membership in customers' Discord servers)

### What changed
- Unlink on a server card sends `?leave=1`: the bot leaves that one server. Disconnect on a bot sends it too: the bot leaves only the
  servers linked to it, using its own token before the token is deleted (`discord_api.leave_guilds`, best effort, never blocks).
- Servers the bot is in but that were never linked to it are left alone.
- After leaving, a server is marked installed only if the official bot is really in it (checked with the official token); otherwise it drops off the dashboard.
- The confirm dialog says so. Without `?leave=1` (old clients) nothing changes.

### To revert
```bash
git revert $(git log --grep="also removes it from its Discord" --format=%h -1)
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Disconnect goes back to only unlinking and deleting the record; the bot stays in the Discord server, idle.
- ⚠️ Bots that already left servers do NOT come back. The owner must re-invite them.

### Kill switch (if any)
- `LEAVE_ON_DISCONNECT=0` on the Guildizer **web** service: Disconnect stops contacting Discord (bot stays in servers). Takes effect on restart.

### Safety properties (verified, not assumed)
- 5 new tests: leave runs with the decrypted token on only the linked servers, unlink leaves just that server, no `leave` param never contacts Discord, kill switch still disconnects, failures are counted instead of raising.
- Not verified: a real Discord leave call (needs a live token).

---

## Guildizer custom bots redesign: card list, minimal bot page, Stop / Start
**Date:** 2026-11-03 · **Risk:** medium · **Touches:** bot hot path (Stop switches a live bot off), Guildizer bots UI

### What changed
- `/guildizer/bots` is now a card grid (search, "N of 5 bots", Servers / Analytics / Add Server / Stop-Start / Delete).
  New `/guildizer/bots/:botId` shows only that bot's linked servers. Token and Re-check moved into the card's ⋯ menu.
- New endpoints `POST /api/custom-bots/<id>/stop` and `/start`. Stop sets status `disabled`, which the fleet worker already
  treats as "not wanted" and stops the gateway client on its next tick. Start needs Pro and sets `needs_restart`.
- Delete and Unlink use confirmation dialogs (they were browser confirms).

### To revert
```bash
git revert $(git log --grep="custom bots redesign" --format=%h -1)
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The old single-page bots view returns; the Stop/Start endpoints disappear.
- ⚠️ A bot that was Stopped stays `disabled` in the database and offline. Set it back with `UPDATE custom_bots SET status='active', needs_restart=true WHERE id=<id>;` or re-enable it before reverting.
- ⚠️ Servers linked to a stopped bot get no bot replies until it is started again.

### Kill switch (if any)
None for the UI. A stopped bot is restarted from its card (Start) or with the SQL above.

### Safety properties (verified, not assumed)
- 3 new tests: stop/start round trip, Start refused without Pro or when already running, paused bots can't be stopped, other owners get 404.
- Not verified: the layout in a real browser at phone width, and a real Discord invite round trip.

---

## Knowledge-base embeddings use the platform key (OpenAI vault/env, then OpenRouter); upload CSRF fix; error auto-hide
**Date:** 2026-11-04 · **Risk:** medium · **Touches:** bot hot path (knowledge-base answers and indexing)

### What changed
- Embeddings now resolve a key in this order: the group's own OpenAI/custom key, the platform `OPENAI_API_KEY` (admin vault first, then env), then OpenRouter
  (the group's own key, else `PLATFORM_OPENROUTER_API_KEY`) using the model `openai/text-embedding-3-small`. Before, only the raw env `OPENAI_API_KEY` was read, so
  Enterprise groups running on the platform OpenRouter key got "no AI API key is configured" on every sync and upload. The same route is used to embed questions.
- A provider error (quota, bad key) is now reported as such instead of being called a missing key.
- Document upload (raw XHR) now falls back to the Bearer token like every other request; it was rejected with "CSRF validation failed".
- The long red sync-error text under a source hides after 30 s; the "Last sync failed" chip stays and its tooltip keeps the reason.

### To revert
```bash
git revert $(git log --grep="knowledge-base embeddings" --format=%h -1)
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Embeddings go back to OpenAI-only (env key); OpenRouter-only setups fail with "no AI API key" again.
- ⚠️ Chunks already embedded through OpenRouter stay stored. They are the same model/dimensions as OpenAI's, so they keep working after a revert.
- ⚠️ OpenRouter embedding calls already made were billed to the platform key; a revert does not refund them.

### Kill switch (if any)
None added. Setting `OPENAI_API_KEY` (vault or env) makes embeddings use OpenAI instead of OpenRouter at once.

### Safety properties (verified, not assumed)
- 8 new tests (route order, OpenRouter prefixed model, honest error message). Existing KB tests: 25 pass; the same 10 fail with and without this change because `bs4` is not installed on the dev machine.
- Not verified: a live OpenRouter embeddings call (no key on the dev machine). The first real sync will show it; a failure now states the provider's error.

---

## Guildizer + Echo embeddings use the OpenRouter key when there is no OpenAI key; Guildizer error text auto-hides
**Date:** 2026-11-04 · **Risk:** medium · **Touches:** bot hot path (Guildizer knowledge indexing and /ask retrieval, Echo semantic search)

### What changed
- Guildizer `kb_index._embed` used only `OPENAI_API_KEY` on the Guildizer service. It now falls back to that service's `OPENROUTER_API_KEY`
  (model `openai/text-embedding-3-small`). A real provider error is now reported as such instead of "no key". Question embedding goes through the same function.
- Echo: `embeddings.embed_text` sent the unprefixed model name to OpenRouter; it now sends `openai/text-embedding-3-small`.
  `embedding_service` (notes) routes `sk-or-` keys to OpenRouter and falls back to `PLATFORM_OPENROUTER_API_KEY` when no OpenAI platform key exists.
- Guildizer sources list: the failure text hides after 30 s; the chip's tooltip keeps the reason.
- Guildizer has no CSRF-token mechanism (Origin check only), so the Telegram upload bug does not exist there.

### To revert
```bash
git revert $(git log --grep="Guildizer + Echo embeddings" --format=%h -1)
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Guildizer embeddings need `OPENAI_API_KEY` again; Echo goes back to OpenAI-only embeddings.
- ⚠️ Vectors already stored through OpenRouter stay; same model and dimensions, so they keep working.
- ⚠️ OpenRouter embedding calls already made were billed; a revert does not refund them.

### Kill switch (if any)
None added. Setting `OPENAI_API_KEY` on the Guildizer service (or the Echo/Telegizer vault) makes embeddings use OpenAI at once.

### Safety properties (verified, not assumed)
- 4 Guildizer + 4 Echo tests; the full Guildizer suite passes (183). The Telegram/Echo backend suite has the same failing set with and without this change (dev machine lacks `bs4`).
- Not verified: a live OpenRouter embeddings call.

---

## `FREE-CORE` - Member Verification, XP & Levels, Scheduled Messages and Raids opened to the Free plan
**Date:** 2026-11-04 · **Risk:** low · **Touches:** live plan limits

### What changed
- Free users can now enable verification, levels (XP), scheduled_messages and raids in group settings (`backend/routes/settings.py`).
- The matching Pro lock (incl. Raid Coordinator) in `frontend/src/config/featureRegistry.js` (`PLAN_GATES.pro`) was removed.
- Marketing already listed these as Free; Webhooks stay Pro and the Landing card now says Pro.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Free users can no longer turn these four features on.
- ⚠️ Anything a free user already enabled is NOT switched off by a revert; `partition_gated_settings` leaves already-on features alone.
- ⚠️ Scheduled messages already queued still send.

### Kill switch (if any)
Set `FREE_CORE_FEATURES_OPEN=0` on the backend service: the four features are gated behind Pro again at once (restart only, no deploy). The frontend no longer shows the Pro lock, so a blocked free user sees the server's upgrade error instead.

### Safety properties (verified, not assumed)
- `featureRegistry.test.js` passes (17); backend module imports and the gated set is raids, knowledge_base, webhooks, assistant.
- Not verified: a live free-account test of enabling each feature.

---

## `harden guild sync` — per-part sync, GS error codes, sync status banner
**Date:** 2026-11-04 · **Risk:** medium · **Touches:** hot path (bot join / worker boot guild sync)

### What changed
- Guild sync (worker boot, `on_guild_join`, dashboard resync) saves server record, channels and roles in separate savepoints; a failure in one no longer discards the others.
- New columns on `guilds`: `sync_status`, `sync_error_code`, `sync_error_detail` (additive, self-healed on startup).
- Dashboard shows a banner with a GS code, Retry and Copy report, and auto-retries once when a served server has no channels. Docs: `discord-board/SYNC_ERRORS.md`.
- Boot sync now commits per guild.

### To revert
```bash
git revert <sha of this commit>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Old all-or-nothing sync and no banner.
- ⚠️ The three new `guilds` columns stay in the database (harmless, unused).
- ⚠️ Channels/roles already saved stay saved.

### Kill switch (if any)
Set `GUILD_SYNC_SAVEPOINTS=0` on the **Discord Bot (worker)** service: sync returns to the old single-transaction behaviour (restart only, no deploy). The banner is read-only and cannot be switched off separately.

### Safety properties (verified, not assumed)
- `tests/test_guild_sync_resilience.py` passes (3): unregistered owner no longer aborts sync; a roles failure keeps channels and marks `partial` / GS-300; error classification.
- Frontend file passes ESLint.
- Not verified: live run against Discord/Postgres (tests use SQLite); the savepoint path on Postgres.

---

## Guildizer — per-action XP for raids, routed Campaigns workspace (Discord)
**Date:** 2026-11-04 · **Risk:** medium · **Touches:** XP payout (money-like), bot hot path (verify buttons), UI

### What changed
- New `discord-board/backend/campaign_rewards.py`: a raid can pay XP per action (like, retweet, comment, quote, follow) from `settings.action_xp`. Only actions that passed (verified, or accepted by an admin approving) are paid, only once the submission is verified. Each payout is recorded in `proof.xp_awarded` under a row lock, so nothing can be paid twice; finishing more actions later pays only the difference.
- Wired into: admin approve (`campaigns_api.py`), the bot's per-action panel and honor/auto-verify paths (`campaign_runtime.py`). Announcement, summary and the create/edit forms show the per-action XP.
- Routed Guildizer Campaigns workspace (UI only) and Telegizer-shaped read-only workspace API fields.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ One flat XP value per campaign/task, exactly as before.
- ⚠️ XP already granted stays granted (a revert never takes XP back). `proof.xp_awarded` and `settings.action_xp` stay in the rows (ignored).
- ⚠️ A raid approved while per-action XP was on paid only for passed actions; after a revert, re-approving it does NOT pay the flat remainder (it is treated as already paid).

### Kill switch
`CAMPAIGN_ACTION_XP_ENABLED=0` on the Guildizer API **and** the Discord Bot (worker) services: back to flat XP in ~30s, no deploy.

### Safety properties (verified, not assumed)
- `tests/test_campaign_action_xp.py` (10): partial pay, double approve pays once, top-up pays only the new action, nothing-passed pays 0, legacy flat-paid rows not paid again, manual actions paid on approve, kill switch, idempotent bot path, panel top-up after admin approval.
- Full Guildizer suite and the Playwright run pass. Not verified: Postgres row-lock behaviour (tests use SQLite) and a live Discord raid end to end.

---

## Guildizer warning escalation: fire once per step, one XP debit per event, bulk native slow mode
**Date:** 2026-11-04 · **Risk:** medium · **Touches:** hot path (warning ladder, XP debit), channel settings

### What changed
- A ladder step now fires only on the warning that reaches it (warning #3 for a step "at 3"), not again on #4, #5... Before, every later warning repeated the lower step.
- A warning that triggers an escalation now costs ONE XP debit (the escalation action's), not the warn debit plus the action debit.
- A step with no window of its own inherits the "count warnings from" lookback; a saved explicit 0 still means all-time.
- Native slow mode accepts many channels per call and refuses channel ids that are not in the server.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Old repeat-on-every-warning ladder behaviour and the double XP debit.
- ⚠️ Punishments, timeouts, XP debits and Discord channel cooldowns already applied are NOT undone.

### Kill switch
`WARN_LADDER_ONCE=0` on the Discord Bot (worker) **and** Guildizer API services: ladder steps repeat as before in ~30s, no deploy. (The XP-debit change has no switch.)

### Safety properties (verified, not assumed)
- `tests/test_warn_ladder_once.py`: steps fire at 3/5/7 only, kill switch, window inheritance. `tests/test_native_slowmode.py`: foreign channel rejected, partial failure reported.

---

## Guildizer XP penalty modes (fixed / percent / reset)
**Date:** 2026-11-04 · **Risk:** low · **Touches:** hot path (XP debit)

### What changed
- Each of warn/timeout/kick/ban can now be No deduction, Fixed XP, Percentage of current XP, or Reset to zero (`leveling2.penalty_<kind>_mode`). A missing mode means Fixed, so every saved server behaves exactly as before.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Fixed-XP-only penalties. Saved `*_mode` keys stay in the rows and are ignored.
- ⚠️ XP already deducted (ledger rows `penalty_<kind>`) is NOT restored; a server set to percent/reset would fall back to reading its stored number as fixed XP.

### Kill switch
None (default mode is unchanged behaviour). Setting every mode back to Fixed in the dashboard restores the old semantics.

### Safety properties (verified, not assumed)
- `tests/test_xp_penalty_modes.py`: rounding, 100% cap, floor at 0, ledger rows, legacy fixed values.

---

## Guildizer roles: privileged-role guards, rank replace policy, self-role publish lifecycle
**Date:** 2026-11-04 · **Risk:** medium · **Touches:** hot path (level role grants, self-role posting)

### What changed
- Level rewards no longer grant a role that carries moderation/management permissions (checked on the live role at grant time). Saving a self-role menu or a new level reward that points at such a role, @everyone, or an integration role is refused with a clear message.
- Optional "replace" rank policy (default stays "stack": keep every earned rank).
- Self-role menus have a derived status (draft/scheduled/publishing/published/unpublished/failed). Updating a published menu now edits the live Discord message in place instead of deleting and re-posting it; a moved channel or deleted message falls back to the old delete + re-post.
- New read-only roles API (counts + member lists from Discord) and a create-role endpoint (no permissions).

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Old unchecked level-reward grants, delete + re-post of menus.
- ⚠️ Roles already created in Discord, roles already granted/removed (including by "replace"), and messages already edited or deleted are NOT undone.

### Kill switch
`LEVEL_REWARD_SAFE_ONLY=0` on the Discord Bot (worker) services: level rewards grant any role again in ~30s, no deploy. "Replace" is off unless an admin sets it per server.

### Safety properties (verified, not assumed)
- `tests/test_roles_api.py` (privileged roles refused for menus and rewards, unavailable counts are null not 0, status lifecycle), `tests/test_xp_penalty_modes.py` (replace policy only drops lower ranks). Not verified: live Discord in-place message edit (no test guild).

---

## Guildizer role applications, staff grants, log-channel check
**Date:** 2026-11-04 · **Risk:** low-medium · **Touches:** grants real Discord roles (approvals, staff grant)

### What changed
- New `/applyrole` slash command and `role_applications` table (additive, created automatically). Staff approve/reject in Members → Roles; approval gives the real Discord role through the bot's token.
- Staff manual grant/revoke endpoints. Both paths refuse roles with moderation/management permissions, @everyone and integration roles.
- Staff log channel check (warns when @everyone can view it) and a test-message button.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ No `/applyrole`, no approval queue, no grant endpoints.
- ⚠️ Roles already granted by an approval or staff grant stay on the members; stored applications stay in the `role_applications` table (harmless, ignored); test messages already sent stay in the channel.

### Kill switch
Empty the "Roles open for application" list in Members → Roles: `/applyrole` then answers "isn't open for applications" immediately, no deploy.

### Safety properties (verified, not assumed)
- `tests/test_role_applications.py`: privileged roles refused, approve grants exactly once, second review 409, failed grant keeps the application pending, strangers get 403. Not verified: a live Discord grant (no test guild).

---

## Guildizer approvals, staff report, session revocation, slow-mode exclusions, review fixes
**Date:** 2026-11-04 · **Risk:** medium · **Touches:** hot path (warning ladder, level grants, automod slow mode), sessions

### What changed
- **Staff approval queue** (opt-in, default OFF): ladder kick/ban/timeout and level ranks can wait in a dashboard queue (`mod_approvals`, table `mod_approvals`). Approving runs the action through Discord.
- **Logout now revokes the session on the server** (`users.session_epoch`, additive column). Every cookie issued before logout stops working; old cookies keep working until the user's first logout.
- Server-wide slow mode: excluded channels / roles / staff log channels (optional; defaults keep today's behaviour except that the mod-log and alerts channels are now skipped).
- Weekly/monthly staff report to the mod-log channel (opt-in, default OFF). Award-history audit rows for level and self-role grants.
- Review fixes: "percent" penalty no longer inherits a fixed amount, "replace" rank policy only removes lower ranks once the higher role is held, role-application / approval reviews can't strand in "reviewing", old self-role entries no longer block saving, bulk slow-mode wait is bounded to 20 s.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Immediate ladder actions and rank grants, stateless sessions, no staff report.
- ⚠️ Actions already approved and executed, roles already granted, reports already posted and sessions already revoked are NOT undone. Items still waiting in `mod_approvals` are never executed after a revert (they stay as rows).

### Kill switch
Untick every action in "Staff approval" (Moderation → Behavior → Warning Escalation, and Members → Roles) to make the bot act immediately again; turn the Staff report switch off. No env var needed. The earlier `WARN_LADDER_ONCE` and `LEVEL_REWARD_SAFE_ONLY` switches still apply.

### Safety properties (verified, not assumed)
- `tests/test_approvals.py` (approve executes once, failed execution stays pending and retries, stale claim takeover, privileged rank refused, report schedule), `tests/test_roles_api.py` (logout revokes a copied cookie, history), `tests/test_native_slowmode.py` (exclusions). Not verified: a live Discord kick/ban/role grant from the queue.

---

## Guildizer race fixes: unique indexes, row locks, publish claim, Discord-change history
**Date:** 2026-11-04 · **Risk:** low-medium · **Touches:** schema (indexes), bot hot path (self-role posting, member updates)

### What changed
- Three partial unique indexes on `role_applications` / `mod_approvals` (one open item per member). Existing duplicate pending rows are closed on startup.
- Trusted-bot edits and self-role publishing now take row locks; a published-menu claim prevents two workers posting the same menu.
- The bot logs role changes made outside Guildizer ("Changed in Discord") into the award history.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Previous behaviour (check-then-insert, no claim, no Discord-change rows).
- ⚠️ The three indexes stay in the database after a revert (harmless; drop with `DROP INDEX uq_role_app_pending, uq_mod_approval_open, uq_mod_approval_rank` if ever needed). Duplicate rows closed at startup stay closed; history rows already written stay.

### Kill switch
None needed for the indexes/locks. To stop the Discord-change history rows only, there is no env flag - revert the commit (they are advisory rows, nothing depends on them).

### Safety properties (verified, not assumed)
- `tests/test_approvals.py`: DB refuses duplicate pending rows, a lost race returns already-pending, publish claim exclusive + expires, existing message adopted, Discord-change rows deduped and flood-guarded. Not verified: Postgres `FOR UPDATE` behaviour under real concurrency (tests run on SQLite, where it is a no-op).

---

## Guildizer security hardening round 2 (privileged roles, hierarchy, team seats, idempotent XP)
**Date:** 2026-11-05 · **Risk:** medium-high · **Touches:** bot hot path (automod ladder, moderation commands, auto-roles, workflows), money-adjacent none, team permissions

### What changed
- **Auto-roles and workflow `add_role` can no longer grant privileged roles** (refused on save, skipped at grant time). Kill switch `LEVEL_REWARD_SAFE_ONLY=0` also lifts this.
- **Slash moderation needs a higher top role than the target** (owner exempt); `ban`/`kick` can no longer be set to "everyone" (existing "everyone" settings for them are treated as admins-only).
- **Automatic ladder never punishes the owner, administrators or anyone at/above the bot** (warning still counts, event is logged as `protected`).
- **Dashboard moderation actions** refuse owner / administrator / above-bot targets, record which dashboard user acted, and use the serving bot's token.
- **Team seats:** inviting / promoting / removing seats now needs Discord Manage Server (a "manager" seat can no longer mint managers). Viewers see a view-only banner and no inbound-webhook secrets.
- XP penalties are idempotent per event key (retried event is not charged twice); "reset XP to zero" needs an explicit confirm flag from the dashboard.
- Bulk moderation save no longer overwrites the trusted-bot list; custom commands can't shadow `/applyrole`, need a response, max 50; outbound webhooks no longer follow redirects; scheduled-message failures are recorded (`scheduled_messages.last_error`, additive column); settings export/import now carries the AutoMod / ladder / warnings config (ids stripped).

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Old permission rules (team managers can invite; "everyone" ban/kick; unchecked auto-roles).
- ⚠️ Nothing already moderated, granted, charged or logged is undone. The `last_error` column stays (harmless).

### Kill switch
- `GUILD_TEAM_MANAGER_CAN_INVITE=1` (Guildizer API): team managers can manage seats again, in ~30 s.
- `LEVEL_REWARD_SAFE_ONLY=0` (Discord Bot): auto-roles / workflow role grants / level rewards stop checking for privileged roles.
- Hierarchy checks have no switch (they only block actions that Discord would also refuse or that escalate privilege).

### Safety properties (verified, not assumed)
- `tests/test_approvals.py` (autorole/workflow refusal, dashboard safeguards, slash hierarchy, key idempotency, export without ids, scheduled failure recorded), `tests/test_team_access.py` (seat rules, viewer secrets). Not verified: live Discord.

---

## Guildizer campaign reward roles + audit gap fixes (webhooks, digest, mirrors, escalation learn, analytics)
**Date:** 2026-11-05 · **Risk:** medium · **Touches:** grants real Discord roles (campaign rewards), outbound HTTP (webhooks), bot hot path (on_message reply hook, content loop)

### What changed
- **Campaign reward roles:** a campaign can name a role (`campaign.settings.reward_role_id`, set in Members → Roles → Campaign reward roles). The bot grants it once to every member whose submission is verified (`campaign_submissions.role_granted_at`, additive columns). Plain roles only; failed grants back off and close out after 5 tries. Turning it on does NOT touch members verified earlier unless "include past" is ticked.
- **Webhooks:** outbound calls resolve the host once, validate it, and connect to exactly that address (DNS-rebinding safe), no redirects; URL/secret editable; "Test" button. **Mirror rules:** the source channel must belong to the server (it was unchecked: another server's channel could be mirrored); rules are editable.
- **Digest:** time zone, "Send now", catch-up when the bot missed the day.
- **Escalation learn** (opt-in): a staff reply to an escalation alert saves question + answer to the knowledge base.
- Analytics overview: moderation actions per day, members by level. AutoMod: caps threshold exposed.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ No campaign role sweep, plain webhook posting, UTC-only digest.
- ⚠️ Roles already granted to campaign completers stay on the members. Knowledge entries already learned stay. Digests/test events already sent stay sent. New columns/keys stay (harmless).

### Kill switch
- Campaign roles: clear the reward role on each campaign in Members → Roles (or `LEVEL_REWARD_SAFE_ONLY=0` only relaxes the privileged-role check - it does not stop grants). Escalation learn and digest "send now" are per-server switches in the dashboard.
- Pinned webhook connections: revert the commit (no env flag).

### Safety properties (verified, not assumed)
- `tests/test_approvals.py::test_campaign_reward_role_*` (granted once per member, retroactive off by default, privileged refused), `tests/test_webhooks_hardening.py` (pinned connect, mixed public/private DNS refused, mirror source check, digest zone/catch-up/send-now, escalation helpers, analytics). Not verified: a real Discord grant, real DNS, real Postgres (`func.date`).

---

## Guildizer webhook proxy opt-in + dialog tests
**Date:** 2026-11-05 · **Risk:** low · **Touches:** outbound HTTP (webhooks)

### What changed
- Outbound webhooks still ignore `HTTP(S)_PROXY` by default (the connection is pinned to the validated address). Setting `OUTBOUND_USE_PROXY=1` lets a deployment that must use an egress proxy send through it.
- Component tests for the webhook and mirror edit dialogs (`AutomationDialogs.test.js`).

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Webhooks ignoring the proxy environment unconditionally (previous behaviour).
- ⚠️ Nothing sent is undone.

### Kill switch
Unset `OUTBOUND_USE_PROXY` (Guildizer API + Discord Bot services): back to direct, pinned connections in ~30 s.

### Safety properties (verified, not assumed)
- `tests/test_webhooks_hardening.py::test_proxy_environment_is_ignored_unless_explicitly_allowed`. With the proxy on, the proxy does its own DNS, so the DNS-rebinding pin does not apply.

---

## `(this commit)` — team invitations: re-send always works, no more rolled-back invites
**Date:** 2026-11-09 · **Risk:** low · **Touches:** data deletion (superseded pending invitations)

### What changed
- Root cause: the invite audit log wrote a `bot_events` row whose `telegram_group_id` is a foreign key to
  `telegram_groups`. Groups owned only through the legacy Bot/Group system have no such row, so the commit
  failed AFTER the Telegram DM was sent. The row was rolled back (Accept button → "no longer valid") and the
  error was misreported as "already pending".
- Invite is now committed BEFORE the DM; the audit log is best-effort and uses `audit_group_id()` (NULL for legacy groups).
- Sending a new invitation deletes any earlier unanswered one to the same person (old buttons → "no longer valid").
  Accepted/declined history is never touched.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Old behaviour (duplicate send refused with "already pending").
- ⚠️ Pending invitations already superseded stay deleted; DMs already sent stay sent.

### Kill switch (if any)
`GROUP_TEAM_DIRECT_INVITES_ENABLED=0` pauses direct invitations (existing switch, no deploy).

### Safety properties (verified, not assumed)
- 30 tests in `test_group_direct_invites.py` pass, incl. legacy-group regression and supersede test.
- Unique index still guarantees one pending invite per person; a conflict returns 409 without sending.

---

## `(this commit)` — auto-delete of command replies on every bot (Telegram + Discord, official + custom)
**Date:** 2026-11-09 · **Risk:** medium · **Touches:** hot path (every group command), data deletion (bot messages only)

### What changed
- Telegram: `command_cleanup` now wraps `CommandHandler.handle_update` and `Bot.send_*` (scoped to the running command, reset in `finally`) plus more `Message.reply_*` methods, so replies sent via `bot.send_message` and the member's `/command` itself are cleaned too. Controls are on the XP & Roles tab (and Moderation → Auto Clean). Moderation/setup commands are never touched.
- Discord (official + custom bots share `bot_core`): new `leveling2.command_reply_delete_after_seconds` (max 900) deletes any PUBLIC slash-command reply; ephemeral replies untouched. Set in Leveling tab.
- Everything is OFF by default (0 = keep).

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Previous narrower behaviour (only `reply_text/html/markdown/photo` replies on Telegram; Discord `/leaderboard` only).
- ⚠️ Messages already deleted do not come back. Saved settings stay in the database, harmless.

### Kill switch (if any)
`COMMAND_AUTODELETE_ENABLED=0` on Railway stops all deletion on Telegram and Discord in ~30 s, no deploy.

### Safety properties (verified, not assumed)
- Tests: 14 in `test_command_cleanup.py` (scope never leaks, other chats/commands untouched), Discord clamp/kill-switch/ephemeral test, full discord-board suite green.
- Telegram scope uses a ContextVar reset in `finally`, so a welcome/warn message from another update is never deleted.

---

## `(this commit)` — unified per-command Command Management (delete command / delete reply / time / status), persisted cleanup jobs
**Date:** 2026-11-09 · **Risk:** medium · **Touches:** data deletion (command + bot messages), hot path (every group command / slash command)

### What changed
- New table UI (Command | Who Can Access | Delete Command | Delete Reply | Time | Status) replaces the old routing cards and auto-delete boxes (Telegram XP & Roles + Moderation → Auto Clean, Guildizer Leveling). Rows are saved per bot + group/server + command.
- Cleanup is now a **persisted job** (`command_cleanup_jobs` table on both backends): one job per command run, one deadline, started when the reply is sent. A timer in each bot process fires it; a sweeper in every bot runner recovers overdue jobs after a restart. Claimed with an atomic UPDATE so workers never double-delete.
- Status OFF makes the command refuse to run (Telegram: routing check; Discord: command tree check).
- Groups/servers that never save the table keep their old auto_clean / leveling2 delays (mapped onto rows, 0 = keep), so nothing starts deleting by surprise.
- Discord can only delete the bot's reply (slash commands are not messages); delays are capped at 890 s (interaction token lifetime).

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Old behaviour: in-memory timers from the previous release and the old settings boxes. Saved `command_table` rows stay in settings JSON and are ignored.
- ⚠️ Messages already deleted do not come back. Pending jobs in `command_cleanup_jobs` are simply never run after a revert (harmless rows; delete them if you like). A command switched OFF in the table starts working again.

### Kill switch (if any)
`COMMAND_AUTODELETE_ENABLED=0` on Railway (Telegram service AND Guildizer service) stops every deletion in ~30 s, no deploy. Pending jobs wait and run when it is turned back on (use `UPDATE command_cleanup_jobs SET status='done' WHERE status='pending'` to drop them instead). The Status switch is per command and not affected by this variable.

### Safety properties (verified, not assumed)
- Telegram: 26 tests on the real job store (SQLite): deadlines, independence per command/chat/bot, restart recovery, lease expiry, double-claim race, missing delete right, retry, late replies, scope never leaks.
- Discord: 13 tests incl. restart recovery, API round-trip, per-server isolation, ephemeral replies skipped. Frontend: 5 component tests.
- Not verified live: real Telegram/Discord deletions in production (no test bot access from this environment).

---

## `<sha>` — Members analytics: real totals, message-based Active, join-based New
**Date:** 2026-11-09 · **Risk:** low · **Touches:** hot path (one throttled write per member per minute on every group message)

### What changed
- Total members now uses the live group count from Telegram/Discord (never below tracked rows); was only the tracked-member rows.
- Every human group message stamps `last_message_at` (official bot: any message, even with XP off; custom bot: every message). Active = sent at least one message. All-time / 30d / 7d / 24h breakdown, clickable in the dashboard.
- Campaign proof links are clickable; CSV export is named after the campaign (CORS now exposes Content-Disposition).
- Official `/leaderboard` and settings top-10 skip 0-XP members (join rows would otherwise fill them).
- Official bot creates the member row at join, so New = every join (verified or not). Guildizer New uses the daily join rollup.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Old tile numbers and no extra write on messages.
- ⚠️ `last_message_at` values and member rows already written stay in the database (harmless).

### Kill switch (if any)
`MEMBER_ACTIVITY_TRACKING=0` on Railway stops the per-message write (30s, no deploy). Totals/labels are read-only and unaffected.

### Safety properties (verified, not assumed)
- Write is throttled to 1/member/minute, wrapped in try/except, never blocks message handling.
- Analytics tests pass for Telegram (10) and Guildizer (9).

## `b73eb77` — Command Management table for every command (Telegram + Discord)
**Date:** 2026-11-10 · **Risk:** medium · **Touches:** bot hot path / data deletion

### What changed
- Telegram: the table now lists moderation commands, /verify, /mywallet and the group's custom commands. A new generic gate in `command_cleanup` ignores any group command whose **Status is off** or that is used **outside its allowed topics** (before this, only /xp /rank /leaderboard and custom commands honoured it).
- Telegram dashboard: Verification, Invite, AI, Moderation and Auto Clean sections each show the same table for their own commands (the old "Command Routing" cards are gone).
- Discord: moderation slash commands and /applyrole added to the table (Status switch already applied to all slash commands); Command Management cards in Leveling, Moderation and Commands.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Old dashboard cards and the shorter command list; commands are no longer silenced by Status/topic rules except /xp /rank /leaderboard and custom commands.
- ⚠️ Saved table rows stay in group settings (harmless). Messages already deleted by a cleanup timer are not restored.

### Kill switch (if any)
`COMMAND_GATE_ENABLED=0` on Railway stops the new Status/topic gate for all Telegram commands (30s, no deploy). `COMMAND_AUTODELETE_ENABLED=0` stops all timed deletions.

### Safety properties (verified, not assumed)
- /start and /linkgroup are never gated; /xp /rank /leaderboard keep their own handler (incl. the "restricted reply" message).
- Gate errors fail open (command runs). Backend tests: Telegram 29, Discord 13; frontend 87 pass.

## `5201046` — Command table: "Who Can Access" roles (Admins / Members) + separate "Where" column
**Date:** 2026-11-10 · **Risk:** medium · **Touches:** bot hot path (command gate)

### What changed
- Telegram command table: "Who Can Access" is now a multi-select (Everyone / Admins / Members) and a new "Where" column holds Everywhere / Selected topics.
- The gate in `command_cleanup` ignores a command when the sender's role doesn't match (admin = Telegram creator/administrator, anonymous group admins count as admins). Applies to every command, /xp /rank /leaderboard included.
- Roles are stored as `roles` inside each command's `command_routing` rule. Absent = everyone, so existing groups are unchanged.

### To revert
```bash
git revert 5201046
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Old single "Who Can Access" dropdown; commands stop being role-restricted.
- ⚠️ Saved `roles` values stay in group settings (harmless, ignored). Commands already ignored are not replayed.

### Kill switch (if any)
`COMMAND_ROLES_ENABLED=0` on Railway stops all role checks (30s, no deploy). Commands then run for everyone again.

### Safety properties (verified, not assumed)
- Role lookup is cached 60s per user and fails open: if Telegram can't be asked, the command runs.
- Only a single role (admins-only or members-only) restricts; both or none = everyone. Backend tests for roles, round trip and end-to-end gate pass; frontend 88 pass. Unrelated knowledge-sources tests were already failing before this change.


---

## `285f164` — "Removed / Left" badge: bots record when a member leaves or is removed
**Date:** 2026-11-12 · **Risk:** low · **Touches:** bot hot path (group service-message handlers, official + custom bots), two nullable columns

### What changed
- `members` and `official_members` get nullable `removed_at` / `removed_reason` columns (added on startup with `ADD COLUMN IF NOT EXISTS`).
- The group service-message handler in both bots now records a left/kicked member (and clears it when they rejoin) before the auto-clean early return. Wrapped in try/except, never raises.
- Dashboard kick/ban sets the flag, unban clears it. The leaderboard and members APIs return `removed`, the UI shows a badge and a "Hide removed" toggle.

### To revert
```bash
git revert 285f164
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Bots stop recording leaves; the badge UI disappears.
- ⚠️ The two new columns stay in the database (harmless, unused). Flags already written stay.
- ⚠️ Nothing is deleted or sent by this feature, so there is nothing else to undo.

### Kill switch
`MEMBER_LEAVE_TRACKING=0` on Railway (30s): the bots stop writing the flags and the dashboard hammer stops setting them. The badge still derives from the moderation log.

### Safety properties (verified, not assumed)
- Display-only: no enforcement threshold, XP, or ban logic reads these columns.
- Only updates an existing member row; never creates rows; bots are ignored.
- Tests cover the flag, the log fallback, rejoin and expired temp-ban.

## `b6826ff` — "Left / Removed / Banned" badge for Discord (Guildizer) members
**Date:** 2026-11-12 · **Risk:** low · **Touches:** bot hot path (Discord member join/leave/ban events), two nullable columns

### What changed
- Discord `members` gets nullable `removed_at` / `removed_reason` (added on startup by the existing self-heal).
- `on_member_remove`, `on_member_ban` and `on_member_join` record a leave/ban and clear it on rejoin; the dashboard kick/ban/tempban/unban does the same. Each call is wrapped so it can never break the event.
- The Guildizer leaderboard and Members list show the badge.

### To revert
```bash
git revert b6826ff
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The bot stops recording leaves; the badge disappears.
- ⚠️ The two new columns stay in the database (harmless). Flags already written stay.
- ⚠️ Nothing is deleted or sent by this feature.

### Kill switch
`MEMBER_LEAVE_TRACKING=0` on the **Discord Bot (worker)** and the Guildizer web service (30s): no more flags are written. Same variable as the Telegram side.

### Safety properties (verified, not assumed)
- Display-only; only updates an existing row, never creates one; bots are ignored.
- A leave event right after a dashboard kick keeps the kick reason. Activity after the removal counts as "back".
- 4 new tests; full Discord suite 279 pass.

---

---

## `419ce03` — Per-task X auto-verify + targets for multi-task campaigns, one X handle per account
**Date:** 2026-11-12 · **Risk:** medium · **Touches:** XP awarding (auto-verifies a task submission and pays its XP), live X API calls on the submit path

### What changed
- A task inside a multi-task campaign (Telegram and Discord) can now carry its own X targets (likes, retweets, comments, quotes, follows) and an "Auto-verify on X" switch (Pro). Stored in the task `settings`; Discord gets a healed nullable `campaign_tasks.settings` JSON column.
- On submit, a pending submission for such a task is upgraded to verified only when the X check confirms every provable goal. Anything unsure stays pending for review. Nothing is ever auto-rejected.
- Telegram: one X handle can be linked to only one Telegram account (the saved handle is already shared across groups). A typed handle that belongs to another account is never auto-verified.
- UI: locked campaigns now show their tasks and (single-task) proof fields read-only.

### To revert
```bash
git revert 419ce03
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Tasks go back to manual-review only; the handle rule disappears.
- ⚠️ XP already paid for auto-verified task submissions is NOT taken back; those submissions stay verified.
- ⚠️ The Discord `campaign_tasks.settings` column stays (harmless). Task settings already saved stay in the database but are ignored.
- ⚠️ Handles already saved stay saved.

### Kill switch
`TASK_X_AUTOVERIFY_ENABLED=0` on Railway, on both the Telegizer service and the Discord Bot (worker) (30s, no deploy). `SOCIAL_HANDLE_UNIQUE=0` turns off only the one-handle rule.

### Safety properties (verified, not assumed)
- Upgrade-only: a task submission is never rejected or downgraded by this path; errors, a missing key or a non-Pro owner all leave it pending.
- Pro gate is enforced on the server (create and update, Telegram and Discord), not just in the UI.
- Tests: 7 Telegram, 4 Discord (positive match, uncertain stays pending, kill switch, non-Pro, saved handle, handle owned by someone else, one-handle rule).

---

## `e2faf82` — Guildizer parity pass: saved X handle per Discord account, team re-invite, KB fallbacks, leaderboard fixes
**Date:** 2026-11-12 · **Risk:** medium · **Touches:** XP awarding (handle used by auto-verify), bot hot path (Discord campaign panel), team invitations

### What changed
- Discord: a member's X handle is saved once per Discord account (new table `social_identities`) and reused by every campaign; the raid panel skips typing and shows Verify / Change handle. One X handle can belong to one Discord account. Telegram: the DM proof prompt offers the saved handle ("-" uses it).
- Team invitations (Discord): a new invite replaces an earlier unanswered one, and is committed before the DM is sent (Telegizer parity).
- Knowledge base (Discord): a rejected platform OpenAI key retries through OpenRouter; an X source that fails to embed no longer advances state or burns the cooldown.
- Discord `/leaderboard` ignores members with 0 XP; the dashboard leaderboard gets a "Hide removed" toggle.

### To revert
```bash
git revert e2faf82
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Campaign panel asks for the handle every time again; old invite / KB / leaderboard behaviour returns.
- ⚠️ The `social_identities` table and saved handles stay (harmless).
- ⚠️ XP already paid, invites already sent or replaced, and sources already synced are NOT undone.

### Kill switch
`SOCIAL_HANDLE_UNIQUE=0` on the Discord Bot (worker) and the Guildizer web service turns off the one-handle-one-account rule. `TASK_X_AUTOVERIFY_ENABLED=0` still disables per-task auto-verify.

### Safety properties (verified, not assumed)
- A typed handle owned by another account is never used to verify; errors fall back to pending, never to rejection.
- 7 new tests; full Discord suite 289 pass.

---

## `3e136b3` — Automatic X re-checks, follow-by-profile-link, handle safety, auto-verify defaults
**Date:** 2026-11-12 · **Risk:** medium · **Touches:** XP awarding (a background job now verifies submissions and pays XP), live X API calls on a 5-minute loop

### What changed
- A task submission that X had not shown yet is re-checked automatically every 5 minutes for 30 minutes (at most ~6 X calls each), then left for a human. Telegram: a Celery/in-process job; Discord: a bot loop. Upgrade-only: never rejects, skips flagged duplicates, same Pro / key gates.
- "Follow" tasks now work with a plain profile link (`x.com/Name`): the follow target is read from it (was only read from a /status link, so a follow task could never verify).
- Discord: only the task's own username-type field counts as the X handle (a UID or wallet is never taken as one or saved).
- Editor: new X tasks start with auto-verify ON (Pro) and an X handle field; Telegram / Discord join tasks start on automatic verification.

### To revert
```bash
git revert 3e136b3
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The re-check job stops; follow tasks need a /status link again; new tasks default to manual.
- ⚠️ Submissions already auto-verified by the re-check keep their verified status and their XP (a revert does not take XP back).

### Kill switch
`TASK_X_AUTOVERIFY_ENABLED=0` (Telegizer service and Discord Bot worker) stops BOTH the submit-time check and the re-check within ~30s, no deploy. The in-process job is `recheck_x_task_submissions` in `backend/app.py`.

### Safety properties (verified, not assumed)
- Compare-and-set on `status='pending'`, so a human decision or a second worker wins; XP is paid once.
- Only submissions 90 s to 30 min old are retried; flagged, closed-campaign and non-Pro cases are skipped.
- 7 new tests (Telegram 3, Discord 4); Discord suite 292 pass.

---

## `15004a8` — Button-driven tasks: short labels, link + Verify panel, live X / join check (Telegram + Discord)
**Date:** 2026-11-12 · **Risk:** medium · **Touches:** bot hot path (task buttons and callbacks), XP awarding (a Verify tap can verify and pay)

### What changed
- Task buttons show a short label with no XP ("🐦 Follow on X", "✈️ Join Telegram channel"); the owner can set their own "Button label". XP is shown once earned ("Verified! +5 XP added").
- A task that can be done with buttons alone now opens a small panel: a link button (the X account / the channel) and **Verify**. X tasks are checked live on the X API; Telegram join tasks by the bot. No typing - the X handle is asked once and remembered.
- Verify results: verified (XP paid once) / "not detected yet" (30 s cooldown, 3 tries) / after 3 misses it is sent to the admins as pending and re-checked automatically for 30 minutes. Never auto-rejected.
- Tasks that need typed or uploaded proof (wallet, UID, screenshot, link) keep the old proof flow. So do X tasks when auto-verify is off or no key is set.

### To revert
```bash
git revert 15004a8
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Long "Submit: <title> (+XP)" style buttons and the proof-by-typing flow return.
- ⚠️ Submissions already verified through a Verify tap keep their status and XP; a revert does not take XP back.
- ⚠️ Custom button labels saved on tasks stay in the task settings (ignored).

### Kill switch
`TASK_X_AUTOVERIFY_ENABLED=0` (Telegizer service and Discord Bot worker): X tasks stop using the panel and go back to the proof flow, and the X checks stop. No kill switch for the short labels (cosmetic).

### Safety properties (verified, not assumed)
- The Verify callback is registered (`engtv_` was missing from the callback filter until tested).
- One submission per member per task is enforced before and inside the submit path, so repeated taps cannot pay twice.
- Tests: 8 new Telegram panel tests, 5 new Discord panel tests; Discord suite 298 pass.

---

## `36b8d18` — Telegram join check: check the linked channel, and never blame the member when the bot cannot look
**Date:** 2026-11-12 · **Risk:** low-medium · **Touches:** bot hot path (campaign task callbacks)

### What changed
- A "join our channel / group" task now checks the chat named by its public `t.me/<name>` task link. Before, with no hidden `verify_chat` setting (there is no UI for it), it silently checked the campaign's OWN group.
- The membership check is now three-way: member / not a member / cannot check. When the bot cannot see the chat (not added, not an admin of a channel, private invite link), the member is NOT told "you haven't joined"; the task is sent to the admins for review instead. The "require membership" gate no longer blocks members in that case either.
- Which bot checks: the one running the campaign (Telegizer's official bot or the owner's custom bot), as before.
- Editor hint: the bot must be in that chat (admin for a channel); use the public link.

### To revert
```bash
git revert 36b8d18
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Join checks go back to the old rule (campaign's own group unless `verify_chat` is set; any failure reads as "not a member").
- ⚠️ Submissions already sent to review or verified by the new check stay as they are.

### Kill switch
None needed: the change only affects join tasks and falls back to manual review. `TASK_X_AUTOVERIFY_ENABLED` does not cover join checks.

### Safety properties (verified, not assumed)
- "cannot check" never auto-verifies and never rejects; it creates a pending submission.
- 4 new tests (link parsing, chat precedence, three-way check, review fallback); Telegram suite 266 pass.

---

## `a637776` — Per-task plan limits: paid-only task options enforced on the server, plus short (i) hints in the editor
**Date:** 2026-11-12 · **Risk:** low-medium · **Touches:** live plan limits (free plan), task editor

### What changed
- Free plans can no longer SAVE a task with a paid-only option, even by calling the API directly. Paid-only per task: automatic X verification, link-validity checks, and automatic verification for any platform other than Telegram (Discord: other than Discord). Still free: manual / honor / screenshot checks and the automatic Telegram join check (it costs nothing).
- Before, only campaign-level options were checked, so a free owner with one task could set a paid option on that task.
- Editor: the automatic-X switch shows a "Pro" chip and an upgrade tooltip on Free; paid-only verification choices are greyed out with "(Pro)"; a small (i) icon explains the Telegram join check (the bot must be in the group, admin for a channel) and the X check (Twitter API key + Pro/Enterprise). The campaign Settings page now knows the real plan.

### To revert
```bash
git revert a637776
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Task-level options are unchecked again (the earlier, looser behaviour); hints disappear.
- ⚠️ Nothing saved is changed by this feature. A free owner who already had such a task keeps it, but cannot re-save it after this change unless the option is removed.

### Kill switch
None (it is a plan check). To loosen it quickly, revert; there is no env var.

### Safety properties (verified, not assumed)
- The paid check runs on create and update; the free Telegram join check is explicitly allowed.
- Tests: pure-function and end-to-end (free owner gets 403 FEATURE_REQUIRES_PRO; free Telegram join task saves). Telegram suite 268 pass, Discord 298 pass.

---

## `6397e8e` — Hardening: malformed task links, and a 25-task cap on Telegram
**Date:** 2026-11-12 · **Risk:** low · **Touches:** bot hot path (task panel buttons), plan limits (task count)

### What changed
- A malformed task link (spaces, a typo, a script URL, too long) no longer reaches a Telegram or Discord link button. Telegram rejects the WHOLE message for a bad button URL, so the member would have seen nothing. The panel now sends without the link button instead.
- A campaign can hold at most 25 tasks on Telegram (Guildizer already had this limit). Telegram allows 100 buttons per message; 25 keeps the picker readable.

### To revert
```bash
git revert 6397e8e
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Links are passed to the buttons unchecked again; the task count is unlimited again.
- ⚠️ A campaign that already has more than 25 tasks is not changed; it can only be saved again with 25 or fewer.

### Kill switch
None (small validation). Revert to remove.

### Safety properties (verified, not assumed)
- 3 new tests (Telegram link + cap, Discord link); Telegram 270, Discord 299, frontend 95 tests pass.

---

## `032f5eb` — Free plans can run up to 3 tasks per campaign (Telegram + Discord)
**Date:** 2026-11-12 · **Risk:** medium (business) · **Touches:** live plan limits (free plan)

### What changed
- Multi-task campaigns used to be Pro-only (a free owner could have exactly 1 task). A free plan can now have up to **3 tasks per campaign**; Pro/Enterprise keep up to 25.
- Unchanged: Free still has 1 active campaign, 3 proof fields, and only the free-cost checks (manual, honor, screenshot, automatic Telegram join / Discord membership). Automatic X verification, link checks and other-platform automatic checks stay Pro.
- Editor: "Add task" stops at 3 on Free with a "(n/3)" note; plan notes and the multi-task switch label were updated.

### To revert
```bash
git revert 032f5eb
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Free is back to 1 task per campaign.
- ⚠️ Campaigns a free owner already saved with 2-3 tasks keep them and keep running; they just cannot be re-saved with more than 1 task.

### Kill switch
None (constant `FREE_MAX_TASKS`). To tighten it quickly set `FREE_MAX_TASKS = 1` in `backend/engagement.py` and `discord-board/backend/campaigns_api.py` (a one-line deploy).

### Safety properties (verified, not assumed)
- Server-side on create and update, both platforms; Free over 3 gets 403 FEATURE_REQUIRES_PRO, Pro up to 25.
- Tests: Telegram 271, Discord 300 pass.

---

## `6afb9f0` — Continuous raids: a new original tweet starts a raid automatically (Telegram + Discord)
**Date:** 2026-11-12 · **Risk:** medium · **Touches:** posts to groups/channels on its own, live X API calls (credits), new table

### What changed
- New "Continuous raids" setup (Campaigns, Tools menu): the owner saves ONE X account; when it posts a new original post (not a reply, repost or quote), a Twitter raid is created and posted in that group (Telegram) or channel (Discord) with the owner's targets. Targets can be fixed or a random range per raid.
- API-credit rules: the X account is checked at most once every 12 hours, one provider call is shared by every group that follows the same account, a manual "Check now" is limited to once an hour, and the first check only records a baseline (old tweets are never raided).
- Safety rules: Pro/Enterprise only; one X account per owner; at most 2 raids per check and 1-5 per day (owner's choice); tweets older than 36 h are skipped; a failed raid never stops the others.
- New tables: Telegram `raid_automations` and Discord `raid_automations` (created at startup). Spawned raids are normal campaigns (title "Raid: ...", `settings.auto_raid`), so close/pause/delete work as usual.
- Jobs: Telegram `run_raid_automations` (every 30 min, cheap DB check); Discord `raid_auto_loop` (every 30 min).

### To revert
```bash
git revert 6afb9f0
git push origin main
```

### What revert restores, and what it does NOT
- ✅ No more automatic raids; the Tools menu entry disappears.
- ⚠️ Raids already created and posted STAY (close them in Campaigns). X credits already used are not refunded. The `raid_automations` tables and saved setups stay (harmless).

### Kill switch
`RAID_AUTO_ENABLED=0` on the Telegizer service and the Discord Bot worker (30 s, no deploy): nothing is fetched or started. Setups are kept and resume when it is set back to 1.

### Safety properties (verified, not assumed)
- Original posts only, baseline first, caps, one fetch per handle, 12 h cadence, 1 h manual limit, Pro gate and one-account rule are each covered by tests (Telegram 14, Discord 7, UI 2).
- A bug found by the tests (a lone setup could not switch account) was fixed before release.

---

## `3319d7a` — Continuous raids: "raid lasts" also changes raids that are already running
**Date:** 2026-11-12 · **Risk:** low-medium · **Touches:** deadlines of running campaigns (they can end sooner)

### What changed
- Saving a different "Raid lasts" length in Continuous raids now also updates the automatic raids that are running at that moment. The new deadline is each raid's own start plus the new length (24 h means 24 h from when it began). If that moment has already passed, the raid ends one hour after saving, so members are not cut off mid-action. The group/channel post is refreshed. Closed raids and campaigns you made by hand are never touched.
- Added a 36-hour choice; the dialog says how many running raids were updated.

### To revert
```bash
git revert 3319d7a
git push origin main
```

### What revert restores, and what it does NOT
- ✅ A changed length applies only to raids created afterwards (the earlier behaviour).
- ⚠️ Deadlines already changed on running raids are not put back (edit a campaign's deadline in its settings if needed). A raid that already ended because it was shortened is not reopened (use Reopen in Campaigns).

### Kill switch
`RAID_AUTO_ENABLED=0` stops the automation, but does not undo deadline changes. A single raid's deadline can always be edited in its campaign settings.

### Safety properties (verified, not assumed)
- Only active raids created by this automation (`settings.auto_raid`) are changed; saving the same length changes nothing.
- 4 new tests (Telegram 2, Discord 2); Telegram 287, Discord 309 pass.

---

## `9e897d7` — When a campaign ends: the post shows an "ended" form and "My submission" stays (Telegram + Discord)
**Date:** 2026-11-12 · **Risk:** low-medium · **Touches:** bot hot path (edits campaign posts on its own)

### What changed
- New submissions were already refused the moment the deadline passed (the campaign checks its own end time). What changed is the announcement post.
- **Telegram:** at the end (auto-expiry) or on a manual Close, the participate buttons are removed but **📋 My Submission** (and the leaderboard, if shown) stay. Before, every button was removed.
- **Discord:** the post is now updated when a campaign ends or is closed: a "This campaign has ended" note, only **📋 My submission** left (private summary of the member's tasks and their status), unpinned. Expired campaigns are also set to Closed, like Telegizer. Live posts get the same "My submission" button. Re-opening an ended campaign puts a fresh live post back.
- Discord only edits posts of campaigns closed in the last 14 days, so old campaigns' messages are never swept.

### To revert
```bash
git revert 9e897d7
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Telegram goes back to removing all buttons at the end; Discord posts are no longer edited at the end and the My submission button is not added to new posts.
- ⚠️ Posts already switched to the ended form stay that way (re-post the campaign from the dashboard to restore a live one). Campaigns already set to Closed stay closed.

### Kill switch
None (small, best-effort edits). Any failure only logs and leaves the post as it was.

### Safety properties (verified, not assumed)
- No message is deleted or re-posted; only the buttons / embed footer change.
- The closing job handles each campaign once (`_post_closed` flag), skips servers another bot serves, and skips old campaigns.
- Tests: Telegram 2 new (287+ pass), Discord 6 new.

---

## `4b7028a` — Ended campaigns show a "🏁 Closed" button next to "My Submission" (Telegram + Discord)
**Date:** 2026-11-12 · **Risk:** low · **Touches:** bot hot path (campaign post buttons, one new callback)

### What changed
- Instead of leaving only "My Submission", an ended campaign's post now shows **🏁 Closed** beside it, so members can see at a glance that it is over.
- Discord: a real disabled button. Telegram cannot grey out a button, so "Closed" is a button that answers with a short notice ("This campaign has ended...") and does nothing else (new callback prefix `engclosed_`).

### To revert
```bash
git revert 4b7028a
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Ended posts go back to showing only "My Submission" (Telegram) / My submission (Discord).
- ⚠️ Posts already switched to the "Closed" form keep their buttons until they are re-posted. Tapping an old "Closed" button after a revert just does nothing.

### Kill switch
None (cosmetic; failures only log).

### Safety properties (verified, not assumed)
- The "Closed" tap never starts a submission or changes data (tested). The callback prefix is registered in the engagement filter.
- Tests: Telegram 17 panel/ended tests, Discord 7 ended-campaign tests; Telegram 290, Discord 316 and frontend 97 pass.

---

## `2730cfc` — Automatic X re-check also runs after a campaign ended; dead Free submission limit removed
**Date:** 2026-11-12 · **Risk:** low · **Touches:** XP awarding (the re-check can verify and pay), plan limits (a constant that was never enforced)

### What changed
- The automatic re-check of pending X task submissions used to skip campaigns that had already ended, so a member who submitted in the last minutes never got their second chance. It now runs for ended campaigns too (still only for submissions younger than 30 minutes, and never for draft or archived campaigns). Product rule: if we cannot confirm someone who did submit, that is our limit, not theirs: they are never rejected automatically.
- Removed `FREE_MAX_SUBMISSIONS_PER_MONTH` (a Free-plan limit of 100 that was never enforced). Nothing changes for any user.

### To revert
```bash
git revert 2730cfc
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The re-check goes back to skipping ended campaigns; the unused constant returns.
- ⚠️ Submissions already verified by the re-check after an end keep their verified status and XP.

### Kill switch
`TASK_X_AUTOVERIFY_ENABLED=0` stops the re-check (both platforms).

### Safety properties (verified, not assumed)
- Upgrade-only (never rejects); skips flagged duplicates, drafts and archived campaigns. 2 new tests; Telegram 291, Discord 317 pass.

## `a63d9bb` — Multiple submissions per member: required count, max per person, extra-submission XP
**Date:** 2026-11-12 · **Risk:** medium · **Touches:** XP awarding, submit hot path (Telegram + Discord), live plan/limit rules

### What changed
- Campaigns with "One submission per person" **off** can now set (all optional, stored in `campaign.settings`, no schema change): `min_submissions` (needed to complete, default 1), `max_submissions` (cap per person per task, blank = unlimited as before), `extra_submission_xp` (XP for each approved submission beyond the required ones, blank = same XP as before).
- Telegram (`backend/engagement.py`, `engagement_bot.py`, `engagement_telegram.py`) and Discord (`discord-board/backend/campaign_limits.py`, `campaign_runtime.py`, `campaigns_api.py`, `campaign_views.py`) both enforce the cap and pay the split XP; the member sees "Submissions: 2 / 3 required (max 5)".
- Create/edit forms (Telegizer `CampaignManager.js`, Guildizer `CampaignsTab.js`) show the three fields when the switch is off.
- Unchanged: one-per-person campaigns, raids (always one), X-task button panels (one per task). Rejected submissions don't count toward the cap.
- Follow-up: the Telegram post and Discord embed show a "Submissions" line (e.g. "2 required, up to 5 · 3 XP per extra") for multi-submission campaigns; the Telegram quota countdown now counts distinct people, not submissions.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Every campaign goes back to "one per person" or "unlimited" with the normal XP on every approval.
- ⚠️ XP already paid (including extra-submission XP) stays. Submissions already sent stay. The three settings keys stay in `campaign.settings` and are simply ignored.

### Kill switch
`MULTI_SUBMISSIONS_ENABLED=0` (Railway, both the Telegizer web/bot service and the Guildizer bot): no cap and no extra-submission XP; campaigns behave exactly as before this change. Takes effect in ~30 seconds, no deploy.

### Safety properties (verified, not assumed)
- Defaults keep old behaviour: blank settings = same as before. Cap counts only non-rejected submissions. Extra XP uses the existing once-per-submission guards (`rewarded` / `reward_granted`), so no double pay.
- Two simultaneous submits at the cap boundary could let one extra through (no row lock on the count); XP is still paid once per submission.
- New tests: Telegram `test_multi_submission_limits.py`, Discord `test_campaign_multi_submission.py`; Discord 325 and Telegram engagement tests pass.

---

---

## `79d3387` — "Auto-verify on X (X API)" verification option for content campaigns (Telegram + Discord)
**Date:** 2026-11-12 · **Risk:** medium · **Touches:** hot path (submissions) / X API credits / plan limits (Pro-only)

### What changed
- New verification mode `x_api` next to the existing "Link-validity check" (which is unchanged). On submit, the X post link is checked: it must exist, be written by the member's X handle (saved, typed, or the post author if no other account owns it) and be newer than the campaign start.
- Only ever upgrades pending → verified. Any doubt (API error, wrong author, old post) leaves it pending for manual review. Never rejects. Pro/Enterprise only.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The option disappears from the dropdown; the old five modes work as before.
- ⚠️ Submissions already auto-verified, XP already paid and X API credits already spent stay. Existing campaigns saved with `x_api` fall back to manual-style handling only after the code is reverted (an unknown mode is treated as manual review).

### Kill switch
`X_API_VERIFY_ENABLED=0` (Railway, both the Telegizer service and the Guildizer bot): `x_api` campaigns go to manual review, no API calls. ~30 seconds, no deploy.

### Safety properties (verified, not assumed)
- No auto-reject path exists. Uncertainty always means manual review.
- Matches the member's OWN X handle (saved first, else typed in a username field), never the post's author, so a copied post doesn't verify. Each post link can only be used once per campaign. Free owners can't switch a campaign to it by editing (403) and the runtime re-checks the plan.
- A member with no saved X handle is asked for it once (a "Your X @username" step in the Telegram DM / Discord form) and it is remembered.
- About 24 h after verification a one-time check looks for the post; if X clearly says it is gone the submission is only FLAGGED for the admin. Status and XP are never changed, so a revert of this part leaves nothing to undo. Same kill switch.
- Also fixed in this change: the Telegram bot's "start task" step used `eng` without importing it, which crashed for any campaign that is not "one per person" (multi-submission campaigns).
- Tests: Telegram `backend/tests/test_x_api_post_verify.py`, Discord `discord-board/backend/tests/test_x_api_post_verify.py` (real DB, full submit path).

---

## `c993a8f` — Editable campaign announcement: line switches + full text with placeholders (Telegram official + custom bots, Discord)
**Date:** 2026-11-12 · **Risk:** medium · **Touches:** hot path (the group / channel announcement is rebuilt by this code)

### What changed
- Campaigns get two new optional settings: `post_hide` (switch off Reward / XP / Submissions / Proof / Deadline / Status lines) and `post_template` (the whole post as text with `{placeholders}`, `**bold**`, `__italic__`). Shown in the wizard's final preview step and in the edit dialog, for Telegizer and Guildizer.
- With neither setting the post is built exactly as before (covered by tests). Text typed by the admin is escaped, so it cannot break Telegram HTML.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Every announcement goes back to the automatic layout.
- ⚠️ Posts already sent keep the text they were sent with until they refresh. The saved `post_hide` / `post_template` values stay in `campaign.settings` and are simply ignored.

### Kill switch
`POST_CUSTOMIZE_ENABLED=0` (Railway, both the Telegizer service and the Guildizer bot): custom text and switches are ignored, the automatic post is used. ~30 seconds, no deploy.

### Safety properties (verified, not assumed)
- Default output unchanged; `default_template` renders to the same text as the automatic post. Lines whose placeholders are all empty are dropped. Template capped at 3000 chars (Discord embed cap 4096).
- Tests: `backend/tests/test_post_template.py`, `discord-board/backend/tests/test_post_template.py`, `test_campaign_preview.py`.

---

## `(this commit)` — Task flow: no repeated questions, next task shown, honest statuses
**Date:** 2026-11-13 · **Risk:** low · **Touches:** hot path (bot DM task flow, Telegram official + custom; Guildizer proof modal)

### What changed
- Telegram (`backend/engagement_bot.py`, shared by Official and Custom bots): an X task reuses the saved X handle instead of asking again; a confirmed Telegram join no longer asks for a Telegram @username; the saved X handle is never offered for a non-X username field; X profile links are accepted for X username fields; a stale "type your @username" step can no longer swallow a later proof; after each task the member gets the task list again with real statuses (✅ verified, 🕒 under review, ❌ rejected).
- Guildizer (`discord-board/backend/campaign_views.py`): the proof form pre-fills the saved X handle.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The previous questions and messages come back.
- ⚠️ Submissions, XP and saved handles created meanwhile stay; nothing is deleted by this change either way.

### Kill switch
`ENGAGEMENT_TASK_FLOW_V2=0` (Railway, Telegizer service): turns off the auto-skip of known answers and the next-task list. ~30 seconds, no deploy. (The Discord pre-fill is cosmetic and has no switch.)

### Safety properties (verified, not assumed)
- XP/duplicate rules untouched: submissions still go through `create_submission` (one per task per member).
- Tests: `backend/tests/test_task_panel.py` (+4), existing task/X tests pass.

---

## UX sprint 1 — accessibility, schedule form checks, connect-bot flow (frontend only)
**Date:** 2026-11-21 · **Risk:** low · **Touches:** data deletion (adds a confirmation step only)

### What changed
- Sidebar / layout / page headers: landmarks, `aria-current`, skip link, keyboard-operable controls, accessible names, AA colour contrast on primary chips and Status links.
- Scheduled messages: past-time / DST-gap / stop-date checks before saving, a double-submit guard, and a confirmation dialog before deleting a schedule. Backend, API calls and scheduling logic are unchanged.
- Connect bot (Telegram and Discord): clearer steps, token-format hint, dialog cannot be closed mid-request, Enter submits, accurate "not connected yet" wording after verify.

### To revert
```bash
git log --oneline --grep="UX sprint 1"
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The previous UI, including one-click delete of a scheduled message.
- ⚠️ Schedules deleted or created in the meantime are not restored or removed. No backend, schema, limit or API contract changed, so there is no data to migrate.

### Kill switch
None (UI only). Revert is the rollback.

### Safety properties (verified, not assumed)
- Same API calls and payloads: create still sends the typed wall time plus timezone; edit still omits an untouched time.
- Tests: `ScheduledMessages.test.js`, `schedule.test.js`, `botToken.test.js`, `a11y.test.js`; Playwright `a11y.spec.js`, `responsive.spec.js`.

---

## UX sprint 2 — a11y sweep fixes, schedule date check, test stabilisation (frontend only)
**Date:** 2026-11-21 · **Risk:** low · **Touches:** scheduling form validation (UI only; no backend, API, price or plan-limit change)

### What changed
- `wallToUtcIso` refuses impossible dates (Feb 30 used to roll to Mar 2 and could be scheduled).
- Accessible names for switches, progress bars/spinners (theme default), the shared copy-link button; analytics page says it shows real data and when it loaded; `/channels` no longer crashes on a non-array API reply.
- Buttons: hover lift only on hover-capable devices, explicit transition properties.
- Removed the unused sidebar `OnboardingChecklist` (the Dashboard has its own).
- Playwright: direct `serve` start, 3 workers, Firefox project (opt-in), settle helper.
- Motion layer (CSS only, `theme.js` + `index.css`): dialog/alert/validation entrance fades, icon-button press scale, card hover lift only on clickable cards and hover-capable devices. All covered by the existing `prefers-reduced-motion` rule.
- Charts: Recharts imports go through `utils/rechartsMotion.js`, which turns chart animation off when the OS asks for reduced motion.
- Accessibility fixes from the data-heavy sweep: 41 `<Tooltip><span>` wrappers use `describeChild`; 10 unlabeled icon buttons named; table filters named; keyboard-focusable scrolling chart and analytics table; status badges meet 4.5:1; Notifications bell name includes the unread count.
- `Dashboard.js`: an `/api/bots` reply without `bots` no longer blanks the whole dashboard.
- Playwright: WebKit and Firefox projects, service workers blocked, data-heavy a11y spec, signed-in responsive spec.

### To revert
```bash
git revert <sha>   # sha is the commit that carries this entry
```

### What revert restores, and what it does NOT
- Restores the previous behaviour of everything above.
- A scheduled message created with a date that was accepted is not changed or removed by a revert.

### Kill switch
None (frontend only). Vercel instant rollback to the previous deployment also works.

---

## Invite XP for Telegram (`/myinvite`) + once-per-person rule on both platforms
**Date:** 2026-11-23 · **Risk:** medium · **Touches:** bot hot path (member join handling) and XP awards. No money, no deletions, no plan limits, no database schema change.

### What changed
- **Telegram (new):** any member can send `/myinvite` and gets their own invite link for that group (created once, then reused). When someone joins through it, the member earns `settings.invites.xp_per_invite` XP (0 to 1000). **The default is 0, so nothing changes until an admin sets a number** in Group settings > Community > Invite Rewards. Needs the group's XP & Levels system on.
- **Telegram (fix):** the shared official bot now records joins made through stored invite links (it created the links but never counted the joins).
- **Rules, both platforms:** only a member's personal link pays (an admin's campaign link never does); one reward per person per group/server, so leaving and re-joining or using a second link pays nothing more; no XP for inviting yourself or for bots.
- **Guildizer:** the existing "XP per referral" now follows the same once-per-person rule (it used to pay again on every re-join).
- Code: `backend/invite_referrals.py` (shared rules), `official_bot.py` and `bot_manager.py` (join hook + `/myinvite`), `database.py` (optional XP reason), `discord-board/backend/invite_tracking.py`, settings UI `InviteRewardField`.

### To revert
```bash
git revert <sha>   # the commit that carries this entry
git push origin main
```

### What revert restores, and what it does NOT
- Restores: no `/myinvite` command, no Telegram invite XP, the official bot stops counting invite joins, Guildizer pays referral XP on every join again.
- **XP already awarded is NOT taken back**, and neither are the XP ledger rows (reason "referral").
- Personal invite links already created with `/myinvite` stay in Telegram and in the invite-links table (they keep working as ordinary tracked links).
- Join rows already recorded stay.

### Kill switch
Set `INVITE_XP_ENABLED=0` on the **backend** service (Telegram) and/or the **Guildizer** service. Takes effect on the next restart of that service, with no deploy. Joins are still tracked and `/myinvite` still hands out links; only the XP is skipped. Setting an amount of 0 in a group's settings turns it off for that group with no restart at all.

### Safety properties (verified, not assumed)
- 26 new Telegram tests and 6 new Guildizer tests: self-invite, bots, admin campaign links, re-join, second link, other groups, amount clamping, XP system off, kill switch, and a join that must never fail because of this code. The existing suites still pass (Guildizer 342 of 342; Telegram 379, plus 12 pre-existing failures that need the missing `bs4` package and fail identically on the old code).
- No new database column: the amount is stored in the group's settings and a personal link is recognised by its name prefix.

---

## `(this commit)` — web app moved from Create React App to Vite; homepage pre-rendered
**Date:** 2026-11-28 · **Risk:** medium · **Touches:** every page of the web app (build tool), Telegram Mini App boot (`tg-boot.js` now deferred)

### What changed
- The frontend builds with Vite instead of react-scripts. Output is still `frontend/build/`, hashed files still live under `/static/`, and the code still reads the same `REACT_APP_*` variables, so Vercel settings and env vars are unchanged. Files containing JSX were renamed `.js` → `.jsx`; unit tests run on Vitest. react-router 6 → 7. `npm audit`: 30 warnings → 0.
- The homepage is rendered to HTML at build time (`scripts/prerender.mjs`) and written into `build/index.html`. Every other route is served `build/app.html`, the plain shell (`vercel.json` rewrite changed from `/index.html` to `/app.html`).
- `tg-boot.js` loads with `defer` instead of blocking. It still runs before the app bundle.
- Layouts, login/register and the debug panel load lazily; the hero chat animates with opacity/transform instead of clip-path.

### To revert
```bash
git revert <sha>
git push origin main
```
Vercel rebuilds with react-scripts from the reverted `package.json`.

### What revert restores, and what it does NOT
- ✅ The CRA build, the plain `index.html` for every route, the blocking `tg-boot.js`.
- ⚠️ No data, payments or messages are involved; nothing to restore beyond the code.
- ⚠️ The 30 dependency warnings come back.

### Kill switch
`PRERENDER=0` in Vercel env (Production), then **Redeploy**: the homepage is served as the plain shell again (old behaviour) while keeping Vite. A build step, so it needs a redeploy (~2 min), not a 30-second switch. If the pre-render ever throws during a build, the script falls back to the plain shell on its own and the deploy still succeeds.
If Mini App login breaks: remove `defer` from the `tg-boot.js` script tag in `frontend/index.html` (one word) and push.

### Safety properties (verified, not assumed)
- Unit tests: 17 files / 137 tests pass on Vitest (same count as on Jest before).
- E2E (Playwright, desktop + phone): 212 passed, 0 failed (56 skipped, as before), against the production build served with the same routing as `vercel.json` (`e2e/serve.json`).
- Lighthouse (phone preset, local): homepage 52–58 → 65–72; first paint ~1.2 s; CLS 0; accessibility and SEO 100.
- Discord settings: four cards that crashed the whole server page when an API response lacked a list now show empty state or a warning instead.

## fix(landing): real moderation count, lighter story hero, slim cookie bar — 2026-11-29
**Date:** 2026-11-29 · **Risk:** low · **Touches:** public stats endpoint (read-only), homepage UI. No money, deletion, bot hot path or plan limits.

### What changed
- `/api/platform-stats` counted event names the bots never write, so "Moderation actions" on the homepage was always 0. It now counts what the official bot (`mod_*`, `automod_action`) and custom bots (`AuditLog`) actually record, counting each AutoMod hit once. The response is cached in-process for 60 s.
- Story hero no longer re-renders every 100 ms: it waits for the next chat change, and the chapter bar is a CSS animation. Fixed a chapter-skip and a freeze found in review.
- Cookie banner is one slim bar (phone: 175 px → 75 px tall). Paraphrased "early feedback" quotes are hidden until real named ones are added. Landing pages gained a `<main>` landmark.

### To revert
```bash
git log --oneline --grep "real moderation count"   # find the sha
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Old counter (shows 0 again), old 100 ms story timer, old cookie card, paraphrased quotes.
- ⚠️ Nothing is written or deleted by this change; there is no data to restore.

### Kill switch
None needed (read-only stats, presentational UI). Stats look wrong → revert; the counter has no side effects.

### Safety properties (verified, not assumed)
- Backend: 392 tests pass (Python 3.12 venv), including `test_platform_stats.py` (both bot types, reversals excluded, AutoMod warn counted once).
- Frontend: 144 unit tests pass; e2e a11y/smoke/responsive pass on desktop + phone; visual baselines updated for echo/landing/pricing (cookie bar).
- Browser: 375/768/1440 px, no sideways scroll, no page errors; all 8 chapters play in order, pause/resume keeps position, reduced motion has no autoplay.
- Lighthouse phone (local, median of 3): performance 69 → 74, LCP 3.1 s → 0.9 s, accessibility 100.

## feat(auth): redesigned login and sign-up; wrong password no longer reloads the page — 2026-11-29
**Date:** 2026-11-29 · **Risk:** medium (sign-in path) · **Touches:** login, sign-up, 2FA screen, API 401 handling. No money, deletion or plan limits.

### What changed
- Login, sign-up and the 2FA step share a new layout: form on the left, a one-time product scene on the right (desktop only). Show/hide password, Caps Lock warning, inline email/name checks, a live "8 or more characters" rule, focused and announced errors, and a sign-up button that explains a missing terms tick instead of staying disabled. The calls sent to the API are unchanged.
- **Bug fix (was live):** a 401 from `/api/auth/login`, `/verify-totp-login`, `/change-password` or `DELETE /account` made the API client clear the session and hard-reload `/login`. So a wrong password showed no message, a wrong 2FA code dropped back to the email step, and a mistyped current password logged the user out. These four now return the error to the form. Other 401s still clear the session.

### To revert
```bash
git log --oneline --grep "redesigned login and sign-up"   # find the sha
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Old centred-card login/sign-up and the old 401 behaviour (including the bug above).
- ⚠️ No data is written by this change. Accounts created meanwhile stay created (same API payload either way).

### Kill switch
None. If sign-in breaks, revert: Vercel redeploys the old UI in about 2 minutes. The backend is untouched.

### Safety properties (verified, not assumed)
- `api.auth401.test.js`: 3 of 4 cases fail on the old interceptor and pass on the new one. 144 frontend unit tests pass.
- Browser (stubbed API) at 375/768/1440 px: empty submit, 401 wrong password (message shown and focused), 2FA wrong code (stays on the code step), terms not ticked, password rule, reduced motion. No sideways scroll, no page errors.
- e2e axe passes on /login and /register (desktop + phone); visual baselines updated for login.

## perf(homepage): hydrate the pre-rendered homepage instead of rebuilding it — 2026-11-29
**Date:** 2026-11-29 · **Risk:** medium (homepage boot path) · **Touches:** homepage rendering only. No money, data, bot hot path or plan limits.

### What changed
- The build-time pre-render now renders the whole `<App>` (not just `<Landing>`). For signed-out visitors on `/`, outside the Telegram Mini App and without `?debug=1`, `src/index.jsx` calls `hydrateRoot`, which attaches to the existing HTML instead of discarding and rebuilding it. Every other case keeps `createRoot`, exactly as before.
- To make the first browser render match the HTML, these now happen after mount: reduced-motion detection and autoplay (story hero), cached landing stats, and the footer year (the build year renders first).
- Analytics helpers moved from `index.jsx` to `services/tracking.js`. Browser-only module code (Sentry init, service worker, cookie-consent boot, PWA banner) is guarded so it can run in the Node pre-render. Hydration fallbacks are logged with `console.error` and sent to Sentry with the tag `phase: hydrate`.

### To revert
```bash
git log --oneline --grep "hydrate the pre-rendered homepage"   # find the sha
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The previous behaviour: client-only render on every route, and the pre-render of `<Landing>` only.
- ⚠️ No data is involved; nothing to restore.

### Kill switch
`PRERENDER=0` in Vercel env (Production), then **Redeploy** (~2 min). The homepage ships an empty `#root`, so `index.jsx` takes the plain `createRoot` path and hydration is off. There is no faster switch: hydration happens before any config could be fetched. A hydration mismatch is not an outage either. React re-renders on the client (the old behaviour) and Sentry gets a `phase: hydrate` event.

### Safety properties (verified, not assumed)
- The browser keeps the server-rendered `<h1>` node (hydrated) for: fresh visitor on phone and desktop, returning visitor with cached stats, and reduced motion. It is replaced (client render) for signed-in visitors and `?debug=1`. No hydration errors were logged in any case.
- Story hero after hydration: chapters advance in order, pause/resume keeps position, reduced motion has no autoplay.
- Lighthouse phone, same machine, alternating runs (median of 4): performance 71 → 78, total blocking time 2,227 → 982 ms, time to interactive 5.9 → 4.6 s.
- 144 unit tests and 168 e2e tests pass (desktop + phone: smoke, axe, responsive, visual).

## feat(auth): forgot/reset password on the new layout; 30% less inlined homepage CSS — 2026-11-29
**Date:** 2026-11-29 · **Risk:** low · **Touches:** forgot/reset password UI, homepage build output. No money, data, bot hot path or plan limits.

### What changed
- Forgot-password and reset-password use the same layout as login and sign-up. Reset adds show/hide, a live length check and a live "passwords match" check, a clear screen for expired or incomplete links (with "Send a new reset link"), and a "Password updated → Sign in" step. The calls sent to the API are unchanged.
- The auth-page chat scene now strikes every line of a wrapped message.
- Build: `scripts/slim-css.mjs` removes legacy vendor prefixes and always-true `@media (min-width:0px)` wrappers from the homepage's pre-rendered CSS. It goes from 109 KB to 77 KB raw (gzip saving is small, about 1 KB; the gain is less CSS to parse on phones).

### To revert
```bash
git log --oneline --grep "forgot/reset password on the new layout"   # find the sha
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The old centred-card forgot/reset pages and the unslimmed CSS.
- ⚠️ No data is involved. Password resets done meanwhile stay done (same API).

### Kill switch
`SLIM_CSS=0` in Vercel env, then **Redeploy**: the pre-render keeps Emotion's CSS exactly as emitted. The UI part has no switch; revert it if needed.

### Safety properties (verified, not assumed)
- Computed styles of all 725 homepage elements are identical with and without slimming in Chromium and WebKit, at 375 and 1440 px, with JavaScript off. Firefox could not be launched in this environment; it has supported every unprefixed property involved since 2014.
- `slimCss.test.js`: drops only the listed prefixes, keeps the ones Safari needs (`-webkit-user-select`, `-webkit-backdrop-filter`, `-webkit-sticky`), unwraps only `min-width:0px`, and leaves keyframes and data URIs intact.
- Browser, stubbed API, 375/768/1440 px: empty email, sent screen, password mismatch, success, expired token, missing token. No sideways scroll, no page errors.
- Hydration is still kept for signed-out visitors. 149 unit tests and 168 e2e tests pass.

## chore(railway): move deploy settings from railway.toml to Railway IaC — 2026-11-29
**Date:** 2026-11-29 · **Risk:** medium (deploy path of every backend service, including the bots) · **Touches:** Railway service settings. No money, data or plan limits.

### What changed
- Railway is retiring config files (`railway.toml`, `railway.json`). Our four config files are replaced by `.railway/railway.ts`.
- `railway config apply` wrote into Railway's own service settings the values that until now existed only in those files: the API's pre-deploy migration and 300 s health check, the Guildizer web API's start command and health check, and the idle Celery worker's start command. The plan was 0 to add, 3 to change, 0 to destroy; databases, Redis and volumes were not touched.
- `railway config migrate cutover` cleared the config-file paths on Discord web, Discord bot and celery-worker. The four old files are deleted in this commit. Their knowledge (Celery re-enable steps, why the pre-deploy migration matters) moved to `.railway/README.md`.
- Restart policy is not supported by the new format; all services use Railway's stored "on failure, up to 10 retries" (was 3 for both APIs and NEVER for the idle worker).

### To revert
Settings in Railway do not change with git. To go back to config files:
```bash
git revert <sha>                      # restores the four files
git push origin main
railway config migrate undo           # restores the saved config-file paths (.railway/.cac-migration.json)
```
This only works until Railway's cutoff for config files (docs: 2027-01-01; the CLI said 2026-12-01).

### What revert restores, and what it does NOT
- ✅ The old files and file paths.
- ⚠️ The settings written by `apply` stay in Railway (they are the same values, so harmless).
- ⚠️ No data is involved.

### Kill switch
None (deploy configuration). If a deploy misbehaves, fix `.railway/railway.ts` and run `railway config apply`, or set the value in the Railway dashboard.

### Safety properties (verified, not assumed)
- `railway config plan` before apply: 0 to add, 3 to change, 0 to destroy. After apply: "already up to date".
- Railway API read-back after apply: `telegram-bot-saas` has preDeploy `python -m backend.migrate` and health check `/health` with timeout 300; Discord web API has its gunicorn start command and `/health`; Discord bot `python bot.py`; celery-worker the idle command. Postgres, Postgres-Discord and Redis are unchanged.
- `railway config migrate status`: no services in production read config files.

## feat(auth): "Continue with Google" and a two-step sign-in / sign-up — 2026-11-30
**Date:** 2026-11-30 · **Risk:** medium (sign-in path, account creation) · **Touches:** login, sign-up, account linking, a new `users.google_sub` column. No money or plan limits.

### What changed
- Sign-in and sign-up open on a short "choose how" screen: Google's official "Continue with Google" / "Sign up with Google" button, "or", "Continue with email". Choosing email opens the short form (`?method=email`; the browser's back button returns to the choices). If Google is off, blocked or inside the Telegram Mini App, the page goes straight to the email form.
- New `POST /api/auth/google`: verifies Google's signed ID token server-side (signature, our client ID, issuer, expiry, verified email), then:
  - signs in the account linked to that Google ID;
  - links an existing account with the same email;
  - or creates one with the same signup rules as email: network limit, device flag, referral, 14-day trial, welcome email, terms acceptance.
  2FA and bans still apply.
- Pre-account-takeover protection: if the matching account had an **unverified** email (someone registered the address without owning it), the owner's Google sign-in resets it:
  - password and 2FA cleared,
  - trusted devices dropped,
  - every earlier session ended (new `users.sessions_valid_after`, checked on every request and on token refresh),
  - a pending referral marked suspicious, so it is never rewarded.
- Linking an **existing** account requires Google to be authoritative for the address: Gmail, or a Workspace account whose `hd` matches the domain. Otherwise: "An account with this email already exists. Sign in with your email and password." (409).
- A double click creating the account twice is handled (unique constraint → treated as sign-in), and non-string fields get a 400 instead of a crash.
- `GET /api/auth/google/config` (public) tells the page whether to show the button.
- Email sign-up and password login are unchanged (shared steps were moved into helpers, not rewritten). A Google-only account trying a password now gets "This account signs in with Google…" instead of the Telegram message.
- Migration: `users.google_sub VARCHAR(64)` + unique index `ix_users_google_sub`, and `users.sessions_valid_after TIMESTAMP` (all additive, nullable).

### To revert
```bash
git log --oneline --grep "Continue with Google"   # find the sha
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The previous single-step email pages and API.
- ⚠️ Accounts created with Google stay. They have no password: their owners get in with **Forgot password** (the reset sets one).
- ⚠️ Squatter passwords cleared on unverified accounts are not restored (by design).
- ⚠️ The `google_sub` and `sessions_valid_after` columns stay (harmless; nothing reads them after a revert).

### Kill switch
Admin panel → Feature flags → **`google_signin_enabled` = off**. Within 30 seconds (the config cache) the button disappears from both pages and `/api/auth/google` refuses (403). Email sign-in is unaffected. No deploy needed.

### Safety properties (verified, not assumed)
- `backend/tests/test_google_signin.py` (15 tests): new account (verified, trial, cookie); repeat sign-in (no duplicate); link a verified account (password kept); squatter reset (password and 2FA cleared, referral not rewarded, the squatter's old refresh token rejected while a new one works); non-authoritative address cannot unlock an existing account; Workspace `hd` can; junk fields give 400; email linked to another Google account refused (409); forged and unverified tokens refused; terms required; registrations-off respected; kill switch hides and refuses; 2FA still required; banned refused; referral recorded and approved; email registration and password login unchanged.
- Browser (fake Google script, stubbed API) at 375/768/1440 px: both pages show Google, "or" and email; the email step and back button work; `?ref=` survives both steps and is sent; 2FA after Google; API errors shown; with Google off the page shows only the email form. No sideways scroll, no page errors.

---

## feat(guildizer): dashboard inside Discord (Activity), /dashboard and a welcome message — 2026-12-01
**Date:** 2026-12-01 · **Risk:** medium (Guildizer login path, bot boot-time command sync, bot guild-join handler) · **Touches:** bot hot path, auth. No money, data deletion or plan limits.

### What changed
- **Command sync at boot (official bot):** no longer `tree.sync()`. It reads the live global commands and keeps Discord's Activity "entry point" command (type 4) in the overwrite (`command_sync.py`). Without this, switching Activities on in the Developer Portal would make Discord reject the sync and the bot would fail to start. With no entry point present, it sends exactly what `tree.sync()` sent. Custom bots are unchanged.
- **New login path for the Activity:** `POST /auth/activity/token` swaps a Discord code for the normal session token, returned as JSON. Every endpoint now also accepts that token as `Authorization: Bearer …` (same signature, expiry and logout-everywhere check as the cookie). The CSRF origin check also allows `<DISCORD_CLIENT_ID>.discordsays.com`.
- **Bot:** new `/dashboard` command (official bot only, reply visible only to the caller). On joining a server, the official bot posts one welcome message with "Open on the web" (plus "Open in Discord" when the Activity is on).
- **Website:** `/guildizer/*` pages run inside Discord without a Telegizer account (Discord sign-in, slim layout). Any other page opened there (`/dashboard`, `/login`, …) returns to the server instead of the Telegizer login. The pre-rendered homepage is cleared on load there, and no service worker is registered (the worker also never touches `/gapi`, so API responses are never cached). The site's CSP now lets discord.com and our own app's host `1514145107559845949.discordsays.com` (not other apps') frame it. Outside Discord nothing changes.
- **Discord servers no longer "disappear" from the website.** Causes: (1) the Discord login hard-expired 14 days after connecting, so every server dropped behind "Connect Discord"; (2) during a deploy the API restarts and the page gave up after one failed request; (3) on reconnect, the list came from one unpaged Discord call (at most 200 servers). Fixes: the session cookie is re-issued on any successful request once it is older than a day (still re-checked against logout-everywhere); reads to the Guildizer API retry on network errors and 502/503/504 (about 5 s, writes never retried); both server pages show the last list that loaded, with a notice and Retry, when a refresh fails (cleared on logout and on 401); the server list is paged. A successful reply (even empty) stays authoritative, so losing Manage Server always removes access; a failed Discord call leaves the list untouched.
- **Logo:** Guildizer mark (Telegizer's paper plane swapped for a guild shield, same blue, crease and motion lines) in `frontend/public/icons/guildizer-*` and `GuildizerMark` (shown in the Discord dashboard header). `guildizer-app-icon-1024.png` is the square file for the Discord app icon.
- **Also:** custom (white-label) bots use the same entry-point-safe sync. "Open in Discord" falls back to an ephemeral web link if Discord refuses the launch. `tzdata` was added to the Guildizer requirements, so digest time zones work even on hosts without a time-zone database (without it they silently fell back to UTC).

### To revert
```bash
git log --oneline --grep "dashboard inside Discord"   # find the sha
git revert <sha>
git push origin main
```
**Before reverting:** if Activities are switched on in the Developer Portal, switch them off first (Developer Portal → Activities → Settings), or delete the "Launch" entry point command. The old `tree.sync()` cannot boot while that command exists.

### What revert restores, and what it does NOT
- ✅ The old boot sync, cookie-only login, no `/dashboard`, no welcome message, and the old CSP.
- ⚠️ Welcome messages already posted stay in those servers. Their "Open in Discord" button then fails ("This interaction failed"); the web link keeps working.
- ⚠️ The `/dashboard` command stays visible in Discord until the next boot sync removes it (automatic on the first restart after the revert).
- ⚠️ Logins made through the Activity created or updated user and membership rows. They stay (the website login writes the same rows).
- ⚠️ After a revert, sessions stop renewing: anyone whose cookie is older than 14 days must press "Connect Discord" again (nothing is lost; their servers come back on login).

### Kill switch
- `GUILDIZER_ACTIVITY_ENABLED=0` on the Guildizer API **and** bot services (Railway → Variables; the services restart in about 30 s). `/auth/activity/token` returns 404, so the Activity shows "can't open inside Discord right now". No new "Open in Discord" buttons appear, and old ones reply with the web link instead. **Default is ON** (unset = on), so the feature works without setting anything.
- `GUILDIZER_WELCOME_ENABLED=0` on the bot service: no welcome message on join. **Default is ON.**
- The Bearer header and the boot sync have no switch. The boot sync is a no-op difference until Activities are on; use the revert above.

### Safety properties (verified, not assumed)
- `discord-board/backend/tests/test_command_sync.py` (5): entry point kept, never duplicated, identity when absent, falls back to `tree.sync()` when the read fails. The real bot module loads 30 global commands including `/dashboard`, and its payload builds.
- `tests/test_activity_auth.py` (9): switch off → 404; missing code → 400; bad code → 502; exchange sends no `redirect_uri`; Bearer works on `/auth/me`; memberships synced with the right manage flag; Discord token never stored; logout-everywhere kills the Bearer token; garbage token → 401; `<id>.discordsays.com` allowed, look-alike hosts and other apps' hosts → 403.
- `tests/test_onboarding.py` (16): dashboard URL; an expired /dashboard reply does not un-register the launch handler; Discord refusing the launch → ephemeral web link; both switches default on; channel choice (system / first postable / none); button set per switch; welcome skipped for custom bots, when switched off, and send failures swallowed; launch button sends callback type 12, or explains when switched off; `dashboard` reserved for custom commands.
- `tests/test_session_persistence.py` (6): a 3-day-old cookie is renewed; a fresh one isn't rewritten; Bearer sessions get no cookie; a failed Discord call leaves memberships untouched; a server you left is removed, and an empty reply removes all access; 202 servers are fetched across 2 pages.
- Full Guildizer suite: 378 passed, 0 failed (the 2 digest time-zone tests that failed before now pass with `tzdata`).
- Frontend: vitest 171 passed (`guildizerApi.test.js`: GET retried through 502/network/503, gives up after 3 retries, writes and 401 never retried, list cache save/clear/corrupt). Browser: with the API answering 503, Manage servers keeps showing the server with a "Showing the list from …" notice and Retry. Earlier: vitest 164 passed (`discordActivity` has 14: detection only trusts our own `1514145107559845949.discordsays.com` host; launch params only on localhost). Production build OK; the Discord SDK sits in its own lazy chunk. Browser runs (stand-in SDK, faked API): at 375/768/1440 it lands on the launching server, every API call carries the Bearer token, non-admin message, switched-off screen, DM launch → server list, "Open on the web" goes through Discord. On the real hostname `1514145107559845949.discordsays.com` (mapped to localhost): `/dashboard`, `/login`, `/pricing` return to the server; on the production build the homepage is not visible at DOMContentLoaded there, but is on the website. The website outside Discord is unchanged.

---

## feat(guildizer): Discord servers stay on the Telegizer account — 2026-12-01
**Date:** 2026-12-01 · **Risk:** medium (Guildizer login path) · **Touches:** auth. No money, data deletion or plan limits.

### What changed
- **Link once:** right after a fresh "Connect Discord", the page calls `POST /auth/telegizer/link`. It needs both logins in the same request: the Discord session and a valid Telegizer login (`X-Telegizer-Token`, verified with the Telegizer API). The Discord user row records `telegizer_user_id`.
- **Telegizer login = Discord login on the website:** a request carrying a linked Telegizer login is that Discord user, with or without a Discord cookie (new browser, cleared cookies, after logout). It also wins over a leftover Discord cookie from someone else on a shared computer.
- **Telegizer logout ends the Discord cookie** (every logout path, plus account deletion, which also unlinks). This fixes an older privacy bug: before, the next person to log in on that browser saw the previous person's Discord servers. The link stays, so logging back in restores the servers.
- **Honest list:** the Discord refresh token is now stored **encrypted** (Fernet, scopes identify+guilds). `GET /api/guilds` re-reads the server list from Discord when it is older than 12 h, so losing Manage Server still removes access without any reconnect. Discord down → list kept. Authorization revoked in Discord → stored token dropped and access removed.
- **"Disconnect Discord"** button on the Discord page (`POST /auth/telegizer/unlink`): removes the link and the stored token, and ends Discord sessions.
- **Hardening (follow-up):** linking only accepts a cookie from a real Discord login in the last 10 minutes (a stolen, old or auto-renewed session gets 403). A link records the session version it was made at, so "log out everywhere" (`POST /auth/logout`) also ends it. Telegizer logout now calls `POST /auth/signout`, which clears this browser's cookie only and keeps the link. New column `users.telegizer_link_epoch`.
- New columns `users.telegizer_user_id` (indexed) and `users.guilds_synced_at`, added automatically at startup (additive).

### To revert
```bash
git log --oneline --grep "stay on the Telegizer account"   # find the sha
git revert <sha>
git push origin main
```
Then, to remove stored Discord refresh tokens and links (recommended):
```sql
UPDATE users SET refresh_token = NULL, telegizer_user_id = NULL;
```

### What revert restores, and what it does NOT
- ✅ Cookie-only Discord login, as before this change.
- ⚠️ Stored encrypted refresh tokens and links stay in the database until the SQL above runs (the old code would null each refresh token at that user's next login).
- ⚠️ Everyone without a valid Discord cookie must press "Connect Discord" again.
- ⚠️ Telegizer logout stops clearing the Discord cookie (the old shared-computer bug returns).

### Kill switch
`GUILDIZER_ACCOUNT_LINK_ENABLED=0` on the Guildizer API service (Railway; restarts in about 30 s). Telegizer logins stop counting as Discord logins, and linking returns 404. Discord cookies, the Activity and the 12-hour refresh for people with a cookie keep working. **Default is ON.**

### Safety properties (verified, not assumed)
- `discord-board/backend/tests/test_account_link.py` (12): linking needs both logins (missing or forged Telegizer login refused); a linked account loads its servers with no cookie and after Guildizer logout; unlinked or forged tokens get nothing; a linked account beats a leftover cookie (shared computer); re-linking moves the account; unlink works and ends sessions; kill switch; a stale list is refreshed from Discord and a lost Manage Server is removed with no reconnect; the rotated refresh token is stored encrypted; a fresh list is not re-fetched; Discord down keeps the list; revoked in Discord removes access.
- `tests/test_activity_auth.py`: the access token is never stored; the refresh token is stored only encrypted.
- Hardening tests: an ordinary or renewed session can't link, nor a login older than 10 minutes (403); "log out everywhere" ends the link and reconnecting restores it; signing out of one browser keeps it.
- Full Guildizer suite: 392 passed. Frontend: vitest 171 passed, production build OK. Browser: back from "Connect Discord" (`?connected=1`), one link request carrying the Telegizer login, URL cleaned; "Disconnect Discord" → one unlink request and the Connect banner returns.

---

## feat(guildizer): one-click "Add Guildizer" that lands on the server, live join detection — 2026-12-03
**Date:** 2026-12-03 · **Risk:** low-medium (Guildizer login path) · **Touches:** auth. No money, data deletion or plan limits.

### What changed
- **One Discord screen instead of two:** every dashboard "Add to server" button now goes to `GET /auth/discord/add` (scopes identify+guilds+bot+applications.commands, the usual non-Administrator permission set, `?guild_id=` preselects a server). The same callback signs the user in and then lands on that server's dashboard (`/guildizer/servers/<id>?connected=1&added=1`), using the server id Discord returns. A plain login still lands on the server list.
- **Live join detection:** on that landing the page shows "Guildizer is joining …", checks every 2 s for up to about 40 s, then "Guildizer joined … A good first step: Moderation › AutoMod" (or "hasn't shown up yet" with Check again).
- **Server lists refresh themselves** when the tab regains focus (back from Discord), at most every 5 s.
- **Railway (not code):** `FRONTEND_URL=https://telegizer.com` was added to the Discord Bot (worker) service on 2026-12-03. It was missing, so the bot's "Open on the web" buttons pointed at localhost.

### To revert
```bash
git log --oneline --grep "One-click Add Guildizer"   # find the sha
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ "Add to server" opens the bot-only invite again; login and adding the bot are two steps.
- ⚠️ The Railway variable `FRONTEND_URL` on the bot service stays (keep it; the bot's buttons need it).

### Kill switch
None needed: the old `/auth/discord/login` and the bot-only invite still work. To fall back quickly without a revert, there is no flag; use the revert above.

### Safety properties (verified, not assumed)
- `discord-board/backend/tests/test_one_click_add.py` (7): one screen asks for identify+guilds+bot+commands with a CSRF state, never Administrator; `guild_id` preselects and junk is ignored; the callback lands on the added server (from the token or from `?guild_id=`); a plain login still lands on the list; dashboard buttons use the new route.
- Full Guildizer suite: 406 passed (with the live-pulse tests below). Frontend: vitest 173 passed, production build OK. Browser (375 px, faked API with the bot appearing 5 s after landing): "joining" banner shown, then "joined", one account-link call, URL cleaned, no page errors.

---

## Same commit — live dashboard bits: bot online dot, live member count, latest moderation
**Date:** 2026-12-03 · **Risk:** low · **Touches:** bot hot path (one tiny DB write per minute in the bot's 60 s loop)

### What changed
- The bot worker stamps `bot_heartbeats` (new table, one row per bot identity) once a minute.
- New `GET /api/guilds/<id>/pulse`: bot online (heartbeat < 3 min), Discord's live member/online counts (cached 2 min per server), the 3 latest moderation actions.
- Server page header shows "● Bot online · 1,234 members (210 online)"; the Moderation area shows a "Latest moderation" strip with "See audit log". Polled once a minute, only while the tab is visible.

### Kill switch (fastest, no deploy)
Railway → **Discord Board (web API)** → set `GUILDIZER_LIVE_PULSE_ENABLED=0` → the endpoint answers 404 and the dashboard hides the dot, online count and strip (members fall back to the stored count). The bot's heartbeat write keeps running; it is harmless.

### To revert
Same commit as "One-click Add Guildizer" above; reverting it removes both.

### What revert does NOT undo
- The `bot_heartbeats` table stays in the database (unused, a few rows). Drop it by hand only if you want: `DROP TABLE bot_heartbeats;`
- `guilds.member_count` values refreshed from Discord stay (they're just more accurate).

### Safety properties (verified, not assumed)
- `discord-board/backend/tests/test_guild_pulse.py` (7): counts are live and cached (one Discord call for two polls) and saved; Discord down → stored count, no crash; online follows the heartbeat (never seen → shows nothing, stale → offline); only the 3 latest real actions; strangers 403, signed-out 401; kill switch 404; one heartbeat row per identity.
- A heartbeat failure is caught and logged at debug level; it never stops the mod-action loop.

---

## feat(guildizer): private channels without Administrator: private log channel, channel check, access choice — 2026-12-03
**Date:** 2026-12-03 · **Risk:** medium (the bot creates channels in customers' servers; a new invite option asks for Administrator) · **Touches:** Guildizer API and dashboard. No money, data deletion, plan limits or bot hot path.

### What changed
- **"Create a private channel for me"** on the Mod-action log and Critical alerts cards. `POST /api/guilds/<id>/log-channel/create {section: mod_log | admin_alerts}` makes `#guildizer-mod-log` / `#guildizer-alerts`: hidden from @everyone, open to the bot and to roles with Administrator or Manage Server (up to 10), then saves it as that section's channel (and switches the section on). A second click reuses the channel. It needs Manage Channels and Manage Roles; without them it answers 409 and says which one.
- **Bot access check:** `GET /api/guilds/<id>/bot-access` reads the bot's real permissions from Discord (channel overwrites included). The channel pickers mark channels Guildizer can't post in; the log channel check now says what is missing and gives the 3 Discord steps (plus the category tip); a banner at the top of a server's dashboard lists server-wide permissions that were unticked and member roles above Guildizer's role (staff roles and integration roles are not counted). Read-only: it changes nothing in Discord.
- **Access choice when adding the bot:** every "Add Guildizer" button opens "Limited access (recommended)" or "Full access (Administrator)". Full access is `/auth/discord/add?access=full`, which asks for Administrator on top of the normal set, so an owner who unticks Administrator on Discord's screen still gets the rest. Custom bots are unchanged. The Developer Portal default stays the limited set.

### To revert
```bash
git log --oneline --grep "private channels without Administrator"   # find the sha
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ No create button, no access banner or channel marks, one plain "Add" link with the limited permissions.
- ⚠️ **Channels already created stay in those servers** (`#guildizer-mod-log`, `#guildizer-alerts`) and stay saved as the log/alert channel, so logs keep arriving there. Only the server's admins can delete them.
- ⚠️ **Servers added with Full access keep Administrator.** A revert can't take a permission back; the server owner removes it in Server Settings → Roles → Guildizer.
- ⚠️ A "channel_created" line stays in those servers' moderation event list.

### Kill switch
- `GUILDIZER_PRIVATE_LOG_CHANNEL_ENABLED=0` on the Guildizer API (Railway → Variables; restarts in about 30 s): the button disappears and the request answers 404. **Default ON.**
- `GUILDIZER_FULL_ACCESS_INVITE_ENABLED=0` on the Guildizer API: `?access=full` asks for the limited set again and the dashboard shows a plain "Add" button. **Default ON.**
- The access check has no switch: it only reads. If Discord is slow, each call fails quietly and the page works as before.

### Safety properties (verified, not assumed)
- `discord-board/backend/tests/test_bot_access.py` (15): permission maths in Discord's order (@everyone deny reaches the bot, a role allow opens a private channel, the bot's own deny beats its role allow, Administrator reaches everything, no View Channel means nothing); roles above the bot skip staff and integration roles; unticked permissions named; endpoint 200 / 403 stranger / 502 when Discord is down; the check lists what the bot lacks; create sends @everyone deny + bot allow + staff-role allow only, saves the section, adds the channel row, logs one event, and a second click reuses the channel; refuses without Manage Channels (409, nothing created); a refused staff-role entry is retried once with only @everyone + the bot; Discord 403 → `missing_permission`; bad section 400, stranger 403, kill switch 404; invite without `access` never asks for Administrator, `access=full` asks for Administrator + the full limited set, and the switch turns it off.
- `test_native_slowmode.py`: the old log channel test still passes (and stays offline).
- Full Guildizer suite: 421 passed. Frontend vitest: 184 passed (`BotAccess.test.jsx` 12: access links, plain link when switched off, banner silent when fine or when Discord is down, banner wording, create button success and the missing-permission message).
- Browser (Chromium, API faked) at 1440 and 375 px: banner shows the missing permission and the VIP role; the picker marks the private channel "Guildizer can't post here" with the fix steps; "Create a private channel for me" adds `#guildizer-mod-log` to the picker straight away and the check then says Guildizer can post; the add menu links to the limited and `access=full` URLs; no page errors.

### Follow-up: review fixes — 2026-12-03
- Reuse only a `#guildizer-*` channel that is still hidden from @everyone: a public channel with the same name is never saved as the log channel (a new private one is made).
- The bot's own channel entry only grants permissions the bot has (Attach Files is dropped when it was unticked); without View Channel, Send Messages, Embed Links or Read Message History the button answers 409 and names them.
- Two clicks at once (two tabs, a retry) can no longer create two channels: the settings row is locked before the lookup.
- If Discord refuses the staff-role entries, the response lists them (`staff_roles_skipped`) and the card tells the owner which roles to add by hand.
- The log channel check works out "visible to @everyone" from the live roles when Discord answers.
- Dashboard: a failed "Check again" keeps the last answer (warnings no longer vanish), an older answer can't overwrite a newer one, and switching servers never shows the previous server's data.
- Tests: `test_bot_access.py` 19, full Guildizer suite 424 passed; frontend 188 passed; browser re-run at 1440/375, no page errors. Revert and kill switches as above.

---

## feat(guildizer): /privacy command, AI opt-out, Guildizer sections in the privacy policy and terms — 2026-12-03
**Risk:** medium · **Touches:** data deletion, bot hot path (one cached check on AI replies)

### What changed
- New `/privacy` slash command (all bot identities). It shows the member what Guildizer stores about them, has a "Stop the AI assistant reading my messages" on/off button, and has "Delete my data" with a confirm step. Every reply is private (ephemeral).
- Delete removes, for that user in **every** server: notes, reminders, tasks, saved X handle, `members` rows (XP, level, wallet, admin notes, verified flag), `xp_events`, `xp_monthly`. It sets `user_id` to NULL on `ai_token_usage` and `feature_usage_events`. It keeps warnings, reports, scheduled bans, campaign submissions and role applications. Code: `discord-board/backend/privacy.py`, `privacy_command.py`.
- New table `ai_opt_outs` (created on boot by `create_all`). Knowledge-base auto-replies, image questions and the DM assistant skip opted-out members. AI moderation still runs for them. The opt-out is cached for 60 s per user.
- Website: a "Guildizer (our Discord bot)" section on `/privacy` and `/terms`, linkable as `#guildizer` (the pages scroll to it). "Last updated" is now December 3, 2026.

### To revert
```bash
git revert 067c667
git push origin main
```

### What revert restores, and what it does NOT
- ✅ `/privacy` disappears at the next command sync. The AI checks and the policy sections go back to before.
- ⚠️ **Data a member deleted is gone.** A revert does not bring back their XP, levels, wallets, notes, reminders, tasks or X handle. The bot can't restore it; only a database backup from before the delete can.
- ⚠️ The `ai_opt_outs` table stays (harmless, unused after a revert). Drop it by hand if wanted.
- ⚠️ A member who deleted their data will be asked to verify again in servers that use first-message verification (the verified flag lived on their `members` row). Level roles they already had stay on their Discord account.

### Kill switch
`GUILDIZER_PRIVACY_DELETE_ENABLED=0` (no more deletes) and `GUILDIZER_AI_OPTOUT_ENABLED=0` (opt-outs ignored), both on the **Discord Bot (worker)** service. See the table at the top.

### Safety properties (verified, not assumed)
- The delete is one transaction: everything goes or nothing does. On error the member is told nothing was deleted.
- Only the member who ran `/privacy` can press its buttons.
- Pressing "Yes, delete it" removes the buttons before the delete starts, so it can't be pressed twice; the same message then says deleted or failed.
- Activity the bot hasn't written to the database yet is dropped before the delete, so the next flush can't recreate the rows straight away.
- Any error reading the opt-out counts as "not opted out", so a database blip can't break message handling.
- Tests: `tests/test_privacy.py` 7 (summary, AI button label follows the saved choice, delete keeps safety records and other users' data, opt-out toggle and kill switch, opt-out survives a delete, message under 2000 characters, delete button follows the kill switch). Full Guildizer suite: 430 passed.
- Browser (Chromium) at 375 and 1440 px: `/privacy#guildizer` and `/terms#guildizer` open on the new section, no page errors.

---

## fix: report DMs, settings save, fake forum topics, official webhooks + compact settings UI — 2026-12-06
**Date:** 2026-12-06 · **Risk:** medium · **Touches:** bot hot path (/report, topic capture), data deletion (fake topic rows)

### What changed
- `/report` now DMs admins on the official bot (it never did) and honours "Selected admins only" on both bots (custom bots ignored it). Shared code: `backend/report_notify.py`.
- Main settings Save no longer fails with `Unknown settings keys: ['command_table']`: server-managed sections and unchanged echoes are dropped before saving (`clean_settings_payload` in `routes/settings.py`). A stale `command_table` can no longer overwrite the Command management save on custom bots either.
- Bots only record forum topics from real forum messages. Before, every reply in a normal group was saved as "Topic 12345". When a topic picker loads for a group that Telegram says is not a forum, its stored fake topics are **deleted** (`group_forum_topics` rows, and auto-named "Topic N" entries in `settings.command_routing.topics`). `backend/forum_topics.py`.
- Webhook URLs of official-bot groups now post through @telegizer_bot (they always answered 404).
- Official `/rank` card uses the group's accent color. Frontend: "?" help tips instead of paragraphs, time pickers instead of typed seconds/minutes, command table as cards on phones, audit log status chips, scheduler as cards.

### To revert
```bash
git revert 915ce83
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Old report, save, topic, webhook and UI behaviour.
- ⚠️ Deleted fake topic rows do **not** come back (they were reply threads, not topics; the bot would start re-adding them after a revert).
- ⚠️ Report DMs and webhook messages already sent stay sent.

### Kill switch (if any)
`REPORT_ADMIN_DMS=off` (report DMs), `OFFICIAL_WEBHOOKS=off` (official webhooks). The topic cleanup has no switch: it only runs when Telegram's getChat says `is_forum: false`, and does nothing if Telegram can't be reached.

### Safety properties (verified, not assumed)
- `backend/tests/test_dec_fixes.py`: echo dropping, unknown keys still rejected, all/selected/kill-switch DMs, one DM batch per reporter per minute, forum vs non-forum vs Telegram-unreachable topic handling, only a "forum" answer is cached (a "not a forum" answer is always re-checked before deleting), a second bot's leftover "Topic N" entries are cleaned, webhook template rendering.
- Command table and scheduler frontend tests updated and passing.

---

## `01e589a` — "Group is quiet" DMs capped at 3; digest DMs each person once; "Open Dashboard" → working "Open App"
**Date:** 2026-12-06 · **Risk:** low · **Touches:** outgoing DMs (no money, no deletion, no hot path)

### What changed
- The daily "hasn't had any messages in 7+ days" DM used to go out **every day**: it judged activity from `MessageBuffer`, which is only filled with AI storage + AI digest on and is purged after 48h. Activity now comes from `TelegramGroup.last_activity`, member `last_message_at` (official and custom bots) and `MessageBuffer`.
- At most 3 reminders per quiet spell, 7+ days apart, then nothing until someone posts in the group again. Reminders sent before this change count toward the cap (matched by owner + group title).
- Text is written by the owner's AI (their key, or platform AI within plan limits); Free plan or AI failure falls back to fixed text. Max 25 AI calls per daily run.
- Digest reports: an owner who also ticked themselves under "selected admins" got two DMs. Now one (custom and official, manual and scheduled).
- "Open Dashboard" → "Open App". The official bot now sets its own chat menu button ("Open App" → Mini App) at startup, replacing a hand-set BotFather "Open Dashboard" button that failed with "Can't reach Telegizer". Its in-chat dashboard/settings/groups/bots buttons open the Mini App (`t.me/<bot>?startapp=…`, same as the profile "Open App") instead of the website in Telegram's browser. Custom-bot buttons already did this; only their label changed. "Connect Account", "Go to Settings" (the connect-Telegram-on-the-website prompts) and "Full Settings on Web" still go to the website on purpose: they link an existing email account.

### To revert
```bash
git revert 01e589a
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Old daily nudge (and its every-day spam) and old digest DM behaviour.
- ⚠️ Reminders already sent stay sent. Rows logged as `inactive_group_nudge:<id>` stay in `bot_dm_messages` (harmless; the old code ignores them).

### Kill switch (if any)
`INACTIVE_GROUP_NUDGES=off` stops all quiet-group DMs. `INACTIVE_NUDGE_AI=off` keeps them but skips AI. `OFFICIAL_MENU_BUTTON=commands` (or `off`) if the new "Open App" menu button misbehaves. A git revert does **not** reset the menu button: Telegram keeps the last one set until BotFather or the bot changes it.

### Safety properties (verified, not assumed)
- `backend/tests/test_inactivity_nudge.py`: 60 simulated days of the daily job send exactly 3 DMs; activity starts a fresh spell; failed sends are not counted; old untagged reminders count toward the cap; member activity counts; markdown is stripped from titles and AI text; AI failure falls back; kill switch sends nothing.
- `backend/tests/test_digest_dm_dedupe.py`: owner ticked as admin gets one DM on all four digest paths (fails without the fix).
- `backend/tests/test_open_app_buttons.py`: menu button modes (app / commands / off), no "Open Dashboard" buttons left in either bot, every `_app_link` code is one the Mini App routes.

---

## `b717c76` — One warning ladder, AutoMod warnings actually count, raid join-mutes expire
**Date:** 2026-12-06 · **Risk:** medium · **Touches:** bot hot path (warnings, mutes, bans)

### What changed
- One escalation policy for both bots (`backend/warning_policy.py`). A group that never set a max-warnings action now mutes (as `group_defaults.py` does); old custom-bot code banned in that case. Before, "Warning thresholds", "Warning escalation" and the escalation ladder could all fire on the same warning, so members collected 13–15 warnings without the expected ban. Now: ladder if on, else the single-threshold rule, else max warnings. The official bot now also does temp bans and per-step counting windows.
- Official bot AutoMod ignored "Warn user": it deleted the message but never stored a warning, so Active warnings showed 0 and escalation never ran. It now stores an `OfficialWarning` (moderator "AutoMod") and checks the ladder.
- Raid lockdown muted new joiners with no end date (permanent). The mute now ends when the lockdown ends (at least 60s).
- `/admins` lists name, @username and admin title; bots and anonymous admins are hidden; long lists are cut to fit one message.
- Rank card supports background start/end colours again (both bots). Dashboard: unused "Command permissions" card removed (backend never read `automod.cmd_perms`); the three warning cards are merged into one ladder card.

### To revert
```bash
git revert b717c76
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Old escalation code paths, old AutoMod behaviour (no stored warnings), old raid mute, old `/admins` text.
- ⚠️ Warnings AutoMod stored stay in `official_warnings` and keep counting toward escalation; remove them from Analytics › Warnings if needed.
- ⚠️ Mutes, temp bans and bans already applied are not lifted by a revert.
- ⚠️ Groups saved with the new ladder card keep `escalation_steps` / `escalation_enabled: true`; the old code reads those too.

### Kill switch (if any)
`AUTOMOD_WARNINGS=0` stops the official bot from storing AutoMod warnings (and so from escalating on them). Messages are still deleted.

### Safety properties (verified, not assumed)
- `backend/tests/test_warning_policy.py`: ladder beats single threshold; an enabled empty ladder does nothing; per-step windows; legacy settings map to one step.
- `backend/tests/test_raid_join_mute.py`: lockdown join-mutes carry an end date and use the remaining lockdown time.
- Full backend suite: 452 passed.

---

## `9839dde` — Scheduled group close (night mode) with notice, image and auto-delete
**Date:** 2026-12-07 · **Risk:** medium · **Touches:** bot hot path (group permissions), new tables `group_media`, `group_close_state`

### What changed
- New card Moderation › Behavior › **Scheduled close** (official and custom bots). Settings in `settings.night_mode`: close/open time, days, timezone, closing notice (text + optional photo), opening notice, when each notice is deleted.
- Every minute the in-process scheduler (`_run_night_mode` → `backend/night_mode.py`) closes the group with `setChatPermissions` (members read-only, admins can still post) and later restores the group's **own** saved permissions. If the saved permissions were already read-only it opens with normal member permissions instead, so a group can't stay locked.
- Notice images are stored in the DB (`group_media`, JPEG ≤1600 px, max 5 MB upload, 3 newest kept per group). Upload: `POST /api/telegram-groups/<chat>/night-mode/image` (custom: `/api/bots/<b>/groups/<g>/night-mode/image`), owner/manager only.

### To revert
**Set the kill switch first and wait one minute**, so every group the feature closed is reopened. Then:
```bash
git revert 9839dde
git push origin main
```

### What revert restores, and what it does NOT
- ✅ No more scheduled closing; the card disappears.
- ⚠️ A revert does NOT reopen a group that is closed at that moment. Without the kill-switch step it stays read-only until an admin changes the group permissions in Telegram.
- ⚠️ Notices already posted stay unless their delete time passed before the revert. Tables `group_media` / `group_close_state` stay (unused, harmless).

### Kill switch (if any)
`NIGHT_MODE=off`: never closes a group, but still reopens the ones it closed and finishes pending notice deletes. The dashboard shows "paused for maintenance".

### Safety properties (verified, not assumed)
- `backend/tests/test_night_mode.py`: windows inside a day / across midnight / chosen start days / timezones; equal times or no days never close; full close→open cycle restores the exact saved permissions; close notice deleted on open, open notice deleted on time; image only from the same group; missing admin rights leave the group open with a clear error; turning the card off at night reopens; kill switch reopens and never closes; an unlinked group that is closed still reopens; upload is owner-scoped, re-encoded, decompression bombs refused.
- Follow-up (cross-check): groups on the /groups page that are run by a custom bot now close via that bot (were silently skipped); disabled/removed groups never close but are reopened; a first failed attempt now shows its error on the card; notices still waiting for their delete time are removed at the next close/open instead of being left behind; overlapping scheduler passes are skipped. Covered by the last five tests in `test_night_mode.py`.
- `frontend/src/components/NightModeCard.test.jsx`: summary in the group timezone, day toggles, live error shown.

---

## `072cb39` — Retry cap for scheduled jobs: 4 tries, then stop and tell the owner once
**Date:** 2026-12-07 · **Risk:** medium · **Touches:** hot path (scheduler, night mode, Discord mod-action loop)

### What changed
- One shared rule (`backend/retry_policy.py`, copy in `discord-board/backend/retry_policy.py`): a failed scheduled job is tried again 1, 5 and 15 min later (4 tries), then it stops and the owner gets **one** in-app alert with a link to the group. Errors that can't fix themselves (blocked, chat not found, bad token, revoked Google access) stop at once.
- Telegram: night mode close (gives up for the night; reopen drops to one try an hour so a group is never left locked), official group digests (skip that digest + one alert/email, instead of an email every 30 min forever), campaign auto-post, workspace reminders (was every minute for 24 h), Google Calendar push (was every 5 min until the meeting), scheduled workflows (paused after 4 failed runs in a row).
- Discord: ended-campaign post update (was every 20 s for up to 14 days), tempban expiry unban (was ONE try, then the member stayed banned; now 4 tries, then an alert).
- New columns (additive, default 0/NULL): `engagement_campaigns.post_attempts/post_last_attempt_at`, `workspace_reminders.delivery_attempts/last_attempt_at`, `automation_workflows.consecutive_failures/paused_reason`, `hub_meetings.calendar_push_attempts/calendar_last_attempt_at`, Discord `scheduled_mod_actions.attempts`.
- Notification fixes (cross-check): every alert now links to the exact tab/sub-tab (`backend/dashboard_links.py`). Report alerts name the group and open Moderation → Reports (official link used the DB row id and opened nothing; custom-bot link was missing). Official raid alert pointed at a non-existent `/bot/official/...` page. "AI needs a human" alerts link to AI → Escalation. Burst-merging no longer lets an alert for group B overwrite the unread alert for group A, and each reminder/workflow/campaign alert is its own item.
- Official digests now raise when nobody received them (the group send error used to be swallowed, so a failed digest was recorded as sent).

### To revert
```bash
git revert 072cb39
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The old open-ended retry loops for every job above, and the old notification links/titles/merging.
- ⚠️ Workflows already auto-paused stay paused (`is_active = false`) — turn them back on in the dashboard. Reminders/digests that were skipped after the cap are NOT re-sent. Alerts already shown stay in the bell. The new columns stay (unused, harmless).

### Kill switch (if any)
`RETRY_CAPS=off` — every job goes back to retrying without a cap (night mode to its old 15/5-min schedule) in ~30 s, no deploy. Counters stop counting while it is off. Difference from the old code: a failing digest is retried every 30 min but no longer emails the owner on each failure. `RETRY_MAX_ATTEMPTS=<n>` changes the cap (default 4). Set on both Railway services (Telegizer + Guildizer).

### Safety properties (verified, not assumed)
- `backend/tests/test_night_mode.py` (5 new): close gives up after 4 tries with exactly one alert linking to the group; retries wait for the backoff; the count resets after the window so the next night tries again; reopen keeps trying hourly after the cap; kill switch restores the old schedule with no alerts.
- `backend/tests/test_retry_policy.py`: backoff timings, cap, permanent-error detection, kill switch, custom cap.
- `discord-board/backend/tests/test_retry_caps.py`: ended-post update backs off and gives up once on try 4; giving up still closes an expired campaign; a successful close resets the count for a reopened campaign; kill switch keeps retrying; tempban unban is pushed back between tries and marked done after 4.
- `backend/tests/test_notification_links.py`: links match the frontend tab ids/sub-tab labels; alerts for different groups are not merged, same-group bursts still are.

---

## `78e4010` — Retry cap follow-up: clearer digest error, workflow pause reason, no false reopen alert
**Date:** 2026-12-07 · **Risk:** low · **Touches:** hot path (night mode alert condition)

### What changed
- "Send digest now" now says why nothing was delivered (HTTP 422 with a readable reason) instead of a raw error; it used to report "Digest sent" even when the group send failed.
- Paused workflows show why they were paused (Workspace → Automations and the workflow builder).
- Night mode only sends "couldn't reopen" when a reopen actually failed, not when a notice delete hiccups while the group is meant to be closed.

### To revert
```bash
git revert 78e4010
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The previous messages and alert condition. Nothing is deleted, sent or charged by this change.

### Kill switch (if any)
`RETRY_CAPS=off` (from `072cb39`) still applies.

### Safety properties (verified, not assumed)
- Full backend suite (487) and night-mode / retry-policy tests pass; frontend page tests pass; both edited JSX files compile.

---

## `f30c943` — reports live refresh, custom bots never auto-deleted, timezone in Settings, full CSV export, Administrator invite
**Date:** 2026-12-08 · **Risk:** medium · **Touches:** data deletion (custom-bot lifecycle) / bot permissions / plan check

### What changed
- Guildizer custom-bot lifecycle: a lapsed custom bot is now only **paused**. The retention reminder and the day-22 delete are skipped unless `CUSTOM_BOT_LIFECYCLE_DELETE_ENABLED=1`. The paused message no longer says "will be removed".
- Guildizer `/auth/me` refreshes the paid-Telegizer stamp on every dashboard load, so a Pro/Enterprise owner never looks lapsed to the lifecycle.
- Guildizer add link asks for **Administrator by default** (`?access=limited` for the smaller set); custom-bot invite links ask for Administrator too. The dashboard menu lists Full access first.
- Telegizer: Moderation › Reports polls every 20 s while open and the "Reported messages" card opens first; the timezone moved to a new Settings › General tab (removed from Scheduler and Polls); leaderboard CSV exports every ranked member (`export=1`, cap 20,000) instead of the 100 on screen.

### To revert
```bash
git revert f30c943
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The old lifecycle (delete stage active again if `CUSTOM_BOT_LIFECYCLE_DRY_RUN=0`), the limited default invite, the old tabs and the 100-row leaderboard export.
- ⚠️ Servers that added the bot with Administrator keep it; a revert does not take permissions back. Their owner removes it in Discord's server settings.
- ⚠️ Nothing is deleted, sent or charged by this change itself.

### Kill switch (if any)
- `GUILDIZER_FULL_ACCESS_INVITE_ENABLED=0` (Guildizer API): every add link is limited again.
- `CUSTOM_BOT_LIFECYCLE_DELETE_ENABLED` already defaults OFF; set `1` only to restore deletion.
- `CUSTOM_BOT_LIFECYCLE_ENABLED=0`: no warnings, pauses or deletes at all.

### Safety properties (verified, not assumed)
- Guildizer backend suite: 436 passed; the one failure (one-click add expected "never Administrator") was updated to the new default and passes, plus a new test proves a lapsed bot is paused but never removed across 400 days.
- Telegizer: analytics/command tests pass (new test: export returns every ranked member and honours the cap); frontend unit tests 192/192; production build OK; Playwright check at 375 px and 1440 px: Settings › General shows the timezone, Scheduler has no timezone card, Reports list refreshes on the 20 s poll, no page errors.

---

## `5f514a7` — answer escalations from the dashboard or by replying in the group; custom-bot escalations fixed
**Date:** 2026-12-08 · **Risk:** medium · **Touches:** hot path (group message handler of the official and custom bots)

### What changed
- Escalation log shows one tab at a time (Waiting first) with counts. A waiting question can be answered in the dashboard: it is marked answered, can teach the bot (auto-reply saved), and can be posted in the group as a reply to the asker.
- In the group, an admin replying to the escalated question (or to the bot's "I've passed this on" message) resolves it and, with auto-learn on, saves the answer. Only text replies reach a DB lookup; admin rights are checked only when the replied-to message is a pending escalation.
- DM replies, group replies and dashboard answers share one resolve-and-learn path (`escalation.resolve_event`).
- Bug fix: custom bots referenced `self.app`, which does not exist, so `/ask` and auto-reply escalations from custom bots were never recorded and auto-reply triggers never loaded. Now `self.app_context`.

### To revert
```bash
git revert 5f514a7
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The old two-card escalation log, DM-only answering, and the old custom-bot code (escalations from custom bots silently fail again).
- ⚠️ Answers already posted in groups stay posted. Auto-replies already learned stay in the Knowledge Base (delete them under AI › Auto Reply). Escalations already marked answered stay answered.

### Kill switch (if any)
`ESCALATION_GROUP_REPLY_LEARN=0` stops in-group reply matching. Dashboard posting only happens when an admin ticks "Post in the group".

### Safety properties (verified, not assumed)
- New tests: dashboard answer resolves, learns and posts as a reply in the right thread; `learn: false` saves nothing; admin replies to the question or the ack resolve and learn; non-admins, unrelated replies, commands, another group and the kill switch change nothing. Isolation tests still pass.

---

## `c8710e6` — Discord cards: clickable mentions, link buttons, banners, DM welcome
**Date:** 2026-12-08 · **Risk:** low · **Touches:** hot path (welcome/leave messages, scheduled posts, campaign posts, DMs)

### What changed
- `#channel`, `@Role` and `/command` names in welcome/leave messages, scheduled posts and campaign cards become clickable Discord mentions (`mentions.py`). Code spans, links and existing mentions are left alone; `@everyone`/`@here` are never converted.
- Scheduled posts can carry up to 5 link buttons; campaign cards get an optional banner image and accent colour, an "Open task" button and plain field names.
- The bot's DMs open with a welcome card: the official bot links to the app, add-to-server, servers, bots, referrals and support; a custom bot only names itself (no Telegizer links).
- Fix: closing a campaign post no longer fails when the channel object has no guild.

### To revert
```bash
git revert c8710e6
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Messages are posted as plain text again, without buttons, banners or the DM card.
- ⚠️ Messages already posted keep their mentions and buttons. Banner/accent/button values saved in campaign or scheduled-post settings stay in the database (ignored by the old code).

### Kill switch (if any)
`MENTION_LINKIFY_ENABLED=0` (plain text again) and `DM_WELCOME_ENABLED=0` (no DM card).

### Safety properties (verified, not assumed)
- Buttons and banners accept https URLs only (server-side), max 5 buttons.
- Mentions only resolve to channels/roles that exist in that server; unknown names stay as typed.
- The DM card shows at most once per person per bot every 12 hours unless they say hi/help/menu; the in-memory record is capped at 50,000 entries.

## `08841ba` — Tickets: types, intake questions, transcript DM, auto-close, delete on close
**Date:** 2026-12-08 · **Risk:** medium · **Touches:** data deletion (optional thread delete) / hot path (ticket buttons, 20s post loop)

### What changed
- A ticket panel can show up to 5 ticket types, one button each, with their own intake questions and role to ping. Without types, the single button can ask up to 5 questions. Answers are asked in a Discord form and shown in the ticket's first message.
- On close the member gets the transcript by DM (on by default, can be turned off).
- Optional auto-close after 12 h to 7 days without messages, checked every 10 minutes per bot. A failing ticket is retried 3 times, then forgotten.
- Optional "delete the thread when closed" (falls back to archiving without Manage Threads). The dashboard keeps the last 20 closed tickets in a collapsed list.
- Old panels keep working: their button id `gz:ticket:<guild>` still matches.

### To revert
```bash
git revert 08841ba
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Single-button tickets with no questions, no DM transcript, no auto-close, archive-only closing.
- ⚠️ Threads already deleted by "delete on close" do **not** come back. Their transcript is in the transcript channel (if one was set) and in the member's DMs.
- ⚠️ Transcripts already DM'd and tickets already auto-closed stay that way. Panels with type buttons (`gz:ticket:<guild>:<n>`) stop responding after a revert: re-post the panel.

### Kill switch (if any)
`TICKET_AUTO_CLOSE_ENABLED=0` stops auto-close. To stop deletion, an admin turns off "Delete the thread when closed" in the dashboard (per server).

### Safety properties (verified, not assumed)
- Deleting is opt-in per server (default off), and happens only after the transcript is sent.
- `close_ticket` removes the open record first; if it was already gone (closed by someone else) it does nothing, so a ticket is never closed twice.
- Auto-close retries are capped at 3 per ticket (retry cap policy); a deleted thread is forgotten at once.

## `c740b6d` — "Open in Discord" on the bot's DM welcome card
**Date:** 2026-12-08 · **Risk:** low · **Touches:** hot path (DM welcome)

### What changed
- The official bot's DM welcome card gets an **Open in Discord** button that launches the dashboard as a Discord Activity (the same launch as `/dashboard`). If Discord refuses the launch there, the click answers with the web link.

### To revert
```bash
git revert c740b6d
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The DM card without the button.
- ⚠️ DM cards already sent keep their button; clicks still work while `gz:launch` is registered (it is, for `/dashboard`).

### Kill switch (if any)
`GUILDIZER_ACTIVITY_ENABLED=0` hides the button (and all Activity launches); `DM_WELCOME_ENABLED=0` stops the card.

### Safety properties (verified, not assumed)
- The button reuses the existing `gz:launch` handler, which never leaves an interaction unanswered.

## `f8095a4` — Final cross-check fixes: no role pings in plain text, ticket embed size
**Date:** 2026-12-08 · **Risk:** low · **Touches:** hot path (welcome/leave/scheduled messages, ticket opening)

### What changed
- `@Role` names in welcome, leave, welcome-DM and scheduled message **text** stay plain text again (a `<@&id>` there would ping the whole role on every join). Channels and commands are still clickable; roles are still linked inside embeds, which never ping.
- Ticket intake answers are capped at 700 characters so the first ticket message stays under Discord's 6000-character embed limit (it used to fail and leave the ticket without Claim/Close buttons).

### To revert
```bash
git revert f8095a4
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Previous behaviour. ⚠️ A revert brings back the role-ping risk; prefer `MENTION_LINKIFY_ENABLED=0` instead if mentions misbehave.

### Kill switch (if any)
`MENTION_LINKIFY_ENABLED=0`.

### Safety properties (verified, not assumed)
- Regression tests: `test_plain_text_never_turns_roles_into_pings`, `test_welcome_render_does_not_ping_roles`.

## `c2948ab` — Cross-check of all phases: Telegram custom bots never auto-deleted, full Discord CSV, stable ticket types
**Date:** 2026-12-08 · **Risk:** medium · **Touches:** data deletion (Telegram custom-bot lifecycle) / plan limits (lapsed bots)

### What changed
- **Telegram custom bots are no longer deleted automatically.** Phase 1 only did this for Discord. A lapsed Telegram custom bot is now only paused and stays connected; the "your data is deleted in N days" reminder and the day-10/day-22 delete are skipped, and the dashboard shows no deletion date. Same switch as Discord: `CUSTOM_BOT_LIFECYCLE_DELETE_ENABLED=1` brings deletion back (set it on the backend service).
- Discord leaderboard CSV exports every ranked member (`export=1`, up to 20,000), not only the 50 on screen.
- Ticket types keep a stable id, so deleting or reordering types never makes an old panel button open a different type. Panels posted earlier today with types: re-post once.
- "Community bots" renamed "Custom bots"; the escalation "At #" box can be cleared while typing.

### To revert
```bash
git revert c2948ab
git push origin main
```

### What revert restores, and what it does NOT
- ⚠️ A revert brings back automatic deletion of lapsed Telegram custom bots once `CUSTOM_BOT_LIFECYCLE_DRY_RUN=0`. Don't revert for that reason: set `CUSTOM_BOT_LIFECYCLE_DELETE_ENABLED=1` instead if deletion is really wanted.
- Bots already deleted before this change do not come back.

### Kill switch (if any)
`CUSTOM_BOT_LIFECYCLE_DELETE_ENABLED` (default off = never delete).

### Safety properties (verified, not assumed)
- `backend/tests/test_custom_bot_never_auto_deleted.py`: a bot paused 30 days is kept, gets no deletion warning and shows no deadline; it is deleted only with the switch on; pause messages carry no deadline.
- `_fire_stage` refuses to delete while the switch is off even if a delete stage is reached.

## `a8cb310` — DM card opens the website; sign-in returns to the Guildizer page
**Date:** 2026-12-08 · **Risk:** low · **Touches:** hot path (DM welcome card text/links only)

### What changed
- Official bot DM card: **Open the app** opens the website dashboard (Telegram and Discord bots in one account); **Connect your Discord** opens the Guildizer page with the Connect Discord button.
- Website: a Guildizer link opened while logged out sends you to login and, after sign-in, back to that Guildizer page (same-site `/guildizer…` paths only).

### To revert
```bash
git revert a8cb310
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Old button targets and the old "always go to /dashboard after login".
- ⚠️ DM cards already sent keep the new links (they still work).

### Kill switch (if any)
`DM_WELCOME_ENABLED=0` stops the card.

### Safety properties (verified, not assumed)
- Return paths are allow-listed (`session.test.js`: `//evil.com`, full URLs, `/admin` and `..` are rejected).

## `feat(alerts)` — tell owners when the Discord bot is removed or loses permissions
**Date:** 2026-12-08 · **Risk:** low · **Touches:** bot hot path (guild remove, role update, member update events)

### What changed
- Official bot removed from a server: the owner gets a dashboard notification (+ web push) and one DM with a "Re-add Guildizer" button. The server stays on Manage servers for 30 days with a red "Bot removed" badge.
- Custom bot removed from a server: its owner gets a dashboard notification.
- The bot loses a server permission it needs (role edited or taken away): a dashboard notification naming what stopped, at most one DM per 6 hours. Server cards show "N missing" instead of "Full access".
- Three new nullable columns on `guilds` (`bot_removed_at`, `perm_alert_missing`, `perm_alert_dm_at`), added by the startup self-heal.

### To revert
```bash
git revert $(git log --format=%h --grep='^feat(alerts)' -1)
git push origin main
```

### What revert restores, and what it does NOT
- ✅ No alerts, no badge, old event handlers.
- ⚠️ Notifications and DMs already sent stay sent. The three columns stay in the database (unused, harmless).

### Kill switch (if any)
`GUILDIZER_REMOVAL_ALERTS_ENABLED=0` on the **Discord Bot (worker)** service: no notifications or DMs. The badge data is still recorded.

### Safety properties (verified, not assumed)
- One DM try per person, never retried; custom bots never DM (`test_removal_alerts.py`).
- Only the server owner is told; if the owner never signed in, at most 3 managers.
- A permission alert fires only when something NEW goes missing; repeat role edits stay quiet.
- Cross-check fixes (`fix(xcheck-alerts)`): no alert or badge when the official bot leaves a
  server that runs on the owner's own custom bot; missing permissions are recorded silently
  when the bot joins or restarts (so the card is right and only real losses alert); the
  bot's own role changes still go into the role history.

## `1873649` — Continue with Discord, several Discord accounts per account
**Date:** 2026-12-08 · **Risk:** medium · **Touches:** sign-in / account creation (14-day trial on new accounts)

### What changed
- Sign-in and sign-up show **Continue with Discord**. Guildizer runs Discord's screen and hands
  telegizer.com a signed, 2-minute, single-use ticket; Telegizer signs in to the account that
  Discord account is linked to, or makes a new one (trial, referral code, signup limits — same as Google).
  A Discord email already used by another account is refused, never merged.
- One Telegizer account can link **several** Discord accounts; the Discord page has "Switch account".
- Discord-made accounts without an email aren't sent to verify an email and can connect Telegram.
- New columns: `users.discord_user_id` (Telegizer), `users.telegizer_linked_at` (Guildizer). Additive.
- Needs `GUILDIZER_BRIDGE_SECRET` set to the **same value** on the Telegizer web service and the
  Guildizer API service. Unset = the button never shows.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ No Discord button; linking moves the Discord account again (one per Telegizer account).
- ⚠️ Accounts already made with Discord stay (with their trial). Without the button, ones without an
  email can't sign in until Discord sign-in returns; ones with an email can use Forgot password.
- ⚠️ Extra Discord links made meanwhile stay in the database; the newest is used.

### Kill switch (if any)
- Admin panel → Feature flags → `discord_signin_enabled` off: button gone, `/api/auth/discord` refuses. (Instant.)
- Or unset `GUILDIZER_BRIDGE_SECRET` on either service: sign-in and the bot's account lookups stop.
- `GUILDIZER_MULTI_DISCORD_ENABLED=0` on the Guildizer API service: linking moves the account again.

### Safety properties (verified, not assumed)
- Forged, expired (>120 s) or reused tickets are refused (`backend/tests/test_discord_signin.py`).
- An existing account is entered only through a live Guildizer link (made with both logins) or
  because it was made with Discord; never by matching email. Disconnecting Discord stops Discord
  sign-in from opening an email/Google/Telegram account (`test_after_disconnecting_...`).
- Only a Discord-**verified** email is passed on (`discord-board/backend/tests/test_discord_signin.py`).
- The X-Guildizer-Account header can only pick a Discord account linked to the caller's own login
  (`test_account_link.py`).

## `1873649` — Official bot DMs: account-aware card, fixed answers, "Talk to support"
**Date:** 2026-12-08 · **Risk:** medium · **Touches:** bot hot path (official bot DMs) / data deletion (new log pruned after 90 days) / AI spend

### What changed
- The official bot's DM card knows if the Discord account is linked. Not linked: Sign up with Discord,
  Add to a server, Talk to support. Linked: My dashboard, Add to a server, Custom bot, Referrals,
  Talk to support. "Open in Discord", My servers and My bots are gone from the card.
- Common questions get fixed answers (no AI). Anything else gets a short pointer plus the buttons.
  The old always-on AI DM chat ("Sorry, I couldn't think of a reply") is gone for the official bot.
- AI answers only inside a chat opened with **Talk to support**: 8 replies per chat, 15 per person
  per day, 300 per day in total, 220 output tokens per reply. Custom bots are unchanged.
- **Referrals** shows the person's link and progress inside Discord (Telegizer bridge call).
- Every DM both ways is saved in `support_messages` / `support_chats` and shown in
  Guildizer admin → Product Analytics → **Bot DMs & Support**. Pruned after 90 days by the
  existing retention sweep (dry-run by default, `RETENTION_SUPPORT_DAYS`).

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The old 9-button card and the old AI DM assistant.
- ⚠️ DM replies already sent stay sent. AI tokens already used are spent.
- ⚠️ The two new tables stay (unused) until dropped by hand; their rows are kept.

### Kill switch (if any)
On the **Discord Bot (worker)** service:
- `GUILDIZER_SUPPORT_AI_ENABLED=0` — no AI at all; Talk to support sends people to the contact page.
- `GUILDIZER_SUPPORT_AI_DAILY_CAP=0` — same effect through the cap (also `_PER_CHAT`, `_PER_USER_DAY`).
- `GUILDIZER_DM_LOG_ENABLED=0` — stop saving DM text.
- `DM_WELCOME_ENABLED=0` — no card on first DM (fixed answers still work).
- `RETENTION_SUPPORT_DAYS=36500` — keep the DM log (effectively never prune).

### Safety properties (verified, not assumed)
- AI is never called outside an open support chat, and stops at each cap (`tests/test_dm_support.py`).
- /privacy AI opt-out is honoured: opted-out people get the contact page, never AI.
- Sent views are stopped first, so discord.py doesn't keep one live view per DM in memory.
- Button clicks are answered by custom_id in `on_interaction`, so they keep working after restarts.

## `(this commit)` — "Add me to a server" follow-up DM, Discord sign-in cross-check fixes
**Date:** 2026-12-08 · **Risk:** medium · **Touches:** bot hot path (official bot DMs) / data deletion (account delete, privacy delete, new queue pruned after 90 days)

### What changed
- **Follow-up DM (new `bot_dms` queue, `dm_outbox.py`):** when someone links Discord to Telegizer and
  the official bot isn't in any server they manage, one DM is queued ("add me to your first server",
  with the add button). The worker sends it from a 30-second loop: at most once per Discord account,
  3 tries, a closed-DMs refusal is not retried, skipped if they unlinked or already added the bot.
  Rows are pruned after 90 days by the retention sweep (`RETENTION_SUPPORT_DAYS`).
- **Website:** opening a "Continue with Discord" link while already signed in now asks "Connect
  Discord to this account?" instead of linking silently (shared computers). Disconnecting one of
  several Discord accounts unlinks the chosen one (it unlinked the wrong one before).
- **Account deletion:** every linked Discord account is unlinked first. Discord/Google sign-in
  accounts with no password can delete by typing DELETE (they could not delete at all before).
- **Privacy:** /privacy delete and admin GDPR purge now also delete the person's DM log
  (`support_messages`, `support_chats`) and queued DMs (`bot_dms`).
- **Smaller fixes:** support caps hold with the DM log off; a quick second line is saved; the
  admin overview counts in SQL; "Talk to support" acknowledges the click before slow work; the
  Telegizer `discord_signin_enabled` switch now also hides the bot's and Guildizer's sign-up
  links; Discord ids left on email/Telegram accounts by the first release are cleared on sign-up.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ No follow-up DM; the previous sign-in, unlink and delete behaviour.
- ⚠️ Follow-up DMs already sent stay sent. Accounts deleted and rows erased by privacy delete or
  purge do not come back. Cleared leftover Discord ids are not restored (they opened nothing).
- ⚠️ The `bot_dms` table stays (unused) until dropped by hand.

### Kill switch (if any)
On the **Discord Bot (worker)** service:
- `GUILDIZER_DM_NUDGE_ENABLED=0` — nothing new is queued and nothing queued is sent.
- Telegizer admin switch `discord_signin_enabled` off — hides "Continue with Discord" on the site,
  the bot card and Guildizer within about a minute.

### Safety properties (verified, not assumed)
- Each follow-up is claimed atomically (pending → sending), so two workers can't both send it;
  one row per Discord account (unique dedupe key) (`tests/test_dm_outbox.py`).
- Unlink-all only touches Discord accounts linked to the caller's own Telegizer login
  (`tests/test_account_link.py`).
- Passwordless delete only for `discord`/`google` accounts without a password; password accounts
  still need the password (`backend/tests/test_discord_signin.py`).

## `01b62f9` — Discord dashboard parity cleanup: one warning ladder, compact Roles / Invites, DM fallback answer
**Date:** 2026-12-09 · **Risk:** low · **Touches:** hot path (Discord DM support replies), moderation settings UI

### What changed
- Discord **Moderation › Behavior**: "Warning thresholds" and "Warning escalation" are one card, like Telegizer.
  A server still on the old threshold sees it as one step; the **first edit saves it as a ladder** and sets
  the threshold action to `none`, so only one policy runs (the backend already ran only one).
- Server page: the role-order banner moved to **Members › Roles** (a small "Fix role order" chip in the
  header links there); "Latest moderation" is a collapsed card under Protection activity; Raids subtab
  removed (raids live in Campaigns, old `sub=Raids` links open Campaigns); Command management is the last
  card in AutoMod, XP & Roles and Settings › Commands, with "Command permissions" folded into it.
- Roles as compact tiles, sections below collapsed; Invite Links reward is one row and recent joins are
  collapsed; Tickets explain why the list is empty; Analytics › Members tiles follow the period switch;
  the Discord account line is one account chip with a menu. 12 px between cards.
- Bot DM **Talk to support**: when the AI gives no answer, a matching fixed answer is sent instead of
  "I couldn't answer that just now"; "add guildizer into my server" now matches the add-bot answer.

### To revert
​```bash
git revert 01b62f9
git push origin main
​```

### What revert restores, and what it does NOT
- ✅ The old cards and layout come back, and DM support returns to the error text when the AI fails.
- ⚠️ Servers whose admins edited the new ladder keep it: `warn_ladder` stays on with its steps and
  `warnings.action` stays `none`. The old Warning thresholds card will show action "none" for them; set it
  back by hand if wanted. DM replies already sent are not undone.

### Kill switch (if any)
- DM support: `GUILDIZER_SUPPORT_AI_ENABLED=0` on the Discord Bot service sends the contact page instead of
  AI or fallback answers (existing switch).
- No switch for the layout; it is front-end only.

### Safety properties (verified, not assumed)
- Backend runs one policy: ladder when on with steps, else the threshold (`moderation_runtime.add_warning`).
- Fallback answer and the new add-bot wording: `discord-board/backend/tests/test_dm_support.py`.
- Layout in a real browser (desktop + phone): `frontend/e2e/discord-dashboard-layout.spec.js`.

## `067c667` — Continue with Telegram, sign-in & connections in Settings, Discord de-duplication
**Date:** 2026-12-09 · **Risk:** medium · **Touches:** auth (new website sign-in method), official bot `/start` hot path, Discord DM support replies

### What changed
- **Continue with Telegram** on sign-in and sign-up. `POST /api/auth/telegram/start` stores a 10-minute request
  in Redis (`tglogin:<token>`); the official bot's `/start login_<token>` asks "Sign in to Telegizer on the
  website?" (shows the browser) and only a tap on **Yes** approves it. The page polls `/api/auth/telegram/poll`
  with a secret that never leaves the browser; the request is single use. New Telegram users get an account
  the same way other sign-ups do (registration flag, IP/device limits, Terms, trial). 2FA still applies.
- The "or" divider is gone from sign-in and sign-up: all methods in one stack.
- **Settings › Sign-in & connections**: sign-in methods row; linked Telegram accounts moved inside it, each
  listing the groups it added (from the `bot_added` events); each Discord account lists its Guildizer servers;
  **Make primary** (`POST /auth/telegizer/primary` on Guildizer) re-dates that link so every device opens it.
- Discord page: the account chip ("Connected as") is only in Settings now. "Latest moderation" is a short list
  inside Protection activity, not its own card. Duplicates removed: Leveling's Leaderboard card (now a
  "Leaderboard" link to Analytics) and Settings › Overview's Roles card (lives in Members › Roles). The invite
  chart is renamed "Invite joins per day".
- Bot DM support: five different wordings when the AI gives no answer and no fixed answer fits.
- Railway (not in git): `GUILDIZER_BRIDGE_SECRET` set on telegram-bot-saas, Discord Board and Discord Bot
  (Discord sign-in now on); the Discord Bot worker uses `GUILDIZER_AI_PROVIDER=openai` with the working
  OpenAI key (gpt-4o-mini), because its OpenRouter and old OpenAI keys were rejected.

### To revert
​```bash
git revert 067c667
git push origin main
​```

### What revert restores, and what it does NOT
- ✅ The Telegram button, `/start login_` handling, the new endpoints and the Settings layout go away.
- ⚠️ Accounts already created with Continue with Telegram stay (auth_provider `telegram`); they can still use
  the Mini App. Primary changes stay (they only moved `telegizer_linked_at`). Messages the bot sent stay.
- ⚠️ The Railway variables are not touched by a revert. To turn Discord sign-in off use its switch below.

### Kill switch (if any)
- Admin flag **`telegram_signin_enabled`** off: the button disappears and start/poll refuse (~30 s, no deploy).
  Old bot links then answer "expired".
- Discord sign-in: admin flag `discord_signin_enabled` (existing).
- DM support AI: `GUILDIZER_SUPPORT_AI_ENABLED=0` on the Discord Bot service (existing).

### Safety properties (verified, not assumed)
- Pending until Yes, wrong secret gets nothing, single use, "No" blocks it, Terms needed for a new account,
  linked accounts found, kill switch: `backend/tests/test_telegram_signin.py`.
- Groups per Telegram account: `backend/tests/test_linked_account_groups.py`; servers per Discord account and
  primary only for your own linked accounts: `discord-board/backend/tests/test_account_link.py`.
- Real browser, desktop + phone: `frontend/e2e/discord-connections.spec.js`, `discord-dashboard-layout.spec.js`.
- Cross-check fixes (`c332f01`): `/api/auth/telegram/start` and `/poll` added to the CSRF exemptions like
  `/api/auth/discord` (a stale login cookie returned "CSRF validation failed"; `test_csrf_exemptions.py`);
  Cancel during a status check no longer signs in (e2e "Cancel stops waiting"); Settings reloads the linked
  Telegram list on connect/disconnect; "Primary" marks the account every device opens with. Revert that
  commit together with this one.

## (this commit) — deploys can't freeze each other; scheduled posts of a switched-off bot stop after 4 tries
**Date:** 2026-12-11 · **Risk:** medium · **Touches:** app startup (every deploy), scheduled message/poll delivery

### What changed
- **Startup:** each database step now ends its transaction before the next one, and waits at most 3 s for a busy
  table (`backend/startup_guard.py`). Two deploys starting together used to wait on each other until Railway's
  5-minute health check failed both (2026-12-09).
- **Custom-bot scheduled messages and polls:** if the bot is off when one is due, it is tried 4 times over about
  21 minutes, then marked "Not sent" and the owner gets one alert. Before, it was retried every minute forever and
  went out late whenever the bot came back. A repeating message continues at its next normal time once the bot runs.
- **Group signals job:** a group whose plan has no platform AI is skipped quietly. Results are saved per group, so
  one failing group no longer discards the others. Plans that include AI may therefore see group health alerts
  that were being lost.
- A failed automatic mute/ban now logs which chat it happened in.

### To revert
​```bash
git revert <sha>
git push origin main
​```

### What revert restores, and what it does NOT
- ✅ The old startup order, unlimited retries and the old job behaviour.
- ⚠️ The new columns (`send_attempts`, `last_attempt_at` on `scheduled_messages` and `polls`) stay; the old code ignores them.
- ⚠️ After a revert, messages marked "Not sent" are picked up again and go out late if their bot is running. Delete unwanted ones first.
- ⚠️ Alerts already sent stay sent.

### Kill switch (if any)
- `RETRY_CAPS=off`: unlimited retries again (same late-send warning as above).
- `STARTUP_LOCK_TIMEOUT_MS=0`: no limit on waiting for a busy table at startup.

### Safety properties (verified, not assumed)
- Real Postgres, three instances starting together: old code froze in 2 of 5 rounds, new code in 0 of 10. With the
  `users`, `bots`, `groups`, `telegram_groups` and `custom_bots` tables locked throughout, it still started in 92 s.
- Cap, single alert, resume, stop date, editing, kill switch: `backend/tests/test_scheduled_retry_cap.py`,
  `test_startup_guard.py`, `test_group_signals_job.py`.

## AutoMod checks edited messages (Telegram and Discord, official and custom bots)
**Date:** 2026-12-11 · **Risk:** medium · **Touches:** bot hot path
**Commit:** `git log --oneline --grep="check edited messages"`

### What changed
- When a member edits a message, the group's existing AutoMod rules now run on the new text. Before, "hi" could be
  edited into a scam link and no bot noticed.
- Only content rules run. Flood, slow mode, raid counters, XP, auto-replies and forwarding ignore edits.
- Admins, trusted members, bots, webhooks, link previews and moving live locations are skipped.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Edits are ignored again.
- ⚠️ Messages already deleted and warnings, mutes or bans already given because of an edit stay. Undo those by hand.

### Kill switch
- `EDIT_MODERATION_ENABLED=0` on **telegram-bot-saas** (Telegram bots) and on **Discord Bot (worker)** (Discord bots).

### Safety properties (verified, not assumed)
- `backend/tests/test_edited_message_moderation.py`, `discord-board/backend/tests/test_edited_message_moderation.py`:
  real library objects, staff and bots skipped, a repeated delivery acts once, kill switch, both bot types.
- Not tested against a live Telegram group or Discord server.

## Anti-nuke on the live audit log, hidden Discord channels, website claims (Discord + website)
**Date:** 2026-12-11 · **Risk:** medium · **Touches:** bot hot path, server restore, published plan list
**Commit:** `git log --oneline --grep="anti-nuke on the live audit log"`

### What changed
- **Anti-nuke** listens to Discord's live audit-log feed instead of fetching the log after each event. It can also
  count webhooks, channels and roles being created, and admin permissions being handed out. Those four limits are 0
  (off) for servers that already use the guard; turning the guard on in the dashboard fills in recommended values.
- It removes every role it can, even if one is above the bot, and says plainly when it could not contain someone.
- **View Audit Log** is now part of the limited invite, and the dashboard warns when it is missing.
- **Hidden channels:** since 2026-11-16 Discord sends `___hidden___` placeholders for channels a bot can't view. Sync,
  backups, restore and verification setup now skip them. Restoring an older backup skips placeholders saved in it.
- **Website:** "API access" removed from Enterprise (no customer API exists); anti-nuke shown as Free, as it always was
  in the code; the permissions FAQ now says the button asks for Administrator.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The old guard, sync, backups and website text.
- ⚠️ Roles already removed or people banned by the guard stay that way: give roles back by hand.
- ⚠️ After a revert, new backups can contain `___hidden___` again, and restoring one can rename a real channel to that.

### Kill switch
- No env var. Per server: Dashboard > Moderation > Anti-nuke guard, switch off, or set the response to "Alert admins only".

### Safety properties (verified, not assumed)
- `discord-board/backend/tests/test_anti_nuke.py` and `test_hidden_channels.py` use discord.py objects built from raw
  payloads: each limit, owner/bot/allow-list exemptions, harmless role edits, role above the bot, placeholder in an
  old backup, administrator bots still back up everything.
- Not tested against a live Discord server.

## Shared ban list across an owner's groups and servers (Telegram + Discord)
**Date:** 2026-12-11 · **Risk:** medium · **Touches:** bot hot path (joins, bans)
**Commit:** `git log --oneline --grep="shared ban list"`

### What changed
- New switch per group/server, **off by default**: Moderation > Shared ban list. A permanent ban in one group bans the
  person in all the same owner's groups that switched it on, and bans them on join later. An unban lifts it everywhere.
- Works for bans from commands, the dashboard, AutoMod, warning escalation, and Telegram's / Discord's own menus.
  Temporary bans, kicks and failed verifications are not shared. Only the owner can switch it or see the list.
- More than 20 bans from one group in 10 minutes stop being shared (logged), so a hijacked admin can't empty the rest.
- Discord: someone who holds a moderator-type role in a server is never banned there by the list.
- **Custom Telegram bots now ask Telegram for member and reaction updates.** They never did, so invite tracking and
  reaction XP did not work on custom bots. Members of those groups can start earning reaction XP after this deploy.
- New table `shared_bans` in both databases.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Bans stay in their own group again. Custom bots stop receiving member and reaction updates at their next start.
- ⚠️ People already banned by the list **stay banned** in every group. Unban them from the list first (dashboard), or by hand.
- ⚠️ The `shared_bans` tables stay; harmless.

### Kill switch
- `SHARED_BANS_ENABLED=0` on **telegram-bot-saas** (Telegram) and on **Discord Bot (worker)** plus **Discord Board (web API)**
  (Discord). Nothing new is shared and joins aren't checked. Existing bans stay.

### Safety properties (verified, not assumed)
- `backend/tests/test_shared_bans.py`, `discord-board/backend/tests/test_shared_bans.py`: other owners' groups are never
  touched, opt-in respected, mass-ban limit, staff exemption, unban only where the list banned, shared managers refused.
- Not tested against live Telegram or Discord.

## Join-request screening (Telegram)
**Date:** 2026-12-11 · **Risk:** medium · **Touches:** bot hot path (joins)
**Commit:** `git log --oneline --grep="join-request screening"`

### What changed
- New switch per group, **off by default**: Members > Verification > Join requests. In groups that approve new members,
  the bot asks each person a button or a small sum in private and approves or declines them. Official and custom bots.
- People on the shared ban list are declined. During a raid lockdown, or when the bot can't message someone, the request
  waits for an admin. Someone who passed isn't asked to verify again after joining.
- A check every scheduler pass closes unanswered requests. Declining is tried at most 3 times per request.
- New table `join_requests`.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Requests wait for an admin again.
- ⚠️ People already let in stay in; people declined have to ask again. The table stays; harmless.

### Kill switch
- `JOIN_REQUESTS_ENABLED=0` on **telegram-bot-saas**. Requests wait for an admin in Telegram.

### Safety properties (verified, not assumed)
- `backend/tests/test_join_requests.py` on both bot types: someone else can't answer, a second press does nothing,
  retry cap, raid lockdown, DM failure, kill switch.
- Not tested against live Telegram.

## Known-spammer check with CAS (Telegram) — removed 2026-12-12, see below
**Date:** 2026-12-11 · **Risk:** low · **Touches:** bot hot path (joins)
**Commit:** `git log --oneline --grep="known-spammer check"`

### What changed
- New card per group, **off by default**: "Known spammers". A joining member's Telegram ID is looked up in the public
  CAS list; listed people are banned, or only reported in the activity log. Official and custom bots.
- **Does nothing until `CAS_API_KEY` is set** on telegram-bot-saas. Without it no request is made and the card is hidden.
- CAS being slow or down never blocks a join: 3 second limit, and after 5 misses in a row it pauses for 10 minutes.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Joins are no longer checked.
- ⚠️ People already banned stay banned; unban them from the group page or in Telegram.

### Kill switch
- `CAS_ENABLED=0` on **telegram-bot-saas**, or remove `CAS_API_KEY`.

### Safety properties (verified, not assumed)
- `backend/tests/test_cas.py` on both bot types: no key means no request, timeouts let people in, the pause, report-only mode.
- Not tested against the live CAS service (no key yet).

## Deleted and edited message log (Discord + Telegram)
**Date:** 2026-12-11 · **Risk:** low · **Touches:** bot hot path (message edits and deletes)
**Commit:** `git log --oneline --grep="message log for deleted"`

### What changed
- **Discord**, official and custom bots, **off by default** (Moderation > Behavior > Message log): members' deleted and
  edited messages are posted to a staff channel. The text is read from the bot's memory and never saved in our database.
  Posts are batched every 2 seconds and capped, so a purge or raid can't flood the channel.
- **Telegram**, official and custom bots, **off by default** (Moderation > Edited messages): an edit made more than a
  minute after posting is saved in the activity log with the text before and after. At most 30 an hour per group.
  Telegram doesn't report deleted messages to bots.
- Writing a Telegram entry also deletes that group's own `message_edited` entries older than 30 days, nothing else.
- The official Discord bot keeps 5000 recent messages in memory instead of 1000, about 10 MB more (estimate).

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Nothing new is logged.
- ⚠️ Posts already in the staff channel, and saved Telegram entries, stay.

### Kill switch
- `MESSAGE_LOG_ENABLED=0` on **Discord Bot (worker)** and/or **telegram-bot-saas**.

### Safety properties (verified, not assumed)
- `discord-board/backend/tests/test_message_log.py`: the log never logs itself, bots are skipped, batching and cap, a
  logging error never stops edit moderation.
- `backend/tests/test_edit_log.py` on both bot types: only opted-in groups are remembered, hourly cap, cleanup touches
  only its own entries.

## Ban appeals (Telegram + Discord)
**Date:** 2026-12-11 · **Risk:** medium · **Touches:** bot hot path (bans), data deletion (retention)
**Commit:** `git log --oneline --grep="ban appeals"`

### What changed
- New per-group and per-server switch, **off by default**: Moderation > Reports > Ban appeals. Banned people write one
  message; staff accept (the ban is lifted) or decline it in the dashboard. Official and custom bots on both platforms.
- With it on, the bot also messages people it bans, with an appeal button. At most 10 a minute per bot. On Discord this
  happens just before the ban and can delay it by up to 1.5 seconds.
- **Telegram:** the private chat handles `/start appeal_<chat id>`. **Discord:** public page `/appeal/<server id>` with a
  Discord sign-in that only reads who the person is (no account, no session).
- New table `ban_appeals` in both databases. The retention sweep deletes appeals after 365 days (on Telegram, answered
  ones only). It follows the existing `RETENTION_DRY_RUN` setting.
- **Bug fix in the same commit:** the Discord approval queue ran kicks, bans and timeouts with the official bot's token,
  so they failed on servers that use a custom bot. It now uses the server's own bot.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ No more appeals or ban messages. Shared appeal links show "page not found".
- ⚠️ Bans lifted by an accepted appeal stay lifted. Messages already sent stay. Appeals deleted by retention are gone.
- ⚠️ Reverting also brings back the approval-queue bug. Prefer the kill switch.

### Kill switch
- `BAN_APPEALS_ENABLED=0` on **telegram-bot-saas**, and on **Discord Board (web API)** and **Discord Bot (worker)**.

### Safety properties (verified, not assumed)
- `backend/tests/test_appeals.py` on both bot types, and `discord-board/backend/tests/test_appeals.py`: a failed unban
  leaves the appeal open, two admins can't both answer, only staff can answer, a person can only appeal as themselves,
  and the message failing never stops the ban.
- Not tested against live Telegram or Discord.

## Social alerts: YouTube, RSS, X, Twitch (Telegram + Discord)
**Date:** 2026-12-11 · **Risk:** medium · **Touches:** live plan limit (new), background posting
**Commit:** `git log --oneline --grep="social alerts"`

### What changed
- New tab, Automation > Social Alerts. The bot posts in a group or channel when a followed YouTube channel, RSS feed,
  X account or Twitch channel has something new. Official and custom bots on both platforms. Nothing runs until
  somebody adds an alert.
- **Plan limit, counting active alerts per group or server:** 1 on Free, 10 on Pro, 25 on Enterprise (Telegram).
  Checked when an alert is added or switched on. Alerts already running are not switched off when a plan ends.
- Alerts run in the Telegram web service's scheduler and in the Discord Bot (worker). Addresses typed by owners are only
  fetched when they are public, on every redirect.
- After 5 failures in a row (about 17 hours) an alert is paused and the owner is told once.
- (Changed 2026-12-12: X alerts now fall back to the platform key, and Twitch was removed. See that entry.)
- New table `social_alerts` in both databases. Deleted with the owner's account on Telegram.
- The cookie banner now sits under dialogs; on a phone it covered their buttons.

### Kill switch
`SOCIAL_ALERTS_ENABLED=0` on `telegram-bot-saas` (Telegram) and on **Discord Bot (worker)** and **Discord Board (web API)**.
Alerts are kept. When it's switched back on, posts older than 48 hours are skipped.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ No more checks or posts; the tab disappears.
- ⚠️ Messages already posted stay. The `social_alerts` tables stay and are harmless.
- ⚠️ X requests already made on an owner's twitterapi.io key are spent.

### How to know it broke
- Railway logs: `social alert <id> failed`, or `_run_social_alerts` timing out.
- The same video or article posted twice, or old posts appearing right after an alert is added.

### Tests
- `backend/tests/test_social_feeds.py` (parsing, private addresses refused, what counts as new, both copies identical),
  `test_social_alerts.py` in both backends, and the browser tests in `frontend/e2e/bot-gaps.spec.js`.

## Giveaways with an Enter button (Telegram + Discord)
**Date:** 2026-12-11 · **Risk:** medium · **Touches:** live plan limit (new), bot buttons, data deletion (retention)
**Commit:** `git log --oneline --grep="giveaways with an Enter button"`

### What changed
- New tab, Engagement > Giveaways. The bot posts a message with an Enter button, draws the winners when the time is up,
  and announces them. Staff can end it early, cancel it, or reroll a winner. Official and custom bots on both platforms.
  Nothing runs until somebody starts one. The existing "Giveaway" campaign type is unchanged.
- **Plan limit, counting running giveaways per group or server:** 1 on Free, 10 on Pro, 25 on Enterprise (Telegram).
  Checked when one is started.
- Winners are saved before they're announced. A failed announcement is tried 5 times, then the owner is told once.
- Drawn by the Telegram web service's scheduler (every minute) and the Discord Bot worker (every 30 seconds).
- New tables `giveaways` and `giveaway_entries` in both databases. Retention deletes entries after 180 days and finished
  giveaways after 365 (follows `RETENTION_DRY_RUN`). Discord's `/privacy delete` removes a member's entries.
- The pricing page lists the limits for social alerts and giveaways.

### Kill switch
`GIVEAWAYS_ENABLED=0` on `telegram-bot-saas` (Telegram) and on **Discord Bot (worker)** and **Discord Board (web API)**.
The button answers "paused". Giveaways that end meanwhile are drawn when it's switched back on.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The tab and the draws are gone.
- ⚠️ Posted giveaway messages stay, but their button stops working and running giveaways are never drawn. Cancel or end
  them in the dashboard first, or use the kill switch instead.
- ⚠️ Announced winners stay announced. Entries deleted by retention are gone.

### How to know it broke
- Railway logs: `giveaway <id> failed`, or a giveaway still "running" minutes after its end.
- Members report "This interaction failed" (Discord) or a button that never answers (Telegram).

### Tests
- `test_giveaways.py` in both backends, and the browser tests in `frontend/e2e/bot-gaps.spec.js`.

## Suggestions, birthdays, temporary roles and live counters
**Date:** 2026-12-11 · **Risk:** medium · **Touches:** bot commands and buttons, data deletion (retention), Discord roles and channels
**Commit:** `git log --oneline --grep="suggestions, birthdays, temporary roles"`

### What changed
- **Telegram and Discord, official and custom bots** (Engagement tab, both off by default, free):
  - Suggestions: `/suggest`, vote buttons, approve or decline in the dashboard. No links, 5 a day per person.
  - Birthdays: `/birthday`, one greeting a year in the group's timezone. Day and month only. On Discord also a role for 24 hours.
- **Discord only**, official and custom bots, free:
  - Temporary roles: `/temprole @member @role 7d`, for staff with Manage Roles. The bot takes the role back.
  - Live counters: up to 5 locked voice channels made from the dashboard, renamed at most every 10 minutes.
- Failures stop after 4 tries and the owner is told once.
- New tables `suggestions`, `suggestion_votes`, `birthdays` (both databases), `temp_roles`, `server_counters` (Discord).
  Retention deletes suggestions and finished temporary roles after 365 days (follows `RETENTION_DRY_RUN`). On Discord that
  includes suggestions nobody answered. `/privacy delete` removes a member's birthday, suggestions and votes.

### Kill switch
Set to `0` on `telegram-bot-saas` (Telegram) and on **Discord Bot (worker)** and **Discord Board (web API)**:
`SUGGESTIONS_ENABLED`, `BIRTHDAYS_ENABLED`. Discord only: `TEMP_ROLES_ENABLED`, `COUNTERS_ENABLED`.
With `TEMP_ROLES_ENABLED=0` no new roles are given, but roles already given are still taken back.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The commands, tabs and background jobs are gone.
- ⚠️ **Temporary roles that are still running stay on the member for good**, because nothing takes them back any more. Use the
  kill switch instead, or first list them: `SELECT guild_id, user_id, role_id, ends_at FROM temp_roles WHERE status='active'`.
- ⚠️ Counter channels stay in the server with their last number. Remove them in the dashboard first, or delete them in Discord.
- ⚠️ Posted suggestions and greetings stay, but the vote buttons stop working. Saved data stays in the tables.

### How to know it broke
- Railway logs: `temporary role <id> failed`, `counters failed in`, `birthdays failed in`, `loop failed`.
- Owners get "A temporary role wasn't removed", "A live counter stopped" or "A birthday message wasn't posted".

### Tests
- `backend/tests/test_suggestions_birthdays.py`, `discord-board/backend/tests/test_server_extras.py`, and
  `frontend/e2e/bot-gaps.spec.js`.

## Custom commands on custom bots, and links behind a slash (Telegram)
**Date:** 2026-12-11 · **Risk:** medium · **Touches:** bot hot path (group commands), data deletion (retention)
**Commit:** `git log --oneline --grep="custom commands run on custom bots"`

### What changed
- **Custom commands now run on custom bots.** Commands saved in the dashboard for a custom bot's group never answered,
  because the only code that ran them was in a handler that doesn't receive commands. The official bot was not affected.
- **AutoMod now looks at commands that carry a link**, on both bot types. `/anything https://scam` used to skip AutoMod.
  Only the group's content rules run. Commands without a link are not checked, and admins are exempt as before.
- Retention deletes answered join requests after 180 days (follows `RETENTION_DRY_RUN`).
- The Discord invite also asks for Connect, which live counters need. Existing servers are not changed.

### Kill switch
`AUTOMOD_COMMAND_LINKS=0` on `telegram-bot-saas` stops the link check. A custom command can be switched off in the dashboard.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Commands with links are ignored by AutoMod again, and custom bots stop answering custom commands.
- ⚠️ Messages already deleted and warnings already given are not undone. Deleted join-request rows are gone.

### How to know it broke
- Owners report that `/ask` or `/report` with a link is deleted although their link rule should allow it.
- Railway logs: `command link check failed`.

### Tests
- `backend/tests/test_command_messages.py`.

## 2026-12-11 — Old temporary-ban timers, and the right page for custom-bot groups

**What changed**
- Discord: the timer of a temporary ban is dropped when the person is unbanned, banned for good from
  the dashboard, or banned through the shared ban list. Before, that timer could end a later permanent
  ban, and lift a shared ban in every server.
- Website: a Telegram group run by a custom bot now opens that bot's own page from My Groups. The
  official page saved settings the custom bot never reads. The old page still works by direct link
  and shows a notice with a button to the right one.

**Kill switch:** none. `SHARED_BANS_ENABLED=0` still stops shared bans completely.

**To undo:** `git revert <this commit>` and push.

**What a revert does not undo:** timers that were already dropped stay dropped, so those people stay
banned until someone unbans them. No settings were moved or deleted.

## 2026-12-12 — CAS and Twitch removed; X alerts may use the platform key

**What changed**
- The CAS known-spammer check is gone (Telegram): no request to cas.chat, no "Powered by CAS" link,
  no dashboard card. It never ran, because no `CAS_API_KEY` was ever set.
- Twitch alerts are gone (both platforms). They never ran either: no Twitch keys were set.
- **Money:** X alerts use the owner's own twitterapi.io key when they added one, otherwise the
  platform key (`TWITTERAPI_IO_KEY`). Each followed X account costs about 48 requests a day on it.
  Free plans can have 1 active alert per group or server, Pro 10.

**Kill switch:** `SOCIAL_ALERTS_ENABLED=0` on telegram-bot-saas and on the Discord worker stops all
alert checks, so no more platform credits are spent. Nothing is deleted.

**To undo:** `git revert <this commit>` and push. That brings back the CAS code (still off without a
key), the Twitch code (still hidden without keys) and owner-key-only X alerts.

**What a revert does not undo:** platform credits already spent on X alerts. After a revert, X alerts
of owners without their own key stop at their next check and are paused after 5 failed tries.

## Telegizer-wide spam list (Telegram)
**Date:** 2026-12-12 · **Risk:** medium · **Touches:** bot hot path (joins, bans), cross-tenant bans
**Commit:** `git log --oneline --grep="Telegizer-wide spam list"`

### What changed
- A permanent ban whose reason reads as spam (AutoMod spam rules, or `/ban spam ...`) is recorded as that owner's signal.
  An owner counts once however many groups they run. 3 separate owners within 30 days = **suspected**; a dashboard report = **reported**.
- Suspected people are only **shown**: in Moderation > Telegizer spam list of groups they're in, and as a note when they join. Nothing is done to them.
- Only a platform admin (Admin > Users & Access > Spam List, `moderation.manage`) can **confirm** or **clear**. A confirmed spammer is
  banned only in groups whose owner switched on "Remove confirmed spammers automatically" (off by default), and at most 10 such bans per group per 10 minutes (counted per process, so up to ~20 across the web and bot processes).
  An owner who marked someone "not a spammer" never has them removed automatically.
- Groups take part by default (they share only spam-ban counts). Owners can switch it off; shared managers can't change it.
- New tables `spam_signals`, `spam_list` (created on boot).

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Bans stay in their own group again; joins aren't checked against the spam list.
- ⚠️ People the list already banned **stay banned**. Clear them in Admin > Spam List **before** reverting (clearing unbans them where the list banned them), or unban by hand.
- ⚠️ The two tables and the `spam_list` settings section stay; harmless.

### Kill switch
- `SPAM_LIST_ENABLED=0` on **telegram-bot-saas**. Nothing is recorded, checked or banned. Existing bans stay. Clearing in the admin panel still unbans.

### Safety properties (verified, not assumed)
- `backend/tests/test_spam_list.py`: one owner counts once, non-spam and app-menu bans don't count, opted-out groups neither send nor receive,
  unban withdraws the signal, old signals expire, suspects are never banned, confirm bans only where auto-ban is on, vouching owners skipped,
  clear unbans only where the list banned, per-group burst limit, other owners' groups/reasons not shown to owners, admin-only review.
- `frontend/e2e/bot-gaps.spec.js` (spam list): group card on official and custom-bot groups, admin review, phone and desktop.
- Not tested against live Telegram.

## `6b4a8e7` — Guildizer AI settings + plan-bridge fallback (Dec 12) — own OpenAI key per server, model choice, last-known plan on Telegizer outage
**Date:** 2026-12-12 · **Risk:** medium · **Touches:** plan limits (paid-plan check), AI spend (own keys)

### What changed
- New `guilds.ai_key_encrypted` / `guilds.ai_model` columns (self-heal adds them). A server owner can paste their own OpenAI key (stored encrypted, only the last 4 characters are ever shown) and pick a model from an allow-list (`gpt-4o-mini`, `gpt-4.1-mini`, `gpt-4o`, `gpt-4.1`).
- The model choice applies to the own key only; the platform key always uses its default model (no server can raise platform spend).
- Text AI (`ai.complete`, `ai.ask`, smart moderation, knowledge-base answers, AI welcome / level-up lines, digest rewrite) tries the server's own key first; any error falls back to the platform key.
- Follow-up commit "fix(guildizer): own AI key fails fast…" (same day): an own key now times out after 20 s with no SDK retries, and after any failure it rests for 5 minutes (platform key answers meanwhile; saving a key ends the rest). Revert that commit alone with `git revert <its sha>` to go back to retrying the own key on every call. Kill switch above still applies.
- The unified-plan bridge (`admin.telegizer_token_tier`) keeps the last good plan for up to 6 hours when telegizer.com can't be reached or returns 5xx. Before, a blip showed paid servers as Free (e.g. "External sources are a Pro feature" on Enterprise). An expired login (4xx) still shows Free.

### To revert
```bash
git revert 6b4a8e7
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Every server goes back to the platform key and default model; plan checks fail closed on a Telegizer outage again.
- ⚠️ Stored own keys stay in the `guilds` table (encrypted). Clear them with `UPDATE guilds SET ai_key_encrypted = NULL;` if you want them gone.
- ⚠️ AI calls already billed to an owner's own key are not undone.

### Kill switch
- `GUILDIZER_BYOK_ENABLED=0` on the Guildizer web service **and** the Discord Bot worker: own keys are ignored within ~60 s (per-server cache), no deploy.

### Safety properties (verified, not assumed)
- `discord-board/backend/tests/test_guild_ai_key.py`: key stored encrypted and never returned, strangers can't read or set it, used only for its own server, a failing own key falls back to the platform key and then rests, the own-key client has a short timeout and no retries, model allow-list enforced (stale values use the default), kill switch and key removal return to the platform key.
- `discord-board/backend/tests/test_plan_bridge.py`: network error and 5xx keep the last good tier; 401 still fails closed.

## `fed32f3` — Discord commands: Everyone / Admins only per command
**Date:** 2026-12-14 · **Risk:** medium · **Touches:** hot path (every slash command checks it)

### What changed
- Each Guildizer command row (Command management) has a "Who can run" choice: Everyone or Admins only. Saved in `guild_settings.extra.command_table[<cmd>].access`.
- Moderation commands (/warn … /auditlog) now read that choice. Everyone lets any member run them; Admins only keeps the command's own Discord permission (Ban Members for /ban, …). The rule that a member can't act on someone with an equal or higher role is unchanged.
- Any other command set to Admins only answers "Only server admins can use this command here." to members without Administrator or Manage Server.
- The old /warn /mute /kick /ban grid is gone from the dashboard; its saved values are still read until a row is saved.

### To revert
```bash
git revert fed32f3
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Moderation commands go back to the old rules (only /warn and /mute could be opened to everyone); other commands are open to everyone again.
- ⚠️ Warnings, mutes, kicks and bans members ran while a command was open to everyone are NOT undone.
- ⚠️ The saved `access` values stay in `command_table` (harmless; the old code ignores them).

### Kill switch
- `COMMAND_ACCESS_ENABLED=0` on the Discord Bot worker: every "who can run" choice is ignored and the defaults apply (moderation = their own Discord permission, everything else = everyone). Takes effect on the next command, no deploy.

### Safety properties (verified, not assumed)
- `discord-board/backend/tests/test_command_cleanup.py`: defaults, legacy `per_command` values, saved choice wins, invalid values rejected, a client that omits `access` keeps the saved one, per-server isolation, kill switch.
- Discord itself still hides moderation commands from members until the owner allows them in Server Settings › Integrations › Guildizer; the dashboard says so on the row.

## `0f0fce1` — member avatars stored with message XP
**Date:** 2026-12-14 · **Risk:** low · **Touches:** hot path (message XP writes one more column)

### What changed
- New nullable column `members.avatar_hash` (added by the startup self-heal, additive only).
- When a member earns message XP, the bot also stores their Discord avatar hash. The members list and leaderboard show the avatar (Discord's default avatar when none is known).
- Everything else in this commit is dashboard layout only (Engagement, AI, Analytics, Settings cards).

### To revert
```bash
git revert 0f0fce1
git push origin main
```

### What revert restores, and what it does NOT
- ✅ XP awards stop writing the avatar; the dashboard shows letters instead of avatars again.
- ⚠️ The `members.avatar_hash` column and its values stay (harmless; old code ignores them). Drop with `ALTER TABLE members DROP COLUMN avatar_hash;` only if you want it gone.

### Kill switch
- None needed: a failure to read the avatar returns None and XP is awarded as before (`_avatar_key` never raises).

### Safety properties (verified, not assumed)
- `discord-board/backend/tests/test_member_avatar.py`: hash stored and refreshed, animated avatars stay animated, an unknown avatar never wipes a known one, default avatar URL when none is known.
- Full Guildizer backend suite passes (666 tests).

## `d2f4da3` — unlinking the sign-in Telegram account keeps the others
**Date:** 2026-12-14 · **Risk:** low · **Touches:** data deletion (Telegram account links)

### What changed
- New `DELETE /api/account/telegram-accounts/sign-in`: unlinks only the Telegram account stored on the user. Other linked accounts stay and the oldest becomes primary. It refuses when Telegram is the only way to sign in (same rule as the old Disconnect Telegram).
- Account settings uses it for the account listed without an id. Before this fix, that row's Unlink (added in 10bdaba) called the old disconnect endpoint, which removed **every** linked Telegram account.
- Spam list: after an admin clears someone, a report filed in the same clock tick as the clear now counts (`>=` instead of `>` on the review time). Before, it could be dropped and the person stayed "cleared".

### To revert
```bash
git revert d2f4da3
git push origin main
```
A revert brings back the 10bdaba behaviour (that row's Unlink removes all linked Telegram accounts). Prefer leaving this in.

### What a revert does NOT undo
- Unlinked accounts stay unlinked; the user links them again with "Add Telegram account". Groups they added stay linked either way.

### Safety properties (verified, not assumed)
- `backend/tests/test_telegram_sign_in_unlink.py`: other accounts stay and the oldest becomes primary; the last one unlinks fully; never removes the only way to sign in.

## `e77010d` — Quizzes on Telegram and Discord (AI & Integrations → Quizzes)
**Date:** 2026-12-15 · **Risk:** medium · **Touches:** hot path (new answer-button handler on every bot), plan limits (new), XP

### What changed
- New quiz system on both platforms: a question bank (written by admins, or by AI from the group's knowledge base, sources and auto replies), review queue, rounds posted now / later / on a schedule, answer buttons, XP when a round closes, 30-day top players.
- New tables (created automatically): Telegram `quiz_configs`, `quiz_questions`, `quiz_rounds`, `quiz_answers`; Discord the same four. Nothing existing changes shape.
- Bots get one more button handler (`qz:` on Telegram, `gz:qz:` on Discord). The Telegram scheduler and the Discord bot loop run `quizzes.run_due()` (about once a minute / every 30 s; at most 20 rounds and 5 automatic quizzes per run).
- Telegram's knowledge-base AI helpers take an optional `max_tokens` (default unchanged, 400).
- Limits: bank 50 / 500 / 1000 questions, 3 / 20 / 50 planned-or-running quizzes, 3 / 20 / 50 AI batches a day (free / pro / enterprise). Telegram free plan needs its own AI key for AI questions.

### To revert
```bash
git revert e77010d
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The Quizzes sub-tab, buttons and loop disappear; nothing else changes.
- ⚠️ XP already given for quizzes stays on members' totals (and their levels).
- ⚠️ Quiz messages already posted stay in the groups; their buttons stop answering.
- ⚠️ The four new tables stay (empty of new rows); drop them by hand only if you want them gone.
- ⚠️ AI batches already used were already billed to the owner's key or counted against platform quota.

### Kill switch
`QUIZZES_ENABLED=0` (everything) or `QUIZ_AI_ENABLED=0` (AI writing only), per service.

### Safety properties (verified, not assumed)
- XP is paid once: the round is closed by a conditional update (`live → ended`) before any XP is given; closing twice returns 409 (tests on both platforms, official and custom bots).
- One answer per person (unique index + check); the "first correct" is set by a conditional update, so two fast answers can't both be first.
- A question that fails the checks (fewer than 2 answers, duplicates, no marked answer, "all of the above") is never saved, whether typed or from AI.
- A failed scheduled post is retried twice, then cancelled and the owner told once; automatic quizzes stop after 5 failures in a row and tell the owner once (retry cap policy).
- AI calls are capped per group per day and counted before the call, so a failing provider can't be retried without limit.

## `ffc725f` — Rewards shop on Telegram and Discord (Engagement → Rewards)
**Date:** 2026-12-15 · **Risk:** medium · **Touches:** hot path (new shop-button handler on every bot), plan limits (new), XP spending, roles given to members

### What changed
- Members spend the XP they earned on rewards the admins list. No second currency: a member's points are XP minus what they spent in that group/server, so XP, level and rank never go down.
- Kinds: handed over by an admin, whitelist spot (saved wallet attached), giveaway entry; on Discord also a role (optionally for N days, via temp roles). Roles with staff permissions are refused.
- Optional stock, per-member limit and approval (points held until approved; a decline gives them back). Request log with CSV export (formula-safe).
- A shop message with one button per reward, refreshed when rewards or stock change.
- New tables (created automatically): `rewards`, `reward_redemptions`, `reward_wallets`, `reward_shops` on both platforms. Retention removes requests older than the audit period (Telegram keeps pending ones; on Discord a request left pending for that long goes too).
- Limit: 3 rewards on free, 50 on Pro (100 Enterprise on Telegram).
- No gambling: no coin flips, slots or bets. Telegram custom titles are not offered (Telegram only lets admins carry a title).

### To revert
```bash
git revert ffc725f
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The Rewards sub-tab, shop buttons and endpoints disappear; XP and levels were never touched, so members keep them.
- ⚠️ Rewards already handed over stay given: roles stay on members (timed roles still end on schedule, they live in temp roles), giveaway entries stay in their giveaways.
- ⚠️ Shop messages already posted stay in the groups; their buttons stop answering.
- ⚠️ Pending requests stay pending with their points spent; approve or decline them before reverting, or the points stay held.
- ⚠️ The four new tables stay; drop them by hand only if you want them gone.

### Kill switch
`REWARDS_ENABLED=0`, per service.

### Safety properties (verified, not assumed)
- No overspending: spending is one conditional update (`spent + cost <= XP`) and stock another (`stock > 0`), so two fast presses can't overspend or oversell (tests on both platforms).
- A delivery that fails (role can't be given, giveaway ended) rolls back the spend; a failed approval declines and gives the points back.
- A request is decided once: `pending → done/declined` is conditional; the second answer gets 409.
- Telegram asks for a second tap within 60 s before spending; Discord shows the price to the member alone before the Buy button.

## `ec203f9` — Activity streaks and digest highlights (Members → XP & Roles)
**Date:** 2026-12-15 · **Risk:** medium · **Touches:** hot path (every group message), XP

### What changed
- Members keep a streak by writing at least once a day; at milestone days (admin-set, default 3/7/14/30/60/100) the bot can post a short note and give XP. Off by default.
- The message path writes at most once per member per day: a member already counted today is answered from memory. Days follow the group's time zone (Telegram) or the time zone saved with the streak settings (Discord).
- The digest gets a Highlights block (longest running streaks, quiz winners, rewards bought) when there is something to show. Telegram: official groups' digest; Discord: every digest.
- New table `activity_streaks` on both platforms (created automatically). Retention removes members silent for the audit period.

### To revert
```bash
git revert ec203f9
git push origin main
```

### What revert restores, and what it does NOT
- ✅ No more streak counting, milestone posts or highlights; the Streaks card disappears.
- ⚠️ XP already given at milestones stays on members' totals.
- ⚠️ Milestone messages already posted stay in the chats.
- ⚠️ The `activity_streaks` table stays; drop it by hand only if you want it gone.

### Kill switch
`STREAKS_ENABLED=0`, per service.

### Safety properties (verified, not assumed)
- A day is counted once: an in-memory check, then a conditional update (`last_day != today`), so a restart or a second process can't count it twice or pay a milestone twice (tests on both platforms, official and custom bots).
- A streak error never breaks message handling: it is logged and rolled back.
- Highlights never stop the digest: any error drops the block and the digest goes out as before.

## `e2494a6` — Support tickets on Telegram (Engagement → Tickets)
**Date:** 2026-12-15 · **Risk:** medium · **Touches:** hot path (a private-chat handler on every bot, group -3), messages sent to members

### What changed
- Members write to a group's admins through the bot's private chat, from a `t.me/<bot>?start=tk_<chat>` link or a "Contact the admins" button the owner posts. One open ticket per member and group; writing again adds to it.
- Admins read and answer in Engagement → Tickets. The answer goes to the member privately with Reply and Close buttons. The owner gets one notification per new ticket, not per message.
- Off by default per group. Limits: 300 open tickets per group, 200 messages per ticket, 2000 characters a message, 6 messages a minute per member.
- New tables `tickets`, `ticket_messages` (created automatically). Retention removes closed tickets and their messages after the audit period; open ones are never removed.
- Discord already has tickets (Guildizer); this is the Telegram side only.

### To revert
```bash
git revert e2494a6
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The Tickets sub-tab, the ticket link and the private-chat handlers disappear; `/start` and private messages go back to appeals and the rest as before.
- ⚠️ Answers already sent stay in members' private chats; their Reply/Close buttons stop answering.
- ⚠️ Contact buttons already posted in groups stay; they open the bot's private chat, which then says nothing about tickets.
- ⚠️ The two tables stay with their messages; drop them by hand only if you want them gone.

### Kill switch
`TICKETS_ENABLED=0`.

### Safety properties (verified, not assumed)
- The private handler only acts after the person opened a ticket link or pressed Reply in the last 30 minutes; otherwise it steps aside and appeals (group -2) and the rest run as before.
- An answer that can't be delivered (member blocked the bot) is not saved, and the admin sees the error (test).
- A member can close only their own ticket; a closed ticket can't be answered or reopened once a newer one is open (409, tests on official and custom bots).

## `7470aa4` — Discord night mode and the Guildizer spam list (Moderation)
**Date:** 2026-12-15 · **Risk:** medium · **Touches:** channel permissions on Discord, bans (auto-ban on join), bot hot path (ban, unban and join events), a new 1-minute loop

### What changed
- **Night mode** (Moderation → Behavior): chosen channels (up to 10) go read-only for @everyone in a daily window, in the server's chosen time zone and nights. Before locking, the bot saves the channel's exact @everyone overwrite (or that it had none) and puts it back when the night ends. Roles allowed to send (staff) still can. Optional notices at close and open.
  - A 1-minute loop in the worker; it only visits servers that use night mode (a `night_locks` row), so it costs nothing elsewhere.
  - Retry cap: a close is tried 3 times, 5 minutes apart; then whatever got locked is opened again, the night is skipped and the owner is told once. Opening retries every 5 minutes until it works, so nothing stays locked.
- **Guildizer spam list** (Moderation → AutoMod): Discord accounts banned for spam by 3+ separate server owners within 30 days are "suspected"; dashboard reports are "reported". Only a platform admin confirms or clears (`/api/admin/spam-list`). Servers take part unless the owner switches it off; auto-ban of confirmed spammers is off unless the owner switches it on; "Not a spammer" stops auto-ban in that server. Kept apart from the Telegizer list: a Telegram id says nothing about a Discord account.
- New tables (created automatically): `night_locks`, `spam_signals`, `spam_list`.

### To revert
```bash
git revert 7470aa4
git push origin main
```

### What revert restores, and what it does NOT
- ⚠️ **Open locked channels first.** If a revert lands during the night window, the loop that reopens is gone: the channels stay read-only with our overwrite. Set `NIGHT_MODE=off`, wait a minute until the dashboard no longer says "Closed now", then revert. If it's too late, remove the @everyone Send Messages deny by hand in each channel.
- ⚠️ People the spam list banned on join stay banned; unban them in Discord if needed. Spam bans other servers recorded stay in `spam_signals`.
- ⚠️ Notices already posted stay in the channels.
- ⚠️ The three tables stay; drop them by hand only if you want them gone.

### Kill switch
`NIGHT_MODE=off` and `SPAM_LIST_ENABLED=0`, on the Guildizer services.

### Safety properties (verified, not assumed)
- Channels reopen exactly as they were: its own overwrite comes back with the same allow/deny, a channel that had none gets ours removed; a channel already locked by us is never re-saved as "before" (tests).
- Close gives up after 3 tries and reopens what it locked; reopen keeps trying; the kill switch still opens (tests).
- A spam-list ban never counts as a new signal; our own "Guildizer spam list" bans are never read as spam bans; one owner counts once across servers; an unban withdraws that owner's signal (tests).
- Only the server owner can change taking part and auto-ban; managers can report, ban here and vouch (tests). A failed check never blocks the welcome flow or the ban event.

## `900eccc` — Telegram starboard, boost rewards and leave message
**Date:** 2026-12-15 · **Risk:** medium · **Touches:** hot path (reaction, boost and leave handlers on every bot), XP, messages posted in groups

### What changed
- **Starboard** (Engagement → Starboard): when a message gets enough reactions (2–100, optionally one emoji only), the bot forwards it to a Hall of Fame (a topic, or a channel where the bot is an admin) and can give the author XP. Telegram reports who reacted only to admin bots and never says who wrote the message, so votes are kept one per person and message for 30 days, and the author is read from the forward.
- **Boost rewards** (Engagement → Boosts): a Telegram Premium boost gives XP and an optional thank-you. Each boost id pays once; a member is paid for at most 4 boosts per group in 30 days (boost, unboost, boost again can't farm XP). `chat_boost` was added to the updates both bots ask Telegram for.
- **Leave message** (Members → Welcome): a short note when someone leaves on their own (not when removed), deleted after 1 min / 5 min / 1 h or kept.
- All three are off by default per group. New tables `star_votes` (30 days), `star_posts`, `boost_rewards` (audit period), created automatically.
- Not built: a log of deleted messages. Telegram never tells bots when a message is deleted; edits are already logged (edit_log).

### To revert
```bash
git revert 900eccc
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The Starboard and Boosts tabs and the Leave message card disappear; the handlers stop.
- ⚠️ Messages already forwarded to the Hall of Fame, thank-yous and leave notes stay in the groups (a pending auto-delete is lost on restart).
- ⚠️ XP already given for starboard posts and boosts stays on members.
- ⚠️ The three tables stay; drop them by hand only if you want them gone. Bots keep receiving `chat_boost` updates until the revert deploys; they are ignored after.

### Kill switch
`STARBOARD_ENABLED=0`, `BOOST_REWARDS_ENABLED=0`, `LEAVE_MESSAGES_ENABLED=0`.

### Safety properties (verified, not assumed)
- A message is forwarded once: the post row is unique and claimed with a conditional update; forwarding is tried at most 3 times, then left alone and logged (tests).
- A boost pays once per boost id and at most 4 times per member per group in 30 days (tests).
- A leave note only goes out when the person left on their own (tests). A reaction, boost or leave error is logged and never breaks message handling.

## `e9c8ac6` — Skill mini-games on Telegram and Discord (AI & Integrations → Quizzes)
**Date:** 2026-12-15 · **Risk:** medium · **Touches:** hot path (short group messages are checked against a live game), XP, a scheduler step (Telegram) and a 1-minute loop (Discord worker)

### What changed
- Two skill games, started by an admin from the Quizzes tab: **Unscramble** (first member to write the word wins) and **Guess the number** (1–100, 3 tries each, closest wins when time is up, earliest on a tie). XP 0–500 for the winner. One game at a time per group or server. Optional custom word list.
- No luck and no stakes: no coin flips, slots, bets or anything a member can lose.
- Messages up to 25 characters are checked; whether a game is live comes from a 20-second in-memory cache, so a group without a game costs nothing extra. On Discord only the game's channel counts.
- Closing: Telegram's existing scheduler tick and a 1-minute Discord loop close games whose time is up (one indexed query when nothing is live).
- New tables `game_rounds`, `game_guesses` on both platforms (created automatically). Retention removes guesses and finished rounds.

### To revert
```bash
git revert e9c8ac6
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The Mini-games card, endpoints, message check and closing job disappear.
- ⚠️ A game live during the revert never posts its result; its message stays in the chat.
- ⚠️ XP already won stays on members.
- ⚠️ The two tables stay; drop them by hand only if you want them gone.

### Kill switch
`GAMES_ENABLED=0`, per service.

### Safety properties (verified, not assumed)
- One winner: winning is a conditional update (`live → won`); a second right answer gets nothing (tests on both platforms, official and custom bots on Telegram).
- The answer is never sent to the dashboard while a game is live, and the scrambled word never contains it in plain form (tests).
- A 4th guess is ignored; a stopped game reads no more answers; the kill switch pays no XP (tests). A game error never breaks message handling.
- The Discord win reply pings nobody (`allowed_mentions` none), whatever a member's name contains.

## `b414256` — Review fixes: night-mode lock order, starboard channel owner, spam-list scope, reward retention
**Date:** 2026-12-15 · **Risk:** medium · **Touches:** data deletion (retention rules), Discord channel permissions, a live dashboard rule (starboard channel)

### What changed
- **Night mode (Discord):** each channel's original permissions are saved and committed *before* it is locked. Before, a crash between locking and saving could make night mode record its own lock as the original and never open the channel again.
- **Starboard (Telegram):** a Hall of Fame channel is accepted only if the group owner's connected Telegram account is an admin of it. Before, any channel the bot could see was accepted, including another customer's. Owners without a connected Telegram account must connect it first (or leave the channel empty and post in the group).
- **Spam list (Guildizer):** a server can ban or vouch only for entries that are its own members and only while it takes part; other ids read as not found. Dashboards never receive the platform team's review note, and a report no longer returns the entry.
- **Retention (both platforms):** reward redemptions are kept when they are still pending (Discord was deleting them) or when the reward has a per-member limit (deleting them would have let members buy it again). Discord retention gained Telegram's optional where-clause; live game rounds are never pruned.

### To revert
```bash
git revert b414256
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The old behaviour of all four, including the bugs above.
- ⚠️ Starboard channels already saved stay saved either way; the check runs on save.
- ⚠️ Rows retention already deleted before this fix (pending Discord requests, limited-reward history) do not come back.

### Kill switch
None new. Existing ones still apply: `NIGHT_MODE=off`, `STARBOARD_ENABLED=0`, `SPAM_LIST_ENABLED=0`, `RETENTION_ENABLED=0` (stops all pruning).

### Safety properties (verified, not assumed)
- A worker killed right after locking a channel still reopens it exactly as before (test).
- Retention deletes an old finished redemption but keeps a pending one and one of a per-member-limited reward (tests on both platforms, official and custom bots on Telegram).
- Starboard refuses a channel the owner doesn't admin and asks for a connected account when there is none (tests, both bot types).
- A server can't ban or vouch for a non-member's entry, can't act while not taking part, and never sees `review_note` (tests).

## `cd35914` — Cost and cross-check fixes: game cache, retry cap, linked bots, double taps, spam-list admin page
**Date:** 2026-12-15 · **Risk:** medium · **Touches:** bot hot path (game check), rewards buying (XP spend), Discord channel permissions (night mode), a scheduled loop's pace

### What changed
- **Games, both platforms:** whether a game is live now comes from one query for all groups, at most every 5 seconds and only while messages arrive; a group or channel without a game costs an in-memory check, no thread and no query. A game started from the dashboard is seen by the bot within 5 seconds (before: up to 20 seconds of ignored answers).
- **Linked custom bots (Telegram):** in an official-page group run by a linked custom bot, shop buttons and games started from the official page now work (before: "This shop isn't open any more" and games nobody could win).
- **Night mode (Discord):** reopening stops after 5 failed tries (it retried every 5 minutes forever) and tells the owner; pressing Save tries again. The closing notice is posted before the lock (the lock stopped the bot posting it), once a night.
- **Rewards, both platforms:** the per-member limit is counted again after the wallet row is locked, so a double tap can't buy twice; on Discord the same role can't be bought twice within a minute.
- **Quizzes, both platforms:** an answer that arrives as the quiz closes is refused ("This quiz has closed") instead of being saved and never paid.
- **Starboard (Telegram):** a group with the starboard off is remembered for a minute, so reactions there cost no query.
- **Discord quiz loop:** every minute instead of every 30 seconds.
- **Guildizer admin → Users & Access → Spam list:** the review queue (confirm or clear) now has a page; before, nothing could become "confirmed".

### To revert
```bash
git revert cd35914
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The previous behaviour of each item above, including its bugs.
- ⚠️ Spam-list decisions made on the new page stay.
- ⚠️ Night-mode servers marked "stuck" stay stuck until the owner presses Save; after a revert the old code never reads that state, so turn night mode off and on to reset it.

### Kill switch
None new. Existing: `GAMES_ENABLED=0`, `NIGHT_MODE=off`, `REWARDS_ENABLED=0`, `STARBOARD_ENABLED=0`, `SPAM_LIST_ENABLED=0`.

### Safety properties (verified, not assumed)
- A game started in another process is answered once the 5-second window passes (Discord test); Telegram and Discord game suites pass.
- Night mode stops after 5 reopen tries, tells the owner once, and opens on the next Save (test); the closing notice is posted while the channel is still open (test).
- The per-member limit and role re-checks catch a second, already-committed press (tests); a linked bot's tap on the official-page shop finds that shop, and another bot's token doesn't (test).
- The spam-list admin page lists, confirms and refreshes, on phone and desktop (browser test).

## `e293924` — Official ↔ custom bot parity, slower idle loops
**Date:** 2026-12-15 · **Risk:** low · **Touches:** bot command handlers, the welcome DM (sends DMs), loop pace

### What changed
- **Telegram commands, same on both bots:** custom bots now answer `/xp`, `/level`, `/warnings`, `/rules`, `/stats`; the official bot now answers `/level`, `/rules`, `/stats`, `/support`, `/userinfo`. Before, the dashboard's command table listed commands some bots never answered. `/remind` and `/assist` (Assistant Hub, official bot only) are no longer listed for custom bots. A test now fails if the table lists a command a bot doesn't answer.
- **Private welcome DM** is offered for official-page groups too (the official bot already ran the same welcome code). A bad placeholder in the DM text no longer breaks the join flow.
- **Discord:** servers run by a custom bot now get the 5-minute level-role catch-up (`level_role_loop`), which only the official bot ran.
- **Discord idle loops:** command clean-up recovery 15s → 30s; command re-sync, reminders, DM outbox, giveaways and scheduled content 30s → 60s. Custom bots run several of these too, so this scales with the number of custom bots. Dashboard copy now says "about a minute".

### To revert
```bash
git revert e293924
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The previous command sets, the hidden DM card and the faster loops.
- ⚠️ Welcome DMs already sent by the official bot stay sent; turning the DM off in Members → Welcome stops new ones at once.

### Kill switch
Welcome DM: switch it off per group in Members → Welcome. Commands: each can be turned off in the command table.

### Safety properties (verified, not assumed)
- Every command in the table has a handler in each bot it is listed for (new static test).
- Full Telegram, Guildizer and frontend suites pass.

---

## Infra (no code) — Telegizer + Guildizer databases moved from Railway Postgres to Supabase
**Date:** 2026-12-19 · **Risk:** medium · **Touches:** data (all of it), hot path (every DB call)

### What changed
- No code changed. Only `DATABASE_URL` on three Railway services changed:
  - `telegram-bot-saas` → Supabase project `telegizer` (us-west-1), database `postgres`, **Session pooler, port 5432**. It must stay on the Session pooler, because startup runs `SET lock_timeout`, which needs a session.
  - `Discord Board (web API)` and `Discord Bot (worker)` → same Supabase project, database `discord`, **Transaction pooler, port 6543**. The free Session pooler allows only 15 clients for the whole project. Putting Discord on it too hit `EMAXCONNSESSION`.
- The old Railway databases (`Postgres`, `Postgres-Discord`) are kept untouched but set **read-only** (`default_transaction_read_only = on`), so nothing can write to the wrong place.
- On Supabase: every `public` table has RLS on, and `anon`/`authenticated` have no grants, so the Supabase Data API cannot read anything. The apps log in as the owner, so they are not affected.
- Before the switch, row counts matched table by table: main 169 tables / 113,136 rows, Discord 90 / 2,762.
- The pre-switch values of `DATABASE_URL` are saved outside the repo, on the maintainer's machine.

### To revert (about 5 minutes, no git)
0. **Start the old databases first.** Both have been stopped since 2026-12-21 to save memory (their volumes, and so the data, were kept). In Railway, open `Postgres`, then `Postgres-Discord` → Deployments → latest deployment → ⋮ → **Redeploy**. Wait until both show Online and their logs say `database system is ready to accept connections`. Do not change or detach the volumes. If the services have been deleted, this revert is no longer possible.
1. Make the old databases writable again. Run in each of `Postgres` and `Postgres-Discord` (Railway → service → Data, or `railway ssh`):
   ```sql
   ALTER DATABASE railway RESET default_transaction_read_only;
   ```
2. In Railway → Variables, set `DATABASE_URL` back to the reference values:
   - `telegram-bot-saas`: `${{Postgres.DATABASE_URL}}`
   - `Discord Board (web API)` and `Discord Bot (worker)`: `${{Postgres-Discord.DATABASE_URL}}`
3. Let the three services redeploy.

### What revert restores, and what it does NOT
- ✅ The apps run on the Railway databases exactly as they were at the switch (2026-12-19 12:24 PKT).
- ⚠️ **Everything written after the switch exists only on Supabase.** That covers XP, new members, settings, payments records and logs. Reverting does not bring that data back to Railway. To keep it, first copy Supabase back to Railway with the same `pg_dump | psql` method, the other way round, while the apps are paused.
- ⚠️ Messages the bots already sent, and payments already charged, are unaffected either way.

### Kill switch
None is needed for a quick fix. If Supabase is down or slow, follow the revert steps above (data written since the switch stays on Supabase).

### Safety properties (verified, not assumed)
- Final copy taken with the source frozen read-only: no write could slip in between copy and switch.
- After the switch: all 3 deploys SUCCESS, no errors in the logs, `/health` 200, Supabase receiving writes, 0 connections left on the old Railway DBs.
- Supabase Free pauses a project after ~1 week without database activity. The bots use the database continuously, so it should not idle.

---

## `5e8b84d` — cap database connections per process (Supabase 15-client pooler)
**Date:** 2026-12-19 · **Risk:** low · **Touches:** hot path (every DB call of the Telegizer web service)

### What changed
- `backend/config.py`: on Postgres, the SQLAlchemy pool is now `pool_size=4`, `max_overflow=3`, `pool_timeout=15`. That is at most 7 connections per process. It used to be 5 + 10 = 15, which on its own fills Supabase's Session pooler (15 clients for the whole project). It would then fail with `EMAXCONNSESSION` while the old and new instance overlap during a deploy. SQLite (dev/tests) is unchanged.
- `backend/migrate.py`: the pre-deploy migration uses a pool of 1 + 2, because it runs while the live app still holds its connections.
- When all 7 are busy, a thread waits up to 15 s for one; it does not error.
- Guildizer (Discord) services are unchanged. They use the Transaction pooler, which has room for ~200 clients.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ SQLAlchemy's default pool (up to 15 connections per process) comes back.
- ⚠️ On Supabase's Session pooler, that brings back the risk of `EMAXCONNSESSION` during deploys. No data is affected either way.

### Kill switch
On Railway `telegram-bot-saas`, set `DB_POOL_SIZE=5` and `DB_MAX_OVERFLOW=10` to get the old pool back in ~30 seconds, with no deploy. If pages or bots get slow and logs show `QueuePool limit ... timed out`, raise `DB_MAX_OVERFLOW` a little (e.g. 5) instead. Keep `2 × (DB_POOL_SIZE + DB_MAX_OVERFLOW)` at 15 or less.

### Safety properties (verified, not assumed)
- Tests: `backend/tests/test_db_pool_config.py` (defaults, env overrides, bad values, SQLite untouched, smaller migration pool) and the full backend suite.
- Measured before the change: the service held 6 connections at rest on 2026-12-19, so 4 kept-open + 3 burst covers normal load.

---

## `ce01a4b` — fewer repeated settings reads (cut database traffic to Supabase)
**Date:** 2026-12-23 · **Risk:** low · **Touches:** hot path (Guildizer's 20 s background loop; Telegizer's 60 s digest job)

### What changed
- Why: since the move to Supabase, database traffic leaves Railway's private network and counts against Supabase Free's 5 GB/month egress quota. Measured traffic was ~1.1 GB/day.
- Guildizer (`discord-board/backend/settings_scan.py`, new): the background loop runs once per bot identity (official + each white-label bot). On every pass, self-roles, tickets (twice) and AutoMod sync each read every server's `extra` settings. Those reads now share one database read every 10 s at most. A write from the bot process clears the cache at once. Changes saved in the dashboard reach the bot up to 10 s later.
- Telegizer (`backend/routes/digest.py`): the 60 s digest job used to load every group's full row, including its whole settings blob. It now reads only each group's `settings.digest` and loads full rows only for groups with a digest switched on.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The old reads come back on the next deploy, along with the old database traffic.
- ⚠️ Nothing is stored, sent or deleted differently, so there is nothing to undo.

### Kill switch
- Guildizer: on Railway `Discord Bot (worker)`, set `SETTINGS_SCAN_CACHE_SECONDS=0` to read the database every time, as before.
- Telegizer: on Railway `telegram-bot-saas`, set `DIGEST_SCAN_LIGHT=0` to load every group again.

### Safety properties (verified, not assumed)
- `discord-board/backend/tests/test_settings_scan.py`: repeat reads share one query, callers get copies, an ORM write clears the cache, expiry after 10 s, the kill switch, and all four pending helpers using the shared read.
- `backend/tests/test_digest_dm_dedupe.py`: only groups with a digest on are loaded, and the kill switch restores the full scan.
- Checked read-only against the live Supabase database: the light digest query runs on Postgres (`settings -> 'digest'`). Of 18 groups, 0 have a digest on right now.
- Not verified yet: the real drop in traffic. Compare Railway's per-service `NETWORK_RX_GB` for a day after the deploy with ~0.50 GB/day (Discord worker) and ~0.61 GB/day (telegram-bot-saas).

## "Discord support chat, plan names, admin groups, iPhone app" — find it with `git log --grep="iPhone app"`
**Date:** 2026-12-25 · **Risk:** medium · **Touches:** hot path (Guildizer official-bot DMs), live plan limits (Discord campaigns and raids)

### What changed
- **Discord DMs:** the menu has six buttons in two rows. "End chat" shows on the newest message only. After 3 quiet minutes the bot asks "Do you have any more questions?"; 2 minutes later it closes the chat. Timers live in the bot process (`discord-board/backend/dm_idle.py`), so waiting costs no database traffic.
- **Links:** the Discord worker has no `BACKEND_URL`, so "Add to a server" and re-add links pointed at `localhost:5000`. On Railway the default is now `https://guild-api.telegizer.com`.
- **Plans:** pages show the real plan name (Enterprise, not "Pro"). A server whose **owner** has a paid Telegizer plan now counts as paid for Discord campaigns, X auto-verify and continuous raids. Before, only the server's own Pro counted there. This unlocks more; it locks nothing.
- **Login:** the Discord pages renew the Telegizer login by themselves instead of asking to "Connect Discord" again after a day.
- **Admin:** group lists include groups run by custom bots, on Telegram and Discord, and every group name opens its page. Read-only.
- **iPhone home-screen app:** the top bar sits below the clock. The rules apply only when `navigator.standalone` is true, which only iOS sets.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The old DM menu, plan checks, admin lists and iPhone layout come back. There is no migration.
- ⚠️ DMs already sent and chats already closed stay that way. People can open a new chat at any time.
- ⚠️ Campaigns, tasks and raids created while the owner's plan counted stay as they are; free-plan limits apply to the next change.
- ⚠️ Reverting brings the `localhost` links back unless `BACKEND_URL=https://guild-api.telegizer.com` is set on the Discord worker first.

### Kill switch
- `GUILDIZER_SUPPORT_IDLE_ENABLED=0` on `Discord Bot (worker)`: no question, no automatic close message. Timing: `GUILDIZER_SUPPORT_IDLE_PROMPT_SECONDS` (180) and `GUILDIZER_SUPPORT_IDLE_CLOSE_SECONDS` (120).
- `GUILDIZER_ACCOUNT_PLAN_ENABLED=0` on both Discord services: the old plan rule for campaigns and raids.

### Safety properties (verified, not assumed)
- `discord-board/backend/tests/test_dm_idle.py`: one "End chat" at a time, question then close, a reply restarts the clock, the kill switch, picking chats up after a restart.
- `discord-board/backend/tests/test_plan_sync.py`: the owner's plan is asked for once an hour, the kill switch, no `localhost` on Railway, custom-bot servers in the admin list.
- `backend/tests/test_admin_all_groups.py`: each chat once, every filter, paging, counts and the detail page for a group only a custom bot knows.
- `frontend/src/services/authRefresh.test.js`: one renewal for several requests, no loop when it fails, never signs anyone out.

## "one plan rule for Discord servers" — find it with `git log --grep="one plan rule"`
**Date:** 2026-12-25 · **Risk:** medium · **Touches:** live plan limits (Discord), admin group lists

### What changed
- **Whose plan counts:** the server **owner's** plan, on the dashboard and in the bot. For a few hours after the "iPhone app" change, a paid *team manager* could also unlock campaigns and raids on a server whose owner is on Free, and the bot then refused to run them. That is closed. The billing page follows the same rule.
- **Background jobs:** knowledge auto-sync and quiz AI in the bot now see the owner's Telegizer plan. Before, they treated a paying owner as Free because nobody is signed in there.
- **Not changed:** the other limits (auto-responses, scheduled messages and so on) still also count a paid manager's own plan.
- **Admin:** Discord lists show the owner's real plan. On Telegram, a group the official bot left and a custom bot now runs is shown under the custom bot, once.
- **Support chat:** no "End chat" button is left behind when the chat ends while an answer is being written.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The previous plan checks and admin lists come back. There is no migration.
- ⚠️ Knowledge already synced and AI calls already made for paying owners stay (and stay paid for).

### Kill switch
- `GUILDIZER_ACCOUNT_PLAN_ENABLED=0` on both Discord services: only Pro bought on Discord counts for campaigns, raids and the bot's jobs.

### Safety properties (verified, not assumed)
- `discord-board/backend/tests/test_plan_sync.py`: a paid manager does not upgrade a free server; a paying owner's server is paid for everyone, on billing and in the bot.
- `backend/tests/test_admin_all_groups.py`: a taken-over group is listed once, and counts match.

## `<sha: see git log "feat(blog)">` — Blog articles, weekly AI draft, reader sources, group totals, pricing text
**Date:** 2026-12-25 · **Risk:** low · **Touches:** a scheduled AI job (small cost), public blog pages

### What changed
- 26 articles from `backend/blog_content/` are added to Admin > Blog as **drafts** on the first start after the deploy. Each is added once; edited or deleted ones are never touched again.
- Every Monday one article is researched and saved as a draft (about $0.10 to $0.30 a week, at most 3 tries). Nothing is published by itself.
- Visits are counted per article, day and source in a new table, `blog_traffic`. No personal data is stored.
- `telegizer.com/blog`, `/blog-sitemap.xml` and `/llms.txt` now go from Vercel straight to the Railway address, because Cloudflare on api.telegizer.com answered search engines with a 403 challenge.
- Admin > TG Groups has a row of totals and shorter lines. Pricing texts name 5 custom bots on Discord (the limit itself did not change).

### To revert
```bash
git revert <sha>
git push origin main
```
Only the crawler fix: in `frontend/vercel.json` change `telegram-bot-saas-production.up.railway.app` back to `api.telegizer.com`.

### What revert restores, and what it does NOT
- ✅ Old pages, admin lists and texts come back.
- ⚠️ Drafts and published articles stay in the database. Delete the ones you don't want in Admin > Blog. The `blog_traffic` table stays, unused.
- ⚠️ AI calls already made stay paid for.

### Kill switch
- `BLOG_AUTODRAFT_ENABLED=0` and `BLOG_INDEXNOW_ENABLED=0` on the Telegizer web service.

### Safety properties (verified, not assumed)
- `backend/tests/test_blog.py`: drafts are added once, the weekly job makes one draft a week and stops after 3 failures, and image boxes and notes never reach readers.

## `<sha: see git log "feat(bots): move">` — Move groups to the official bot, trial-end reminders live
**Date:** 2026-12-25 · **Risk:** medium · **Touches:** bot hot path, live plan limits (lapsed custom bots are paused), messages to users

### What changed
- **Reminders and pausing are live** (`CUSTOM_BOT_LIFECYCLE_DRY_RUN=0` on `telegram-bot-saas`). Trial ended: messages on day 0 and 1, pause on day 3. Paid plan ended: day 0, 3 and 6, pause on day 7. Runs at 02:00 UTC. Nothing is deleted.
- The dry run had marked stages as sent without sending them. Bots that lapsed before today (ids 5, 6, 8, 10) start again at day 0, so their owners are told before anything pauses.
- An owner who renewed is no longer paused. At most one step per bot per day.
- **Move to @telegizer_bot** (`backend/official_move.py`): when the official bot becomes admin in a group the owner asked to move, settings, XP, auto-replies, knowledge files and planned posts are copied. The custom bot then ignores that group, and pauses after its last one. Reactivating takes the groups back.

### To revert
First set `CUSTOM_BOT_LIFECYCLE_DRY_RUN=1` in Railway: the old code would pause owners who renewed.
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ⚠️ Moved groups are labelled as custom-bot groups again at the next start, although their custom bot is paused. Reactivate those bots, or keep the code and use the kill switch instead.
- ⚠️ Messages already sent stay sent. Paused bots stay paused; the owner's Reactivate button needs a plan with custom bots.
- ⚠️ Copied rows stay in the official tables, and the columns `groups.move_requested_at` and `groups.moved_to_official_at` stay.

### Kill switch
- `CUSTOM_BOT_LIFECYCLE_DRY_RUN=1`: no messages, no pauses. `CUSTOM_BOT_LIFECYCLE_ENABLED=0`: the whole job off.
- `CUSTOM_BOT_MOVE_ENABLED=0`: no new moves.

### Safety properties (verified, not assumed)
- `backend/tests/test_official_move.py`: a group moves only with proof (Telegram says the owner is admin there, or it is already theirs through the official bot); the startup repair does not undo a move; moving back returns the groups with new XP; an owner who renewed is never paused; a reminder and the pause never fall on the same day; a dry run uses nothing up.

## `<sha: see git log "fix(bots): one rule">` — One custom bot per trial, one rule for every way to connect a bot
**Date:** 2026-12-25 · **Risk:** medium · **Touches:** live plan limits, billing (when plans end), starting and stopping bots

### What changed
- The signup trial includes **one custom bot, once**. Deleting it does not allow a different one, and a bot already tried cannot be tried from a new account (`custom_bot_trials`). Paid plans keep 3 / 50.
- The website, dashboard, Echo and Telegram bot all connect through `backend/custom_bot_connect.py`.
- A paused bot can no longer be switched on with the dashboard power button without a plan. Admin "Disable" really stops the bot, and "Enable" needs the owner's plan or a granted trial.
- Cancelling a trial, a refund, and an admin moving someone to Free now start the reminders and the pause.
- **Paid plans end 7 days after `subscription_expires`.** Before, Pro earned by referrals or given an end date by an admin never ended.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The old limits, at once.
- ⚠️ Accounts already moved to Free stay on Free, and messages already sent stay sent.
- ⚠️ The table `custom_bot_trials` stays (harmless).

### Kill switch
- `CUSTOM_BOT_TRIAL_ONE_BOT=0` for the one-bot rule; `CUSTOM_BOT_LIFECYCLE_DRY_RUN=1` for reminders and pauses. The plan end date has no switch: revert instead.

### Safety properties (verified, not assumed)
- `backend/tests/test_custom_bot_limits.py`: every way in gives the same answer; paying always works; an extended plan is not ended early; a granted trial protects the bot.

## Choose which bots run, unrecorded lapses, trial funnel (Telegram custom bots)
**Date:** 2026-12-25 · **Risk:** medium · **Touches:** plan limits, bot pausing

### What changed
- My Bots: an owner with more bots than the plan runs picks which ones stay on. The rest are paused (`pause_reason = plan_limit`). Nothing pauses until the owner saves a choice.
- The daily lifecycle job also starts the reminders for a bot that is running although its owner's plan ended without a record. On 2026-12-25 that was one bot (id 4): message on 2026-12-26, pause about 3 days later.
- Admin > Custom Bots shows trial → bot connected → reminder → paid or moved (new column `users.custom_bot_reminded_at`).
- The pricing page, home page and FAQ say the trial includes 1 custom Telegram bot. That text is fixed: change it too if you change `CUSTOM_BOT_TRIAL_ONE_BOT` or `CUSTOM_BOT_TRIAL_GATE_ENABLED`.

### To revert
```bash
git log --oneline --grep="choose which bots run"   # find the commit
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The picker, the funnel and the catch-all rule go away.
- ⚠️ Messages already sent stay sent, and paused bots stay paused; owners switch them on with Reactivate. The new column stays and is harmless.

### Kill switch
- `CUSTOM_BOT_LIFECYCLE_DRY_RUN=1` stops all reminders and automatic pauses, including the new rule. The picker has no switch; it only acts when an owner presses Save.

### Safety properties (verified, not assumed)
- `backend/tests/test_custom_bot_limits.py`: a choice above the plan, or with someone else's bot, changes nothing; a paused bot is never deleted; the unrecorded lapse gets day 0, day 1, then the pause; a paying owner's bot is untouched.

## `<sha: see git log "fix(echo): groups">` — Echo in groups, and free for everyone within a daily budget
**Date:** 2026-12-26 · **Risk:** medium · **Touches:** AI costs, a live plan limit, bot hot path (every group message Echo sees), messages to owners

### What changed
- **Free plan now includes AI for Echo only** (chat, and finding meetings and tasks in 2 groups): 30,000 tokens per person per day, and $0.10 per day for all Free users together, about $3 a month at most. When either is used up, messages wait for the next day; reminders, tasks and notes keep working without AI. Free groups are read every 20 minutes when something looks urgent, otherwise every 3 hours. AI for groups (auto-reply, digests) stays Pro.
- **AI used in Echo chat now counts** against the daily limit on every plan. Before, it was not counted at all.
- Times: messages reach the AI with their local date and time, and reminders, meetings, quiet hours and the digest time use the owner's own timezone. **Quiet hours and digest times set before today were run as UTC and now run as local time.**
- Long conversations are read in parts of 150 messages. Before, a cut-off AI answer lost everything in it.
- Messages are no longer thrown away when the AI can't run (daily allowance used up) or fails. They wait, 72 hours at most, and are dropped after 4 failed AI calls in a row.
- Everyone who connected the same group through Echo gets their own meetings and tasks. Before, only one person did. Each person's AI allowance pays for their own copy.
- A group that gets a new Telegram id (private group made public) stays connected.
- Messages sent while the server restarts are read afterwards. Before, Echo told Telegram to discard them, and a shutdown could remove its webhook.
- Setup no longer fails silently: a person without an account is told how to connect, and `/start` continues a setup that was blocked. The confirmation says when Echo must be made admin or the plan has no AI.
- The same meeting mentioned again is saved once. Times use the timezone from Settings when the Echo one is not set.
- Follow-up reminders, meeting reminders and decision notes are stored encrypted like the rest. The old code can read them too.
- Reminders that could not be sent are tried again (about 5 times). Names with `_` or `*` no longer break reminders and digests.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The old behavior, including the message loss above.
- ⚠️ Groups already moved to their new Telegram id stay moved (correct either way). Messages sent and meetings saved stay.

### Kill switch
- Admin panel → AI settings: "Echo on Free: daily tokens per person" or "daily budget for all free users" to `0`. Echo's free AI is off within 30 seconds, no deploy. The pricing page still mentions it.
- To stop one group, the owner pauses it in the Echo dashboard.

### Safety properties (verified, not assumed)
- `backend/tests/test_echo_groups.py` and `test_echo_free.py` cover each point above. If Redis can't count the budget, Free gets no AI. A group its owner paused stays paused after an id change. Not tested against live Telegram.

## `<sha: see git log "fix(billing): a custom bot owner's plan">` — a custom bot owner's plan covers the Discord servers it runs
**Date:** 2026-12-26 · **Risk:** low · **Touches:** a live plan limit (Guildizer)

### What changed
- A Discord server now gets the best plan of its Discord owner and of the person whose custom bot runs it. Before, only the owner's plan counted, so a server run by an Enterprise user's own bot showed Free and had Free limits.
- Someone who only manages a server still doesn't bring their plan to it.
- The Billing tab compares Free and paid from the limits that are really enforced. It no longer promises "unlimited" campaigns (the limit is 10).

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Only the server owner's plan counts again. Servers covered through a custom bot go back to Free limits.
- ⚠️ Campaigns, posts and workflows made above the Free limits stay; new ones are refused.

### Kill switch
`GUILDIZER_BOT_OWNER_PLAN_ENABLED=0` on **both** Discord services.

### Safety properties (verified, not assumed)
- `discord-board/backend/tests/test_plan_sync.py`: covered through the custom bot, not covered on official-bot servers, off with the kill switch.

## `<sha: see git log "feat(moderation): judge reports">` — reports with context and XP, raid alarms that explain themselves
**Date:** 2026-12-26 · **Risk:** medium · **Touches:** the bot message path (Telegram and Discord), member XP

### What changed
- The bots keep each member's last 4 messages in memory (not in the database) in groups that allow /report. When someone is reported, those messages are saved with the report and deleted after 30 days.
- An admin marks a report good or false. Good: the reporter gets XP (20) and the reported member loses XP (50); the amounts are per group. False: no XP changes.
- Raid alarms save why they went off. "False alarm" ends the lockdown and makes that group need 1 more account next time (at most 5 more), with Undo.
- New columns: `details, outcome, reward_xp, penalty_xp, reviewed_by, reviewed_at, reported_message_id` on the two Telegram report tables; `details, reward_xp, penalty_xp` on `mod_reports` and `meta` on `protection_events` (Discord). All nullable.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The old report list and the fixed raid triggers come back. The new columns are ignored; leave them.
- ⚠️ XP already given or taken stays (ledger reasons `report_reward`, `report_penalty`).
- ⚠️ Saved message text is no longer cleaned up after a revert. Empty it once: `UPDATE reported_messages SET details = NULL; UPDATE official_reported_messages SET details = NULL;` and on Discord `UPDATE mod_reports SET details = NULL;`

### Kill switches (Telegram and Discord services)
- `REPORT_MESSAGES=0` saves no messages, `REPORT_XP=0` moves no XP, `RAID_LEARNING=0` ignores what false alarms taught.

### Safety properties (verified, not assumed)
- `backend/tests/test_report_review.py` and `discord-board/backend/tests/test_report_review.py`: XP moves once even when pressed twice, strangers get 404, XP never drops below 0, text gone after 30 days, learning is capped, saving the settings page can't overwrite it.

## `<sha: see git log "feat(ui): real pictures">` — real Telegram pictures, and channel names with emoji become clickable
**Date:** 2026-12-26 · **Risk:** low · **Touches:** what the Discord bot posts (channel mentions), new read-only endpoint `/api/photos`

### What changed
- The dashboard shows the real picture of Telegram members, groups, custom bots and Echo groups. The server fetches each one through the bot, shrinks it to 96 px and keeps it in memory for a day. Nothing is stored in the database and no bot token leaves the server.
- `#verify-first` in a Discord message now links to a channel named `✅・verify-first`. When two channels would fit, the text stays as written.
- Previews of a custom bot show that bot's name and picture.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Letters instead of pictures, and only exact channel names become links. No data changes either way.

### Kill switches
- `TELEGRAM_PHOTOS=0` (Telegizer web service): letters instead of pictures, Telegram is not asked.
- `MENTION_LINKIFY_ENABLED=0` (Guildizer): plain text instead of links.

### Safety properties (verified, not assumed)
- `backend/tests/test_photos.py`: strangers get nothing and Telegram is not even asked, a picture is only given for members or admins of a group you can open, no token in any reply, a slow Telegram never holds a request longer than 1.5 s.

## `<sha: see git log "feat(team): share a whole bot on Discord">` — whole-bot sharing on Discord and in account Settings
**Date:** 2026-12-26 · **Risk:** medium · **Touches:** who can open a Discord server's dashboard

### What changed
- An owner can make a one-use code (7 days, up to 10 people per bot) that gives someone every Discord server a bot looks after for them, as manager or viewer. Checked on every request: it stops covering a server when the owner no longer manages it.
- Two new tables in the Discord database: `bot_shares`, `bot_share_invites` (row security on).
- Account Settings › Team members now shares bots on both platforms. The old team list there never gave access to anything; it only shows for people who already have one.
- Servers someone shared with you that run on a custom bot are now listed on Manage servers.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ Whole-bot access ends at once. Single-server seats (Settings › Team) keep working.
- ⚠️ The two tables stay and are ignored. Settings a shared manager already changed stay changed.

### Kill switches (Guildizer API)
- `GUILD_BOT_SHARING=0` ends whole-bot access only. `GUILD_TEAM_ACCESS_ENABLED=0` ends all team access.

### Safety properties (verified, not assumed)
- `discord-board/backend/tests/test_bot_sharing.py`: a share covers only servers the owner manages on that bot, codes work once, a viewer can't write, a shared manager can't invite others, removing someone works even with the switch off, deleting a bot deletes its shares.

## `<sha: see git log "fix(team): close gaps in whole-bot sharing">` — whole-bot sharing: gaps closed
**Date:** 2026-12-26 · **Risk:** medium · **Touches:** who can open a Discord server's dashboard, who sees its payment history

### What changed
- Removing someone on a server's Settings › Team also blocks whole-bot shares for them on that server (new table `bot_share_blocks`). The tab lists people who get in through a whole bot, with Block / Allow.
- A share pauses when Discord has not confirmed the sharer's servers for 7 days, or when the sharer disconnects Discord. It works again after they connect. When the shared person loads their servers, the sharer's list is re-read from Discord if it is older than 12 hours.
- Deleting a Telegizer account, or a custom bot removed after Pro ended, deletes the whole-bot shares and open codes that belonged to it.
- Open access codes and payment history are shown only to people with Manage Server on Discord.
- Telegram: leaving one shared bot leaves only that owner's share.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ⚠️ **People blocked on one server get in again** through their whole-bot share: the older code ignores `bot_share_blocks`. Set `GUILD_BOT_SHARING=0` first if that matters.
- ⚠️ Shares and codes already deleted do not come back; the owner makes a new code.

### Kill switches (Guildizer API)
- `GUILD_BOT_SHARING=0` ends whole-bot access. Owners can still see and remove people while it is off.

### Safety properties (verified, not assumed)
- `discord-board/backend/tests/test_bot_sharing.py`: a removed seat never turns into a higher role, a failed Discord check does not make an old list look fresh, disconnecting pauses shares and account deletion ends them.
- `backend/tests/test_group_features_batch.py`: leaving one official-bot share keeps the other owner's.

## `<sha: see git log "feat(ui): shorter screens">` — Bots swapped by hand hand the group over, one command menu, better pictures
**Date:** 2026-12-27 · **Risk:** medium · **Touches:** bot hot path

### What changed
- When an owner removes their own bot from a group and the official bot is admin there, the official bot takes the group over with its settings, as the Move button does. It also happens on `/linkgroup`. While the custom bot is still in the group nothing changes.
- The "/" command menu is the same on the official bot and on custom bots.
- Member pictures: the bot looks the member up in the group when Telegram refuses the first request, and failed pictures are not cached.
- Discord lists return `avatar_url` for people in warnings, events and team.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ⚠️ Groups already handed over stay with the official bot. The old custom-bot row is kept, not deleted.
- ⚠️ Telegram keeps the last command menu until a bot restarts and sets it again.

### Kill switch (if any)
- `CUSTOM_BOT_MOVE_ENABLED=0` stops the hand-over (and the Move button). `TELEGRAM_PHOTOS=0` stops Telegram pictures.

### Safety properties (verified, not assumed)
- `backend/tests/test_official_move.py`: no hand-over while the custom bot is in the group, when its status is unknown, or when the owner is not proven to be the group's admin.
- `backend/tests/test_command_parity.py`: every menu entry is answered by both bots.

## `<sha: see git log "fix(bots): reminders">` — Custom-bot reminders go out on the promised day
**Date:** 2026-12-27 · **Risk:** low · **Touches:** live plan limits (when lapsed bots pause)

### What changed
- The nightly job counted exact 24-hour days. The run on 27 December was 17 seconds short, so the second reminder was skipped. Up to an hour short now counts as a full day.
- Reminders state the days really left, so the pause falls on the date the owner was first told.

### To revert
```bash
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ⚠️ Messages already sent stay sent, and paused bots stay paused.

### Kill switch
- `CUSTOM_BOT_LIFECYCLE_DRY_RUN=1`: no messages, no pauses.

### Safety properties (verified, not assumed)
- `backend/tests/test_official_move.py`: a run seconds short of a day still reminds, and a late reminder names the right day.

## Less database traffic, second round (find the sha with `git log --grep "database traffic"`)
**Date:** 2026-12-27 · **Risk:** medium · **Touches:** bot hot path, data deletion (fake topics only)

### What changed
- Command clean-up runs from timers. The database is only searched for missed ones at start, 2.5 minutes later, then every 5 minutes (was 15 s on Telegram, 30 s on Discord, per bot).
- A database connection is tested only after 30 s without use, not before every use.
- The Telegram scheduler asks about a job only when it can be due.
- The Discord 20 s loop asks one small "any work?" question, and re-reads server settings only when they changed.
- Night mode and the official digest read only their own settings, not the whole group record.
- Once a day, auto-named "Topic 12345" entries are deleted from groups that Telegram says have no Topics. The bot reads this list on every message, and in one group it had grown to 182 KB.

### To revert
```bash
git log --oneline --grep "database traffic"
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ All the old reading patterns, and the higher Supabase traffic with them.
- ⚠️ Deleted fake topic entries do not come back. They were reply threads, not real topics.

### Kill switch
- One per part, in the table at the top: `DB_PING_IDLE_SECONDS`, `COMMAND_CLEANUP_SWEEP_SECONDS`, `JOB_CLAIM_MEMORY_ENABLED`, `WORK_PULSE_SECONDS`, `SETTINGS_SCAN_FINGERPRINT`, `NIGHT_MODE_SCAN_LIGHT`, `DIGEST_SCAN_LIGHT`, `FAKE_TOPIC_CLEANUP_ENABLED`.

### Safety properties (verified, not assumed)
- A job still can't run twice: the atomic database claim is unchanged (`test_job_claim_memory.py`, `test_command_cleanup.py`).
- A dead idle connection is replaced before the caller sees it (`test_db_ping.py`).
- If the "any work?" question fails, every queue is read (`test_work_pulse.py`).
- Topics are kept when the group is a forum or Telegram can't be asked; real names are always kept (`test_light_scans.py`).

## Less Discord database traffic, third round (find the sha with `git log --grep "one-minute checks"`)
**Date:** 2026-12-27 · **Risk:** medium · **Touches:** bot hot path (Discord worker only)

### What changed
- The Discord one-minute jobs (reminders, scheduled messages, polls, events, DMs, giveaways, quizzes, temporary roles, counters, night mode, games, social alerts) share one small "any work?" question. A queue is read only when it may have work.
- The digest and staff report re-read server settings only when they changed.
- One database error no longer stops scheduled messages, reminders, timed bans or command updates until a restart. The failed job tries again after 1, 5, 15, then every 60 minutes, and only when the database accepts writes.

### To revert
```bash
git log --oneline --grep "one-minute checks"
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The old reading pattern, and the higher Supabase traffic with it.
- ⚠️ The old weakness comes back too: one database error stops those jobs until the worker restarts.
- ⚠️ Messages already sent stay sent.

### Kill switch
- `WORK_PULSE_SECONDS=0` on the Discord Bot worker: every queue is read on every pass again. `SETTINGS_SCAN_FINGERPRINT` covers the digest and staff report. The retry after errors has no switch.

### Safety properties (verified, not assumed)
- Each "any work?" answer turns on for due work, and all answers turn on if the question fails (`test_work_pulse.py`).
- A job that keeps failing repeats 4 times in 2 hours, not 120 times (`test_work_pulse.py`).

## Pictures never hold up the dashboard, and fake topics are cleaned in every group (find the sha with `git log --grep "hold up the dashboard"`)
**Date:** 2026-12-27 · **Risk:** low · **Touches:** data deletion (fake topics only), `/api/photos`

### What changed
- Only one picture request at a time waits for Telegram (up to 1.5 s). The web service has four request threads, so several people opening a campaign together could make every page wait. The others are told "pending" and ask again 2 seconds later.
- The daily fake-topic clean-up picks its 50 groups at random. It always took the same first 50, so later groups might never have been cleaned. What may be deleted has not changed.

### To revert
```bash
git log --oneline --grep "hold up the dashboard"
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The old waiting and the old order.
- ⚠️ Deleted fake topic entries do not come back. They were reply threads, not real topics.

### Kill switch
- `TELEGRAM_PHOTOS=0`: letters instead of pictures. `FAKE_TOPIC_CLEANUP_ENABLED=0`: no clean-up.

### Safety properties (verified, not assumed)
- A second picture request answers at once while the first waits (`test_photos.py`).
- A group behind many real forums still gets its turn (`test_light_scans.py`).

## `<sha: see git log --grep "bots put back by hand">` — Bots put back by hand get their group back, and shared Discord access is safer
**Date:** 2026-12-28 · **Risk:** medium · **Touches:** bot hot path

### What changed
- Telegram: a custom bot that is made admin again in a group it handed over gets the group back. The owner can also send `/linkgroup@their_bot`. Before, the bot stayed silent there.
- Telegram: pressing Stop on a custom bot no longer counts as leaving the group. A paused bot still lets its groups go, because Reactivate returns them.
- Telegram: a custom bot that left more than 7 days ago, or before this change, only fills in settings the owner has not set up on the official bot.
- Discord: the renewed sign-in token is saved before the servers are read, so a failed read no longer ends a person's access. After a failure the next try waits 5 minutes (new column `users.guilds_tried_at`).
- Discord: people who shared a bot are re-checked in the background, one check at a time.
- Discord: Manage servers lists servers you manage that run on someone else's custom bot.

### To revert
```bash
git log --oneline --grep "bots put back by hand"
git revert <sha>
git push origin main
```

### What revert restores, and what it does NOT
- ✅ The old rules for the next swap.
- ⚠️ Groups already returned to a custom bot, or handed to the official one, stay where they are.
- ⚠️ Settings overwritten by a swap before this change do not come back.
- The column `users.guilds_tried_at` stays and is ignored.

### Kill switch
- `CUSTOM_BOT_MOVE_ENABLED=0` (Telegizer) stops hand-overs to the official bot. Returning a group to its own bot keeps working.
- `GUILD_BOT_SHARING=0` (Discord API service) ends whole-bot shares and their background check.

### Safety properties (verified, not assumed)
- `backend/tests/test_official_move.py`: a plain member adding the bot, a rights change, a stranger's command, or a group another account runs now never returns a group.
- `discord-board/backend/tests/test_bot_sharing.py`, `test_account_link.py`: an unconfirmed list gives no access while it is checked, and a rate-limited read keeps the new token.

## Template — copy this for the next change

```markdown
## `<sha>` — <one-line summary>
**Date:** · **Risk:** low/medium/high · **Touches:** money / data deletion / hot path / plan limits

### What changed
<plain English, 2–4 bullets>

### To revert
​```bash
git revert <sha>
git push origin main
​```

### What revert restores, and what it does NOT
- ✅ …
- ⚠️ … (especially: anything deleted, sent, or charged is NOT undone by a revert)

### Kill switch (if any)
<env var that disables it in 30s without a deploy>

### Safety properties (verified, not assumed)
- …
```
