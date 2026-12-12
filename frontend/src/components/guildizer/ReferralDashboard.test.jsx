import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { vi } from 'vitest';

vi.mock('@mui/material/useMediaQuery', () => ({ default: () => true }));
vi.mock('../../context/GuildizerUiPrefsContext', () => ({
  useGuildizerUiPrefs: () => ({ ready: true, isOpen: () => true, toggle: () => {} }),
}));
vi.mock('react-router-dom', () => ({ useSearchParams: () => [new URLSearchParams(), () => {}] }));
const { default: ReferralDashboard } = await import('./ReferralDashboard');

global.IS_REACT_ACT_ENVIRONMENT = true;

test('phone: recent joins are cards, nothing forces a wide layout', () => {
  const el = document.createElement('div'); document.body.appendChild(el);
  const root = createRoot(el);
  const data = {
    total_joins: 2, active_inviters: 1, xp_per_referral: 10, daily: [],
    leaderboard: [{ inviter_id: '1', inviter_name: 'nabiladarya', joins: 2 }],
    recent: [{ id: 1, joiner_name: 'hassbuilds.', inviter_name: 'nabiladarya', code: 'UU2ydBHcAp', created_at: new Date().toISOString() }],
  };
  act(() => { root.render(<ReferralDashboard data={data} xp="10" setXp={() => {}} onSave={() => {}} />); });
  expect(el.querySelector('table')).toBeNull();
  expect(el.innerHTML).not.toContain('min-width: 560px');
  expect(el.textContent).toContain('hassbuilds.');
  expect(el.textContent).toContain('UU2ydBHcAp');
  act(() => root.unmount()); el.remove();
});
