import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { vi } from 'vitest';

vi.mock('@mui/material/useMediaQuery', () => ({ default: () => true }));
vi.mock('../../../services/guildizerApi', () => ({ default: { get: vi.fn(), put: vi.fn() } }));
vi.mock('../../../components/guildizer/InsightsStrip', () => ({ default: () => null }));
const { default: guildizerApi } = await import('../../../services/guildizerApi');
const { default: MembersTab } = await import('./MembersTab');

global.IS_REACT_ACT_ENVIRONMENT = true;
const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });

test('phone: one card per member with every field, no wide table', async () => {
  guildizerApi.get.mockResolvedValue({ data: { total: 1, total_matching: 1, members: [
    { user_id: '1048628468755218572', username: 'nabiladarya', xp: 640, level: 7, warnings: 0, verified: false, has_wallet: false, wallet: null },
  ] } });
  const el = document.createElement('div'); document.body.appendChild(el);
  const root = createRoot(el);
  act(() => { root.render(<MembersTab guildId="1" />); });
  await flush();
  expect(el.querySelector('table')).toBeNull();
  const card = el.querySelector('[data-testid="member-card"]');
  expect(card.textContent).toContain('nabiladarya');
  expect(card.textContent).toContain('640');
  expect(card.textContent).toContain('Lv 7');
  expect(card.textContent).toContain('Unverified');
  act(() => root.unmount()); el.remove();
});
