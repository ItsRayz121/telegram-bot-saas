import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import Streaks from './Streaks';

vi.mock('react-toastify', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

global.IS_REACT_ACT_ENVIRONMENT = true;

const Card = ({ title, children }) => <section aria-label={title}><h2>{title}</h2>{children}</section>;
const DATA = {
  settings: { enabled: true, announce: true, timezone: 'UTC', milestones: [{ days: 3, xp: 10 }, { days: 7, xp: 30 }] },
  kill_switch: false, timezone: 'UTC', active: 2,
  top: [{ id: '7', name: 'ann', days: 9 }, { id: '8', name: 'bob', days: 2 }],
  best: [{ id: '7', name: 'ann', days: 12 }],
};

async function mount() {
  const api = { get: vi.fn().mockResolvedValue({ data: DATA }), save: vi.fn().mockResolvedValue({ data: DATA }) };
  const el = document.createElement('div');
  document.body.appendChild(el);
  const root = createRoot(el);
  await act(async () => { root.render(<Streaks api={api} Card={Card} />); });
  await act(async () => { await Promise.resolve(); });
  return { el, api, root };
}

const button = (el, label) => [...el.querySelectorAll('button')].find((b) => b.textContent.includes(label));

test('shows running streaks and the best ever', async () => {
  const { el, root } = await mount();
  expect(el.textContent).toContain('Running now · 2');
  expect(el.textContent).toContain('9 days');
  expect(el.textContent).toContain('Best ever: ann 12d');
  expect(button(el, 'Save').disabled).toBe(true);          // nothing changed yet
  act(() => root.unmount());
});

test('a new milestone enables saving, sorted by days', async () => {
  const { el, api, root } = await mount();
  await act(async () => { button(el, 'Add milestone').click(); });
  expect(button(el, 'Save').disabled).toBe(false);
  await act(async () => { button(el, 'Save').click(); });
  expect(api.save.mock.calls[0][0].milestones.map((m) => m.days)).toEqual([3, 7, 14]);
  act(() => root.unmount());
});
