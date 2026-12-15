import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import guildizerApi from '../../../services/guildizerApi';
import DiscordNightMode from './DiscordNightMode';

vi.mock('../../../services/guildizerApi', () => ({ default: { get: vi.fn(), put: vi.fn() } }));
vi.mock('../../../components/guildizer/GuildizerCollapsibleCard', () => ({
  default: ({ title, children }) => <section><h2>{title}</h2>{children}</section>,
}));
vi.mock('react-toastify', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

global.IS_REACT_ACT_ENVIRONMENT = true;

const SETTINGS = { enabled: false, start: '00:00', end: '06:00', days: [0, 1, 2, 3, 4, 5, 6], timezone: 'UTC', channel_ids: [],
  close_message: '', open_message: '', notify: true };
const OVERVIEW = { settings: SETTINGS, kill_switch: false, closed: false, state: 'open', default_close: 'closed', default_open: 'open' };

async function mount(data) {
  guildizerApi.get.mockResolvedValue({ data });
  const el = document.createElement('div');
  document.body.appendChild(el);
  const root = createRoot(el);
  await act(async () => { root.render(<DiscordNightMode guildId="1" channels={[{ id: '5', name: 'general', type: 0 }]} />); });
  await act(async () => { await Promise.resolve(); });
  return el;
}

test('turning it on asks for a channel before saving', async () => {
  const el = await mount(OVERVIEW);
  const toggle = [...el.querySelectorAll('label')].find((l) => l.textContent.includes('Close channels at night')).querySelector('input');
  await act(async () => { toggle.click(); });
  expect(el.textContent).toContain('Choose at least one channel.');
  const save = [...el.querySelectorAll('button')].find((b) => b.textContent === 'Save');
  expect(save.disabled).toBe(true);
});

test('a bad response shows Retry instead of breaking the tab', async () => {
  const el = await mount({ settings: undefined });
  expect(el.textContent).toContain('Night mode didn’t load.');
});
