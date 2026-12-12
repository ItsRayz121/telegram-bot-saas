import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { vi } from 'vitest';

vi.mock('../../../services/guildizerApi', () => ({ default: { get: vi.fn() } }));
vi.mock('../../../context/GuildizerUiPrefsContext', () => ({
  useGuildizerUiPrefs: () => ({ ready: true, isOpen: () => true, toggle: () => {} }),
}));
import guildizerApi from '../../../services/guildizerApi';
import AnalyticsTab from './AnalyticsTab';
import { MemoryRouter } from 'react-router-dom';

global.IS_REACT_ACT_ENVIRONMENT = true;
let root; let el;
afterEach(() => { act(() => root.unmount()); el.remove(); });
const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });

const DATA = {
  totals: { messages: 5, joins: 1, leaves: 2, actives_today: 3 },
  series: [{ date: '2026-12-01', messages: 1, joins: 0, leaves: 1, mod_actions: 0 }],
  level_distribution: [{ label: '1-4', members: 113 }, { label: '5-9', members: 1 }],
};

test('shows the server size moved out of the page header', async () => {
  guildizerApi.get.mockResolvedValue({ data: DATA });
  el = document.createElement('div'); document.body.appendChild(el);
  root = createRoot(el);
  act(() => { root.render(<MemoryRouter><AnalyticsTab guildId="1" server={{ members: 124, online: 17, channels: 49, roles: 14 }} /></MemoryRouter>); });
  await flush();
  const text = el.textContent;
  expect(text).toContain('124');
  expect(text).toContain('17 online');
  expect(text).toContain('49');
  expect(text).toContain('14');
});
