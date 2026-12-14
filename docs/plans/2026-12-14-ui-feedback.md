# UI feedback pass — 2026-12-14

Source: owner review of the mini app on iPhone (57 screenshots). Decisions taken:
- Bottom bar: **Home | Communities | Bots | Echo | Account** (Communities = Telegram groups +
  Discord servers; Bots = Telegram + Discord bots, official and custom).
- Command management: **every command selectable** (Everyone / Admins only), including
  /ban and /kick. A warning shows when a destructive command is opened to everyone; the bot's
  existing role-hierarchy check still blocks a member from acting on anyone at or above them.

House rule applied everywhere: explanation text goes behind a "?" (HelpTip) next to the title,
not as a paragraph or helper line. Long lists of rows show one line each; tap a row for detail.

## Phase 1 — Moderation › AutoMod (Guildizer)
- AutoMod card shows its On/Off chip.
- Caps / action / blocked-words helper lines → HelpTips; preset packs → one "Add a preset pack" dropdown.
- Message rate limits: slowmode paragraph → HelpTip; empty state one short line.
- Command management: every row gets an inline "Who can run" select (half width) instead of
  "Who: Everyone"; the separate 4-command grid goes away; Discord delete note → HelpTip.
  Backend: `command_permissions.per_command` accepts every command; bot gate honours it.
- Protection activity: one line per event; tap to expand the detail line.

## Phase 2 — Moderation › Behavior / Reports, Members › Welcome / Self-roles
- Ban appeals, self-roles notes → HelpTips. Mod-action log vs message log stay separate (different
  content) — explained in their HelpTips.
- Welcome: `#channel-name` in a welcome/rules text becomes a real clickable channel mention when
  the channel exists (bot converts to `<#id>`; preview renders it as a link).

## Phase 3 — Members › XP & Roles / Roles
- Level → role milestones: Level and XP as two equal editable fields (edit either; they stay in sync).
- Leveling command management uses the same inline Who selector.
- Roles: tap a role → details expand inline below the grid (no dialog). Hierarchy warning becomes a
  compact chip with a HelpTip. "Not assigned by Guildizer" filter gets a proper bordered toggle.
- Staff approval for level ranks: text → HelpTip.
- Award history: tap a row to see what changed.

## Phase 4 — Engagement
- Giveaways / Suggestions / Birthdays / Counters: description → HelpTip, cards collapsible.
- Tickets: preview footnote and empty text shortened; Boosts: placeholders as tap-to-copy chips,
  role note → HelpTip. Invite joins: tighter row (inviter · code · date on fewer lines).

## Phase 5 — AI & Integrations
- Model select: "?" no longer overlaps the arrow.
- API key field appears only after "Use my key".
- Custom instructions is a sixth personality option; its box opens only when chosen.

## Phase 6 — Analytics & Settings
- Leaves chart: tapping a bar shows who left below the chart, not in a popup.
- Members list: name + ID on one line, XP / level / verified chips beside; wallet and notes behind
  "Add wallet" / "Add note"; avatars where Discord gives one. Leaderboard: avatars, bordered Export.
- Digest: texts → HelpTips, Preview inside the card. Commands / Backups notes → HelpTips.

## Phase 7 — App shell and account pages
- Bottom bar as decided above; Bots page lists Telegram and Discord bots.
- Manage servers: drop the two redundant banners. My Groups: tidy toolbar (refresh/help right,
  equal-width Join with code / Link group).
- Echo: intro → HelpTip; Add to group and Manage assistant equal width.
- Account: Telegram section without the duplicate "connected" box and Disconnect button;
  "Added another way" line removed; "Add Discord account" next to Discord. Team members note → HelpTip.
- Admin › Proof metrics: explanatory texts → HelpTips.

## Phase 8 — Live chat support
- Diagnose why support chat does not work; fix.

Each phase: build + tests, review the diff, commit, push to main, then the next phase.
