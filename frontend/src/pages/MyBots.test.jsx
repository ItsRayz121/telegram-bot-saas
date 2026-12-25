import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import MyBots from './MyBots';
import { customBots } from '../services/api';

vi.mock('../services/api', () => ({
  customBots: { list: vi.fn(), getLifecycleStatus: vi.fn(() => Promise.resolve({ data: { group_count: 2, member_count: 9 } })) },
  telegramGroups: { list: vi.fn(() => Promise.resolve({ data: { groups: [] } })) },
}));
vi.mock('../components/TopNav', () => ({ default: ({ actions }) => <div>{actions}</div> }));
vi.mock('../components/AppPlatformSwitch', () => ({ default: () => null }));
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

const paused = {
  id: 5, bot_name: 'Acme', bot_username: 'acme_bot', status: 'paused', health_status: 'paused',
  pause_reason: 'trial_expired', created_at: '2026-12-01T00:00:00',
};
let host;
let root;
const show = async (tier, data) => {
  localStorage.setItem('user', JSON.stringify({ subscription_tier: tier }));
  customBots.list.mockResolvedValue({ data });
  await act(async () => root.render(<MemoryRouter><MyBots /></MemoryRouter>));
};
const button = (text) => [...document.querySelectorAll('button')].find((b) => b.textContent.includes(text));

describe('MyBots', () => {
  beforeEach(() => { host = document.body.appendChild(document.createElement('div')); root = createRoot(host); });
  afterEach(async () => { await act(async () => root.unmount()); host.remove(); localStorage.clear(); });

  it('still shows a paused bot, with the free move, after the plan ended', async () => {
    await show('free', { bots: [paused], slots: { ok: false, limit: 0, used: 1, reason: 'free', message: 'Needs Pro.' } });
    expect(host.textContent).toContain('@acme_bot');
    expect(button('Move to official bot')).toBeTruthy();
    expect(host.textContent).not.toContain('Custom Bots requires Pro');
  });

  it('shows the plan lock to a free account without bots', async () => {
    await show('free', { bots: [], slots: { ok: false, limit: 0, used: 0, reason: 'free', message: 'Needs Pro.' } });
    expect(host.textContent).toContain('Custom Bots requires Pro');
  });

  it('says why a trial cannot add a second bot instead of opening the form', async () => {
    await show('pro', { bots: [{ ...paused, status: 'active', health_status: 'active', pause_reason: null }],
      slots: { ok: false, limit: 1, used: 1, reason: 'trial', message: 'Your free trial includes one custom bot.' } });
    expect(host.textContent).toContain('1 of 1 used');
    await act(async () => { button('Connect bot').click(); });
    expect(document.body.textContent).toContain('Your free trial includes one custom bot.');
    expect(document.body.textContent).not.toContain('Connect your own bot');
  });
});
