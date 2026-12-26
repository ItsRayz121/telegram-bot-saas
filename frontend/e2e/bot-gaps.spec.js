// Dashboard screens added or changed by the 2026-12 bot-gaps work. APIs are stubbed.
//   node e2e/build.js && npx playwright test e2e/bot-gaps.spec.js
const { test, expect } = require('@playwright/test');
const path = require('path');
const { isolate } = require('./helpers');
const { setup, json, ago } = require('./discord-stubs');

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

// ── Join-request screening (Telegram) ────────────────────────────────────────────────────

for (const [name, url, base] of [['official', `/groups/${TG}`, `/api/telegram-groups/${TG}`], ['custom', '/bot/3/group/7', '/api/bots/3/groups/7']]) {
  test(`join requests (${name} bot): warnings, settings, approval link`, async ({ page }) => {
    const state = await setupTelegram(page, { verification: {}, join_requests: { enabled: false } });
    await page.route(`**${base}/join-requests/status`, (r) => json(r, { kill_switch: false, approval_on: false, can_invite: false, approved: 41, declined: 12, waiting: 2, open: 0 }));
    await page.route(`**${base}/join-requests/link`, (r) => json(r, { link: 'https://t.me/+AbCdEfGhIjKlMnOp' }, 201));
    await page.goto(`${url}?tab=members&sub=Verification`);
    const header = page.getByRole('button', { name: /^Join requests/ });
    await header.click({ timeout: 20000 });
    await page.getByLabel('Screen join requests').check();
    await expect(page.getByText(/Invite users via link/)).toBeVisible();
    await expect(page.getByText(/lets people join without asking/)).toBeVisible();
    await expect(page.getByText('Last 7 days: 41 let in, 12 declined, 2 left for an admin.')).toBeVisible();
    await page.getByLabel('Question').click();
    await page.getByRole('option', { name: 'Solve a small sum' }).click();
    await page.getByRole('button', { name: 'Preview message' }).click();
    await expect(page.getByText('7 + 5 = ?')).toBeVisible();
    await page.getByRole('button', { name: 'Create approval link' }).click();
    await expect(page.getByText('https://t.me/+AbCdEfGhIjKlMnOp')).toBeVisible();
    await noSideScroll(page);
    await header.scrollIntoViewIfNeeded();
    await shot(page.locator('[id="card-tg.members.join_requests"]'), `join-requests-${name}`);
    await page.getByRole('button', { name: /^Save/ }).first().click();
    await expect.poll(() => state.saved?.join_requests).toMatchObject({ enabled: true, method: 'math' });
  });
}

// ── Message log ──────────────────────────────────────────────────────────────────────────

test('discord message log: private channel button, what to log, saved', async ({ page }) => {
  await setup(page);
  let saved = null;
  const cfg = { warnings: {}, warn_ladder: { steps: [] }, auto_clean: {}, mod_log: {}, admin_alerts: {}, automod: {}, command_permissions: {},
    bot_policy: {}, anti_nuke: {}, emoji_reactions: {}, social_replies: {}, reports: {},
    message_log: { enabled: false, channel_id: null, log_deletes: true, log_edits: true, ignore_channel_ids: [] } };
  await page.route('**/api/guilds/101/moderation', (r) => {
    if (r.request().method() === 'PUT') { saved = r.request().postDataJSON(); return json(r, { ...cfg, ...saved }); }
    return json(r, cfg);
  });
  await page.goto('/guildizer/servers/101?tab=moderation&sub=Behavior');
  const card = page.getByRole('button', { name: /^Message log/ });
  if (!(await card.isVisible().catch(() => false))) await page.getByRole('button', { name: 'Behavior' }).or(page.getByRole('tab', { name: 'Behavior' })).first().click({ timeout: 20000 });
  await card.click();
  await page.getByLabel('Log deleted and edited messages').check();
  await page.getByLabel('Edited messages', { exact: true }).uncheck();
  await expect(page.getByLabel('Channels to leave out')).toBeVisible();
  await noSideScroll(page);
  await card.scrollIntoViewIfNeeded();
  await shot(page, 'message-log');
  await page.getByRole('button', { name: /^Save/ }).first().click();
  await expect.poll(() => saved?.message_log?.enabled).toBe(true);
  expect(saved.message_log.log_edits).toBe(false);
});

for (const [kind, url, api] of [['official', `/groups/${TG}`, `**/api/telegram-groups/${TG}/edit-log`], ['custom', '/bot/3/group/7', '**/api/bots/3/groups/7/edit-log']]) {
  test(`telegram-${kind} edited messages: switch, entries, save`, async ({ page }) => {
    const state = await setupTelegram(page, { automod: {} });
    await page.route(api, (r) => json(r, { entries: [{ id: 1, detail: `@sam: hello → https://scam.example/${'a'.repeat(120)}`, created_at: '2026-12-11T09:00:00' }] }));
    await page.goto(url);
    const card = page.getByRole('button', { name: /^Edited messages/ });
    await card.click({ timeout: 20000 });
    await page.getByLabel('Record edited messages').check();
    await expect(page.getByText(/@sam: hello → https/)).toBeVisible();
    await noSideScroll(page);
    await card.scrollIntoViewIfNeeded();
    await shot(page, `edit-log-${kind}`);
    await page.getByRole('button', { name: /^Save/ }).first().click();
    await expect.poll(() => state.saved?.edit_log?.enabled).toBe(true);
  });
}

// ── Ban appeals ──────────────────────────────────────────────────────────────────────────

const APPEALS = {
  open: [{ id: 5, user_id: '5500112233', name: '@sam_with_a_really_long_telegram_username', status: 'open', ban_reason: 'AutoMod: scam links',
    text: `My little brother had my phone.\n\nI'm sorry. ${'verylongword'.repeat(20)}`, created_at: '2026-12-11T09:00:00Z' }],
  decided: [{ id: 4, user_id: '1', name: '@kim', text: 'x', status: 'declined', reply: 'Third time.', created_at: '2026-12-01T09:00:00Z', decided_at: '2026-12-02T09:00:00Z' }],
};
async function appealsFlow(page, api, link, name) {
  const answers = [];
  await page.route(api, (r) => {
    if (r.request().method() === 'POST') { answers.push(r.request().postDataJSON()); return json(r, { ok: true }); }
    return json(r, { ...APPEALS, open: answers.length ? [] : APPEALS.open, link, kill_switch: false });
  });
  const card = page.getByRole('button', { name: /^Ban appeals/ });
  await card.click({ timeout: 20000 });
  await expect(page.getByText(/My little brother/)).toBeVisible();
  await expect(page.getByText(link)).toBeVisible();
  await noSideScroll(page);
  await card.scrollIntoViewIfNeeded();
  await shot(page, name);
  await page.locator('#main-content').or(page.locator('[id="card-tg.moderation.ban_appeals"]')).last().getByRole('button', { name: 'Accept', exact: true }).click();
  await page.getByLabel('Message to them (optional)').fill('Welcome back');
  await page.getByRole('button', { name: 'Accept and unban' }).click();
  await expect(page.getByText('No appeals waiting.')).toBeVisible();
  expect(answers).toEqual([{ decision: 'accept', reply: 'Welcome back' }]);
}

for (const [kind, url, api] of [['official', `/groups/${TG}`, /\/api\/telegram-groups\/-1009001\/appeals/], ['custom', '/bot/3/group/7', /\/api\/bots\/3\/groups\/7\/appeals/]]) {
  test(`telegram-${kind} ban appeals`, async ({ page }) => {
    await setupTelegram(page, { automod: {}, appeals: { enabled: true, wait_days: 21 } });
    await page.goto(`${url}?tab=moderation&sub=Reports`);
    await appealsFlow(page, api, `https://t.me/my_bot?start=appeal_${TG}`, `appeals-${kind}`);
    await expect(page.getByText('Wait 21 days')).toBeVisible();
  });
}

test('discord ban appeals', async ({ page }) => {
  await setup(page);
  const cfg = { warnings: {}, warn_ladder: { steps: [] }, auto_clean: {}, mod_log: {}, admin_alerts: {}, automod: {}, command_permissions: {},
    bot_policy: {}, anti_nuke: {}, emoji_reactions: {}, social_replies: {}, reports: {}, appeals: { enabled: true, dm_on_ban: true, question: '', wait_days: 30 } };
  await page.route('**/api/guilds/101/moderation', (r) => json(r, cfg));
  await page.route('**/api/guilds/101/reports**', (r) => json(r, { reports: [] }));
  await page.goto('/guildizer/servers/101?tab=moderation&sub=Reports');
  await appealsFlow(page, /\/api\/guilds\/101\/appeals/, 'https://telegizer.com/appeal/101', 'appeals-discord');
});

test('appeal page: sign in, write, send; the proof leaves the address bar', async ({ page }) => {
  await isolate(page);
  const sent = [];
  let state = { state: 'can', ban_reason: 'Spam links', question: '' };
  await page.route('**/api/appeals/101**', (r) => {
    if (r.request().method() === 'GET') return json(r, { server: { id: '101', name: 'BitgetWallet Pakistan', icon: null }, text_min: 10, text_max: 1000 });
    sent.push(r.request().postDataJSON());
    if (!r.request().url().endsWith('/state')) state = { state: 'open' };
    return json(r, { name: 'sam', ...state });
  });
  await page.goto('/appeal/101');
  await expect(page.getByRole('button', { name: 'Continue with Discord' })).toBeVisible({ timeout: 20000 });
  await noSideScroll(page);
  await shot(page, 'appeal-signin');
  await page.goto('about:blank');
  await page.goto('/appeal/101#t=proof');
  await expect(page.getByText('Ban reason: Spam links')).toBeVisible({ timeout: 20000 });
  expect(page.url()).not.toContain('proof');
  const send = page.getByRole('button', { name: 'Send appeal' });
  await expect(send).toBeDisabled();
  await page.getByRole('textbox').fill('I am sorry, please let me back in.');
  await shot(page, 'appeal-form');
  await send.click();
  await expect(page.getByText(/Your appeal was sent/)).toBeVisible();
  expect(sent[sent.length - 1]).toEqual({ token: 'proof', text: 'I am sorry, please let me back in.' });
});

test('appeal page: a server that takes no appeals', async ({ page }) => {
  await isolate(page);
  await page.route('**/api/appeals/102', (r) => json(r, { error: 'off' }, 404));
  await page.goto('/appeal/102');
  await expect(page.getByText(/doesn’t take ban appeals/)).toBeVisible({ timeout: 20000 });
});

// ── Social alerts: the same screen on Telegram (official + custom bot) and Discord ──────────

async function alertsFlow(page, base, { name, fill, sent, place }) {
  const rows = [{ id: 1, kind: 'rss', source: 'https://b.example/feed', name: 'A blog with a really long name that has to wrap somewhere', topic_id: 12,
    channel_id: '1', role_id: 'r1', template: '', active: false, failures: 5, last_error: "That website couldn't be found.", last_posted_at: ago(90) }];
  const calls = [];
  let refuse = true;
  await page.route(`**${base}/social-alerts**`, (r) => {
    const m = r.request().method();
    const path = new URL(r.request().url()).pathname.split('/social-alerts')[1];
    const body = r.request().postDataJSON?.() || null;
    if (m !== 'GET') calls.push([m, path, body]);
    if (m === 'POST' && !path) {
      if (refuse) { refuse = false; return json(r, { error: "That channel couldn't be found." }, 400); }
      rows.push({ ...rows[0], id: 2, kind: body.kind, name: 'My Channel', active: true, last_error: null, failures: 0, last_posted_at: null });
      return json(r, { alert: rows[1] }, 201);
    }
    if (m === 'DELETE') { rows.shift(); return json(r, { ok: true }); }
    if (m !== 'GET') return json(r, { ok: true });
    return json(r, { alerts: rows, limit: 1, kinds: ['youtube', 'rss', 'x'], has_x_key: false, kill_switch: false,
      default_templates: { youtube: '{name} posted a new video: {title}\n{link}', rss: 'New from {name}: {title}\n{link}', x: '{name} posted on X:\n{link}' } });
  });
  return async () => {
    await expect(page.getByRole('heading', { name: 'Social alerts' })).toBeVisible({ timeout: 20000 });
    await expect(page.getByText('Paused. Switch it on to try again.')).toBeVisible();
    await page.getByRole('button', { name: 'Send test' }).click();
    await expect(page.getByText('Test message sent')).toBeVisible();

    await page.getByRole('button', { name: 'Add alert' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Follow').click();
    await page.getByRole('option', { name: 'X account' }).click();
    await expect(dialog.getByRole('link', { name: 'under Campaigns' })).toBeVisible();        // only when there's no platform key either
    await expect(dialog.getByRole('button', { name: 'Add alert' })).toBeDisabled();
    await dialog.getByLabel('Follow').click();
    await page.getByRole('option', { name: 'YouTube channel' }).click();
    await dialog.getByLabel('Channel link or @name').fill('@mychannel');
    await fill(dialog);
    await noSideScroll(page);
    await shot(page, `${name}-form`);
    await dialog.getByRole('button', { name: 'Add alert' }).click();
    await expect(dialog.getByText("That channel couldn't be found.")).toBeVisible();      // what was typed stays
    await dialog.getByRole('button', { name: 'Add alert' }).click();
    await expect(dialog).toBeHidden();
    await expect(page.getByText('My Channel')).toBeVisible();
    expect(calls.filter((c) => c[1] === '').pop()[2]).toMatchObject({ kind: 'youtube', source: '@mychannel', ...sent });

    await expect(page.getByRole('button', { name: 'Add alert' })).toBeDisabled();
    await expect(page.getByText(`Your plan includes 1 active alert per ${place}. Pro includes 10.`)).toBeVisible();
    await noSideScroll(page);
    await shot(page, name);
    await page.getByRole('button', { name: /^Delete A blog/ }).click();
    await page.getByRole('dialog').getByRole('button', { name: 'Delete' }).click();
    await expect(page.getByText(/^A blog with/)).toBeHidden();
    expect(calls.pop()[0]).toBe('DELETE');
  };
}

for (const [kind, url, base] of [
  ['official', `/groups/${encodeURIComponent(TG)}?tab=automation&sub=Social%20Alerts`, `/api/telegram-groups/${TG}`],
  ['custom', '/bot/3/group/7?tab=automation&sub=Social%20Alerts', '/api/bots/3/groups/7'],
]) {
  test(`social alerts, ${kind} Telegram bot: add, plan limit, test, delete`, async ({ page }) => {
    await setupTelegram(page, {});
    await page.route('**/forum-topics', (r) => json(r, { topics: [{ thread_id: 12, name: 'News' }] }));
    const flow = await alertsFlow(page, base, {
      name: `social-alerts-${kind}`, place: 'group', sent: { topic_id: 12 },
      fill: async (dialog) => {
        await dialog.getByText('Main group chat', { exact: true }).click();
        await page.getByRole('option', { name: /News/ }).click();
      },
    });
    await page.goto(url);
    await flow();
  });
}

test('social alerts, Discord: add, plan limit, test, delete', async ({ page }) => {
  await setup(page);
  const flow = await alertsFlow(page, '/api/guilds/101', {
    name: 'social-alerts-discord', place: 'server', sent: { channel_id: '2', role_id: 'r1' },
    fill: async (dialog) => {
      await expect(dialog.getByRole('button', { name: 'Add alert' })).toBeDisabled();
      await dialog.getByLabel('Post in').click();
      await page.getByRole('option', { name: '# support' }).click();
      await dialog.getByLabel('Mention a role (optional)').click();
      await page.getByRole('option', { name: '@Moderator' }).click();
    },
  });
  await page.goto('/guildizer/servers/101?tab=Automation&sub=Social%20Alerts');
  await flow();
});

// ── Giveaways: the same screen on Telegram (official + custom bot) and Discord ──────────────

async function giveawaysFlow(page, base, { name, fill, sent }) {
  const done = { id: 1, prize: 'A very long prize name that keeps going: 3 months of Discord Nitro plus a t-shirt', winner_count: 2, min_level: 0, channel_id: '1',
    role_id: '', status: 'ended', entries: 48, ends_at: ago(90), ended_at: ago(89), winners: [{ id: '11', name: '@sam' }, { id: '12', name: 'Kim with a surprisingly long display name' }] };
  const rows = [done];
  const calls = [];
  await page.route(`**${base}/giveaways**`, (r) => {
    const path = new URL(r.request().url()).pathname.split('/giveaways')[1];
    if (r.request().method() === 'GET') return json(r, { giveaways: rows, limit: 1, kill_switch: false });
    const body = r.request().postDataJSON?.() || null;
    calls.push([path, body]);
    if (!path) rows.unshift({ ...done, ...body, id: 2, status: 'active', entries: 1, winners: [], ends_at: ago(-600) });
    if (path === '/1/reroll') done.winners = [{ id: '13', name: '@alex' }, done.winners[1]];
    if (path === '/2/cancel') rows[0].status = 'cancelled';
    return json(r, { ok: true }, path ? 200 : 201);
  });
  return async () => {
    await expect(page.getByRole('heading', { name: 'Giveaways' }).or(page.getByRole('button', { name: /^Giveaways/ })).first()).toBeVisible({ timeout: 20000 });
    await expect(page.getByText('No giveaway is running.')).toBeVisible();
    await page.getByRole('button', { name: 'New giveaway' }).click();
    const dialog = page.getByRole('dialog');
    const post = dialog.getByRole('button', { name: 'Post giveaway' });
    await expect(post).toBeDisabled();
    await dialog.getByLabel('Prize').fill('100 USDT');
    await dialog.getByLabel('Winners').fill('40');
    await expect(dialog.getByText('1 to 20')).toBeVisible();
    await dialog.getByLabel('Winners').fill('3');
    await fill(dialog);
    await dialog.getByLabel('Minimum level (optional)').fill('2');
    await noSideScroll(page);
    await shot(page, `${name}-form`);
    await post.click();
    await expect(dialog).toBeHidden();
    expect(calls[0][1]).toMatchObject({ prize: '100 USDT', winner_count: 3, minutes: 1440, min_level: 2, ...sent });
    await expect(page.getByRole('button', { name: 'New giveaway' })).toBeDisabled();
    await page.getByRole('button', { name: 'Pick someone instead of @sam' }).click();
    await page.getByRole('button', { name: 'Pick new winner' }).click();
    await expect(page.getByText('@alex')).toBeVisible();
    expect(calls[1]).toEqual(['/1/reroll', { user_id: '11' }]);
    await noSideScroll(page);
    await shot(page, name);
    await page.locator('#main-content').getByRole('button', { name: 'Cancel', exact: true }).click();
    await page.getByRole('button', { name: 'Cancel giveaway' }).click();
    await expect(page.getByText('No giveaway is running.')).toBeVisible();
  };
}

for (const [kind, url, base] of [
  ['official', `/groups/${encodeURIComponent(TG)}?tab=community&sub=Giveaways`, `/api/telegram-groups/${TG}`],
  ['custom', '/bot/3/group/7?tab=community&sub=Giveaways', '/api/bots/3/groups/7'],
]) {
  test(`giveaways, ${kind} Telegram bot: start, reroll, cancel`, async ({ page }) => {
    await setupTelegram(page, {});
    await page.route('**/forum-topics', (r) => json(r, { topics: [{ thread_id: 12, name: 'News' }] }));
    const flow = await giveawaysFlow(page, base, {
      name: `giveaways-${kind}`, sent: { topic_id: 12 },
      fill: async (dialog) => {
        await dialog.getByText('Main group chat', { exact: true }).click();
        await page.getByRole('option', { name: /News/ }).click();
      },
    });
    await page.goto(url);
    await flow();
  });
}

test('giveaways, Discord: start, reroll, cancel', async ({ page }) => {
  await setup(page);
  const flow = await giveawaysFlow(page, '/api/guilds/101', {
    name: 'giveaways-discord', sent: { channel_id: '2', role_id: 'r2' },
    fill: async (dialog) => {
      await dialog.getByLabel('Post in').click();
      await page.getByRole('option', { name: '# support' }).click();
      await dialog.getByLabel('Who can enter').click();
      await page.getByRole('option', { name: 'Only @Verified' }).click();
    },
  });
  await page.goto('/guildizer/servers/101?tab=Engagement&sub=Giveaways');
  await flow();
});

// ── Suggestions, birthdays and live counters ────────────────────────────────────────────────

const LONG = 'Could we have a separate place for trading screenshots, because the main chat gets hard to follow when everyone posts theirs at once?';

async function stubExtras(page, base, extra) {
  const sug = { settings: { enabled: false, ...extra.where }, kill_switch: false, suggestions: [
    { id: 1, name: '@sam', text: LONG, status: 'open', reply: '', up: 12, down: 3, created_at: ago(50) },
    { id: 2, name: 'Kim with a surprisingly long display name', text: 'Pin the rules', status: 'approved', reply: 'Done last week', up: 4, down: 0, created_at: ago(900) }] };
  const bday = { settings: { enabled: false, hour: 9, message: '', ...extra.where, ...extra.birthday }, timezone: 'Asia/Karachi', total: 12, kill_switch: false,
    default_message: '🎂 Happy birthday {names}! Have a great day.',
    upcoming: [{ id: 1, name: '@sam', date: '11 December', days: 0 }, { id: 2, name: 'Averyveryverylongunbrokenusernamethatkeepsgoingandgoing', date: '29 February', days: 80 }] };
  const calls = [];
  const handle = (d) => (r) => {
    const req = r.request();
    if (req.method() === 'GET') return json(r, d);
    const body = req.postDataJSON();
    calls.push([req.method(), new URL(req.url()).pathname.replace(base, ''), body]);
    if (req.method() === 'PUT') d.settings = { ...d.settings, ...body };
    else sug.suggestions[0] = { ...sug.suggestions[0], status: 'approved', reply: body.reply };
    return json(r, { ok: true });
  };
  await page.route(`**${base}/suggestions**`, handle(sug));
  await page.route(`**${base}/birthdays`, handle(bday));
  return calls;
}

async function suggestionsFlow(page, calls, name, pick, sent) {
  await expect(page.getByRole('heading', { name: 'Suggestions' }).or(page.getByRole('button', { name: /^Suggestions/ })).first()).toBeVisible({ timeout: 20000 });
  await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeHidden();
  await page.getByLabel('Take suggestions').check();
  await pick();
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect.poll(() => calls[0]?.[2]).toMatchObject({ enabled: true, ...sent });
  await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeHidden();
  await page.getByRole('button', { name: 'Approve' }).click();
  await page.getByLabel('Reply (optional)').fill('Starts Monday');
  await page.getByRole('button', { name: 'Approve suggestion' }).click();
  await expect(page.getByText('No open suggestions.')).toBeVisible();
  expect(calls[1]).toEqual(['POST', '/suggestions/1', { decision: 'approve', reply: 'Starts Monday' }]);
  await noSideScroll(page);
  await shot(page, `suggestions-${name}`);
}

async function birthdaysFlow(page, calls, name, pick, sent) {
  await expect(page.getByRole('heading', { name: 'Birthdays' }).or(page.getByRole('button', { name: /^Birthdays/ })).first()).toBeVisible({ timeout: 20000 });
  await page.getByLabel('Congratulate members').check();
  await pick();
  await page.getByLabel('Post at').click();
  await page.getByRole('option', { name: '18:00' }).click();
  await noSideScroll(page);
  await shot(page, `birthdays-${name}`);
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect.poll(() => calls.at(-1)?.[2]).toMatchObject({ enabled: true, hour: 18, ...sent });
  await expect(page.getByText('11 December · Today')).toBeVisible();
}

for (const [kind, url, base] of [
  ['official', `/groups/${encodeURIComponent(TG)}`, `/api/telegram-groups/${TG}`],
  ['custom', '/bot/3/group/7', '/api/bots/3/groups/7'],
]) {
  test(`suggestions and birthdays, ${kind} Telegram bot`, async ({ page }) => {
    await setupTelegram(page, {});
    await page.route('**/forum-topics', (r) => json(r, { topics: [{ thread_id: 12, name: 'News' }] }));
    const calls = await stubExtras(page, base, { where: { topic_id: null } });
    const pick = async () => {
      await page.getByText('Main group chat', { exact: true }).click();
      await page.getByRole('option', { name: /News/ }).click();
    };
    await page.goto(`${url}?tab=community&sub=Suggestions`);
    await suggestionsFlow(page, calls, kind, pick, { topic_id: 12 });
    await page.goto(`${url}?tab=community&sub=Birthdays`);
    await birthdaysFlow(page, calls, kind, pick, { topic_id: 12 });
  });
}

test('suggestions and birthdays, Discord', async ({ page }) => {
  await setup(page);
  const calls = await stubExtras(page, '/api/guilds/101', { where: { channel_id: '' }, birthday: { role_id: '', timezone: 'UTC' } });
  const channel = async () => {
    await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeDisabled();
    await page.getByLabel('Post in').click();
    await page.getByRole('option', { name: '# support' }).click();
  };
  await page.goto('/guildizer/servers/101?tab=Engagement&sub=Suggestions');
  await suggestionsFlow(page, calls, 'discord', channel, { channel_id: '2' });
  await page.goto('/guildizer/servers/101?tab=Engagement&sub=Birthdays');
  await birthdaysFlow(page, calls, 'discord', async () => {
    await channel();
    await page.getByLabel('Role for the day').click();
    await page.getByRole('option', { name: '@Verified' }).click();
  }, { channel_id: '2', role_id: 'r2' });
});

test('live counters, Discord: add, fix, remove', async ({ page }) => {
  await setup(page);
  const rows = [{ id: 1, kind: 'members', role_id: '', label: 'Members', value: 1204, problem: 'The bot needs Manage Channels, View Channels and Connect.' }];
  const calls = [];
  await page.route('**/api/guilds/101/counters**', (r) => {
    const req = r.request();
    const p = new URL(req.url()).pathname.split('/counters')[1];
    if (req.method() !== 'GET') calls.push([req.method(), p, req.postDataJSON?.() || null]);
    if (req.method() === 'POST' && !p) rows.push({ id: 2, value: 12, problem: '', label: 'Verified', kind: 'role', role_id: 'r2' });
    if (p === '/1/retry') rows[0].problem = '';
    if (req.method() === 'DELETE') rows.shift();
    return json(r, { counters: rows, limit: 5, kill_switch: false });
  });
  await page.goto('/guildizer/servers/101?tab=Engagement&sub=Counters');
  await expect(page.getByText('Members: 1,204', { exact: true })).toBeVisible({ timeout: 20000 });
  await shot(page, 'counters-problem');
  await page.getByRole('button', { name: 'Try again' }).click();
  await expect(page.getByText(/It stopped updating/)).toBeHidden();
  await page.getByRole('button', { name: 'Add counter' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByText('The channel will look like “Members: 1,204”.')).toBeVisible();
  await dialog.getByLabel('Count').click();
  await page.getByRole('option', { name: 'Members with a role' }).click();
  await expect(dialog.getByRole('button', { name: 'Add counter' })).toBeDisabled();
  await dialog.getByLabel('Role', { exact: true }).click();
  await page.getByRole('option', { name: '@Verified' }).click();
  await shot(page, 'counters-form');
  await dialog.getByRole('button', { name: 'Add counter' }).click();
  await expect(page.getByText('Verified: 12')).toBeVisible();
  expect(calls[1]).toEqual(['POST', '', { kind: 'role', role_id: 'r2', label: '' }]);
  await page.getByRole('button', { name: 'Remove Members' }).click();
  await page.getByRole('button', { name: 'Remove counter' }).click();
  await expect(page.getByText('Members: 1,204', { exact: true })).toBeHidden();
  await noSideScroll(page);
});

// ── A group run by a custom bot opens the page that bot reads ───────────────────────────────

test('custom-bot group: the list opens the bot page, the official page points there', async ({ page }) => {
  await setupTelegram(page, { automod: {} });
  const custom_page = { bot_id: 3, group_id: 7, bot_username: 'my_community_guard_bot' };
  const group = { id: 41, telegram_group_id: TG, title: 'My Crypto Community', group_name: 'My Crypto Community', username: 'mcc', bot_status: 'active',
    linked_via_bot_type: 'custom', linked_bot_id: 5, linked_bot_username: 'my_community_guard_bot', member_count: 1200, access_role: 'owner', custom_page };
  await page.route('**/api/telegram-groups', (r) => json(r, { groups: [group] }));
  await page.route(`**/api/official-groups/${TG}/settings`, (r) => json(r, { settings: { automod: {} }, group, owner_plan: 'pro', access_role: 'owner' }));
  await page.goto(`/groups/${TG}`);
  const notice = page.getByRole('alert').filter({ hasText: '@my_community_guard_bot runs this group' });
  await expect(notice).toBeVisible({ timeout: 20000 });
  await noSideScroll(page);
  await shot(page, 'custom-bot-notice');
  await notice.getByRole('link', { name: 'Open its page' }).click();
  await expect(page).toHaveURL(/\/bot\/3\/group\/7$/);
  await expect(notice).toHaveCount(0);
  await page.goto('/groups');
  await page.locator('.MuiCard-root', { hasText: 'My Crypto Community' }).getByRole('button', { name: 'Settings', exact: true }).click({ timeout: 20000 });
  await expect(page).toHaveURL(/\/bot\/3\/group\/7/);
});

// ── Telegizer-wide spam list: group card (official + custom bot) and the admin review queue ──

const FLAGGED = [
  { id: 11, user_id: '6600112233', name: '@airdrop_claim_support_official_2026_bonus', status: 'suspected', owner_count: 4,
    last_signal_at: '2026-12-11T09:00:00', your_mark: null },
  { id: 12, user_id: '6600445566', name: '', status: 'confirmed', owner_count: 6, last_signal_at: '2026-12-10T09:00:00', your_mark: 'automod' },
];

async function spamListFlow(page, api) {
  const calls = [];
  await page.route(api, (r) => {
    const { pathname } = new URL(r.request().url());
    if (r.request().method() === 'POST') { calls.push([pathname.split('/').slice(-2).join('/'), r.request().postDataJSON()]); return json(r, { ok: true, status: 'reported' }, 201); }
    return json(r, { kill_switch: false, taking_part: true, auto_ban: false, is_owner: true, min_owners: 3, window_days: 30, flagged: FLAGGED });
  });
  return { calls, run: async (state) => {
    // The expand arrow, not the row's centre: on a phone the help icon sits there.
    const header = page.locator('[id="card-tg.moderation.spam_list"] .MuiAccordionSummary-expandIconWrapper');
    await header.click({ timeout: 20000 });
    await expect(page.getByText('@airdrop_claim_support_official_2026_bonus')).toBeVisible();
    await expect(page.getByText(/Banned for spam by 4 group owners/)).toBeVisible();
    await expect(page.getByText(/Confirmed by a Telegizer reviewer/)).toBeVisible();
    await noSideScroll(page);
    await header.scrollIntoViewIfNeeded();
    await shot(page, `spam-list-${test.info().title.split(' ')[0]}`);

    await page.getByRole('button', { name: 'Report a spammer' }).click();
    await page.getByRole('textbox', { name: 'User ID', exact: true }).fill('x 4242');
    await expect(page.getByRole('button', { name: 'Send report' })).toBeDisabled();  // a note is required
    await page.getByLabel('What did they do?').fill('DMs members fake airdrop links');
    await page.getByRole('button', { name: 'Send report' }).click();
    await expect.poll(() => calls.find((c) => c[0] === 'spam-list/report')?.[1]).toEqual({ user_id: '4242', note: 'DMs members fake airdrop links' });

    await page.getByRole('button', { name: 'Ban here' }).first().click();
    await page.getByRole('dialog').getByRole('button', { name: 'Ban here' }).click();
    await expect.poll(() => calls.some((c) => c[0] === '11/ban')).toBe(true);

    await page.getByLabel('Remove confirmed spammers', { exact: true }).check();
    await page.getByRole('button', { name: /^Save/ }).first().click();
    await expect.poll(() => state.saved?.spam_list?.auto_ban).toBe(true);
  } };
}

for (const [kind, url, api] of [['official', `/groups/${TG}`, /\/api\/telegram-groups\/-1009001\/spam-list/], ['custom', '/bot/3/group/7', /\/api\/bots\/3\/groups\/7\/spam-list/]]) {
  test(`telegram-${kind} spam list`, async ({ page }) => {
    const state = await setupTelegram(page, { automod: {}, spam_list: { enabled: true, auto_ban: false } });
    const flow = await spamListFlow(page, api);
    await page.goto(url);
    await flow.run(state);
  });
}

test('admin spam list review', async ({ page }) => {
  await setup(page);
  const me = { id: 1, email: 'e2e@example.com', email_verified: true, role: 'user', subscription_tier: 'pro', is_admin: true,
    admin_role: 'moderator', admin_permissions: ['moderation.view', 'moderation.manage'] };
  await page.route('**/api/auth/me', (r) => json(r, { user: me }));
  const decided = [];
  await page.route(/\/api\/admin\/spam-list/, (r) => {
    const { pathname } = new URL(r.request().url());
    if (r.request().method() === 'POST') { decided.push([pathname, r.request().postDataJSON()]); return json(r, { entry: {} }); }
    if (/\/spam-list\/11$/.test(pathname)) {
      return json(r, { entry: { ...FLAGGED[0], applied_count: 0, review_note: '' }, evidence: [
        { kind: 'automod', reason: 'AutoMod: promotional detection', group: 'Crypto Signals VIP', owner: 'owner1@example.com', owner_id: 3, counts: true, created_at: '2026-12-11T09:00:00' },
        { kind: 'admin', reason: '/ban scam DMs to members '.repeat(4), group: 'NFT Hub', owner: 'owner2@example.com', owner_id: 4, counts: true, created_at: '2026-12-10T09:00:00' },
        { kind: 'vouch', reason: 'Known member, false alarm', group: 'Trading Room', owner: 'owner3@example.com', owner_id: 5, counts: false, created_at: '2026-12-09T09:00:00' },
      ] });
    }
    return json(r, { entries: [{ ...FLAGGED[0], reviewed_at: null }], total: 1, page: 1, per_page: 30,
      counts: { reported: 2, suspected: 1, confirmed: 7, cleared: 1 }, min_owners: 3, kill_switch: false });
  });
  await page.goto('/admin/access/spam-list');
  await expect(page.getByRole('tab', { name: 'To review (3)' })).toBeVisible({ timeout: 20000 });
  await noSideScroll(page);
  await shot(page, 'spam-list-admin');
  await page.getByRole('button', { name: 'Review' }).click();
  await expect(page.getByText('1 owner marked this person as not a spammer.')).toBeVisible();
  const confirmBtn = page.getByRole('button', { name: 'Confirm spammer' });
  await expect(confirmBtn).toBeDisabled();
  await page.getByLabel('Review note').fill('Checked: airdrop scam in 4 groups');
  await shot(page, 'spam-list-admin-review');
  await confirmBtn.click();
  await expect.poll(() => decided[0]).toEqual(['/api/admin/spam-list/11/confirm', { note: 'Checked: airdrop scam in 4 groups' }]);
});

// ── Private welcome DM: offered on official-page groups too (same welcome code on both bots) ──
test('telegram-official: private welcome DM card is there and saves', async ({ page }) => {
  const state = await setupTelegram(page, { welcome: { enabled: true, message: 'Hi {first_name}' } });
  await page.goto(`/groups/${TG}?tab=members&sub=Welcome`);
  const header = page.getByRole('button', { name: /^Private welcome DM/ });
  await header.click({ timeout: 20000 });
  await expect(page.getByText(/started @telegizer_bot in Telegram/)).toBeVisible();
  await page.getByLabel('Send DM to new members').check();
  await page.getByLabel('DM message').fill('Welcome to {group_name}! Read the pinned post first.');
  await header.scrollIntoViewIfNeeded();
  await shot(page, 'official-welcome-dm');
  await page.getByRole('button', { name: /^Save/ }).first().click();
  await expect.poll(() => state.saved?.welcome?.dm_enabled).toBe(true);
  expect(state.saved.welcome.dm_message).toContain('{group_name}');
  await noSideScroll(page);
});
