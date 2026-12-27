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
const fits = async (page, tables = true) => {
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(1);
  if (!tables) return;   // the 6-column members table keeps its own scroll box on tablets
  const boxes = await page.evaluate(() => [...document.querySelectorAll('.MuiTableContainer-root')].filter((e) => e.scrollWidth - e.clientWidth > 1).map((e) => `${e.scrollWidth}>${e.clientWidth}`));
  expect(boxes).toEqual([]);
};
const oneLine = async (a, b) => {
  const [x, y] = [await a.boundingBox(), await b.boundingBox()];
  expect(Math.abs((x.y + x.height / 2) - (y.y + y.height / 2))).toBeLessThan(14);
};
test.beforeEach(({}, info) => { test.skip(info.project.name !== 'desktop', 'sets its own widths'); });

const members = [1, 2, 3].map((i) => ({ id: i, telegram_user_id: `${i}`, first_name: `Member ${i}`, username: `m${i}`, xp: 600 - i * 90, level: 7 - i, role: 'Member' }));

for (const [side, url, base] of [
  ['official', `/groups/${TG}`, `**/api/telegram-groups/${TG}`],
  ['custom', '/bot/4/group/7', '**/api/bots/4/groups/7'],
]) {
  test(`Telegram ${side}: short screens that fit`, async ({ page }) => {
    test.setTimeout(150000);
    await setup(page);
    await page.route('**/api/photos?*', (r) => json(r, { photos: Object.fromEntries(new URL(r.request().url()).searchParams.get('keys').split(',').map((k) => [k, PIC])), pending: [] }));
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
      await fits(page, false); await shot(page, `${side}-members-${w}`);

      await page.goto(`${url}?tab=community&sub=${encodeURIComponent('Invite Links')}`);
      const create = page.getByRole('button', { name: 'Create link' }).first();
      await expect(create).toBeVisible();
      await oneLine(create, page.getByText('Invite links', { exact: true }).last());
      await fits(page); await shot(page, `${side}-invites-${w}`);
    }
  });
}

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
