# Community features build (December 2026)

Agreed with the owner on 2026-12-15. Each phase is built, checked, committed and pushed
before the next one starts. A full cross-check of every phase runs at the end.

Rules for every phase:
- Same layout system as today: collapsible cards, short text, details behind the "?" tip.
- Telegram and Discord share one React component where the feature exists on both.
- Every feature has a kill switch (env var) and a plan limit where it costs money or AI.
- Scheduled work runs in the loops that already exist (Telegram scheduler, Discord bot
  loop). No new services, no new cron.
- No gambling: no coin flips, slots, bets or robbing. No second currency.

## Phase 1: Quizzes (both)

AI & Integrations → Quizzes.

- Question bank. Admins write questions, or AI writes them from the group's knowledge:
  uploaded files, website/X/YouTube sources and auto replies marked as AI knowledge.
- Review: AI questions wait for approval unless the admin turns review off.
- Rounds: post now, schedule for later, or automatic every N hours. Members answer with
  buttons, one answer each. When the round closes the bot reveals the answer, names the
  first correct person and gives XP (first correct and every correct, set by the admin).
- Top players for the last 30 days.
- Kill switches: `QUIZZES_ENABLED` (everything), `QUIZ_AI_ENABLED` (AI writing only).
- Limits: AI batches per group per day (Telegram free plan needs an own AI key).
- Load: one indexed query a minute for due rounds and due automatic quizzes; AI is called
  at most a few times a day per group and only when the bank runs low.

## Phase 2: Rewards shop (both)

Engagement → Rewards. Members spend XP they earned; spending never lowers their level
(a separate "spent" total). Rewards: Discord role, Telegram admin title, whitelist spot,
giveaway entry, custom. Cost, stock, optional approval, redemption log and CSV export.

## Phase 3: Streaks and weekly highlights (both)

Daily activity streaks with milestone XP. A weekly highlights post: top members, quiz
winners, new members, busiest day.

## Phase 4: Tickets (Telegram)

Private support tickets through the bot's DM, with staff replies from the dashboard.

## Phase 5: Telegram starboard, message log, leave message, boost rewards

## Phase 6: Discord night mode and the Telegizer spam list on Discord

## Phase 7: Skill mini-games (both)

Unscramble the word, guess the number, using the quiz rounds and XP.
