# Layout, reports, raids and sharing (2026-12-26)

"GitHub" in the request is voice typing for Guildizer. Every item applies to Telegizer (official and
custom bots) and Guildizer (official and custom bots) wherever the same screen exists.

## Decisions
- **Plan of a Discord server:** the best of its Discord owner's plan and the plan of the person whose custom bot runs it. A manager's own plan does not count.
- **Report verdicts:** good report = reporter +20 XP, reported person -50 XP. False report = no XP. Amounts are per group. Nothing moves until an admin taps.
- **Raid verdict "False alarm":** ends the lockdown, makes the trigger one step less sensitive, capped, with Undo.
- **Bot sharing:** one place in account Settings (Team members), plus the shortcut on both Communities pages. No third copy inside each bot.
- **Explanations:** behind the "?" that sits after the label. At most one short line stays visible.

## Phase 1: billing
- [x] Custom bot owner's plan covers the server (API, bot, admin lists), kill switch, REVERT entry
- [x] Billing tab: right plan name, no upgrade or "not configured" text when covered

## Phase 2: small layout fixes
- [x] "?" after the label everywhere (Settings, others found by search)
- [x] Card header badges stay on the title line (Extended rules, Smart moderation)
- [x] Extended rules: each rule on one line
- [x] Role order warning only inside "Level -> role milestones"
- [x] Spam list, flagged members, social alerts, invite topic, invite rewards, report admins, protection activity: text behind "?"
- [ ] Reported messages card collapses (could not reproduce; the long list goes in Phase 5)
- [x] Audit log collapses
- [x] Analytics: members/channels/roles first, then the period buttons
- [x] AI activity: even gaps, model link removed (setting exists under AI)
- [x] Question bank: counts on one tidy line
- [x] Referrals: text and "How it works" behind "?"
- [x] Message previews and rank card preview show the real logo or bot picture

## Phase 3: campaigns (shared workspace)
- [x] Entry card: text behind "?", equal buttons
- [x] Header: back, title, Tools, New campaign on one line; plan chip with "?" and refresh
- [x] Overview: three stats in a row; attention, chart, active collapsible, text behind "?"
- [x] List: aligned filters, count box, compact table card with dates and numbers
- [x] Queue: aligned filters, small stat boxes
- [x] Detail: compact header, dates table, actions on one line; 4 stats; collapsible panels; rewards and details tables; description two lines with "more", markdown rendered
- [x] Submissions and results: no sideways scroll on phones; Pick winners on the count line

## Phase 4: roles and bots
- [x] Role details compact; View members opens a table in place and closes again
- [x] Filter pills aligned
- [x] My bots (Telegram): header on one line; cards compact
- [x] My bots (Discord): same layout as Telegram, card in two lines
- [x] Dashboard bot cards compact (both); Redeem code no longer alone on a row

## Phase 5: reports and raids
- [x] Save the reported message and the person's last messages with the report (memory only until a report), 30 days
- [x] Latest 6, "See more" page, details with good / false verdict and XP, once per report
- [x] Raid events keep the reason and samples; details view; correct / false alarm with Undo

## Phase 6: pictures and clickable channels
- [x] Telegram member, bot and group pictures, cached, tokens never exposed
- [x] Channel names with emoji prefixes resolve to real mentions; previews show them as mentions

## Phase 7: sharing
- [x] Discord "Share a whole bot" (official and custom), working grants, codes, revoke
- [x] Same sharing in account Settings

## Phase 8: full cross-check

- [x] Telegram suite, Discord suite, unit tests, and browser tests on phone and desktop
- [x] Tablet width (768px) on Settings, both Communities pages and a server's pages
- [x] A shared manager cannot move a server to a bot of their own
