import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { vi } from 'vitest';
import { MemoryRouter, useLocation } from 'react-router-dom';

vi.mock('../../../services/guildizerApi', () => ({ default: { get: vi.fn(), put: vi.fn() } }));
import guildizerApi from '../../../services/guildizerApi';
import CampaignRoleRewards from './CampaignRoleRewards';

global.IS_REACT_ACT_ENVIRONMENT = true;
let root; let el; let loc;
function Where() { loc = useLocation(); return null; }
afterEach(() => { act(() => root.unmount()); el.remove(); });
const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });

test('each campaign links back to the campaign; the explanation sits behind the ?', async () => {
  guildizerApi.get.mockResolvedValue({ data: { campaigns: [{ id: 7, title: 'Real Cashback', status: 'draft', role_id: null }] } });
  el = document.createElement('div'); document.body.appendChild(el);
  root = createRoot(el);
  act(() => { root.render(<MemoryRouter initialEntries={['/guildizer/servers/1?tab=Members&sub=Roles']}><CampaignRoleRewards guildId="1" safeRoles={[]} /><Where /></MemoryRouter>); });
  await flush();
  expect(el.textContent).not.toContain('A member whose campaign submission is verified');
  const open = el.querySelector('[aria-label="Open campaign Real Cashback"]');
  expect(open).not.toBeNull();
  act(() => { open.click(); });
  expect(loc.search).toContain('tab=Engagement');
  expect(loc.search).toContain('sub=Campaigns');
});
