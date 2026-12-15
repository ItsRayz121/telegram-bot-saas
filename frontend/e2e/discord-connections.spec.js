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

test('Discord page: removed banner; the connected account is only in Settings', async ({ page }) => {
  await setup(page);
  await page.goto('/guildizer');
  await expect(page.getByText('Guildizer was removed from 1 server.')).toBeVisible({ timeout: 20000 });
  await expect(page.getByRole('button', { name: /Discord account @rayz/ })).toHaveCount(0);
  await page.goto('/settings');
  await page.locator('#discord').getByRole('button', { name: /Discord account @rayz/ }).click({ timeout: 20000 });
  await page.getByRole('menuitem', { name: /Add another account/ }).click();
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

test('Settings: one Sign-in & connections section for Telegram and Discord', async ({ page }) => {
  await setup(page);
  await page.goto('/settings');
  await expect(page.getByText('Sign-in & connections', { exact: true })).toBeVisible({ timeout: 20000 });
  await expect(page.getByText('Linked Telegram accounts', { exact: true })).toHaveCount(0);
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

test('Two linked Discord accounts: servers per account, make one primary', async ({ page }) => {
  await setup(page);
  await page.route('**/auth/telegizer/accounts', (r) => json(r, { multi: true, accounts: [
    { id: '555', username: 'rayz', avatar_url: null, current: true, servers: [{ id: '101', name: 'Crypto Hub', custom_bot: false }] },
    { id: '777', username: 'rayz_alt', avatar_url: null, current: false, servers: [] },
  ] }));
  let primary = null;
  await page.route('**/auth/telegizer/primary', (r) => { primary = r.request().postDataJSON(); return json(r, { primary: '777' }); });
  await page.goto('/settings');
  const discord = page.locator('#discord');
  await expect(discord.getByText('1 server', { exact: true })).toBeVisible({ timeout: 20000 });
  await discord.getByText('1 server', { exact: true }).click();
  await expect(discord.getByText('Crypto Hub')).toBeVisible();
  await expect(discord.getByText('No servers with Guildizer yet')).toBeVisible();
  await expect(discord.getByText('Primary', { exact: true })).toBeVisible();
  await page.screenshot({ path: path.join(OUT, `discord-accounts-${test.info().project.name}.png`) });
  await discord.getByRole('button', { name: 'Make primary' }).click();
  await expect.poll(() => primary).toEqual({ id: '777' });
});

async function loggedOut(page) {
  await page.route(/^https?:\/\/(?!127\.0\.0\.1|localhost)/, (r) => r.abort());
  await page.route('**/api/**', (r) => json(r, {}));
  await page.route('**/api/auth/discord/config', (r) => json(r, { enabled: true }));
  await page.route('**/api/auth/google/config', (r) => json(r, { enabled: false }));
}

test('Sign-in and sign-up offer Continue with Discord', async ({ page }) => {
  await loggedOut(page);
  await page.route('**/auth/discord/signin', (r) => r.fulfill({ status: 200, contentType: 'text/html', body: '<p>discord</p>' }));
  await page.goto('/register?ref=FRIEND1');
  await expect(page.getByRole('button', { name: 'Sign up with Discord' })).toBeVisible({ timeout: 20000 });
  await page.goto('/login');
  const btn = page.getByRole('button', { name: 'Continue with Discord' });
  await expect(btn).toBeVisible({ timeout: 20000 });
  await expect(page.getByRole('button', { name: 'Continue with email' })).toBeVisible();
  await page.screenshot({ path: path.join(OUT, `discord-login-${test.info().project.name}.png`) });
  await btn.click();
  await expect(page).toHaveURL(/guild-api\.telegizer\.com\/auth\/discord\/signin/);
});

test('Back from Discord: the ticket signs in, links the account and opens the Discord page', async ({ page }) => {
  await loggedOut(page);
  let posted = null;
  let linked = false;
  await page.route('**/api/auth/discord', (r) => { posted = r.request().postDataJSON(); return json(r, {
    token: 'new-token', created: true,
    user: { id: 9, email: null, email_verified: false, auth_provider: 'discord', subscription_tier: 'pro' } }, 201); });
  await page.route('**/auth/discord/confirm', (r) => json(r, { ok: true }));
  await page.route('**/auth/telegizer/link', (r) => { linked = r.request().headers()['x-telegizer-token'] === 'new-token'; return json(r, { linked: true }); });
  await page.route(/\/(?<!api\/)auth\/me$/, (r) => json(r, { id: '555', username: 'rayz', avatar_url: null }));
  await page.route('**/api/auth/me', (r) => json(r, { user: { id: 9, email: null, email_verified: false, auth_provider: 'discord', subscription_tier: 'pro' } }));
  await page.route('**/api/guilds', (r) => json(r, { guilds: GUILDS, invite_url: null }));
  await page.route('**/api/custom-bots', (r) => json(r, { bots: [], entitled: false }));
  await page.goto('/auth/discord?ticket=abc.def');
  await expect(page).toHaveURL(/\/guildizer$/, { timeout: 20000 });
  expect(posted).toMatchObject({ ticket: 'abc.def', tos_accepted: true });
  expect(linked).toBe(true);
});

test('A sign-in link from another browser is refused before signing in', async ({ page }) => {
  await loggedOut(page);
  let signedIn = false;
  await page.route('**/auth/discord/confirm', (r) => json(r, { error: 'other_browser' }, 403));
  await page.route('**/api/auth/discord', (r) => { signedIn = true; return json(r, {}); });
  await page.goto('/auth/discord?ticket=someone-elses');
  await expect(page.getByText('started on another device or browser')).toBeVisible({ timeout: 20000 });
  expect(signedIn).toBe(false);
});

test('Expired Discord ticket explains and offers to try again', async ({ page }) => {
  await loggedOut(page);
  await page.route('**/auth/discord/confirm', (r) => json(r, { ok: true }));
  await page.route('**/api/auth/discord', (r) => json(r, { error: 'That Discord sign-in link has expired. Try Continue with Discord again.', code: 'DISCORD_TICKET_INVALID' }, 401));
  await page.goto('/auth/discord?ticket=old');
  await expect(page.getByText('That Discord sign-in link has expired')).toBeVisible({ timeout: 20000 });
  await expect(page.getByRole('button', { name: /Try Continue with Discord again/ })).toBeVisible();
  expect(page.url()).not.toContain('ticket=');
});

test('Admin: Bot DMs & Support shows stats, unanswered questions and a thread', async ({ page }) => {
  await setup(page);
  await page.route(/\/(?<!api\/)auth\/me$/, (r) => json(r, { id: '555', username: 'rayz', is_admin: true, admin_role: 'super' }));
  await page.route('**/api/admin/support/overview*', (r) => json(r, {
    days: 7, people: 12, messages_in: 40, menus: 10, faq_answers: 18, fallbacks: 4, ai_replies: 6,
    support_chats: 3, capped_chats: 1, input_tokens: 4200, output_tokens: 800,
    top_faq: [{ key: 'add_bot', count: 7 }, { key: 'price', count: 5 }],
    unanswered: [{ discord_user_id: '901', text: 'does it work with music bots?', at: '2026-12-08T10:00:00Z' }],
    ai_enabled: true, logging: true, limits: { per_chat: 8, per_user_day: 15, daily: 300 } }));
  await page.route('**/api/admin/support/people?*', (r) => json(r, { page: 1, per_page: 30, total: 1, people: [
    { discord_user_id: '901', username: 'mira', linked: true, messages: 6, ai_replies: 2, open_chat: true,
      last_text: 'thanks, that fixed it', last_source: 'user', last_at: '2026-12-08T10:05:00Z' }] }));
  await page.route('**/api/admin/support/people/901', (r) => json(r, {
    user: { discord_user_id: '901', username: 'mira', linked: true }, chats: [],
    messages: [
      { id: 1, direction: 'in', source: 'user', text: 'my bot cannot kick people', at: '2026-12-08T10:01:00Z' },
      { id: 2, direction: 'out', source: 'ai', text: 'Drag the Guildizer role above the others.', tokens: 120, at: '2026-12-08T10:01:05Z' },
    ] }));
  await page.goto('/guildizer/admin/analytics/support-dms');
  await expect(page.getByText('does it work with music bots?')).toBeVisible({ timeout: 20000 });
  await expect(page.getByText('Fixed answers', { exact: true })).toBeVisible();
  await page.getByRole('cell', { name: /@mira/ }).click();
  await expect(page.getByText('Drag the Guildizer role above the others.')).toBeVisible();
  await page.screenshot({ path: path.join(OUT, `admin-support-${test.info().project.name}.png`), fullPage: true });
});

test('Admin: Spam list shows reports and confirms one', async ({ page }) => {
  await setup(page);
  await page.route(/\/(?<!api\/)auth\/me$/, (r) => json(r, { id: '555', username: 'rayz', is_admin: true, admin_role: 'super' }));
  let entries = [
    { id: 7, user_id: '123456789012345678', name: 'spammy', status: 'suspected', owner_count: 3, last_signal_at: '2026-12-14T10:00:00Z' },
    { id: 8, user_id: '223456789012345678', name: '', status: 'reported', owner_count: 1, last_signal_at: '2026-12-13T10:00:00Z' },
  ];
  let decided = null;
  await page.route('**/api/admin/spam-list/7', (r) => {
    decided = JSON.parse(r.request().postData());
    entries = entries.filter((e) => e.id !== 7);
    return json(r, { entry: { id: 7, status: 'confirmed' } });
  });
  await page.route(/\/api\/admin\/spam-list(\?.*)?$/, (r) => json(r, { entries }));
  await page.goto('/guildizer/admin/access/spam-list');
  await expect(page.getByText('spammy')).toBeVisible({ timeout: 20000 });
  await expect(page.getByText('Unknown')).toBeVisible();
  await page.screenshot({ path: path.join(OUT, `admin-spam-list-${test.info().project.name}.png`), fullPage: true });
  await page.getByRole('row', { name: /spammy/ }).getByRole('button', { name: 'Confirm' }).filter({ visible: true }).click();
  await expect(page.getByText('spammy')).toBeHidden();
  expect(decided).toEqual({ decision: 'confirm' });
});

test('Already signed in: Discord sign-in connects Discord to that account, no new account', async ({ page }) => {
  await setup(page);   // signed in as e2e@example.com
  let signinCalled = false;
  let linked = false;
  await page.route('**/auth/discord/confirm', (r) => json(r, { ok: true }));
  await page.route('**/api/auth/discord', (r) => { signinCalled = true; return json(r, {}); });
  await page.route('**/auth/telegizer/link', (r) => { linked = r.request().headers()['x-telegizer-token'] === 'e2e'; return json(r, { linked: true }); });
  // Ticket payload names the Discord account: {"u":"rayz"}
  const ticket = `${Buffer.from(JSON.stringify({ d: '555', u: 'rayz', j: 'x' })).toString('base64url')}.sig`;
  await page.goto(`/auth/discord?ticket=${ticket}`);
  // Never linked silently: both accounts are named and the person chooses.
  await expect(page.getByText('Connect Discord to this account?')).toBeVisible({ timeout: 20000 });
  await expect(page.getByText('@rayz will be added to', { exact: false })).toBeVisible();
  await expect(page.getByText("You're signed in as e2e@example.com.")).toBeVisible();
  expect(linked).toBe(false);
  await page.screenshot({ path: path.join(OUT, `discord-confirm-link-${test.info().project.name}.png`) });
  await page.getByRole('button', { name: 'Connect to this account' }).click();
  await expect(page).toHaveURL(/\/guildizer$/, { timeout: 20000 });
  expect(linked).toBe(true);
  expect(signinCalled).toBe(false);
});

test('Already signed in as someone else: "Use a different account" signs in with Discord instead', async ({ page }) => {
  await setup(page);
  let linkedAs = null;
  let loggedOut = false;
  await page.route('**/auth/discord/confirm', (r) => json(r, { ok: true }));
  await page.route('**/api/auth/logout', (r) => { loggedOut = true; return json(r, { ok: true }); });
  await page.route('**/api/auth/discord', (r) => json(r, { token: 'mine', created: false,
    user: { id: 9, email: 'me@example.com', email_verified: true, auth_provider: 'discord', subscription_tier: 'pro' } }));
  await page.route('**/auth/telegizer/link', (r) => { linkedAs = r.request().headers()['x-telegizer-token']; return json(r, { linked: true }); });
  await page.goto('/auth/discord?ticket=abc.def');
  await page.getByRole('button', { name: 'Use a different account' }).click({ timeout: 20000 });
  await expect(page).toHaveURL(/\/guildizer$/, { timeout: 20000 });
  expect(loggedOut).toBe(true);
  expect(linkedAs).toBe('mine');      // linked to the Discord sign-in account, not e2e's
});

test('Expired website login: Discord sign-in still works and does not bounce to /login', async ({ page }) => {
  await loggedOut(page);
  await page.addInitScript(() => { localStorage.setItem('token', 'expired'); });
  await page.route('**/auth/discord/confirm', (r) => json(r, { ok: true }));
  await page.route('**/api/auth/me', (r) => (r.request().headers().authorization === 'Bearer expired'
    ? json(r, { error: 'expired' }, 401)
    : json(r, { user: { id: 9, email: null, email_verified: false, auth_provider: 'discord', subscription_tier: 'pro' } })));
  await page.route('**/api/auth/discord', (r) => json(r, { token: 'new-token', created: false,
    user: { id: 9, email: null, email_verified: false, auth_provider: 'discord', subscription_tier: 'pro' } }));
  await page.route('**/auth/telegizer/link', (r) => json(r, { linked: true }));
  await page.route(/\/(?<!api\/)auth\/me$/, (r) => json(r, { id: '555', username: 'rayz', avatar_url: null }));
  await page.route('**/api/guilds', (r) => json(r, { guilds: [], invite_url: null }));
  await page.route('**/api/custom-bots', (r) => json(r, { bots: [], entitled: false }));
  await page.goto('/auth/discord?ticket=abc');
  await expect(page).toHaveURL(/\/guildizer$/, { timeout: 20000 });
});

test('Discord-only account (no password): delete with typed DELETE, every Discord account unlinked first', async ({ page }) => {
  await setup(page);
  const discordUser = { id: 1, email: null, email_verified: false, role: 'user', auth_provider: 'discord',
    has_password: false, subscription_tier: 'free' };
  await page.addInitScript((u) => localStorage.setItem('user', JSON.stringify(u)), discordUser);
  await page.route('**/api/auth/me', (r) => json(r, { user: discordUser }));
  const order = [];
  await page.route('**/auth/telegizer/unlink', (r) => { order.push(['unlink', r.request().postDataJSON()]); return json(r, { linked: false }); });
  await page.route('**/api/auth/account', (r) => { order.push(['delete', r.request().postDataJSON()]); return json(r, { message: 'ok' }); });
  await page.goto('/settings');
  // Danger zone starts folded.
  await page.getByRole('button', { name: 'Danger zone', exact: true }).click({ timeout: 20000 });
  await page.getByRole('button', { name: 'Delete my account' }).click({ timeout: 20000 });
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByLabel('Your password')).toHaveCount(0);
  await dialog.getByLabel('Type "DELETE" to confirm').fill('DELETE');
  await dialog.getByRole('button', { name: 'Delete forever' }).click();
  await expect.poll(() => order.length).toBe(2);
  expect(order).toEqual([['unlink', { all: true }], ['delete', { confirm: 'DELETE' }]]);
});

test('Disconnect with two accounts unlinks the one being shown, not the other', async ({ page }) => {
  await setup(page);
  await page.addInitScript(() => localStorage.setItem('guildizer_account', '777'));
  await page.route('**/auth/telegizer/accounts', (r) => json(r, { multi: true, accounts: [
    { id: '777', username: 'rayz_alt', avatar_url: null, current: true },
    { id: '555', username: 'rayz', avatar_url: null, current: false },
  ] }));
  let header = null;
  await page.route('**/auth/telegizer/unlink', (r) => { header = r.request().headers()['x-guildizer-account'] || ''; return json(r, { linked: false }); });
  await page.goto('/settings');
  await page.locator('#discord').getByRole('button', { name: 'Disconnect Discord' }).click({ timeout: 20000 });
  const confirm = page.getByRole('dialog').getByRole('button', { name: /Disconnect/ });
  if (await confirm.count()) await confirm.click();
  await expect.poll(() => header).toBe('777');
});

test('Continue with Telegram: open the bot, tap Yes, signed in (no "or" divider)', async ({ page }) => {
  await loggedOut(page);
  await page.route('**/api/auth/telegram/config', (r) => json(r, { enabled: true }));
  await page.route('**/api/auth/telegram/start', (r) => json(r, {
    token: 'tok_1234567890abcdefghij', secret: 's3cret', url: 'https://t.me/TelegizerBot?start=login_tok_1234567890abcdefghij', expires_in: 600,
  }));
  let polls = 0;
  let body = null;
  await page.route('**/api/auth/telegram/poll', (r) => {
    polls += 1;
    body = r.request().postDataJSON();
    return polls < 2 ? json(r, { status: 'pending' })
      : json(r, { status: 'approved', created: false, token: 'jwt', user: { id: 1, full_name: 'Neo', subscription_tier: 'free' } });
  });
  await page.goto('/login');
  await expect(page.getByRole('button', { name: 'Continue with Telegram' })).toBeVisible({ timeout: 20000 });
  await expect(page.getByText(/^or$/i)).toHaveCount(0);
  await page.getByRole('button', { name: 'Continue with Telegram' }).click();
  const open = page.getByRole('link', { name: 'Open Telegram' });
  await expect(open).toHaveAttribute('href', /t\.me\/TelegizerBot\?start=login_/);
  await page.screenshot({ path: path.join(OUT, `telegram-login-${test.info().project.name}.png`) });
  await expect(page).toHaveURL(/\/dashboard/, { timeout: 15000 });
  expect(body).toMatchObject({ token: 'tok_1234567890abcdefghij', secret: 's3cret', tos_accepted: true });
});

test('Continue with Telegram: Cancel stops waiting and never signs in', async ({ page }) => {
  await loggedOut(page);
  await page.route('**/api/auth/telegram/config', (r) => json(r, { enabled: true }));
  await page.route('**/api/auth/telegram/start', (r) => json(r, {
    token: 'tok_cancel_1234567890ab', secret: 'x', url: 'https://t.me/TelegizerBot?start=login_tok_cancel_1234567890ab', expires_in: 600,
  }));
  let polls = 0;
  // Slow answer that would sign in: Cancel lands while it is in flight.
  await page.route('**/api/auth/telegram/poll', async (r) => {
    polls += 1;
    await new Promise((res) => setTimeout(res, 1500));
    return json(r, { status: 'approved', token: 'jwt', user: { id: 1, full_name: 'Neo', subscription_tier: 'free' } });
  });
  await page.goto('/login');
  await page.getByRole('button', { name: 'Continue with Telegram' }).click({ timeout: 20000 });
  await expect.poll(() => polls, { timeout: 10000 }).toBe(1);
  await page.getByRole('button', { name: 'Cancel' }).click();
  await page.waitForTimeout(4000);
  await expect(page).toHaveURL(/\/login/);
  expect(polls).toBe(1);
  await expect(page.getByRole('button', { name: 'Continue with Telegram' })).toBeVisible();
});
