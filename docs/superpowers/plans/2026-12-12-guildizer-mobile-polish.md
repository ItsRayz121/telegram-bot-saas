# Guildizer Mobile Polish Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the Guildizer server dashboard (Telegram mini app + website) clean on a phone: text behind icons, no sideways scroll, warnings at the point of action, plus own-AI-key, model picker, leaves drill-down and a working Discord link in the mini app.

**Architecture:** Reuse `HelpTip` + `GuildizerCollapsibleCard.help`; add `IssueTip` and `ResponsiveTable` shared components; move paragraphs into `help`; phone (`< md`) card layouts for tables. Backend changes in `discord-board/backend` behind kill switches.

**Tech Stack:** React 18 + MUI v5 + Vite/Vitest (frontend), Flask + SQLAlchemy + discord.py + pytest (discord-board backend).

**Spec:** `docs/superpowers/specs/2026-12-12-guildizer-mobile-polish-design.md`

## Global Constraints

- No horizontal scroll at 375px on any Guildizer page.
- Every toggle keeps a one-line visible label; long text goes into `help`/`HelpTip`.
- UI-only changes must not change request payloads.
- Backend features ship with kill switches and a REVERT.md entry when they touch AI keys.
- Each phase: `npm test`, `npm run build`, backend `pytest` (for backend phases), Playwright screenshots at 375/768/1440, then commit + push to `main` (wait ≥ 3 min between pushes: Railway double-deploy).

## Review Focus

1. Long server/member names (40+ chars, emoji) in phone cards: must ellipsize, not widen the page. Test in `ResponsiveTable.test.jsx`.
2. `IssueTip` "Noted" when the condition changes later (new role above bot): must reappear. Test in `IssueTip.test.jsx` (signature changes → shown).
3. Own AI key: key must never come back in an API response; bad key must fall back to platform key, not break AI. pytest `test_guild_ai_key.py`.
4. Model picker with a model not on the allow-list (stale saved value): server falls back to default. pytest.
5. Keyboard open in mini app with a field near the bottom: field visible. Manual check + unit test on `useKeyboardOpen`.

---

### Task 1: Shared `IssueTip` (warning icon with Noted)

**Files:** Create `frontend/src/components/IssueTip.jsx`, `frontend/src/components/IssueTip.test.jsx`.

**Interfaces — Produces:** `<IssueTip id signature title details fix onFix? />` where `id` = storage key (e.g. `gz:roleorder:<guildId>`), `signature` = string describing current condition; Noted stores `signature` in localStorage; hidden while stored === current.

- [ ] Test: renders "!" button; click shows title/details/"How to fix"; "Noted" hides it; re-render with different `signature` shows it again.
- [ ] Implement with MUI `IconButton` (`WarningAmberRounded`, warning color) + `Popover` like `HelpTip`.
- [ ] `npx vitest run src/components/IssueTip.test.jsx` → PASS.

### Task 2: Shared `ResponsiveTable`

**Files:** Create `frontend/src/components/ResponsiveTable.jsx` + test.

**Interfaces — Produces:** `<ResponsiveTable columns rows rowKey renderCard? />`; `columns: [{ key, label, render?(row), align?, primary?, secondary? }]`. `>= md`: MUI table. `< md`: stacked cards; `primary` column as title (ellipsized), others as `label: value` pairs in a 2-column grid; `renderCard` overrides.
- [ ] Test (mock `useMediaQuery` true): a 60-char name renders with `noWrap`; no element with `overflowX: auto`.
- [ ] Implement; PASS.

### Task 3: Header slim + issue icon + keyboard fix + timer bug

**Files:** Modify `pages/guildizer/GuildizerServerDetail.jsx` (header ~L360-415), `pages/guildizer/BotAccessBanner.jsx`, `pages/guildizer/tabs/AnalyticsTab.jsx` (add server stats card), `components/CommandManagementTable.jsx` (`TimeSelect`), create `hooks/useKeyboardOpen.js`.
- [ ] Header: name + `BotStatusDot` beside it; remove counts line and "Fix role order" chip.
- [ ] Analytics Overview: StatCards for members, online, channels, roles (data passed from detail page).
- [ ] `BotAccessBanner` → compact row: `IssueTip` (signature = sorted ids of roles above) + "Check again"; full text in popover.
- [ ] `useKeyboardOpen()` → boolean via `window.visualViewport` height < 0.75 × innerHeight; when true, the sticky top block in detail page and the app TopNav get `display:none`; on `focusin` call `el.scrollIntoView({block:'center'})`.
- [ ] Reproduce timer bug in Playwright at 375px (native select inside card); fix (likely `disabled` when Discord cannot delete command and reply flag off, or Select menu clipped) so value changes and saves.
- [ ] Tests, build, screenshots, commit `feat(guildizer): slim header, issue icon, keyboard-safe inputs`, push.

### Task 4: Moderation (AutoMod, Behavior, Reports, Trusted bots)

**Files:** `pages/guildizer/tabs/ProtectionTab.jsx`, `NativeSlowmode.jsx`, `TrustedBots.jsx`, `PrivateLogChannel.jsx`, `LogChannelCheck.jsx`, `StaffReport.jsx`.
- [ ] Every card intro paragraph → `help` prop (Raid, Anti-nuke, Smart mod, Native AutoMod sync, Social replies, Slow mode note, Advanced, Mod-log, Critical alerts, Warning escalation, Staff approval, Reports).
- [ ] Raid thresholds and anti-nuke counts in a 2-column grid; Smart moderation Pro badge in title line.
- [ ] Command management: toggle label one line, "Who can run" 2×2 grid.
- [ ] Trusted bots: dialog → inline "+ Add" row with Autocomplete over server bots, raw ID accepted.
- [ ] LogChannelCheck OK state → one line with lock icon + "i".
- [ ] Warning escalation "Counting" select spans to delete column.
- [ ] Tests/build/screens; commit + push.

### Task 5: Members (Verification, XP & Roles, Voice, Roles)

**Files:** `LevelingTab.jsx`, `RoleHub.jsx`, `RoleDirectory.jsx`, `RoleApplications.jsx`, `CampaignRoleRewards.jsx`, `CampaignsTab.jsx` (reward-role shortcut), verification card in `MembersTab`/settings.
- [ ] Intros → help; verification "when to verify" text → help.
- [ ] Milestone row: bordered block, grid `Level | XP chip | Role | New role | delete` (phone: 2 rows inside one frame).
- [ ] Rank card: live preview (gradient + accent bar + sample name/level).
- [ ] XP penalties: rows `Action · Mode · Amount · −N XP`, preview XP explained in help.
- [ ] Campaign reward roles: link from each row to the campaign (`?tab=Engagement&sub=Campaigns&campaign=<id>`); campaign row gets "Reward role" link to `?tab=Members&sub=Roles&focus=campaign-roles`.
- [ ] Commit + push.

### Task 6: Engagement (Invite links, Tickets, Starboard, Boosts, Events)

**Files:** `EngagementSubtabs.jsx`, `components/guildizer/ReferralDashboard.jsx`.
- [ ] Top inviters + stat cards fit at 375px (no overflow); XP-per-referral row wraps.
- [ ] Tickets: remove duplicate off-alert; group fields (Panel / Routing / Behaviour); add `TicketPreview` (panel embed + button + first message).
- [ ] Intros → help. Commit + push.

### Task 7: AI & Automation + own key + model

**Files:** backend `discord-board/backend/models.py` (guild settings: `ai_key_encrypted`, `ai_model`), `ai.py` (per-guild key/model resolution), new `ai_settings_api.py` (GET status / PUT key / DELETE key / PUT model), register in `app.py`, migration per repo pattern, `tests/test_guild_ai_key.py`; frontend `AiSubtabs.jsx`, `KnowledgeTab.jsx`, `components/guildizer/GuildizerKnowledgeSources.jsx`, `AutomationSubtabs.jsx`, `AutomationTab.jsx`, `ContentTab.jsx`, `services/guildizerApi.js`.
- [ ] pytest: key stored encrypted, GET never returns it (only `has_own_key`, last 4); `ai` uses own key when set; failing own key → platform; model not in `ALLOWED_MODELS` → default; kill switch `GUILDIZER_BYOK_ENABLED=0` ignores own key.
- [ ] Implement; PASS.
- [ ] Platform AI card → green/red chip + "Use my own key" field.
- [ ] Fix Pro gate on external sources to accept Enterprise.
- [ ] Personalities: names only, descriptions in help. All intros → help.
- [ ] REVERT.md entry. Commit + push.

### Task 8: Analytics & Settings + leaves drill-down

**Files:** `AnalyticsSubtabs.jsx`, `AnalyticsTab.jsx`, `MembersTab.jsx`, `TeamTab.jsx`, `BillingTab.jsx`, `SettingsTab.jsx`; backend `member_presence.py` / `stats_api` endpoint `GET /guilds/<id>/analytics/left?date=YYYY-MM-DD` + test.
- [ ] Members, Audit log, Leaderboard, Protection activity → `ResponsiveTable`.
- [ ] "By type"/"Most actioned"/"Members by level" behind "i"; level buckets as cubes.
- [ ] AI activity model chip opens picker (Task 7 API).
- [ ] Digest preview behind "Preview" button.
- [ ] Leaves bar click → drawer with names (pytest for endpoint: only that guild, only that day, max 200).
- [ ] Team/Billing/Channels text trims. Commit + push.

### Task 9: Account settings + Discord link in mini app

**Files:** account settings page (`pages/AccountSettings*`), `pages/guildizer/DiscordConnection.jsx`, `DiscordAccount.jsx`, `GuildizerBots.jsx`; backend `account_link.py` if root cause there.
- [ ] Root-cause why the mini app shows "Connect your Discord" for a linked account (header/token path); fix + test.
- [ ] Collapsible sections; Discord chip in Sign-in; text → help; compact Connect card.
- [ ] Final full-page screenshot sweep at 375/768/1440; commit + push.
