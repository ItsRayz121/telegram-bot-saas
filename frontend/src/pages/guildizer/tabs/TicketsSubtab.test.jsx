import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';

vi.mock('../../../services/guildizerApi', () => ({ default: { get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn() } }));
vi.mock('../../../context/GuildizerUiPrefsContext', () => ({
  useGuildizerUiPrefs: () => ({ ready: true, isOpen: () => true, toggle: () => {} }),
}));
import guildizerApi from '../../../services/guildizerApi';
import { TicketsSubtab } from './EngagementSubtabs';

global.IS_REACT_ACT_ENVIRONMENT = true;
const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });

test('tickets: no duplicate "off" banner, grouped sections and a panel preview', async () => {
  guildizerApi.get.mockResolvedValue({ data: {
    enabled: false, panel_channel_id: null, open: [], recent_closed: [], counter: 0, topics: [], questions: [],
    panel_title: 'Need help?', panel_message: 'Click below.', button_label: 'Open a ticket', max_open_per_member: 1, auto_close_hours: 0,
  } });
  const el = document.createElement('div'); document.body.appendChild(el);
  const root = createRoot(el);
  act(() => { root.render(<MemoryRouter><TicketsSubtab guildId="1" /></MemoryRouter>); });
  await flush();
  expect(el.textContent).not.toContain('Tickets are off.');
  expect(el.textContent).toContain('Panel');
  expect(el.textContent).toContain('Routing');
  expect(el.textContent).toContain('Behaviour');
  expect(el.textContent).toContain('Preview ticket panel');
  act(() => root.unmount()); el.remove();
});
