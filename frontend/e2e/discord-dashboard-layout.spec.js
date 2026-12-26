// Discord server page layout (Dec 9 cleanup): role-order chip in the header (full note in
// Members › Roles), no Raids subtab, one Warning escalation card, compact roles, invite
// links and tickets, and Members tiles that follow the period switch. APIs are stubbed.
//   node e2e/build.js && npx playwright test e2e/discord-dashboard-layout.spec.js --project=desktop
const { test, expect } = require('@playwright/test');
const path = require('path');

const OUT = path.join(__dirname, '__parity__');
const { setup, json, ago } = require('./discord-stubs');

const shot = (page, name) => page.screenshot({ path: path.join(OUT, `gz-layout-${name}-${test.info().project.name}.png`), fullPage: true });

test('slim header; role order flagged in the milestones card with a ! (details behind it)', async ({ page }) => {
  await setup(page);
  await page.goto('/guildizer/servers/101');
  await expect(page.getByText('BitgetWallet Pakistan').first()).toBeVisible({ timeout: 20000 });
  await expect(page.getByRole('button', { name: 'Fix role order' })).toHaveCount(0);
  await expect(page.getByText(/124 members|117 members/)).toHaveCount(0);
  await expect(page.getByText(/Latest moderation · /)).toHaveCount(0);
  await expect(page.getByRole('button', { name: /^Protection activity/ })).toBeVisible();
  await shot(page, 'automod');
  await page.getByText('Engagement', { exact: true }).click();
  await expect(page.getByRole('tab', { name: 'Raids' })).toHaveCount(0);
  await page.goto('/guildizer/servers/101?tab=Members&sub=Roles');
  await expect(page.getByText('Award history')).toBeVisible({ timeout: 20000 });
  await expect(page.getByText(/^Role order/)).toHaveCount(0);
  await shot(page, 'roles');
  // The warning lives where the order matters: inside "Level → role milestones".
  await page.goto('/guildizer/servers/101?tab=Members&sub=XP+%26+Roles');
  const card = page.getByRole('button', { name: /^Level → role milestones/ });
  await expect(card).toBeVisible({ timeout: 20000 });
  await expect(page.getByText(/^Role order/)).toBeHidden();
  await card.click({ position: { x: 12, y: 12 } });
  await expect(page.getByText('Role order · below 6 of your roles')).toBeVisible();
  await page.getByRole('button', { name: /^Issue: Guildizer’s role/ }).click();
  await expect(page.getByText(/Moderator, BD, Creator and 3 more/)).toBeVisible();
});

test('Behavior: one Warning escalation card showing the old threshold as a step', async ({ page }) => {
  await setup(page);
  await page.goto('/guildizer/servers/101?tab=Moderation&sub=Behavior');
  const card = page.getByRole('button', { name: /^Warning escalation/ });
  await expect(card).toBeVisible({ timeout: 20000 });
  await expect(page.getByText('Warning thresholds')).toHaveCount(0);
  await expect(page.getByText('Auto-delete notices')).toBeVisible();
  // Open/closed state is remembered per user and may still be loading: retry the expand.
  await expect(async () => {
    if ((await card.getAttribute('aria-expanded')) !== 'true') await card.click({ position: { x: 12, y: 12 } });
    await expect(page.getByText('Showing your earlier warning setting as a step.')).toBeVisible({ timeout: 2000 });
  }).toPass({ timeout: 15000 });
  await expect(page.getByLabel('At warning number')).toHaveValue('3');
  await shot(page, 'behavior');
});

test('Invite Links, Tickets and Members analytics', async ({ page }) => {
  await setup(page);
  await page.goto('/guildizer/servers/101?tab=Engagement&sub=Invite+Links');
  await expect(page.getByText('Referral reward', { exact: true })).toBeVisible({ timeout: 20000 });
  await expect(page.getByText('Recent joins via invites · 92')).toBeVisible();
  await shot(page, 'invites');
  await page.goto('/guildizer/servers/101?tab=Engagement&sub=Tickets');
  await expect(page.getByRole('button', { name: /^Ticket system/ })).toBeVisible({ timeout: 20000 });
  await expect(page.getByText(/Tickets are off\./)).toHaveCount(0);
  await shot(page, 'tickets');
  await page.goto('/guildizer/servers/101?tab=Analytics&sub=Members');
  await expect(page.getByText('Sent a message · all time')).toBeVisible({ timeout: 20000 });
  await page.getByRole('button', { name: '30 Days' }).click();
  await expect(page.getByText('Sent a message · last 30 days')).toBeVisible();
  await expect(page.getByText('39', { exact: true })).toBeVisible();
  await shot(page, 'members');
});
