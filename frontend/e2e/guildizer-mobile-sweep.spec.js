// Guildizer mobile polish (Dec 12): on a phone no Guildizer page may scroll sideways.
// Visits every tab of server 101 with every card opened and fails if anything sticks out
// past the screen edge (tab strips, which scroll by design, are excluded). Saves a
// full-page screenshot of each tab for review.
//   node e2e/build.js && npx playwright test e2e/guildizer-mobile-sweep.spec.js --project=mobile
const { test, expect } = require('@playwright/test');
const path = require('path');
const { setup, json, ago } = require('./discord-stubs');

const OUT = path.join(__dirname, '__parity__', 'sweep');

const TABS = [
  ['Moderation', 'AutoMod'], ['Moderation', 'Behavior'], ['Moderation', 'Reports'],
  ['Members', 'Verification'], ['Members', 'Welcome'], ['Members', 'XP & Roles'], ['Members', 'Self-roles'], ['Members', 'Roles'],
  ['Engagement', 'Invite Links'], ['Engagement', 'Campaigns'], ['Engagement', 'Tickets'], ['Engagement', 'Starboard'],
  ['Engagement', 'Boosts'], ['Engagement', 'Events'], ['Engagement', 'Giveaways'], ['Engagement', 'Suggestions'],
  ['Engagement', 'Birthdays'], ['Engagement', 'Rewards'], ['Engagement', 'Counters'],
  ['AI & Integrations', 'Knowledge Base'], ['AI & Integrations', 'Quizzes'], ['AI & Integrations', 'Escalation'],
  ['Automation', 'Scheduler'], ['Automation', 'Auto Reply'], ['Automation', 'Polls'], ['Automation', 'Forwarding'],
  ['Automation', 'Workflows'], ['Automation', 'Webhooks'], ['Automation', 'Threads'],
  ['Analytics', 'Members'], ['Analytics', 'Leaderboard'], ['Analytics', 'Audit Log'], ['Analytics', 'Warnings'],
  ['Analytics', 'Digest'], ['Analytics', 'AI Activity'], ['Analytics', 'Overview'],
  ['Settings', 'Overview'], ['Settings', 'Commands'], ['Settings', 'Team'], ['Settings', 'Billing'],
];

async function extraStubs(page) {
  const long = 'a_really_long_member_name_from_discord_2026';
  await page.route('**/api/guilds/101/members*', (r) => json(r, { total: 2, total_matching: 2, members: [
    { user_id: '1048628468755218572', username: 'nabiladarya', xp: 640, level: 7, warnings: 0, verified: false, wallet_address: null },
    { user_id: '1113473619297841203', username: long, xp: 162, level: 2, warnings: 1, verified: true, wallet_address: '0x1234567890abcdef1234567890abcdef12345678' },
  ] }));
  await page.route('**/api/guilds/101/leaderboard*', (r) => json(r, { leaderboard: [
    { user_id: '1', username: 'nabiladarya', xp: 640, level: 7 }, { user_id: '2', username: long, xp: 162, level: 2 },
    { user_id: '3', username: 'satoshithe2nd_', xp: 59, level: 1 },
  ] }));
  const days = Array.from({ length: 14 }, (_, i) => ({ day: new Date(Date.now() - (13 - i) * 864e5).toISOString().slice(0, 10), messages: i * 3, joins: i % 4, leaves: i % 3, mod_actions: i % 5 }));
  await page.route('**/api/guilds/101/analytics?*', (r) => json(r, {
    totals: { messages: 120, joins: 20, leaves: 9, actives_today: 4 }, series: days,
    level_distribution: [{ label: '1-4', members: 113 }, { label: '5-9', members: 1 }, { label: '10-19', members: 0 }],
  }));
  await page.route('**/api/guilds/101/ai-settings', (r) => json(r, { has_own_key: false, model: 'gpt-4o-mini', models: ['gpt-4o-mini', 'gpt-4o'], byok_enabled: true, platform_configured: true }));
  await page.route('**/api/guilds/101/ai-status', (r) => json(r, { provider: 'openai', provider_connected: true, smart_moderation: false, human_like: true, kb_configured: true, counts: { today: 0, week: 0, month: 0, total: 0 }, links: {} }));
  await page.route('**/api/guilds/101/insights/audit*', (r) => json(r, { total: 243, ai_events: 0, rule_events: 243, by_category: [{ category: 'slow_mode', count: 83 }], most_actioned_members: [{ username: long, count: 20 }], series: [], note: 'Counts cover every tracked member.' }));
  await page.route('**/api/guilds/101/insights/ai*', (r) => json(r, { requests: 2, tokens_in: 165, tokens_out: 148, moderation_decisions: 0, moderation_removals: 0, moderation_no_action: 0, by_model: [{ model: 'gpt-4o-mini', requests: 2 }], series: [] }));
  await page.route('**/api/guilds/101/insights/warnings*', (r) => json(r, { total: 0, members_warned: 0, recent: 0, repeat_offenders: 0, from_automod: 0, from_moderators: 0, top_warned: [], series: [] }));
  await page.route('**/api/guilds/101/warnings*', (r) => json(r, { warnings: [{ id: 1, user_id: '7', username: long, reason: 'spam link', created_at: ago(30) }] }));
  await page.route('**/api/guilds/101/settings', (r) => json(r, { welcome_enabled: true, welcome_channel_id: '1', welcome_message: 'Welcome {user}!', leave_enabled: false, leave_channel_id: null, leave_message: '', autorole_enabled: false, autorole_ids: [], welcome2: {} }));
  await page.route('**/api/guilds/101/knowledge', (r) => json(r, { documents: [{ id: 1, title: 'Bitget_Wallet_Agency_Brief_v9_final_version.pdf', kind: 'pdf', chunks: 9, enabled: true, created_at: ago(9000) }] }));
  await page.route('**/api/guilds/101/knowledge/sources', (r) => json(r, { sources: [], pro: true, enabled: true, max_sources: 10 }));
  await page.route('**/api/guilds/101/team', (r) => json(r, { enabled: true, direct_enabled: true, your_role: 'owner', members: [], invites: [], invitations: [], direct_invites: [] }));
  await page.route('**/api/guilds/101/billing', (r) => json(r, { configured: false, is_pro: true, plan: 'enterprise', via_account: true, pricing: { pro: { name: 'Pro', price_usd: 9, period_days: 30, features: ['Smart moderation', 'More campaigns'] } } }));
  await page.route('**/api/guilds/101/billing/history', (r) => json(r, { history: [] }));
  await page.route('**/api/guilds/101/giveaways', (r) => json(r, { giveaways: [{ id: 1, status: 'active', prize: 'Nitro', winner_count: 1, entries: 12, ends_at: ago(-600), channel_id: '1', role_id: '' }], limit: 3 }));
  await page.route('**/api/guilds/101/suggestions', (r) => json(r, { settings: { enabled: true, channel_id: '1' }, suggestions: [] }));
  await page.route('**/api/guilds/101/birthdays', (r) => json(r, { settings: { enabled: true, channel_id: '1', role_id: '', hour: 9, message: '' }, timezone: 'UTC', default_message: 'Happy birthday {names}!', upcoming: [], total: 0 }));
  await page.route('**/api/guilds/101/streaks', (r) => json(r, {
    settings: { enabled: true, announce: true, timezone: 'Asia/Karachi', milestones: [{ days: 3, xp: 10 }, { days: 365, xp: 1000 }] },
    kill_switch: false, timezone: 'Asia/Karachi', active: 1, top: [{ id: '7', name: long, days: 365 }], best: [{ id: '7', name: long, days: 365 }] }));
  await page.route('**/api/guilds/101/rewards', (r) => json(r, {
    rewards: [{ id: 1, name: long, details: long, kind: 'role', cost: 1250000, stock: 0, per_member: 1000, needs_approval: true, role_id: '1', role_days: 365, giveaway_id: null, active: true }],
    redemptions: [{ id: 1, reward_id: 1, reward: long, user_id: '7', name: long, cost: 1250000, wallet: '0x' + 'a'.repeat(60), status: 'pending', created_at: ago(30) }],
    pending: 1, shop: { posted: true, channel_id: '1', posted_at: ago(60) }, giveaways: [{ id: 1, name: 'Nitro' }],
    kinds: ['custom', 'role', 'whitelist', 'giveaway'], limit: 50, kill_switch: false }));
  await page.route('**/api/guilds/101/spam-list', (r) => json(r, {
    settings: { enabled: true, auto_ban: false }, taking_part: true, is_owner: true, kill_switch: false, min_owners: 3, window_days: 30,
    flagged: [{ id: 1, user_id: '670000000000000001', name: long, status: 'suspected', owner_count: 4, last_signal_at: ago(60), your_mark: 'admin' }] }));
  await page.route('**/api/guilds/101/games', (r) => json(r, {
    games: [{ id: 2, kind: 'number', answer: null, status: 'live', ends_at: ago(-300), winner_name: '', created_at: ago(1) },
      { id: 1, kind: 'unscramble', answer: 'lighthouse', status: 'won', winner_name: long, created_at: ago(60) }],
    kinds: ['unscramble', 'number'], open_minutes: [2, 5, 10, 15, 30, 60], settings: { words: ['moon'], only_mine: false }, builtin_words: 68, kill_switch: false }));
  await page.route('**/api/guilds/101/night-mode', (r) => json(r, {
    settings: { enabled: true, start: '23:30', end: '07:00', days: [0, 1, 2, 3, 4], timezone: 'America/Argentina/Buenos_Aires', channel_ids: ['1'],
      close_message: long, open_message: '', notify: true },
    kill_switch: false, closed: true, state: 'closed', default_close: 'closed', default_open: 'open' }));
  await page.route('**/api/guilds/101/counters', (r) => json(r, { counters: [], limit: 3 }));
  const longQ = 'Which wallet feature lets a member swap tokens across chains without leaving the app, according to the agency brief?';
  await page.route('**/api/guilds/101/quizzes', (r) => json(r, {
    config: { auto: true, every_hours: 24, open_minutes: 10, xp_first: 20, xp_correct: 5, channel_id: '1', ai_fill: true, review: true,
      use_files: true, use_sources: true, use_replies: true, next_at: ago(-300), last_error: null },
    questions: [
      { id: 1, question: longQ, options: ['Cross-chain swap through the built-in bridge aggregator', 'Manual withdrawal', 'A centralised exchange', 'Paper wallet'], correct: 0, explanation: 'Page 3.', origin: 'ai', source: 'Knowledge: Bitget_Wallet_Agency_Brief_v9_final_version.pdf', status: 'pending', times_asked: 0 },
      { id: 2, question: 'Sky colour?', options: ['Blue', 'Green'], correct: 0, explanation: '', origin: 'manual', source: '', status: 'ready', times_asked: 3 },
    ],
    rounds: [
      { id: 5, question: longQ, options: ['a', 'b'], correct: 0, status: 'live', automatic: true, answer_count: 12, correct_count: 7, ends_at: ago(-5), post_at: ago(5), channel_id: '1', first: null },
      { id: 4, question: 'Sky colour?', options: ['Blue', 'Green'], correct: 0, status: 'ended', automatic: false, answer_count: 30, correct_count: 21, ends_at: ago(600), post_at: ago(610), channel_id: '1', first: { id: '9', name: long } },
    ],
    leaders: [{ id: '9', name: long, correct: 14 }, { id: '8', name: 'nabiladarya', correct: 3 }],
    material: { file: 1, source: 0, reply: 2 }, ai: { available: true, reason: null, left: 19 },
    limits: { bank: 500, queued: 20, ai_batches: 20, plan: 'pro' }, kill_switch: false,
  }));
  const crow = (command, access, extra = {}) => ({ command, module: 'Moderation', access, delete_command: false, delete_reply: true, seconds: 30, enabled: true, configured: false, ...extra });
  await page.route('**/api/guilds/101/command-table', (r) => json(r, {
    commands: [crow('/warn', 'admins'), crow('/ban', 'everyone'), crow('/kick', 'admins'), crow('/rank', 'everyone'), crow('/leaderboard', 'admins'), crow('/ask', 'everyone')],
    limits: { min_seconds: 1, max_seconds: 86400, can_delete_command: false, note: 'Discord does not let a bot delete a member\'s slash command, only the bot\'s reply.' },
    xp_command_channel_ids: [], delete_failures_24h: 0 }));
  const ev = (i, category, action, username, detail) => ({ id: i, category, action, username, user_id: String(i), detail, created_at: ago(i * 10) });
  await page.route('**/api/guilds/101/protection/events*', (r) => json(r, { total: 3, events: [
    ev(1, 'slow_mode', 'deleted', 'honyg143', 'Slow mode: 60s between messages (~43s left)'),
    ev(2, 'referral', 'join', 'hassbuilds.', 'invited by nabiladarya via UU2ydBHcAp'),
    ev(3, 'role_policy', 'discord_change', long, 'Added Unverified (changed in Discord)'),
  ] }));
}

test.describe('Guildizer on a phone', () => {
  test.beforeEach(async ({ page }, info) => {
    test.skip(info.project.name !== 'mobile', 'phone-only sweep');
    await setup(page);
    await extraStubs(page);
  });

  for (const [tab, sub] of TABS) {
    test(`${tab} › ${sub} never scrolls sideways`, async ({ page }) => {
      const errors = [];
      page.on('pageerror', (e) => errors.push(String(e.message || e).slice(0, 200)));
      page.on('console', (m) => { if (m.type() === 'error' && /TypeError|ReferenceError|is not|Cannot read/.test(m.text())) errors.push(m.text().slice(0, 300)); });
      test.info().annotations.push({ type: 'errors', description: 'see console' });
      page.on('close', () => { if (errors.length) console.log(`PAGEERROR ${tab} › ${sub}: ${errors.join(' | ')}`); });
      if (process.env.PW_CARDS) {
        await page.addInitScript(() => localStorage.setItem('telegizer_cookie_consent', 'declined'));
      }
      await page.goto(`/guildizer/servers/101?tab=${encodeURIComponent(tab)}&sub=${encodeURIComponent(sub)}`);
      await expect(page.getByText('BitgetWallet Pakistan').first().or(page.getByText('Something went wrong'))).toBeVisible({ timeout: 20000 });
      await page.waitForTimeout(500);
      const crashed = await page.getByText('Something went wrong').count();
      expect(crashed, `page crashed: ${errors.join(' | ')}`).toBe(0);
      await page.waitForTimeout(800);
      // Open every collapsed card so hidden content is measured too. One at a time, waiting for
      // it to open: clicking "the first closed card" again before React re-renders closes it again.
      for (let i = 0; i < 40; i += 1) {
        const opened = await page.evaluate(() => {
          const el = document.querySelector('main .MuiAccordionSummary-root[aria-expanded="false"], main .MuiAccordionSummary-root button[aria-expanded="false"]:not([aria-haspopup])');
          if (!el) return null;
          el.click();
          return true;
        });
        if (!opened) break;
        await page.waitForTimeout(120);
      }
      await page.waitForTimeout(300);
      const offenders = await page.evaluate(() => {
        const vw = document.documentElement.clientWidth;
        const out = [];
        for (const el of document.querySelectorAll('main *')) {
          if (el.closest('[role="tablist"], [data-hscroll], .MuiTabs-root')) continue;
          const r = el.getBoundingClientRect();
          if (!r.width || !r.height) continue;
          if (r.right > vw + 1) {
            const s = getComputedStyle(el);
            if (s.position === 'fixed') continue;
            out.push(`${el.tagName.toLowerCase()}.${String(el.className).split(' ').slice(0, 2).join('.')} "${(el.textContent || '').trim().slice(0, 40)}" right=${Math.round(r.right)}`);
          }
        }
        return out.slice(0, 8);
      });
      await page.screenshot({ path: path.join(OUT, `${tab}-${sub}.png`.replace(/[^a-z0-9.-]+/gi, '_')), fullPage: true });
      // PW_CARDS=1 also saves the whole tab, one screen at a time (the page scrolls inside
      // <main>, so the full-page shot above only shows the first screen).
      if (process.env.PW_CARDS) {
        const main = page.locator('main').first();
        const [h, total] = await main.evaluate((m) => [m.clientHeight, m.scrollHeight]);
        for (let k = 0, y = 0; y < total && k < 30; k += 1, y += h - 80) {
          await main.evaluate((m, top) => { m.scrollTop = top; }, y);
          await page.waitForTimeout(150);
          await page.screenshot({ path: path.join(OUT, 'cards', `${tab}-${sub}-${String(k).padStart(2, '0')}.png`.replace(/[^a-z0-9.-]+/gi, '_')) });
        }
      }
      expect(offenders, offenders.join('\n')).toEqual([]);
    });
  }

  test('Knowledge base: Add offers a link or a text entry, one form at a time', async ({ page }) => {
    await page.goto('/guildizer/servers/101?tab=AI%20%26%20Integrations&sub=Knowledge%20Base');
    const card = page.locator('main .MuiAccordionSummary-root').filter({ hasText: 'Knowledge base' }).first();
    await expect(card).toBeVisible({ timeout: 20000 });
    if (!(await page.getByRole('button', { name: 'Upload file' }).isVisible())) await card.click();
    await expect(page.getByRole('button', { name: 'Upload file' })).toBeVisible();
    await expect(page.getByLabel('Website, X or YouTube link')).toHaveCount(0);
    await expect(page.getByLabel('Title')).toHaveCount(0);
    await page.getByRole('button', { name: 'Add', exact: true }).click();
    await page.getByRole('menuitem', { name: 'Text entry' }).click();
    await expect(page.getByLabel('Title')).toBeVisible();
    await page.getByRole('button', { name: 'Add', exact: true }).click();
    await page.getByRole('menuitem', { name: 'Website, X or YouTube link' }).click();
    await expect(page.getByLabel('Website, X or YouTube link')).toBeVisible();
    await expect(page.getByLabel('Title')).toHaveCount(0);
    await page.getByRole('button', { name: 'Cancel' }).click();
    await expect(page.getByLabel('Website, X or YouTube link')).toHaveCount(0);
    await page.screenshot({ path: path.join(OUT, 'kb-add-menu.png') });
  });
});
