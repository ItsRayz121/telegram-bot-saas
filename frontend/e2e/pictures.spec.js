// Real pictures (members, groups, bots) and clickable channel names in previews. APIs are stubbed.
//   node e2e/build.js && npx playwright test e2e/pictures.spec.js
const { test, expect } = require('@playwright/test');
const path = require('path');
const { setup, json, GUILD } = require('./discord-stubs');

const TG = '-1009001';
const pic = (color) => `data:image/svg+xml;base64,${Buffer.from(`<svg xmlns="http://www.w3.org/2000/svg" width="96" height="96"><rect width="96" height="96" fill="${color}"/><circle cx="48" cy="40" r="18" fill="#fff"/><circle cx="48" cy="96" r="32" fill="#fff"/></svg>`).toString('base64')}`;
const COLOR = { u: '#7c5cd6', g: '#1f8f6b', l: '#1f8f6b', b: '#c2572b', c: '#c2572b', h: '#2b6cc2' };
const shot = (page, name) => page.screenshot({ path: path.join(__dirname, '__parity__', `pictures-${name}-${test.info().project.name}.png`) });

async function photos(page) {
  const asked = [];
  await page.route('**/api/photos?*', (r) => {
    const q = new URL(r.request().url()).searchParams;
    const keys = q.get('keys').split(',');
    asked.push(...keys.map((k) => `${q.get('scope') || ''}|${k}`));
    return json(r, { photos: Object.fromEntries(keys.map((k) => [k, k === 'u:3' ? null : pic(COLOR[k[0]])])), pending: [],
      ...(keys.includes('bot') ? { bot_name: (q.get('scope') || '').startsWith('bot:') ? 'Gate Bot' : null } : {}) });
  });
  return asked;
}

// The cards start folded and the preview sits behind its own button.
async function openPreview(page) {
  const head = page.getByRole('button', { name: /^Welcome message/ }).first();
  await head.waitFor();
  if (await head.getAttribute('aria-expanded') === 'false') await head.click();
  await page.getByRole('button', { name: /^Preview/ }).first().click();
  return page.getByTestId('message-preview').first();
}

const members = [1, 2, 3, 4, 5].map((i) => ({ id: i, telegram_user_id: `${i}`, first_name: `Member ${i}`, username: `m${i}`, xp: 600 - i * 90, level: 7 - i, role: 'Member' }));

test('My groups and My bots show the real pictures', async ({ page }) => {
  await setup(page);
  const asked = await photos(page);
  await page.route('**/api/telegram-groups', (r) => json(r, { groups: [
    { telegram_group_id: TG, title: 'My Crypto Community', bot_status: 'active', linked_via_bot_type: 'official', access_role: 'owner' }] }));
  await page.route('**/api/custom-bots', (r) => json(r, { bots: [{ id: 6, bot_name: 'Gate Bot', bot_username: 'gate_bot', status: 'active', linked_groups_count: 1 }], max_custom_bots: 5, bot_count: 1 }));
  await page.goto('/groups');
  await expect(page.locator(`img[src^="data:image/svg"]`).first()).toBeVisible();
  await shot(page, 'groups');
  await page.goto('/my-bots');
  await expect.poll(() => asked).toContain('|cb:6');
  await expect(page.locator(`img[src="${pic(COLOR.c)}"]`).first()).toBeVisible();
  await shot(page, 'bots');
});

for (const [side, url, api, scope] of [
  ['official', `/groups/${TG}`, `**/api/telegram-groups/${TG}`, `official:${TG}`],
  ['custom', '/bot/4/group/7', '**/api/bots/4/groups/7', 'bot:4:7'],
]) {
  test(`leaderboard members have their picture (${side})`, async ({ page }) => {
    await setup(page);
    const asked = await photos(page);
    const group = { id: 7, telegram_group_id: TG, title: 'My Crypto Community', group_name: 'My Crypto Community' };
    const serve = (r) => json(r, { settings: { welcome: { enabled: true, message: 'Hi {first_name}!' } }, group, access_role: 'owner', owner_plan: 'pro' });
    await page.route(`**/api/official-groups/${TG}/settings`, serve);
    await page.route('**/api/bots/4/groups/7/settings', serve);
    await page.route(`${api}/leaderboard*`, (r) => json(r, { members, total: 5, leaderboard: members }));
    await page.goto(`${url}?tab=analytics&sub=Leaderboard`);
    await expect(page.getByText('Member 4').first()).toBeVisible();
    await expect(page.locator(`img[src="${pic(COLOR.u)}"]`)).toHaveCount(6);   // podium 1, 2 + table 1, 2, 4, 5: member 3 has none
    expect(asked.filter((k) => k === `${scope}|u:1`)).toHaveLength(1);
    await page.evaluate(() => window.scrollTo(0, 0));
    await shot(page, `leaderboard-${side}`);
    await page.goto(`${url}?tab=members&sub=Welcome`);
    const preview = await openPreview(page);
    await preview.scrollIntoViewIfNeeded();
    await expect(preview.getByText(side === 'custom' ? 'Gate Bot' : 'Telegizer', { exact: true }).first()).toBeVisible();
    await shot(page, `welcome-${side}`);
  });
}

test('Discord: the custom bot and a clickable #verify-first in the welcome preview', async ({ page }) => {
  await setup(page);
  await page.route('**/api/guilds/101', (r) => json(r, { ...GUILD, bot: { name: 'Gate Bot', avatar_url: pic(COLOR.b) },
    channels: [{ id: '1', name: '✅・verify-first', type: 0 }, ...GUILD.channels] }));
  await page.route('**/api/guilds/101/settings', (r) => json(r, { welcome_enabled: true, welcome_channel_id: '1', autorole_ids: [], welcome2: {},
    welcome_message: 'Welcome {user}! Start in #verify-first, then say hi in #general.' }));
  await page.goto('/guildizer/servers/101?tab=Members&sub=Welcome');
  const preview = await openPreview(page);
  await preview.scrollIntoViewIfNeeded();
  await expect(preview).toContainText('Gate Bot');
  await expect(preview).toContainText('#✅・verify-first');
  await expect(preview).toContainText('Welcome @user-5678!');     // the sample name, without stray marks
  await shot(page, 'discord-welcome');
});
