// Dashboard screens added or changed by the 2026-12 bot-gaps work. APIs are stubbed.
//   node e2e/build.js && npx playwright test e2e/bot-gaps.spec.js
const { test, expect } = require('@playwright/test');
const path = require('path');
const { isolate } = require('./helpers');
const { setup, json } = require('./discord-stubs');

const shot = (target, name) => target.screenshot({ path: path.join(__dirname, '__parity__', `gap-${name}-${test.info().project.name}.png`) });
const noSideScroll = async (page) => expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(1);

test('anti-nuke: warns about View Audit Log, fills new limits when switched on, saves them', async ({ page }) => {
  await setup(page);
  await page.route('**/api/guilds/101/bot-access', (r) => json(r, {
    admin: false, missing_guild: [{ name: 'View Audit Log', used_for: 'anti-nuke guard' }], roles_above: { count: 0, names: [] }, channels: {},
  }));
  let saved = null;
  const off = { enabled: false, window_seconds: 300, max_bans: 5, max_kicks: 5, max_channel_deletes: 3, max_role_deletes: 3,
    max_webhook_creates: 0, max_channel_creates: 0, max_role_creates: 0, max_admin_grants: 0, action: 'strip_roles', whitelist_user_ids: [] };
  const cfg = { warnings: {}, warn_ladder: { steps: [] }, auto_clean: {}, mod_log: {}, admin_alerts: {}, automod: {}, command_permissions: {},
    bot_policy: {}, anti_nuke: off, emoji_reactions: {}, social_replies: {}, reports: {} };
  await page.route('**/api/guilds/101/moderation', (r) => {
    if (r.request().method() === 'PUT') { saved = r.request().postDataJSON(); return json(r, { ...cfg, ...saved }); }
    return json(r, cfg);
  });
  await page.goto('/guildizer/servers/101');
  await page.getByRole('button', { name: /^Anti-nuke guard/ }).click({ timeout: 20000 });
  await expect(page.getByText('The guard can’t see anything yet')).toBeVisible();
  await page.getByLabel('Contain a compromised admin account').check();
  await expect(page.getByLabel('Max webhooks created')).toHaveValue('5');
  await expect(page.getByLabel('Max admin permissions given')).toHaveValue('3');
  await noSideScroll(page);
  await page.getByLabel('Max webhooks created').scrollIntoViewIfNeeded();
  await shot(page, 'anti-nuke');
  await page.getByRole('button', { name: /^Save/ }).first().click();
  await expect.poll(() => saved?.anti_nuke?.max_admin_grants).toBe(3);
  expect(saved.anti_nuke.max_bans).toBe(5);
});

for (const [url, name] of [['/guildizer-landing', 'guildizer-landing'], ['/pricing', 'pricing']]) {
  test(`${name}: no API claim`, async ({ page }) => {
    await isolate(page);
    await page.goto(url);
    await expect(page.getByText('Enterprise').first()).toBeVisible({ timeout: 20000 });
    await expect(page.getByText(/API access/i)).toHaveCount(0);
    await noSideScroll(page);
  });
}

// ── Shared ban list: the same card on Telegram (official + custom bot) and Discord ──────────

const TG = '-1009001';
async function setupTelegram(page, settings) {
  await setup(page);
  const group = { id: 7, telegram_group_id: TG, title: 'My Crypto Community', group_name: 'My Crypto Community', bot_status: 'active' };
  const state = { saved: null };
  const serve = (r) => {
    if (r.request().method() === 'PUT') { state.saved = r.request().postDataJSON(); return json(r, { settings: state.saved }); }
    return json(r, { settings: state.saved || settings, group, owner_plan: 'pro', access_role: 'owner', timezone: 'UTC' });
  };
  await page.route(`**/api/official-groups/${TG}/settings`, serve);
  await page.route('**/api/bots/3/groups/7/settings', serve);
  return state;
}

const BANS = [
  { id: 1, user_id: '5500112233', name: '@wallet_support_official_verified_2026', reason: 'AutoMod: scam links', source: 'My Crypto Community', created_at: '2026-12-10T09:00:00', applied_count: 2 },
  { id: 2, user_id: '5500445566', name: '', reason: '', source: '', created_at: '2026-12-09T09:00:00', applied_count: 3 },
];

async function sharedBansFlow(page, api, place) {
  const calls = [];
  let bans = [...BANS];
  await page.route(api, (r) => {
    const m = r.request().method();
    if (m === 'POST') { calls.push(['add', r.request().postDataJSON()]); return json(r, { ban: {}, already_listed: false }, 201); }
    if (m === 'DELETE') { calls.push(['remove', r.request().url().split('/').pop()]); bans = bans.slice(1); return json(r, { ok: true }); }
    return json(r, { is_owner: true, group_count: 3, groups: ['Announcements', 'My Crypto Community', 'Trading Room'], bans, total: bans.length });
  });
  return { calls, run: async () => {
    const header = page.getByRole('button', { name: /^Shared ban list/ });
    await header.click({ timeout: 20000 });
    await expect(page.getByText(`3 ${place}s share this list`)).toBeVisible();
    await expect(page.getByText('@wallet_support_official_verified_2026')).toBeVisible();
    await expect(page.getByText('ID 5500445566')).toBeVisible();
    await page.getByRole('button', { name: 'Add', exact: true }).last().click();
    await page.getByRole('textbox', { name: 'User ID', exact: true }).fill('abc 777');
    await page.getByRole('button', { name: 'Ban everywhere' }).click();
    await expect.poll(() => calls.find((c) => c[0] === 'add')?.[1].user_id).toBe('777');
    await header.scrollIntoViewIfNeeded();
    await shot(page, `shared-bans-${test.info().title.split(' ')[0]}`);
    await page.getByRole('button', { name: /^Unban @wallet/ }).click();
    await page.getByRole('button', { name: 'Unban everywhere' }).last().click();
    await expect.poll(() => calls.some((c) => c[0] === 'remove' && c[1] === '1')).toBe(true);
    await noSideScroll(page);
  } };
}

test('telegram-official shared bans', async ({ page }) => {
  await setupTelegram(page, { shared_bans: { enabled: true }, automod: {} });
  const flow = await sharedBansFlow(page, /\/api\/telegram-groups\/-1009001\/shared-bans/, 'group');
  await page.goto(`/groups/${TG}`);
  await flow.run();
});

test('telegram-custom shared bans', async ({ page }) => {
  await setupTelegram(page, { shared_bans: { enabled: true }, automod: {} });
  const flow = await sharedBansFlow(page, /\/api\/bots\/3\/groups\/7\/shared-bans/, 'group');
  await page.goto('/bot/3/group/7');
  await flow.run();
});

test('discord shared bans', async ({ page }) => {
  await setup(page);
  await page.route('**/api/guilds/101/moderation', (r) => json(r, { shared_bans: { enabled: true }, automod: {}, bot_policy: {}, anti_nuke: {}, warnings: {},
    warn_ladder: { steps: [] }, auto_clean: {}, mod_log: {}, admin_alerts: {}, command_permissions: {}, emoji_reactions: {}, social_replies: {}, reports: {} }));
  const flow = await sharedBansFlow(page, /\/api\/guilds\/101\/shared-bans/, 'server');
  await page.goto('/guildizer/servers/101');
  await flow.run();
});

test('telegram shared bans: switching on is saved with the page', async ({ page }) => {
  const state = await setupTelegram(page, { shared_bans: { enabled: false }, automod: {} });
  await page.route(/\/api\/telegram-groups\/-1009001\/shared-bans/, (r) => json(r, { is_owner: true, group_count: 0, groups: [], bans: [], total: 0 }));
  await page.goto(`/groups/${TG}`);
  await page.getByRole('button', { name: /^Shared ban list/ }).click({ timeout: 20000 });
  await page.getByLabel('Share bans with my other groups').check();
  await page.getByRole('button', { name: /^Save/ }).first().click();
  await expect.poll(() => state.saved?.shared_bans?.enabled).toBe(true);
});
