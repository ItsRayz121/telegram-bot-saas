// "Share a whole bot" on Telegram, Discord and in account Settings. APIs are stubbed.
//   node e2e/build.js && npx playwright test e2e/sharing.spec.js
const { test, expect } = require('@playwright/test');
const path = require('path');
const { setup, json, GUILD } = require('./discord-stubs');

const shot = (page, name) => page.screenshot({ path: path.join(__dirname, '__parity__', `sharing-${name}-${test.info().project.name}.png`) });
const noSideScroll = async (page) => expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(1);

const BOTS = {
  telegram: [{ key: '__official__', label: 'Telegizer (official)', kind: 'official', group_count: 4, people: 0 }, { key: 'gate_bot', label: '@gate_bot', kind: 'custom', group_count: 1, people: 1 }],
  discord: [{ key: 'official', label: 'Guildizer', kind: 'official', group_count: 2, people: 1 }, { key: 'bot:5', label: 'GateBot', kind: 'custom', group_count: 1, people: 0 }],
};

async function prepare(page) {
  await setup(page);
  const calls = [];
  const team = { members: [{ user_id: '88', full_name: 'Finn', role: 'manager', email: null }], invites: [], max_members: 10, group_count: 2 };
  for (const [side, base, mine] of [['telegram', '**/api/group-team', 'mine'], ['discord', '**/api/bot-team', 'mine']]) {
    await page.route(`${base}/bots`, (r) => json(r, { bots: BOTS[side] }));
    await page.route(`${base}/${mine}`, (r) => json(r, { bots: side === 'discord' ? [{ bot_key: 9, label: 'Ali Bot', role: 'viewer', group_count: 3, owner_name: 'ali' }] : [] }));
    await page.route(`${base}/bots/*/team`, (r) => json(r, team));
    await page.route(`${base}/bots/*/team/invites`, (r) => {
      calls.push([side, new URL(r.request().url()).pathname, r.request().postDataJSON()]);
      team.invites = [{ id: 1, code: 'AbCdEf123456', role: r.request().postDataJSON().role, expires_at: new Date(Date.now() + 6e8).toISOString() }];
      return json(r, { invite: team.invites[0] }, 201);
    });
  }
  await page.route('**/api/telegram-groups', (r) => json(r, { groups: [{ telegram_group_id: '-1009001', title: 'My Crypto Community', bot_status: 'active', linked_via_bot_type: 'official', access_role: 'owner' }] }));
  await page.route('**/api/guilds', (r) => json(r, { invite_url: 'https://example.test/add', guilds: [
    { ...GUILD, channels: undefined, roles: undefined },
    { id: '102', name: 'Ali Community', bot_present: true, custom_bot_id: 77, member_count: 40, is_owner: false, via_team: true, your_role: 'viewer' }] }));
  await page.route('**/api/team/redeem', (r) => { calls.push(['redeem', r.request().postDataJSON()]); return json(r, { ok: true, scope: 'bot', guild: { name: 'all servers of Ali Bot' } }); });
  return calls;
}

async function shareFrom(page, bot) {
  await page.getByRole('button', { name: 'Share a whole bot' }).click();
  const picker = page.getByRole('dialog');
  await expect(picker.getByText(bot)).toBeVisible();
  await expect(picker.getByText('Someone you trust gets')).toHaveCount(0);           // the explanation is behind "?"
  await picker.getByText(bot).click();
}

for (const [side, url, bot, want] of [
  ['telegram', '/groups', '@gate_bot', '/api/group-team/bots/gate_bot/team/invites'],
  ['discord', '/guildizer', 'Guildizer', '/api/bot-team/bots/official/team/invites'],
  ['discord-servers', '/guildizer/servers', 'GateBot', '/api/bot-team/bots/bot%3A5/team/invites'],
]) {
  test(`share a whole bot: ${side}`, async ({ page }) => {
    const calls = await prepare(page);
    await page.goto(url);
    await expect(page.getByRole('button', { name: 'Refresh' }).first()).toBeVisible();
    await expect(page.getByRole('button', { name: 'Join with access code' })).toBeVisible();
    await noSideScroll(page);
    await shot(page, side);
    await shareFrom(page, bot);
    const dialog = page.getByRole('dialog').filter({ hasText: 'Share all' });
    await expect(dialog.getByText('Finn')).toBeVisible();
    await dialog.getByRole('button', { name: 'Viewer', exact: true }).click();
    await dialog.getByRole('button', { name: 'Create code' }).click();
    await expect(dialog.getByText('AbCdEf123456')).toBeVisible();
    expect(calls).toEqual([[side.split('-')[0], want, { role: 'viewer' }]]);
    await page.waitForTimeout(300);
    await shot(page, `${side}-dialog`);
  });
}

test('Discord: join with a code, and shared servers are listed without Unlink', async ({ page }) => {
  const calls = await prepare(page);
  await page.goto('/guildizer/servers');
  const card = page.locator('.MuiCard-root').filter({ hasText: 'Ali Community' });
  await expect(card.getByText('Shared · view only')).toBeVisible();
  await expect(card.getByRole('button', { name: 'Unlink' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Join with access code' }).click();
  await page.getByRole('textbox', { name: 'Access code' }).fill('AbCdEf123456');
  await page.getByRole('button', { name: 'Join', exact: true }).click();
  await expect(page.getByText('You now have access to all servers of Ali Bot.')).toBeVisible();
  expect(calls).toEqual([['redeem', { code: 'AbCdEf123456' }]]);
});

test('account Settings lists the bots of both platforms', async ({ page }) => {
  await prepare(page);
  await page.goto('/settings');
  const head = page.getByRole('button', { name: 'Team members', exact: true });
  await head.click();
  for (const t of ['Telegizer (official)', '@gate_bot', 'GateBot', 'Ali Bot']) await expect(page.getByText(t, { exact: true })).toBeVisible();
  await head.scrollIntoViewIfNeeded();
  await noSideScroll(page);
  await page.getByText('Ali Bot', { exact: true }).scrollIntoViewIfNeeded();
  await shot(page, 'settings');
  await page.getByText('GateBot', { exact: true }).click();
  await expect(page.getByRole('dialog').getByText('Share all servers of GateBot')).toBeVisible();
});
