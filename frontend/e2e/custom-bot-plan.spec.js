// Choosing which custom bots run on a smaller plan, the admin funnel, and the trial's bot limit
// on the pricing page. APIs are stubbed.
//   npm run e2e:build && npx playwright test e2e/custom-bot-plan.spec.js
const { test, expect } = require('@playwright/test');
const path = require('path');

const json = (route, body) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
const shot = (page, name, info) => page.screenshot({ path: path.join(__dirname, '__parity__', `${name}-${info.project.name}.png`) });
const fits = (page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
const bot = (id, name, groups) => ({
  id, bot_name: name, bot_username: `${name}_bot`, linked_groups_count: groups, status: 'active', health_status: 'active',
  created_at: '2026-10-01T00:00:00', pause_reason: null,
});

async function signIn(page, extra) {
  const user = { id: 1, email: 'e2e@example.com', email_verified: true, role: 'user', subscription_tier: 'pro',
    tour_completed: true, ...extra };
  await page.addInitScript((u) => {
    localStorage.setItem('token', 'e2e');
    localStorage.setItem('user', JSON.stringify(u));
  }, user);
  await page.route(/^https?:\/\/(?!127\.0\.0\.1|localhost)/, (r) => r.abort());
  await page.route('**/api/**', (r) => json(r, {}));
  await page.route('**/api/auth/me', (r) => json(r, { user }));
}

test('the owner picks which bots stay on', async ({ page }, info) => {
  await signIn(page);
  await page.route('**/api/custom-bots', (r) => json(r, {
    bots: [bot(1, 'alpha', 1), bot(2, 'a_really_long_bot_username_here', 9), bot(3, 'gamma', 4), bot(4, 'delta', 2)],
    slots: { ok: false, limit: 3, used: 4, reason: 'paid', message: 'x' },
  }));
  let sent;
  await page.route('**/api/custom-bots/running', (r) => {
    if (r.request().method() === 'PUT') sent = r.request().postDataJSON();
    return json(r, { paused: ['alpha_bot'], started: [], failed: [] });
  });
  await page.goto('/custom-bots');
  const picker = page.getByRole('group', { name: 'Bots to keep running' });
  await expect(picker.getByRole('checkbox', { checked: true })).toHaveCount(3);
  await expect(picker.getByRole('checkbox').first()).toBeDisabled();
  await picker.scrollIntoViewIfNeeded();
  expect(await fits(page)).toBe(true);
  await shot(page, 'bot-run-picker', info);
  await page.getByRole('button', { name: 'Save choice' }).click();
  await expect.poll(() => sent).toEqual({ bot_ids: [2, 3, 4] });
});

test('the admin funnel shows each step', async ({ page }, info) => {
  await signIn(page, { role: 'admin', is_admin: true, admin_role: 'super_admin', admin_permissions: ['bots.view', 'dashboard.view'] });
  await page.route('**/api/admin/custom-bots?*', (r) => json(r, { bots: [], total: 0 }));
  await page.route('**/api/admin/custom-bots/funnel*', (r) => json(r, {
    days: 0, trial: 24, connected: 7, reminded: 5, paid: 1, moved: 2, no_action: 2, paid_without_reminder: 1,
  }));
  await page.goto('/admin/bots/bots');
  await expect(page.getByText('Do the trial reminders work?')).toBeVisible();
  await expect(page.getByText('29% of trials')).toBeVisible();
  await expect(page.getByText('40% of reminded').first()).toBeVisible();
  await shot(page, 'custom-bot-funnel', info);
});

test('the pricing page states the trial bot limit', async ({ page }, info) => {
  await page.route(/^https?:\/\/(?!127\.0\.0\.1|localhost)/, (r) => (/\/api\//.test(r.request().url()) ? json(r, {}) : r.abort()));
  await page.goto('/pricing');
  await expect(page.getByText('3 custom Telegram bots (1 during the trial)', { exact: false })).toBeVisible();
  const cell = page.getByRole('cell', { name: '3 (1 during the trial)' });
  await cell.scrollIntoViewIfNeeded();
  await expect(cell).toBeVisible();
  expect(await fits(page)).toBe(true);
  await shot(page, 'pricing-trial-bots', info);
});
