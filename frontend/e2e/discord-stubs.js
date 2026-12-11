// Shared stubs for the Discord server dashboard (server 101). No request leaves the machine.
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

module.exports = { setup, json, ago, GUILD };
