import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';

vi.mock('../../services/guildizerApi', () => ({
  default: { get: vi.fn(), post: vi.fn() },
}));

import guildizerApi from '../../services/guildizerApi';
import AddGuildizerButton, { withFullAccess } from './AddGuildizerButton';
import BotAccessBanner, { rolesTitle, rolesList } from './BotAccessBanner';
import PrivateLogChannel from './tabs/PrivateLogChannel';
import { clearBotAccess, loadBotAccess, missingIn } from './useBotAccess';

global.IS_REACT_ACT_ENVIRONMENT = true;

const mounted = [];
function render(ui) {
  const el = document.createElement('div');
  document.body.appendChild(el);
  const root = createRoot(el);
  act(() => { root.render(ui); });
  mounted.push([root, el]);
  return el;
}
afterEach(() => {
  while (mounted.length) { const [r, e] = mounted.pop(); act(() => r.unmount()); e.remove(); }
  clearBotAccess();
  vi.clearAllMocks();
});
const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });

const OK = { admin: false, missing_guild: [], roles_above: { count: 0, names: [] }, channels: {}, private_log_channel: true };

describe('withFullAccess', () => {
  test('adds access=full and keeps the other parameters', () => {
    expect(withFullAccess('https://api.example/auth/discord/add?guild_id=5'))
      .toBe('https://api.example/auth/discord/add?guild_id=5&access=full');
    expect(withFullAccess('https://api.example/auth/discord/add')).toBe('https://api.example/auth/discord/add?access=full');
    expect(withFullAccess(null)).toBe(null);
  });
});

describe('AddGuildizerButton', () => {
  const ADD = 'https://api.example/auth/discord/add';

  test('offers full access (recommended) first, then limited', () => {
    const el = render(<AddGuildizerButton href={ADD}>Add to server</AddGuildizerButton>);
    act(() => { el.querySelector('button').click(); });
    const links = [...document.querySelectorAll('a[role="menuitem"]')];
    expect(links.map((a) => a.textContent)).toEqual([
      expect.stringContaining('Full access (recommended)'),
      expect.stringContaining('Limited access'),
    ]);
    expect(links[0].getAttribute('href')).toBe(`${ADD}?access=full`);
    expect(links[1].getAttribute('href')).toBe(`${ADD}?access=limited`);
  });

  test('is a plain link when full access is switched off', () => {
    const el = render(<AddGuildizerButton href={ADD} fullAccess={false}>Add</AddGuildizerButton>);
    const a = el.querySelector('a');
    expect(a.getAttribute('href')).toBe(ADD);
    expect(a.getAttribute('target')).toBe('_blank');
  });

  test('renders nothing without a link', () => {
    expect(render(<AddGuildizerButton href={null}>Add</AddGuildizerButton>).innerHTML).toBe('');
  });
});

describe('missingIn', () => {
  test('reads one channel, defaults to nothing missing', () => {
    const access = { channels: { 7: { missing: ['View Channel'] } } };
    expect(missingIn(access, 7)).toEqual(['View Channel']);
    expect(missingIn(access, '8')).toEqual([]);
    expect(missingIn(null, 7)).toEqual([]);
  });
});

describe('loadBotAccess', () => {
  test('a failed re-check keeps the last good answer', async () => {
    guildizerApi.get.mockResolvedValueOnce({ data: OK });
    expect(await loadBotAccess('5')).toEqual(OK);
    guildizerApi.get.mockRejectedValueOnce({ response: { status: 502 } });
    expect(await loadBotAccess('5', { force: true })).toEqual(OK);
    expect(await loadBotAccess('5')).toEqual(OK);                // still cached, no new request
    expect(guildizerApi.get).toHaveBeenCalledTimes(2);
  });

  test('an older answer does not overwrite a newer one', async () => {
    let releaseOld;
    guildizerApi.get
      .mockReturnValueOnce(new Promise((r) => { releaseOld = () => r({ data: { ...OK, admin: false } }); }))
      .mockResolvedValueOnce({ data: { ...OK, admin: true } });
    const old = loadBotAccess('6');
    expect((await loadBotAccess('6', { force: true })).admin).toBe(true);
    releaseOld();
    await old;
    expect((await loadBotAccess('6')).admin).toBe(true);
  });
});

describe('BotAccessBanner', () => {
  test('silent when everything is fine', async () => {
    guildizerApi.get.mockResolvedValue({ data: OK });
    const el = render(<BotAccessBanner guildId="1" />);
    await flush();
    expect(el.textContent).toBe('');
  });

  test('silent when Discord cannot be reached', async () => {
    guildizerApi.get.mockRejectedValue({ response: { status: 502 } });
    const el = render(<BotAccessBanner guildId="1" />);
    await flush();
    expect(el.textContent).toBe('');
  });

  test('names unticked permissions and roles above the bot', async () => {
    guildizerApi.get.mockResolvedValue({ data: {
      ...OK,
      missing_guild: [{ name: 'Manage Roles', used_for: 'level roles, self-roles, verification' }],
      roles_above: { count: 4, names: ['VIP', 'Level 50', 'OG'] },
    } });
    const el = render(<BotAccessBanner guildId="1" />);
    await flush();
    // One short line each; the details sit behind the "!".
    expect(el.textContent).toContain('below 4 of your roles');
    expect(el.textContent).not.toContain('members with VIP');
    const tips = [...el.querySelectorAll('[aria-label^="Issue:"]')];
    expect(tips.length).toBe(2);
    tips.forEach((t) => act(() => { t.click(); }));
    expect(document.body.textContent).toContain('Manage Roles: needed for level roles');
    expect(document.body.textContent).toContain('members with VIP, Level 50, OG and 1 more.');
    expect(guildizerApi.get).toHaveBeenCalledWith('/api/guilds/1/bot-access');
  });

  test('Noted hides the role-order line until the roles change', async () => {
    localStorage.clear();
    guildizerApi.get.mockResolvedValue({ data: { ...OK, roles_above: { count: 2, names: ['VIP', 'OG'] } } });
    const el = render(<BotAccessBanner guildId="9" />);
    await flush();
    act(() => { el.querySelector('[aria-label^="Issue:"]').click(); });
    const noted = [...document.querySelectorAll('button')].find((b) => b.textContent === 'Noted');
    act(() => { noted.click(); });
    expect(el.textContent).toBe('');
    localStorage.clear();
  });
});

describe('rolesTitle / rolesList', () => {
  test('reads naturally for one, a few and many roles', () => {
    expect(rolesTitle({ count: 1, names: ['VIP'] })).toBe('Guildizer’s role is below one of your roles');
    expect(rolesTitle({ count: 6, names: ['A'] })).toBe('Guildizer’s role is below 6 of your roles');
    expect(rolesList({ count: 1, names: ['VIP'] })).toBe('VIP');
    expect(rolesList({ count: 2, names: ['VIP', 'OG'] })).toBe('VIP and OG');
    expect(rolesList({ count: 5, names: ['A', 'B', 'C'] })).toBe('A, B, C and 2 more');
  });
});

describe('PrivateLogChannel', () => {
  test('creates the channel and hands it back', async () => {
    guildizerApi.post.mockResolvedValue({ data: { channel: { id: '9', name: 'guildizer-mod-log', type: 0 }, created: true } });
    const onCreated = vi.fn();
    const el = render(<PrivateLogChannel guildId="1" section="mod_log" onCreated={onCreated} />);
    act(() => { el.querySelector('button').click(); });
    await flush();
    expect(guildizerApi.post).toHaveBeenCalledWith('/api/guilds/1/log-channel/create', { section: 'mod_log' });
    expect(onCreated).toHaveBeenCalledWith({ id: '9', name: 'guildizer-mod-log', type: 0 }, true, []);
  });

  test('passes on staff roles Discord would not add', async () => {
    guildizerApi.post.mockResolvedValue({ data: { channel: { id: '9', name: 'guildizer-alerts', type: 0 }, created: true, staff_roles_skipped: ['Mods'] } });
    const onCreated = vi.fn();
    const el = render(<PrivateLogChannel guildId="1" section="admin_alerts" onCreated={onCreated} />);
    act(() => { el.querySelector('button').click(); });
    await flush();
    expect(onCreated.mock.calls[0][2]).toEqual(['Mods']);
  });

  test('lists several missing permissions naturally', async () => {
    guildizerApi.post.mockRejectedValue({ response: { status: 409, data: { error: 'missing_permission', missing: ['Manage Roles', 'Embed Links', 'Send Messages'] } } });
    const el = render(<PrivateLogChannel guildId="1" section="mod_log" />);
    act(() => { el.querySelector('button').click(); });
    await flush();
    expect(el.textContent).toContain('needs Manage Roles, Embed Links and Send Messages to create');
  });

  test('explains a missing permission', async () => {
    guildizerApi.post.mockRejectedValue({ response: { status: 409, data: { error: 'missing_permission', missing: ['Manage Channels'] } } });
    const el = render(<PrivateLogChannel guildId="1" section="admin_alerts" />);
    act(() => { el.querySelector('button').click(); });
    await flush();
    expect(el.textContent).toContain('Guildizer needs Manage Channels to create a channel');
  });
});
