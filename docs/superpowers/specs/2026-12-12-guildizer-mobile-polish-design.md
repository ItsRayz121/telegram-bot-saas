# Guildizer dashboard: mobile-first polish (design)

Date: 2026-12-12 · Scope: Telegizer frontend `frontend/src/pages/guildizer/**`,
`frontend/src/components/guildizer/**`, account settings page, plus four backend
additions in `discord-board/backend`.

## Intent

The Guildizer server dashboard (used mostly inside the Telegram mini app on a phone)
should read like a professionally designed product: little visible text, nothing cut
off, no sideways scrolling, related settings kept together, and problems flagged next
to the setting they affect instead of as page banners. Desktop must look at least as
good as today.

## Goals

1. **No horizontal scroll anywhere at 375px.** Every table (Top inviters, Members,
   Leaderboard, Audit log, Protection activity) gets a stacked phone layout that shows
   all key fields on screen; desktop keeps the table.
2. **Explanations behind icons.** Every descriptive paragraph under a card title or
   setting moves into the card's `help` "?" popover (existing `HelpTip`), or an "i"
   for facts. What stays visible is at most one short line. Applies to every card in
   the screenshots and the same pattern everywhere else in Guildizer.
3. **Warnings at the point of action.** New `IssueTip` (amber "!" icon next to the
   feature's "?"): tap → short title, details, "How to fix", and a "Noted" button.
   "Noted" hides it for that server until the underlying condition changes (e.g. a new
   role ends up above Guildizer). Replaces the header "Fix role order" chip and the big
   Roles-tab banner; the icon sits on the Roles card and on features the role order
   blocks.
4. **Slim header.** Server name + green "Bot online" dot only. Members/online/channels/
   roles counts move to Analytics → Overview.
5. **Keyboard never covers the field.** In the mini app, when an input is focused and
   the on-screen keyboard is up, the sticky top bar + server header + tab rows collapse
   and the focused field scrolls into view (visualViewport-based).
6. **Fix bugs found:** command auto-delete timer can't be changed on phone; "External
   sources are a Pro feature" shown on Enterprise; general cut-off text in command cards.

## Per-area changes

- **Moderation / AutoMod:** all card intros → help. Raid mode: thresholds in a 2-column
  grid. Smart moderation: Pro badge on the title line. Anti-nuke, Native AutoMod sync,
  Slow mode "whole server" note, Advanced → help/one line. Command management: one-line
  toggle label, "Who can run" as a 2×2 grid. Trusted bots: replace dialog with inline
  "+ Add" row containing a name search (server bots listed first, ID still accepted).
- **Moderation / Behavior:** Warning escalation "Counting" select spans the row up to the
  delete column; Staff approval text → help. Mod-log / Critical alerts: private-channel
  check becomes a compact status line with a lock icon + "i".
- **Members:** Verification text trimmed to one line + help. XP & Roles: level-up,
  voice, milestones intros → help; each milestone row reads as one framed block
  (Level · XP · Role · New role · delete); rank card style gets a live preview;
  XP penalties redesigned as a clear table-like list (action → mode → amount →
  "−N XP" preview), preview-XP input explained via help.
- **Roles:** "Campaign reward roles" stays in Roles; add a "Reward role" shortcut on
  each campaign that deep-links to it, and a link from Roles back to the campaign
  (your choice: keep in Roles, link both ways).
- **Engagement:** Invite links stats + top inviters fit on screen. Tickets: remove the
  duplicate "tickets are off" alert (status chip already says it), tidy the form into
  grouped sections, add a ticket panel + first-message preview. Starboard, Boosts,
  Events intros → help.
- **AI & Integrations:** AI provider card becomes a status chip (green = platform key
  active, red = none) + **own API key option** (paste key; stored encrypted; used for
  this server instead of the platform key; clear to revert). Knowledge base: supported
  formats as one short line. Personalities: name only, description in help. Escalation,
  learn-from-staff, frustration detection, image understanding → short labels + help.
- **Automation:** Scheduler, Polls, Auto-reply, Forwarding, Webhooks, Threads intros →
  help.
- **Analytics:** Members table phone layout (equal-size filter buttons); Audit log and
  Leaderboard phone cards; "By type" / "Most actioned" behind "i"; AI activity gets a
  **model picker** chip next to "Models"; Warnings text → help; Digest preview only
  behind a "Preview" button (as Telegizer does); Overview: **tap a "Leaves per day" bar
  → list of members who left that day**; Members by level as small cubes.
- **Settings:** Team access text → help, "New invite code" on one line; Channels note →
  help; Billing: Enterprise chip only, extra lines removed.
- **Account settings:** Profile, Data & privacy, Danger zone, Team members, Google
  Calendar become collapsible; Sign-in & connections shows Email / Telegram / Discord
  status chips (Discord "connected" or "not connected"); explanatory lines → help;
  Discord page: "Connect your Discord" becomes a compact, polished card.
- **Discord linked across apps:** once Discord is connected on a Telegizer account,
  the mini app (and every other signed-in place) shows it as connected and it stays
  connected. Root-cause why the mini app shows "Connect your Discord" despite
  `account_link.py` and fix it.

## Backend additions

1. Per-server own AI key: encrypted column on guild settings (existing `crypto.py`),
   `ai.py` uses it before the platform key; API to set/clear/test; never returned in
   plain text. Kill switch `GUILDIZER_BYOK_ENABLED`. REVERT.md entry.
2. Per-server AI model choice from an allow-list; `ai.py` honours it for that server.
3. Leaves by day: endpoint returning members who left on a given date from
   `member_presence` (name from member stats), last 30 days.
4. Discord link in mini app: fix found during root-cause (likely token/header path).

## Non-goals

- No change to bot behaviour other than AI key/model selection.
- No new plans/pricing logic.
- Not touching the separate `discord-board/frontend` app.

## Anti-goals

- Any horizontal scroller introduced or left at 375px.
- Hiding a setting's meaning so well that it's unclear what a toggle does (every
  toggle keeps a clear one-line label).
- Breaking saved settings (UI-only changes must not change payloads).

## Approach

One sensible way: reuse what exists (`HelpTip`, `GuildizerCollapsibleCard.help`,
`CommandManagementTable` phone cards) and add two shared pieces (`IssueTip`,
a responsive `ResponsiveTable` that renders cards below `md`). Alternatives
considered: a new design system (too large, risks regressions), CSS-only overflow
fixes (keeps sideways scroll, which you ruled out).

## Phases (each: build → tests → Playwright 375/768/1440 screenshots → commit & push)

1. Shared pieces + header + keyboard fix + timer bug.
2. Moderation.  3. Members.  4. Engagement.  5. AI & Automation (incl. own key, model).
6. Analytics & Settings (incl. leaves drill-down).  7. Account settings + Discord link.

## Left to the builder

Exact wording of help texts (short, plain, humanizer pass), icon choices (MUI
outlined), spacing per the existing theme.
