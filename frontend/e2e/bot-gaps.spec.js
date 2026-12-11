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
