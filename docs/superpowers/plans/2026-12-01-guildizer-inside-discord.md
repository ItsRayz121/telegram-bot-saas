# Guildizer inside Discord — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** A Discord server admin can find Guildizer in Discord, add it to their server without visiting telegizer.com, and open the full server dashboard inside Discord (a Discord *Activity*, the equivalent of a Telegram Mini App) or on the website.

**Architecture:** Three layers. (1) The bot gains in-Discord entry points: a welcome message on join and a `/dashboard` command, both offering "Open in Discord" (an interaction callback of type 12, LAUNCH_ACTIVITY) and "Open on the web". (2) The Guildizer API gains a second login path for the Activity: the Embedded App SDK's `authorize` code is exchanged server-side for the same signed session token the cookie flow issues, returned as JSON and sent back as `Authorization: Bearer`. (3) The existing telegizer.com React app runs unchanged inside Discord's iframe through Discord's proxy (`<client_id>.discordsays.com`, URL mappings `/gapi → guild-api.telegizer.com`, `/ → telegizer.com`); in Activity mode `/guildizer/*` routes skip the Telegizer email login and use a slim layout.

**Tech Stack:** Flask + discord.py 2.4.0 (Guildizer backend), React 18 + Vite + MUI (frontend), `@discord/embedded-app-sdk`.

**Spec:** this document's Goal plus the Discord docs read on 2026-12-01: activities/how-activities-work, development-guides/networking, building-an-activity, developer-tools/embedded-app-sdk, interactions/application-commands.

## Global Constraints

- The official bot's global command sync must never drop the PRIMARY_ENTRY_POINT command (type 4). Discord rejects a bulk overwrite that omits it, and the sync runs in `setup_hook`, so a rejection would stop the bot from booting.
- Code ships **before** Activities are enabled in the Developer Portal.
- Kill switch `GUILDIZER_ACTIVITY_ENABLED` (default `0`): when off, `/auth/activity/token` returns 404 and no "Open in Discord" button is shown.
- Kill switch `GUILDIZER_WELCOME_ENABLED` (default `1`): when off, the bot posts nothing on join.
- `/dashboard` and the welcome message exist on the **official bot only**. White-label custom bots never mention Telegizer.
- Activity session token is kept in memory only (no localStorage/cookie); each launch re-authorizes with `prompt: "none"`.
- The Discord OAuth access token is used in hand and returned once to the Activity for `sdk.commands.authenticate`. It is never stored server-side (same rule as `auth.discord_callback`).
- The Activity token exchange sends **no** `redirect_uri` (the SDK's authorize sets none).
- Every commit touching the bot hot path or auth adds a REVERT.md entry in the same commit.

## Review Focus

1. Admin opens the Activity in a server where they lack Manage Server → a clear "you need Manage Server" screen, not a blank page or a redirect to /login.
2. Activity opened in a DM or group DM (`sdk.guildId` null) → lands on the server list, not a crash.
3. Bot joins a server with no system channel, or one where it can't send → it tries the first text channel it can post in, else stays silent; the join sync still completes.
4. `GUILDIZER_ACTIVITY_ENABLED=0` while an old welcome message's launch button is clicked → ephemeral "not available" reply, no interaction failure.
5. Bearer header carrying a token from before a logout-everywhere (epoch bump) → 401, exactly like the cookie.

---

## Phase A — Backend (discord-board/backend)

### Task 1: Entry-point-safe global command sync

**Files:**
- Create: `discord-board/backend/command_sync.py`
- Modify: `discord-board/backend/bot.py:44` (replace `await self.tree.sync()`)
- Test: `discord-board/backend/tests/test_command_sync.py`

**Interfaces:**
- Produces: `merge_entry_point(local: list[dict], remote: list[dict]) -> list[dict]`. Returns `local` plus each remote command with `type == 4` whose name is not already in `local`, copied with keys `id, name, type, handler, description, integration_types, contexts` (only the keys present).
- Produces: `async def sync_global(client) -> int`: reads remote global commands, builds the tree payload the way `CommandTree.sync()` does, PUTs the merged list, and returns the count. If the remote read fails, it falls back to `client.tree.sync()`.

- [x] Test `test_entry_point_preserved`: local `[{"name":"ping","type":1}]`, remote `[{"id":"9","name":"launch","type":4,"handler":2}]` → result names `["ping","launch"]`, launch keeps `handler == 2`.
- [x] Test `test_no_entry_point_is_identity`: remote only type-1 commands → result `== local`.
- [x] Test `test_local_entry_point_wins`: local already has a type-4 `launch` → no duplicate.
- [x] Run, see fail; implement; run, see pass.
- [x] Swap `bot.py` setup_hook to `await command_sync.sync_global(self)`. Leave custom bots on `tree.sync()`: their apps have no Activity.

### Task 2: Bearer session + Activity token exchange

**Files:**
- Modify: `discord-board/backend/discord_api.py` (`exchange_code(code, redirect_uri=_DEFAULT)`; passing `None` omits the field)
- Modify: `discord-board/backend/auth.py` (bearer in `current_user_id`; factor `_upsert_login(db, profile, guilds) -> int` out of the callback; new `POST /auth/activity/token`)
- Modify: `discord-board/backend/config.py` (`ACTIVITY_ENABLED`, `WELCOME_ENABLED`)
- Modify: `discord-board/backend/app.py` (origin check also accepts `<DISCORD_CLIENT_ID>.discordsays.com`)
- Test: `discord-board/backend/tests/test_activity_auth.py`

**Interfaces:**
- `POST /auth/activity/token` body `{"code": str}` → 200 `{"session": str, "access_token": str, "user": {...}}`; 400 `missing_code`; 404 when the switch is off; 502 `oauth_failed`.
- `current_user_id()` reads the cookie first, then `Authorization: Bearer <session>`; same epoch check.

- [x] Tests, using a faked `discord_api`: switch off → 404; good code → 200 and `/auth/me` with `Authorization: Bearer <session>` → 200; memberships upserted with `can_manage`; `exchange_code` called with `redirect_uri=None`; epoch bumped → 401; Origin `https://<id>.discordsays.com` POST passes, `https://evil.com` → 403.
- [x] Implement; run the new tests + full backend suite.

### Task 3: `/dashboard` + welcome message + launch button

**Files:**
- Create: `discord-board/backend/onboarding.py`
- Modify: `discord-board/backend/bot.py` (attach command + dynamic item, official only)
- Modify: `discord-board/backend/bot_core.py:462` (`on_guild_join` → `onboarding.send_welcome` for the official bot, after sync, errors swallowed)
- Modify: `discord-board/backend/settings_api.py` `_RESERVED` (+`dashboard`). Not `command_cleanup.BUILTIN_COMMANDS`: that list is for public replies, and /dashboard replies ephemerally.
- Test: `discord-board/backend/tests/test_onboarding.py`

**Interfaces:**
- `dashboard_url(guild_id: int) -> str` = `FRONTEND_URL + GUILDIZER_FRONTEND_PATH + "/servers/" + id`
- `pick_welcome_channel(guild) -> channel | None`: system channel if the bot can send there, else the first text channel by position it can send in.
- `build_view(guild_id: int) -> discord.ui.View`: `LaunchActivityButton` (custom_id `gz:launch`) when `Config.activity_enabled()`, then a link button "Open on the web".
- `LaunchActivityButton.callback`: switch on → raw `POST /interactions/{id}/{token}/callback {"type": 12}`; switch off → ephemeral "Opening inside Discord isn't available right now. Use the web link."
- `/dashboard`: guild only; ephemeral embed + `build_view`. A non-manager gets the same buttons; the dashboard itself enforces access.

- [x] Tests: URL shape; channel picking (system ok / system blocked → first sendable / none → None); view has 1 button with the switch off and 2 with it on; welcome is skipped when the switch is off or the bot is a custom bot.
- [x] Implement; full suite.
- [x] REVERT.md entry (bot hot path + auth) in the same commit as Tasks 1–3.

## Phase B — Frontend (frontend/)

### Task 4: Activity runtime + API client

**Files:**
- Create: `frontend/src/utils/discordActivity.js`
- Modify: `frontend/src/services/guildizerApi.js`
- Test: `frontend/src/utils/discordActivity.test.js`

**Interfaces:**
- `isDiscordActivity(): boolean`: computed once at module load. True when the hostname ends with `.discordsays.com`, or `?frame_id=` and `?instance_id=` are both present.
- `startActivity(): Promise<{guildId: string|null, channelId: string|null, user}>`: memoised. Lazy-imports the SDK, `ready()`, `authorize({client_id, response_type:"code", state:"", prompt:"none", scope:["identify","guilds"]})`, `POST /gapi/auth/activity/token`, `authenticate`, then `setGuildizerBearer(session)`.
- `openExternal(url: string)`: `sdk.commands.openExternalLink` in an Activity, otherwise `window.open(url, "_blank", "noopener")`.
- guildizerApi: in Activity mode, `baseURL = "/gapi"`, `withCredentials = false`, `Authorization: Bearer` when set, no `X-Telegizer-Token`. Exported `setGuildizerBearer(token)`.

- [x] Tests: detection for hostname / query / plain browser; the API client uses `/gapi` and the bearer in Activity mode.

### Task 5: Routes, layout, framing

**Files:**
- Create: `frontend/src/layouts/ActivityLayout.jsx`, `frontend/src/pages/guildizer/ActivityGate.jsx`
- Modify: `frontend/src/App.jsx` (the `GuildizerRoute` wrapper used by every `/guildizer/*` route; `/` → `/discord-activity` in an Activity; `/discord-activity` landing)
- Modify: `frontend/src/index.jsx` (no hydration in an Activity)
- Modify: `frontend/vercel.json` CSP `frame-ancestors` += `https://discord.com https://*.discord.com https://*.discordsays.com`
- Modify: external links in `pages/guildizer/**` → `openExternal`

- [x] `ActivityGate`: spinner → `startActivity()` → children; on error, a message plus a Retry button. `/discord-activity` navigates to `/guildizer/servers/<guildId>`, or to `/guildizer/servers` when there's no guild.
- [x] Server detail 403 in an Activity → "You need the Manage Server permission in this server to manage Guildizer."
- [x] Build passes; vitest passes; Playwright run at 375/768/1440 on `/discord-activity` with the SDK mocked.

## Phase C — Discord-side setup (owner, not code)

See the hand-off section of the session reply: Installation tab, Activities + URL mappings, app profile and policies, then `GUILDIZER_ACTIVITY_ENABLED=1` on Railway, then listings (top.gg), verification at 75 servers, privileged intents.

## Later (not in this plan)

- Member-facing Activity view (rank, leaderboard, campaigns) for non-admins, like Telegram's member Mini App.
- App Directory listing assets (screenshots, short/long description), once verified.
