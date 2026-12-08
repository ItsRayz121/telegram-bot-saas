// Discord connection screens in a real browser: removed-bot badge, missing permissions,
// "Connected as / Switch account". Guildizer and Telegizer APIs are stubbed.
//   node e2e/build.js && npx playwright test e2e/discord-connections.spec.js --project=desktop
const { test, expect } = require('@playwright/test');
const path = require('path');

const OUT = path.join(__dirname, '__parity__');
const json = (route, body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

const GUILDS = [
  { id: '101', name: 'Pixel Club', bot_present: true, member_count: 420, is_owner: true, missing_permissions: ['Ban Members'], sync: {} },
  { id: '102', name: 'Night Owls', bot_present: false, bot_removed_at: '2026-12-07T10:00:00Z', member_count: 88, is_owner: true,
    invite_url: 'https://gz.example/auth/discord/add?guild_id=102', sync: {} },
];

async function setup(page) {
  await page.addInitScript(() => {
    localStorage.setItem('token', 'e2e');
    localStorage.setItem('user', JSON.stringify({ id: 1, email: 'e2e@example.com', email_verified: true, role: 'user' }));
  });
  await page.route(/^https?:\/\/(?!127\.0\.0\.1|localhost)/, (r) => r.abort());
  await page.route('**/api/**', (r) => json(r, {}));
  await page.route('**/api/health*', (r) => json(r, { status: 'ok' }));
  await page.route('**/auth/me', (r) => json(r, { id: '555', username: 'rayz', global_name: 'Rayz', avatar_url: null }));
  await page.route('**/api/guilds', (r) => json(r, { guilds: GUILDS, invite_url: 'https://gz.example/auth/discord/add', full_access_invite: true }));
  await page.route('**/api/custom-bots', (r) => json(r, { bots: [], entitled: false }));
}

test('Discord page: removed banner and connected account', async ({ page }) => {
  await setup(page);
  await page.goto('/guildizer');
  await expect(page.getByText('Guildizer was removed from 1 server.')).toBeVisible({ timeout: 20000 });
  await expect(page.getByText('Connected as')).toBeVisible();
  await page.getByRole('button', { name: /Switch account/ }).click();
  await expect(page.getByRole('dialog')).toContainText('Not you?');
  await page.screenshot({ path: path.join(OUT, `discord-switch-${test.info().project.name}.png`) });
});

test('Manage servers: red badge, Re-add, missing permissions', async ({ page }) => {
  await setup(page);
  await page.goto('/guildizer/servers');
  await expect(page.getByText('Bot removed')).toBeVisible({ timeout: 20000 });
  await expect(page.getByRole('button', { name: /Re-add Guildizer/ })).toBeVisible();
  await expect(page.getByText('1 missing')).toBeVisible();
  await page.screenshot({ path: path.join(OUT, `discord-servers-${test.info().project.name}.png`), fullPage: true });
});
