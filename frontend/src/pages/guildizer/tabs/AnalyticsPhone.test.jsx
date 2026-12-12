import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';

vi.mock('@mui/material/useMediaQuery', () => ({ default: () => true }));
vi.mock('../../../services/guildizerApi', () => ({ default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));
vi.mock('../../../components/guildizer/InsightsStrip', () => ({ default: () => null, DigestPreview: () => null }));
vi.mock('../../../context/GuildizerUiPrefsContext', () => ({
  useGuildizerUiPrefs: () => ({ ready: true, isOpen: () => true, toggle: () => {} }),
}));
const { default: guildizerApi } = await import('../../../services/guildizerApi');
const { LeaderboardSubtab, AuditLogSubtab, WarningsSubtab } = await import('./AnalyticsSubtabs');

global.IS_REACT_ACT_ENVIRONMENT = true;
const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 300)); });
async function mount(ui) {
  const el = document.createElement('div'); document.body.appendChild(el);
  const root = createRoot(el);
  act(() => { root.render(<MemoryRouter>{ui}</MemoryRouter>); });
  await flush();
  return { el, done: () => { act(() => root.unmount()); el.remove(); } };
}

test('leaderboard on a phone: rows are cards with rank, XP and level, no table', async () => {
  guildizerApi.get.mockResolvedValue({ data: { leaderboard: [
    { rank: 4, user_id: '4', username: 'bluberrry12', xp: 40, level: 1, wallet: null },
  ] } });
  const { el, done } = await mount(<LeaderboardSubtab guildId="1" />);
  expect(el.querySelector('table')).toBeNull();
  const row = el.querySelector('[data-testid="board-row"]');
  expect(row.textContent).toContain('bluberrry12');
  expect(row.textContent).toContain('40');
  expect(row.textContent).toContain('Lv 1');
  done();
});

test('audit log on a phone: one card per event with action, target, reason and time', async () => {
  guildizerApi.get.mockResolvedValue({ data: { events: [
    { id: 1, action: 'deleted', username: 'honyg143', category: 'slow_mode', detail: 'Slow mode: 60s between messages', created_at: new Date().toISOString() },
  ] } });
  const { el, done } = await mount(<AuditLogSubtab guildId="1" />);
  expect(el.querySelector('table')).toBeNull();
  const row = el.querySelector('[data-testid="event-row"]');
  expect(row.textContent).toContain('deleted');
  expect(row.textContent).toContain('honyg143');
  expect(row.textContent).toContain('Slow mode: 60s');
  done();
});

test('warnings on a phone: cards, explanation behind the ?', async () => {
  guildizerApi.get.mockResolvedValue({ data: { warnings: [
    { id: 9, user_id: '5', username: 'ok_hashu', reason: 'spam', moderator_name: null, created_at: new Date().toISOString() },
  ] } });
  const { el, done } = await mount(<WarningsSubtab guildId="1" />);
  expect(el.querySelector('table')).toBeNull();
  expect(el.querySelector('[data-testid="warning-row"]').textContent).toContain('ok_hashu');
  expect(el.textContent).not.toContain('Click any row to see full details');
  done();
});
