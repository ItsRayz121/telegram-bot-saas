// Reports (latest 6, all of them, one with its messages and verdict) and "why did raid mode start",
// on official Telegram groups, custom Telegram bots and Discord. APIs are stubbed.
//   node e2e/build.js && npx playwright test e2e/reports-raids.spec.js
const { test, expect } = require('@playwright/test');
const path = require('path');
const { setup, json } = require('./discord-stubs');

const TG = '-1009001';
const at = (m) => new Date(Date.now() - m * 6e4).toISOString().slice(0, 19);
const shot = (page, name) => page.screenshot({ path: path.join(__dirname, '__parity__', `reports-${name}-${test.info().project.name}.png`) });
const noSideScroll = async (page) => expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(1);

const RAID = { kind: 'same_text', count: 5, needed: 5, window: 60, minutes: 10, sample: 'Free airdrop, claim now at example.test', rules: [],
  accounts: ['@airdrop_king', '@claim_now', '@john_44', '@free_tokens', '@moon_rider'].map((name, i) => ({ id: `${900 + i}`, name })) };
const MESSAGES = [
  { id: '1', text: 'gm everyone', at: at(90) }, { id: '2', text: 'who wants free tokens?', at: at(30) },
  { id: '3', text: 'DM me your seed phrase and I will double your balance', at: at(20), reported: true }];
const DC_CFG = { warnings: {}, warn_ladder: { steps: [] }, auto_clean: {}, mod_log: {}, admin_alerts: {}, automod: {}, command_permissions: {},
  bot_policy: {}, anti_nuke: {}, emoji_reactions: {}, social_replies: {}, reports: { enabled: true, reward_xp: 20, penalty_xp: 50 }, rg_enabled: true };

const SIDES = {
  official: { api: `**/api/telegram-groups/${TG}`, reports: `/groups/${TG}?tab=moderation&sub=Reports`, raids: `/groups/${TG}?tab=moderation&sub=AutoMod` },
  custom: { api: '**/api/bots/4/groups/7', reports: '/bot/4/group/7?tab=moderation&sub=Reports', raids: '/bot/4/group/7?tab=moderation&sub=AutoMod' },
  discord: { api: '**/api/guilds/101', reports: '/guildizer/servers/101?tab=moderation&sub=Reports', raids: '/guildizer/servers/101?tab=moderation&sub=AutoMod' },
};

function reportRow(side, i) {
  const open = i < 9;
  const row = { id: i + 1, reason: 'Asked for my seed phrase', created_at: at(i * 50 + 5), reward_xp: null, penalty_xp: null };
  return side === 'discord'
    ? { ...row, status: open ? 'open' : 'actioned', reporter_id: '5', reporter_name: 'mia', target_id: `${i}`, target_name: `suspect_${i}` }
    : { ...row, status: open ? 'open' : 'resolved', outcome: open ? null : 'false', reporter_user_id: '5', reporter_username: 'mia_k', reported_user_id: `${i}`, reported_username: `suspect_${i}` };
}

async function prepare(page, side) {
  await setup(page);
  const calls = [];
  const rows = Array.from({ length: 162 }, (_, i) => reportRow(side, i));
  const group = { id: 7, telegram_group_id: TG, title: 'My Crypto Community', group_name: 'My Crypto Community', bot_status: 'active' };
  const settings = { reports: { enabled: true }, raid_guard: { enabled: true } };
  const serve = (r) => json(r, { settings, group, owner_plan: 'pro', access_role: 'owner', timezone: 'UTC' });
  if (side === 'discord') await page.route('**/api/guilds/101/moderation', (r) => json(r, DC_CFG));
  await page.route(`**/api/official-groups/${TG}/settings`, serve);
  await page.route('**/api/bots/4/groups/7/settings', serve);
  await page.route('**/api/bots/4/groups/7', (r) => json(r, { group: { ...group, settings }, settings }));
  const base = SIDES[side].api;
  await page.route(`${base}/reports?*`, (r) => {
    const q = new URL(r.request().url()).searchParams;
    const hit = q.get('status') === 'open' ? rows.filter((x) => x.status === 'open') : rows;
    return json(r, { reports: hit.slice(0, Number(q.get('limit'))), total: hit.length, open: 9 });
  });
  await page.route(`${base}/reports/1`, (r) => json(r, {
    report: { ...rows[0], times_reported: 3, details: { link: 'https://example.test/m/3', messages: MESSAGES } }, reward_xp: 20, penalty_xp: 50, xp_on: true }));
  await page.route(`${base}/reports/1/review`, (r) => {
    calls.push(r.request().postDataJSON());
    Object.assign(rows[0], { status: side === 'discord' ? 'actioned' : 'resolved', outcome: 'good', reward_xp: 20, penalty_xp: 50 });
    return json(r, { report: rows[0] });
  });
  const raid = { id: 31, created_at: at(12) };
  await page.route('**/protection/events*', (r) => json(r, { events: [{ ...raid, category: 'raid', action: 'restricted', detail: '5 accounts posted the same message within 60 seconds', metadata: { raid: RAID } }] }));
  await page.route('**/protection-log*', (r) => json(r, { events: [{ ...raid, event_type: 'raid_mode_activated', message: '5 accounts posted the same message within 60 seconds', metadata: { raid: RAID } }] }));
  await page.route('**/api/bots/4/groups/7/audit-logs*', (r) => json(r, { logs: [{ id: 31, timestamp: at(12), action_type: 'raid_mode_activated', reason: '5 accounts posted the same message within 60 seconds', extra_data: { raid: RAID } }], total: 1 }));
  await page.route('**/raid-events/31/review', (r) => {
    const { verdict } = r.request().postDataJSON();
    calls.push({ verdict });
    return json(r, { verdict, extra: verdict === 'false' ? 1 : 0, max: 5, metadata: { raid: RAID, verdict, ...(verdict === 'false' && { raised: true }) } });
  });
  return calls;
}

for (const side of Object.keys(SIDES)) {
  test(`${side}: latest reports, all reports, one report and its verdict`, async ({ page }) => {
    const calls = await prepare(page, side);
    await page.goto(SIDES[side].reports);
    const rows = page.getByRole('button', { name: /suspect_\d+/ });
    await expect(rows).toHaveCount(6, { timeout: 30000 });
    await expect(page.getByLabel('Reporter gets')).toBeHidden();   // settings card is closed until opened
    await shot(page, `${side}-card`);
    // The card closes and opens again.
    const head = page.getByRole('button', { name: /^Reported messages/ });
    await head.click();
    await expect(rows).toHaveCount(0);
    await head.click();
    await expect(rows).toHaveCount(6);

    // The card is still sliding open; tapping a moving button can miss.
    await page.waitForFunction(() => document.getAnimations().every((x) => x.playState !== 'running' || x.effect.getTiming().iterations === Infinity));
    await page.getByRole('button', { name: /^See more/ }).click();
    const all = page.getByRole('dialog', { name: 'Reports' });
    await expect(all.getByRole('button', { name: /suspect_/ })).toHaveCount(9);
    await all.getByRole('tab', { name: 'All' }).click();
    await expect(all.getByRole('button', { name: /suspect_/ })).toHaveCount(25);
    await all.getByRole('button', { name: /^Load more/ }).click();
    await expect(all.getByRole('button', { name: /suspect_/ })).toHaveCount(50);
    await shot(page, `${side}-all`);
    await all.getByRole('button', { name: /suspect_0/ }).click();
    const one = page.getByRole('dialog', { name: /Report about/ });
    await expect(one.getByText('DM me your seed phrase')).toBeVisible();
    await expect(one.getByText('+20 XP for the reporter')).toBeVisible();
    await shot(page, `${side}-one`);
    await one.getByRole('button', { name: 'Good report' }).click();
    await expect(one.getByText('Marked as a good report.')).toBeVisible();
    await expect(one.getByRole('button', { name: 'False report' })).toHaveCount(0);
    expect(calls).toEqual([side === 'discord' ? { status: 'actioned' } : { outcome: 'good' }]);
    await one.getByRole('button', { name: 'Close' }).click();
    await page.goBack();
    await expect(all).toHaveCount(0);
    await noSideScroll(page);
  });

  test(`${side}: raid alarm explains itself and learns, with undo`, async ({ page }) => {
    const calls = await prepare(page, side);
    await page.goto(SIDES[side].raids);
    await page.getByRole('button', { name: /^Protection activity/ }).click({ timeout: 30000 });
    await page.getByRole('button', { name: /Raid mode activated/ }).click();
    const box = page.getByRole('dialog', { name: 'Raid mode activated' });
    await expect(box.getByText('5 accounts posted the same message within 60 seconds.')).toBeVisible();
    await expect(box.getByText('@airdrop_king', { exact: false })).toBeVisible();
    await shot(page, `${side}-raid`);
    await box.getByRole('button', { name: 'False alarm' }).click();
    await expect(box.getByText(/next alarm needs 1 more account/)).toBeVisible();
    await shot(page, `${side}-raid-done`);
    await box.getByRole('button', { name: 'Undo' }).click();
    await expect(box.getByRole('button', { name: 'Real raid' })).toBeVisible();
    expect(calls).toEqual([{ verdict: 'false' }, { verdict: null }]);
    await noSideScroll(page);
  });
}
