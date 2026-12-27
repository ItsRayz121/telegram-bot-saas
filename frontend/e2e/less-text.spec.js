// Short screens (help behind "?"), people's pictures, no sideways scroll. Official and custom groups, and Discord.
//   npm run e2e:build && npx playwright test e2e/less-text.spec.js --project=desktop
const { test, expect } = require('@playwright/test');
const path = require('path');
const { setup, json, ago, GUILD } = require('./discord-stubs');

const TG = '-1009001';
const PIC = `data:image/svg+xml;base64,${Buffer.from('<svg xmlns="http://www.w3.org/2000/svg" width="96" height="96"><rect width="96" height="96" fill="#7c5cd6"/><circle cx="48" cy="40" r="18" fill="#fff"/></svg>').toString('base64')}`;
const WIDTHS = [375, 768, 1440];
const shot = async (page, name) => { await page.waitForTimeout(400); await page.screenshot({ path: path.join(__dirname, '__parity__', `less-${name}.png`), fullPage: true }); };
// Nothing may stick out: neither the page nor a scroll box inside it.
const fits = async (page) => {
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(1);
  const boxes = await page.evaluate(() => [...document.querySelectorAll('.MuiTableContainer-root')].filter((e) => e.scrollWidth - e.clientWidth > 1).map((e) => `${e.scrollWidth}>${e.clientWidth}`));
  expect(boxes).toEqual([]);
};
const oneLine = async (a, b) => {
  const [x, y] = [await a.boundingBox(), await b.boundingBox()];
  expect(Math.abs((x.y + x.height / 2) - (y.y + y.height / 2))).toBeLessThan(14);
};
test.beforeEach(({}, info) => { test.skip(info.project.name !== 'desktop', 'sets its own widths'); });

const members = [1, 2, 3].map((i) => ({ id: i, telegram_user_id: `${i}`, first_name: `Member ${i}`, username: `m${i}`, xp: 600 - i * 90, level: 7 - i, role: 'Member' }));
Object.assign(members[0], { first_name: 'Muhammad Abdurrahman Al-Farooqi', username: 'a_very_long_telegram_username_32', role: 'Community Champion',
  is_verified: true, is_muted: true, is_admin: true, active_warnings: 2, wallet_address: '0x52908400098527886E0F7030069857D2E4169EE7' });
const pics = (page) => page.route('**/api/photos?*', (r) => json(r, { photos: Object.fromEntries(new URL(r.request().url()).searchParams.get('keys').split(',').map((k) => [k, PIC])), pending: [] }));

// One finished campaign: three people on the board, two of them winners.
const people = [1, 2, 3].map((i) => ({ telegram_user_id: `90${i}`, telegram_username: i === 3 ? null : `member_with_a_long_name_${i}`, user_id: `90${i}`, username: `member_with_a_long_name_${i}`, avatar_url: PIC }));
const board = { total_participants: 3, reward_xp: 10, entries: people.map((p, i) => ({ ...p, rank: i + 1, verified_count: 3 - i, xp_earned: 30 - i * 10, first_verified_at: ago(500) })) };
const subs = people.map((p, i) => ({ ...p, id: i + 1, status: 'verified', payload: {}, proof: {}, created_at: ago(600) }));
const campaign = { id: 9, title: 'Alpha quiz', type: 'proof_collection', status: 'closed', reward_xp: 10, tasks: [], custom_fields: [], settings: { winners: people.slice(0, 2) } };
const review = { items: subs, submissions: subs, total: 3, pending_total: 0, page: 1, pages: 1, campaigns: [] };
const shown = (scope) => scope.locator(`img[src="${PIC}"]`);

// The three campaign lists of a workspace: results (winners + leaderboard), submissions, review queue.
const campaignLists = async (page, url, name) => {
  for (const w of WIDTHS) {
    await page.setViewportSize({ width: w, height: 900 });
    await page.goto(`${url}/campaigns/9?tab=results`);
    await expect(shown(page.getByRole('table', { name: 'Campaign leaderboard' }))).toHaveCount(3);
    const winners = page.getByRole('alert').filter({ hasText: 'Winners:' });
    await expect(shown(winners)).toHaveCount(2);
    await expect(winners).toContainText('@member_with_a_long_name_1');
    await fits(page); await shot(page, `${name}-results-${w}`);
    await page.goto(`${url}/campaigns/9?tab=submissions`);
    await expect(shown(w < 900 ? page.getByRole('list', { name: 'Submissions' }) : page.locator('tbody'))).toHaveCount(3);
    await fits(page); await shot(page, `${name}-submissions-${w}`);
    await page.goto(`${url}/campaigns/review?status=all`);
    await expect(page.getByText('@member_with_a_long_name_1').first()).toBeVisible();
    await expect(shown(page.getByRole('list', { name: 'Submissions' }))).toHaveCount(3);
    await fits(page);
  }
};

for (const [side, url, base] of [
  ['official', `/groups/${TG}`, `**/api/telegram-groups/${TG}`],
  ['custom', '/bot/4/group/7', '**/api/bots/4/groups/7'],
]) {
  test(`Telegram ${side}: short screens that fit`, async ({ page }) => {
    test.setTimeout(150000);
    await setup(page);
    await pics(page);
    const group = { id: 7, telegram_group_id: TG, title: 'My Crypto Community', group_name: 'My Crypto Community' };
    const serve = (r) => json(r, { settings: {}, group, access_role: 'owner', owner_plan: 'pro' });
    await page.route(`**/api/official-groups/${TG}/settings`, serve);
    await page.route('**/api/bots/4/groups/7/settings', serve);
    for (const b of [base, `**/api/official-groups/${TG}`]) {
      await page.route(`${b}/leaderboard*`, (r) => json(r, { members, total: 3, leaderboard: members }));
      await page.route(`${b}/members*`, (r) => json(r, { members, total: 3, pages: 1 }));
      await page.route(`${b}/invite-links*`, (r) => json(r, { invite_links: [{ id: 1, name: 'Twitter campaign', invite_link: 'https://t.me/+abc', joins_total: 12, uses_count: 12, is_active: true, created_by_username: 'fazal' }] }));
    }
    await page.route('**/insights/warnings-summary*', (r) => json(r, { active_records: 9, members_with_active: 6, members_with_multiple: 2, max_active_per_member: 3, issued_in_period: 14, issued_members_in_period: 8,
      series: [{ date: '2026-12-20', count: 2 }, { date: '2026-12-21', count: 5 }], by_reason: [{ label: 'Links', count: 5 }], by_issuer: { Automation: 7, Moderator: 2 },
      escalation: { steps: [{ at_warning: 3, label: 'muted 1h' }, { at_warning: 5, label: 'banned 1d' }] } }));
    await page.route('**/insights/warnings-members*', (r) => json(r, { members: [], total: 0, pages: 1 }));
    await page.route(`**/api/telegram-groups/${TG}/team`, (r) => json(r, { enabled: true, direct_enabled: true, max_members: 10, invites: [], inherited: [],
      members: [{ user_id: 5, full_name: 'Ali Raza Khan Community Manager', email: 'ali.raza.with.a.long.address@example.com', role: 'manager', telegram_user_id: '11' }], invitations: [] }));
    await page.route(`**/api/telegram-groups/${TG}/team/admins`, (r) => json(r, { supported: true, bot_username: 'gate_bot', bot_official: side === 'official', admins: [
      { telegram_user_id: '11', name: 'Ali Raza Khan Community Manager', username: 'ali_raza_the_manager', status: 'administrator', bot_started: true },
      { telegram_user_id: '12', name: 'Finn', username: 'finn', status: 'administrator', bot_started: false }] }));

    for (const w of WIDTHS) {
      await page.setViewportSize({ width: w, height: 900 });
      await page.goto(`${url}?tab=settings&sub=${encodeURIComponent('Team Access')}`);
      await expect(page.getByText('Finn').first()).toBeVisible();
      await expect(page.getByText('Bot-ready admins')).toHaveCount(0);
      await expect(page.locator(`img[src="${PIC}"]`).first()).toBeVisible();
      await fits(page); await shot(page, `${side}-team-${w}`);

      await page.goto(`${url}?tab=analytics&sub=Warnings`);
      const issued = page.getByText('Issued · last 30 days');
      await expect(issued).toBeVisible();
      const period = page.getByText('30 days', { exact: true }).first();
      expect((await period.boundingBox()).y).toBeLessThan((await issued.boundingBox()).y);
      await expect(page.getByText(/not period-limited|Most held by one/)).toHaveCount(0);
      await fits(page); await shot(page, `${side}-warnings-${w}`);

      await page.goto(`${url}?tab=analytics&sub=Members`);
      const crm = page.getByRole('button', { name: 'CRM' }).or(page.getByRole('link', { name: 'CRM' })).first();
      await expect(crm).toBeVisible();
      await oneLine(crm, page.getByRole('button', { name: /^Export/ }).first());
      await expect(page.getByText('Muhammad Abdurrahman Al-Farooqi').first()).toBeVisible();
      await fits(page);
      // Nothing is lost: what the narrow table leaves out is in the row's details.
      const heads = page.getByRole('columnheader');
      if (w >= 600) await expect(heads).toHaveCount(w === 768 ? 5 : 8);
      await page.getByRole('button', { name: /more details/i }).first().click();
      for (const t of ['Community Champion', '0x529084…169EE7']) await expect(page.getByText(t).first()).toBeVisible();
      if (w === 768) await expect(page.getByText('Level', { exact: true })).toBeVisible();
      await fits(page); await shot(page, `${side}-members-${w}`);

      await page.goto(`${url}?tab=community&sub=${encodeURIComponent('Invite Links')}`);
      const create = page.getByRole('button', { name: 'Create link' }).first();
      await expect(create).toBeVisible();
      await oneLine(create, page.getByText('Invite links', { exact: true }).last());
      await fits(page); await shot(page, `${side}-invites-${w}`);
    }
  });
}

for (const [side, url, base] of [
  ['official', `/groups/${TG}`, `**/api/telegram-groups/${TG}`],
  ['custom', '/bot/4/group/7', '**/api/bots/4/groups/7'],
]) {
  test(`Telegram ${side}: campaign lists have pictures`, async ({ page }) => {
    test.setTimeout(150000);
    await setup(page); await pics(page);
    const serve = (r) => json(r, { settings: {}, group: { id: 7, telegram_group_id: TG, title: 'G', group_name: 'G' }, access_role: 'owner', owner_plan: 'pro' });
    await page.route(`**/api/official-groups/${TG}/settings`, serve);
    await page.route('**/api/bots/4/groups/7/settings', serve);
    await page.route(`${base}/campaigns/9`, (r) => json(r, { campaign }));
    await page.route(`${base}/campaigns/9/submissions*`, (r) => json(r, { submissions: subs }));
    await page.route(`${base}/campaigns/9/leaderboard*`, (r) => json(r, board));
    await page.route(`${base}/engagement/queue*`, (r) => json(r, review));
    await campaignLists(page, url, side);
  });
}

test('Discord: campaign lists have pictures', async ({ page }) => {
  test.setTimeout(150000);
  await setup(page);
  let asked = 0;
  await page.route('**/api/photos?*', (r) => { asked += 1; return json(r, { photos: {}, pending: [] }); });
  const base = `**/api/guilds/${GUILD.id}`;
  await page.route(base, (r) => json(r, { ...GUILD, is_pro: true, plan: 'pro' }));
  await page.route(`${base}/campaigns/9`, (r) => json(r, campaign));
  await page.route(`${base}/campaigns/9/submissions*`, (r) => json(r, { submissions: subs }));
  await page.route(`${base}/campaigns/9/leaderboard*`, (r) => json(r, board));
  await page.route(`${base}/campaign-workspace/queue*`, (r) => json(r, review));
  await campaignLists(page, `/guildizer/servers/${GUILD.id}`, 'discord');
  expect(asked).toBe(0);          // Discord ids never go to the Telegram picture endpoint
});

test('Participant page: pictures for people who took part, letters for everyone else', async ({ page }) => {
  await setup(page);
  const asked = [];
  await page.route('**/api/photos?*', (r) => { const q = new URL(r.request().url()).searchParams; asked.push(q.get('scope'));
    return json(r, { photos: Object.fromEntries(q.get('keys').split(',').map((k) => [k, k === 'u:902' ? null : PIC])), pending: [] }); });
  let mine = [];
  await page.route('**/api/engagement/campaigns/9', (r) => json(r, { campaign: { ...campaign, is_open: false, my_submissions: mine, my_submission: mine[0] || null } }));
  await page.route('**/api/engagement/campaigns/9/leaderboard*', (r) => json(r, { ...board, me: null }));
  await page.setViewportSize({ width: 375, height: 900 });
  await page.goto('/task/9');
  const pic = page.locator('.MuiAvatar-root', { hasText: 'M' });
  await expect(page.getByText('@member_with_a_long_name_1')).toBeVisible();
  await expect(pic).toHaveCount(2);
  expect(asked).toEqual([]);
  mine = [{ id: 1, status: 'verified', task_id: null }];
  for (const w of WIDTHS) {
    await page.setViewportSize({ width: w, height: 900 });
    await page.goto('/task/9');
    await expect(shown(page)).toHaveCount(2);
    await expect(pic).toHaveCount(1);          // 902 has no photo: their letter
    await fits(page); await shot(page, `participant-${w}`);
  }
  expect(new Set(asked)).toEqual(new Set(['campaign:9']));
});

test('My Groups: no "groups only" banner', async ({ page }) => {
  await setup(page);
  await page.route('**/api/telegram-groups', (r) => json(r, { groups: [{ telegram_group_id: TG, title: 'My Crypto Community', bot_status: 'active', linked_via_bot_type: 'official', access_role: 'owner' }] }));
  await page.goto('/groups?bot=official');
  await expect(page.getByText('My Crypto Community').first()).toBeVisible();
  await expect(page.getByText(/groups only/)).toHaveCount(0);
  await fits(page);
});

test('Discord: people have their picture and nothing scrolls sideways', async ({ page }) => {
  test.setTimeout(120000);
  await setup(page);
  const p = { user_id: '88', username: '0xfaseeh', avatar_url: PIC };
  await page.route('**/api/guilds/101/protection/events*', (r) => json(r, { total: 1, events: [{ id: 1, ...p, action: 'deleted', category: 'link', created_at: ago(30) }] }));
  await page.route('**/api/guilds/101/warnings*', (r) => json(r, { warnings: [{ id: 1, ...p, reason: 'Posted a link', created_at: ago(30) }] }));
  await page.route('**/api/guilds/101/team', (r) => json(r, { enabled: true, direct_enabled: true, your_role: 'owner', can_edit: true, invites: [], direct_invites: [], inherited: [],
    members: [{ ...p, role: 'manager' }], invitations: [{ id: 3, invitee_discord_id: '88', invitee_name: '0xfaseeh', role: 'manager', status: 'accepted', avatar_url: PIC, created_at: ago(90) }] }));
  for (const w of WIDTHS) {
    await page.setViewportSize({ width: w, height: 900 });
    for (const [tab, sub] of [['Analytics', 'Audit Log'], ['Analytics', 'Warnings'], ['Settings', 'Team']]) {
      await page.goto(`/guildizer/servers/${GUILD.id}?tab=${tab}&sub=${encodeURIComponent(sub)}`);
      await expect(page.getByText('0xfaseeh').first()).toBeVisible();
      await expect(page.locator(`img[src="${PIC}"]`).first()).toBeVisible();
      await fits(page); await shot(page, `discord-${sub.replace(' ', '')}-${w}`);
    }
  }
});
