// Scheduled messages and polls that a switched-off custom bot could not send show "Not sent"
// and messages stay editable. APIs are stubbed.
//   node e2e/build.js && npx playwright test e2e/scheduled-not-sent.spec.js
const { test, expect } = require('@playwright/test');
const path = require('path');

const json = (route, body) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
const msg = (o) => ({ message_text: 'hi', send_at: '2026-12-10T09:00:00Z', timezone: 'UTC', repeat_interval: null, is_sent: false, not_sent: false, ...o });

async function setup(page) {
  await page.addInitScript(() => {
    localStorage.setItem('token', 'e2e');
    localStorage.setItem('user', JSON.stringify({ id: 1, email: 'e2e@example.com', email_verified: true, role: 'user' }));
  });
  await page.route(/^https?:\/\/(?!127\.0\.0\.1|localhost)/, (r) => r.abort());
  await page.route('**/api/**', (r) => json(r, {}));
  await page.route('**/api/auth/me', (r) => json(r, { user: { id: 1, email: 'e2e@example.com', email_verified: true, role: 'user', subscription_tier: 'pro' } }));
  await page.route('**/api/bots/1', (r) => json(r, { bot: { id: 1, bot_username: 'b', is_active: false, groups: [] } }));
  await page.route('**/api/bots/1/groups/2/settings', (r) => json(r, { settings: {}, group: { id: 2, group_name: 'G', telegram_group_id: '-1001' } }));
  await page.route('**/scheduled-messages', (r) => json(r, [
    msg({ id: 1, title: 'A long weekly reminder about the group rules for everyone', not_sent: true }),
    msg({ id: 2, title: 'Daily tip', repeat_interval: 1440, not_sent: true }),
    msg({ id: 3, title: 'Welcome', is_sent: true }),
  ]));
  await page.route('**/polls', (r) => json(r, { polls: [
    { id: 1, question: 'Best day?', options: ['a', 'b'], scheduled_at: '2026-12-10T09:00:00Z', is_sent: false, not_sent: true },
  ] }));
}

test('scheduled messages show Not sent and stay editable', async ({ page }, info) => {
  await setup(page);
  await page.goto('/bot/1/group/2?tab=automation&sub=Scheduler');
  await expect(page.getByText('Not sent', { exact: true })).toHaveCount(2);
  await expect(page.getByLabel('Edit scheduled message').first()).toBeEnabled();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({ path: path.join(__dirname, '__parity__', `scheduled-not-sent-${info.project.name}.png`) });
});

test('polls show Not sent', async ({ page }) => {
  await setup(page);
  await page.goto('/bot/1/group/2?tab=automation&sub=Polls');
  await expect(page.getByText('Not sent', { exact: true })).toBeVisible();
});
