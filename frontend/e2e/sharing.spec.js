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
    { id: '102', name: 'Ali Community', bot_present: true, custom_bot_id: 77, member_count: 40, is_owner: false, via_team: true, your_role: 'viewer' },
    { id: '103', name: 'Co-admin Server', bot_present: true, custom_bot_id: 77, member_count: 9, is_owner: false, others_bot: true },
    { id: '104', name: 'Under My Own Bot', bot_present: true, custom_bot_id: 5, member_count: 9, is_owner: true, others_bot: false }] }));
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
  // I manage this one myself, but the bot is someone else's: listed here, since it can't be under my bots.
  const coAdmin = page.locator('.MuiCard-root').filter({ hasText: 'Co-admin Server' });
  await expect(coAdmin.getByRole('button', { name: 'Settings' })).toBeVisible();
  await expect(coAdmin.getByRole('button', { name: 'Unlink' })).toHaveCount(0);
  await expect(page.getByText('Under My Own Bot')).toHaveCount(0);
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

test('leaving a Telegram share names that one share', async ({ page }) => {
  await prepare(page);
  await page.route('**/api/group-team/mine', (r) => json(r, { bots: ['Ali', 'Sara'].map((n, i) => (
    { id: i + 1, bot_key: '__official__', label: 'Official bot', role: 'manager', group_count: 2, owner_name: n })) }));
  const left = [];
  await page.route('**/api/group-team/bots/__official__/team/leave*', (r) => { left.push(new URL(r.request().url()).search); return json(r, { ok: true }); });
  page.on('dialog', (d) => d.accept());
  await page.goto('/settings');
  await page.getByRole('button', { name: 'Team members', exact: true }).click();
  await page.getByRole('listitem').filter({ hasText: 'from Sara' }).getByRole('button', { name: 'Leave' }).click();
  await expect.poll(() => left).toEqual(['?share_id=2']);
});

test('sharing paused: people can still be removed', async ({ page }) => {
  await prepare(page);
  await page.route('**/api/bot-team/bots', (r) => json(r, { bots: BOTS.discord, paused: true }));
  await page.route('**/api/bot-team/bots/*/team', (r) => json(r, { members: [{ user_id: '88', full_name: 'Finn', role: 'manager' }], invites: [], max_members: 10, group_count: 2, paused: true }));
  await page.goto('/guildizer');
  await page.getByRole('button', { name: 'Share a whole bot' }).click();
  await expect(page.getByText('Sharing is paused right now. You can still remove people.')).toBeVisible();
  await page.getByRole('dialog').getByText('Guildizer', { exact: true }).click();
  const dialog = page.getByRole('dialog').filter({ hasText: 'Share all' });
  await expect(dialog.getByRole('button', { name: 'Create code' })).toBeDisabled();
  await expect(dialog.getByRole('button', { name: 'Remove access' })).toBeEnabled();
});

test('Refresh clears the offline warning', async ({ page }) => {
  await prepare(page);
  let up = false;
  await page.addInitScript(() => localStorage.setItem('guildizer_servers_cache', JSON.stringify({ savedAt: Date.now(), guilds: [] })));
  await page.route('**/api/guilds', (r) => (up ? json(r, { invite_url: 'https://example.test/add', guilds: [] }) : json(r, {}, 500)));
  await page.goto('/guildizer');
  const warning = page.getByText("Couldn't refresh your servers just now.");
  await expect(warning).toBeVisible();
  up = true;
  await page.getByRole('button', { name: 'Refresh' }).first().click();
  await expect(warning).toHaveCount(0);
});

test('server Team tab: whole-bot people can be blocked by the owner, and helpers only look', async ({ page }) => {
  await prepare(page);
  const team = { enabled: true, direct_enabled: true, your_role: 'owner', can_edit: true, members: [], invites: [], invitations: [], direct_invites: [],
    inherited: [{ user_id: '88', full_name: 'Finn', role: 'manager', shared_by: 'ali', blocked: false }] };
  await page.route('**/api/guilds/101/team', (r) => json(r, team));
  await page.route('**/api/guilds/101/team/members/88', (r) => { team.inherited[0].blocked = true; return json(r, { ok: true }); });
  await page.route('**/api/guilds/101/team/members/88/allow', (r) => { team.inherited[0].blocked = false; return json(r, { ok: true }); });
  await page.goto('/guildizer/servers/101?tab=Settings&sub=Team');
  await expect(page.getByText('manager · shared by ali')).toBeVisible();
  await noSideScroll(page);
  await page.getByRole('button', { name: 'Block', exact: true }).click();
  await expect(page.getByText('blocked on this server · shared by ali')).toBeVisible();
  await shot(page, 'team-tab');
  await page.getByRole('button', { name: 'Allow', exact: true }).click();
  await expect(page.getByText('manager · shared by ali')).toBeVisible();
  Object.assign(team, { your_role: 'manager', can_edit: false });
  await page.reload();
  await expect(page.getByText('Only people with Manage Server on Discord can change the team.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Block', exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'New code' })).toHaveCount(0);
});

test('old team: open invites can be cancelled', async ({ page }) => {
  await prepare(page);
  const team = { id: 1, name: 'Acme', members: [{ user_id: 1, email: 'e2e@example.com', role: 'owner' }], pending_invites: [{ id: 7, invited_email: 'wrong@example.com', role: 'member' }] };
  await page.route('**/api/team', (r) => json(r, { team }));
  await page.route('**/api/team/invites/7', (r) => { team.pending_invites = []; return json(r, { ok: true }); });
  await page.goto('/settings');
  await page.getByRole('button', { name: 'Old team list: Acme', exact: true }).click();
  await expect(page.getByText('wrong@example.com')).toBeVisible();
  await page.getByRole('button', { name: 'Cancel invite' }).click();
  await expect(page.getByText('wrong@example.com')).toHaveCount(0);
});
