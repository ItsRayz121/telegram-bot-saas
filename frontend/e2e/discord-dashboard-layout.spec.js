// Discord server page layout (Dec 9 cleanup): role-order chip in the header (full note in
// Members › Roles), no Raids subtab, one Warning escalation card, compact roles, invite
// links and tickets, and Members tiles that follow the period switch. APIs are stubbed.
//   node e2e/build.js && npx playwright test e2e/discord-dashboard-layout.spec.js --project=desktop
const { test, expect } = require('@playwright/test');
const path = require('path');

const OUT = path.join(__dirname, '__parity__');
const json = (route, body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
const ago = (m) => new Date(Date.now() - m * 60000).toISOString();
const usage = (o = {}) => ({ self_role_menus: [], auto_role: false, level_rewards: [], unlocks: [], ...o });

const GUILD = {
  id: '101', name: 'BitgetWallet Pakistan', bot_present: true, member_count: 117, is_owner: true, your_role: 'owner', sync: {},
  channels: [{ id: '1', name: 'general', type: 0 }, { id: '2', name: 'support', type: 0 }],
  roles: [{ id: 'r1', name: 'Moderator' }, { id: 'r2', name: 'Verified' }],
};

async function setup(page) {
  await page.addInitScript(() => {
    localStorage.setItem('token', 'e2e');
    localStorage.setItem('user', JSON.stringify({ id: 1, email: 'e2e@example.com', email_verified: true, role: 'user' }));
  });
  await page.route(/^https?:\/\/(?!127\.0\.0\.1|localhost)/, (r) => r.abort());
  await page.route('**/api/**', (r) => json(r, {}));
  await page.route(/\/(?<!api\/)auth\/me$/, (r) => json(r, { id: '555', username: 'itsrayz786', global_name: 'Fazal Elahi', avatar_url: null }));
  await page.route('**/api/auth/me', (r) => json(r, { user: { id: 1, email: 'e2e@example.com', email_verified: true, role: 'user', subscription_tier: 'pro' } }));
  await page.route('**/api/guilds/101', (r) => json(r, GUILD));
  await page.route('**/api/guilds/101/setup-checklist', (r) => json(r, { dismissed: true }));
  await page.route('**/api/guilds/101/bot-access', (r) => json(r, {
    admin: true, missing_guild: [], roles_above: { count: 6, names: ['Moderator', 'BD', 'Creator'] }, channels: {},
  }));
  await page.route('**/api/guilds/101/pulse', (r) => json(r, {
    bot_online: true, member_count: 117, online_count: 20,
    recent: [{ id: 1, action: 'deleted', username: 'mav_1k', category: 'slow_mode', created_at: ago(900) },
      { id: 2, action: 'timeout', username: '0xfaseeh', category: 'flood', created_at: ago(950) }],
  }));
  await page.route('**/api/guilds/101/moderation', (r) => json(r, {
    warnings: { max_warnings: 3, action: 'timeout', timeout_minutes: 30, window_hours: 0 },
    warn_ladder: { enabled: false, steps: [] }, auto_clean: { join_messages: true }, mod_log: {}, admin_alerts: {},
    automod: {}, command_permissions: {}, bot_policy: {}, anti_nuke: {}, emoji_reactions: {}, social_replies: {}, reports: {},
  }));
  await page.route('**/api/guilds/101/protection/events*', (r) => json(r, { events: [] }));
  await page.route('**/api/guilds/101/approvals', (r) => json(r, { settings: { require_approval: [], rank_approval: false }, approvals: [] }));
  await page.route('**/api/guilds/101/command-table', (r) => json(r, { commands: [], limits: {} }));
  await page.route('**/api/guilds/101/roles/overview*', (r) => json(r, { status: 'ok', roles: [
    { id: 'e', name: '@everyone', everyone: true, member_count: 117, assignable: false, usage: usage() },
    { id: 'a', name: 'Admin', color: '#e91e63', member_count: 3, assignable: false, usage: usage({ self_role_menus: ['Roles'] }) },
    { id: 'm', name: 'Moderator', color: '#1abc9c', member_count: 1, assignable: true, usage: usage() },
    { id: 'c', name: 'Creator', color: '#e74c3c', member_count: 11, assignable: true, usage: usage({ self_role_menus: ['Roles'] }) },
    { id: 'am', name: 'Ambassadors', color: '#2ecc71', member_count: 12, assignable: true, usage: usage({ level_rewards: [10] }) },
    { id: 'v', name: 'Verified', color: '#3498db', member_count: 92, assignable: true, usage: usage({ auto_role: true }) },
    { id: 't', name: 'Ticket Tool', color: '#99aab5', member_count: 0, assignable: false, managed: true, usage: usage() },
  ] }));
  await page.route('**/api/guilds/101/roles/history*', (r) => json(r, { events: [{ id: 1, source: 'Changed in Discord', username: '0xfaseeh', detail: 'Added Verified', at: ago(60) }], total: 1 }));
  await page.route('**/api/guilds/101/roles/campaign-rewards', (r) => json(r, { campaigns: [] }));
  await page.route('**/api/guilds/101/roles/applications*', (r) => json(r, { applications: [], roles: [] }));
  await page.route('**/api/guilds/101/referrals', (r) => json(r, {
    xp_per_referral: 10, total_joins: 92, active_inviters: 7,
    leaderboard: [{ inviter_id: '1', inviter_name: 'nabiladarya', joins: 82 }, { inviter_id: '2', inviter_name: 'i_c_y_', joins: 3 }],
    recent: [{ id: 1, joiner_name: '0xfaseeh', inviter_name: 'nabiladarya', code: 'abc', created_at: ago(30) }], daily: [],
  }));
  await page.route('**/api/guilds/101/tickets', (r) => json(r, {
    enabled: false, panel_channel_id: null, open: [], recent_closed: [], counter: 0, topics: [], questions: [],
    panel_title: 'Need help?', panel_message: 'Click the button below.', button_label: 'Open a ticket', max_open_per_member: 1, auto_close_hours: 0,
  }));
  await page.route('**/api/guilds/101/insights/members*', (r) => json(r, {
    total: 117, active: { '24h': 10, '7d': 16, '30d': 39, all: 64 }, new: { '24h': 1, '7d': 3, '30d': 24 },
    verified: 84, with_warnings: 0, with_wallet: 1, level_distribution: [{ label: '1-4', count: 107 }],
  }));
  await page.route('**/api/guilds/101/members*', (r) => json(r, { members: [], total: 108, total_matching: 108 }));
}

const shot = (page, name) => page.screenshot({ path: path.join(OUT, `gz-layout-${name}-${test.info().project.name}.png`), fullPage: true });

test('header chip instead of the banner; no Raids; no separate Latest moderation card', async ({ page }) => {
  await setup(page);
  await page.goto('/guildizer/servers/101');
  const chip = page.getByRole('button', { name: 'Fix role order' });
  await expect(chip).toBeVisible({ timeout: 20000 });
  await expect(page.getByText('Guildizer’s role is below 6 of your roles')).toHaveCount(0);
  await expect(page.getByText(/Latest moderation · /)).toHaveCount(0);
  await expect(page.getByRole('button', { name: /^Protection activity/ })).toBeVisible();
  await shot(page, 'automod');
  await page.getByText('Engagement', { exact: true }).click();
  await expect(page.getByRole('tab', { name: 'Raids' })).toHaveCount(0);
  await chip.click();
  await expect(page).toHaveURL(/tab=Members&sub=Roles/);
  await expect(page.getByText('Guildizer’s role is below 6 of your roles')).toBeVisible();
  await expect(page.getByText('Moderator, BD, Creator and 3 more')).toBeVisible();
  await expect(page.getByText('Award history')).toBeVisible();
  await shot(page, 'roles');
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
  await expect(page.getByText(/Tickets are off\./)).toBeVisible({ timeout: 20000 });
  await shot(page, 'tickets');
  await page.goto('/guildizer/servers/101?tab=Analytics&sub=Members');
  await expect(page.getByText('Sent a message · all time')).toBeVisible({ timeout: 20000 });
  await page.getByRole('button', { name: '30 Days' }).click();
  await expect(page.getByText('Sent a message · last 30 days')).toBeVisible();
  await expect(page.getByText('39', { exact: true })).toBeVisible();
  await shot(page, 'members');
});
