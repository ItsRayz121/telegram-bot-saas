import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { MemoryRouter } from 'react-router-dom';

vi.mock('../../services/guildizerApi', () => ({
  default: { get: vi.fn(), post: vi.fn() },
  guildizerLoginUrl: () => 'https://api.example/auth/discord/login',
  guildizerNotifications: {},
  guildListCache: { save: vi.fn(), load: vi.fn(), clear: vi.fn() },
  linkAfterConnect: vi.fn(),
  guildizerUnlinkAccount: vi.fn(),
}));

import { ServerCard } from './GuildizerServers';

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
});

const base = { id: '5', name: 'Pixel Club', member_count: 3, invite_url: 'https://api.example/auth/discord/add?guild_id=5' };

describe('ServerCard owner alerts', () => {
  test('removed server shows the red badge and a Re-add button', () => {
    const el = render(<ServerCard guild={{ ...base, bot_present: false, bot_removed_at: '2026-12-01T10:00:00Z' }}
      count={1} navigate={() => {}} fullAccess={false} />);
    expect(el.textContent).toContain('Bot removed');
    expect(el.textContent).toContain('Re-add Guildizer');
    const link = el.querySelector('a');
    expect(link.getAttribute('href')).toBe(base.invite_url);
  });

  test('a server that never had the bot keeps the plain Add button', () => {
    const el = render(<ServerCard guild={{ ...base, bot_present: false }} count={1} navigate={() => {}} fullAccess={false} />);
    expect(el.textContent).toContain('Not installed');
    expect(el.textContent).not.toContain('Bot removed');
    expect(el.textContent).toContain('Add Guildizer');
  });

  test('missing permissions replace the Full access chip', () => {
    const el = render(<ServerCard guild={{ ...base, bot_present: true, missing_permissions: ['Ban Members', 'Kick Members'] }}
      count={1} navigate={() => {}} />);
    expect(el.textContent).toContain('2 missing');
    expect(el.textContent).not.toContain('Full access');
  });
});

describe('DiscordAccount', () => {
  test('shows who is connected and opens the add-account explanation', async () => {
    const { default: DiscordAccount } = await import('./DiscordAccount');
    const el = render(<MemoryRouter><DiscordAccount me={{ id: '1', username: 'rayz', global_name: 'Ray Z' }} /></MemoryRouter>);
    expect(el.textContent).toContain('Ray Z');
    expect(el.textContent).toContain('Connected as @rayz');
    // The account chip opens one menu: add another account, manage connections.
    act(() => { el.querySelector('button').click(); });
    const item = [...document.querySelectorAll('[role="menuitem"]')].find((b) => b.textContent.includes('Add another account'));
    expect(document.body.textContent).toContain('Manage connections');
    act(() => { item.click(); });
    expect(document.body.textContent).toContain('Not you?');
    expect(document.body.textContent).toContain('Both accounts stay');
    expect(document.body.textContent).toContain('Continue to Discord');
  });

  test('renders nothing before the account is known', async () => {
    const { default: DiscordAccount } = await import('./DiscordAccount');
    const el = render(<MemoryRouter><DiscordAccount me={null} /></MemoryRouter>);
    expect(el.textContent).toBe('');
  });
});
