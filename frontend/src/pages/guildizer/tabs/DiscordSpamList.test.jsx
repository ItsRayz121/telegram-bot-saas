import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import guildizerApi from '../../../services/guildizerApi';
import DiscordSpamList from './DiscordSpamList';

vi.mock('../../../services/guildizerApi', () => ({ default: { get: vi.fn(), put: vi.fn(), post: vi.fn() } }));
vi.mock('../../../components/guildizer/GuildizerCollapsibleCard', () => ({
  default: ({ title, children }) => <section><h2>{title}</h2>{children}</section>,
}));
vi.mock('react-toastify', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

global.IS_REACT_ACT_ENVIRONMENT = true;

const DATA = { settings: { enabled: true, auto_ban: false }, taking_part: true, is_owner: true, kill_switch: false, min_owners: 3,
  window_days: 30, flagged: [{ id: 1, user_id: '670000000000000001', name: 'spammer', status: 'suspected', owner_count: 4, your_mark: null }] };

test('speaks of servers and Guildizer, and the auto-ban switch saves at once', async () => {
  guildizerApi.get.mockResolvedValue({ data: DATA });
  guildizerApi.put.mockResolvedValue({ data: DATA });
  const el = document.createElement('div');
  document.body.appendChild(el);
  await act(async () => { createRoot(el).render(<DiscordSpamList guildId="9" />); });
  await act(async () => { await Promise.resolve(); });
  expect(el.textContent).toContain('Take part in the Guildizer spam list');
  expect(el.textContent).toContain('Banned for spam by 4 server owners');
  expect(el.textContent).not.toContain('Telegizer');
  const auto = [...el.querySelectorAll('label')].find((l) => l.textContent.includes('Remove confirmed spammers')).querySelector('input');
  await act(async () => { auto.click(); });
  expect(guildizerApi.put).toHaveBeenCalledWith('/api/guilds/9/spam-list/settings', { enabled: true, auto_ban: true });
});
