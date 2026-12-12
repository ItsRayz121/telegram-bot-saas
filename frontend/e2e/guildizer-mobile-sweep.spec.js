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
  ['Engagement', 'Boosts'], ['Engagement', 'Events'],
  ['AI & Integrations', 'Knowledge Base'], ['AI & Integrations', 'Escalation'],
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
      await page.goto(`/guildizer/servers/101?tab=${encodeURIComponent(tab)}&sub=${encodeURIComponent(sub)}`);
      await expect(page.getByText('BitgetWallet Pakistan').first()).toBeVisible({ timeout: 20000 });
      await page.waitForTimeout(800);
      // Open every collapsed card so hidden content is measured too.
      for (let i = 0; i < 3; i += 1) {
        const closed = page.locator('.MuiAccordionSummary-root[aria-expanded="false"]');
        const n = await closed.count();
        if (!n) break;
        for (let j = 0; j < n; j += 1) await closed.nth(0).click({ force: true }).catch(() => {});
        await page.waitForTimeout(300);
      }
      const offenders = await page.evaluate(() => {
        const vw = document.documentElement.clientWidth;
        const out = [];
        for (const el of document.querySelectorAll('main *')) {
          if (el.closest('[role="tablist"], [data-hscroll]')) continue;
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
      expect(offenders, offenders.join('\n')).toEqual([]);
    });
  }
});
