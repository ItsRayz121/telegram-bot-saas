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
  // Guildizer's /auth/me (not Telegizer's /api/auth/me, which gets a signed-in user below).
  await page.route(/\/(?<!api\/)auth\/me$/, (r) => json(r, { id: '555', username: 'rayz', global_name: 'Rayz', avatar_url: null }));
  await page.route('**/api/auth/me', (r) => json(r, { user: { id: 1, email: 'e2e@example.com', email_verified: true,
    role: 'user', subscription_tier: 'free', telegram_connected: true, telegram_username: 'rayz_tg' } }));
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

test('Server page: first-five-minutes checklist', async ({ page }) => {
  await setup(page);
  const guild = { ...GUILDS[0], channels: [{ id: '1', name: 'general', type: 0 }], roles: [], your_role: 'owner' };
  await page.route('**/api/guilds/101', (r) => json(r, guild));
  await page.route('**/api/guilds/101/setup-checklist', (r) => json(r, { log_channel: false, moderation: true, welcome: false, dismissed: false, read_only: false }));
  await page.route('**/api/guilds/101/bot-access', (r) => json(r, { admin: false, missing_guild: [], roles_above: { count: 2, names: ['VIP', 'Members'] }, channels: {} }));
  await page.goto('/guildizer/servers/101');
  await expect(page.getByText('First five minutes · 1 of 4 done')).toBeVisible({ timeout: 20000 });
  await page.screenshot({ path: path.join(OUT, `discord-checklist-${test.info().project.name}.png`), fullPage: true });
  await page.getByRole('listitem').filter({ hasText: 'Set the welcome message' }).getByRole('button', { name: 'Open' }).click();
  await expect(page).toHaveURL(/tab=Members&sub=Welcome/);
});

test('Settings: one Connections section for Telegram and Discord', async ({ page }) => {
  await setup(page);
  await page.goto('/settings');
  await expect(page.getByText('Connections', { exact: true })).toBeVisible({ timeout: 20000 });
  await expect(page.locator('#discord')).toContainText('Connected as');
  await expect(page.locator('#discord')).toContainText('Disconnect Discord');
  await page.locator('#telegram').scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(OUT, `discord-settings-${test.info().project.name}.png`) });
});

test('Server page without the bot offers Re-add with the server preselected', async ({ page }) => {
  await setup(page);
  const guild = { ...GUILDS[1], channels: [], roles: [], your_role: 'owner', full_access_invite: false };
  await page.route('**/api/guilds/102', (r) => json(r, guild));
  await page.goto('/guildizer/servers/102');
  const alert = page.getByRole('alert').filter({ hasText: 'Guildizer was removed from Night Owls' });
  await expect(alert).toBeVisible({ timeout: 20000 });
  await expect(alert.getByRole('link', { name: 'Re-add Guildizer' })).toHaveAttribute('href', /guild_id=102/);
});

test('Custom bot wizard names the Developer Portal switch to fix', async ({ page }) => {
  await setup(page);
  await page.route('**/api/custom-bots', (r) => (r.request().method() === 'POST'
    ? json(r, { bot: { id: 3, bot_username: 'mybot', application_id: '42', intents_ok: false, intents_members: true, intents_message_content: false },
      setup_issues: [{ key: 'message_content_intent', title: 'Message Content Intent is off',
        fix: 'On the Bot page, under Privileged Gateway Intents, turn on Message Content Intent and press Save Changes.',
        url: 'https://discord.com/developers/applications/42/bot' }] }, 201)
    : json(r, { bots: [], entitled: true })));
  await page.goto('/guildizer');
  await page.getByRole('button', { name: /Add bot/ }).first().click();
  await page.getByRole('button', { name: 'I have my token' }).click();
  await page.getByLabel('Bot token').fill('abc.def.ghi');
  await page.getByRole('button', { name: 'Connect' }).click();
  await expect(page.getByRole('dialog')).toContainText('Message Content Intent is off');
  await expect(page.getByRole('button', { name: 'Check again' })).toBeVisible();
  await page.screenshot({ path: path.join(OUT, `discord-wizard-${test.info().project.name}.png`) });
});
