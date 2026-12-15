import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import Rewards from './Rewards';

vi.mock('react-toastify', () => ({ toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() } }));

global.IS_REACT_ACT_ENVIRONMENT = true;

const Card = ({ title, badge, children }) => (
  <section aria-label={title}><h2>{title}</h2>{typeof badge === 'string' ? <span>{badge}</span> : badge}{children}</section>
);
const target = { fromShop: (s) => ({ topic_id: s.topic_id || null }), ready: () => true, fields: () => null };

function overview(over = {}) {
  return {
    rewards: [
      { id: 1, name: 'Shoutout', details: '', kind: 'custom', cost: 300, stock: 2, per_member: 1, needs_approval: true, giveaway_id: null, active: true },
      { id: 2, name: 'Role', details: '', kind: 'role', cost: 100, stock: null, per_member: null, needs_approval: false,
        role_id: '9', role_days: 7, giveaway_id: null, active: false },
    ],
    redemptions: [
      { id: 5, reward_id: 1, reward: 'Shoutout', user_id: '7', name: 'ann', cost: 300, wallet: '', status: 'pending', created_at: '2026-12-14T10:00:00Z' },
      { id: 4, reward_id: 1, reward: 'Shoutout', user_id: '8', name: 'bob', cost: 300, wallet: '0xabc', status: 'done', created_at: '2026-12-13T10:00:00Z' },
    ],
    pending: 1,
    shop: { posted: false, topic_id: null, posted_at: null },
    giveaways: [],
    kinds: ['custom', 'whitelist', 'giveaway'],
    limit: 3,
    kill_switch: false,
    ...over,
  };
}

async function mount(data) {
  const api = { get: vi.fn().mockResolvedValue({ data }), decide: vi.fn().mockResolvedValue({ data: { ok: true } }) };
  const el = document.createElement('div');
  document.body.appendChild(el);
  const root = createRoot(el);
  await act(async () => {
    root.render(<Rewards api={api} place="group" Card={Card} target={target} roles={[{ id: '9', name: 'VIP' }]} />);
  });
  await act(async () => { await Promise.resolve(); await Promise.resolve(); });
  return { el, api, root };
}

test('lists rewards with price, stock and limits, and the waiting request first', async () => {
  const { el, root } = await mount(overview());
  const text = el.textContent;
  expect(text).toContain('2 of 3');
  expect(text).toContain('300 points · Handed over by you · 2 left · 1 per member · Needs approval');
  expect(text).toContain('Role (hidden)');
  expect(text).toContain('@VIP for 7d');
  expect(text).toContain('1 waiting');
  expect(text).toContain('ann');
  expect(text).not.toContain('0xabc');            // the done request is under "All"
  act(() => root.unmount());
});

test('approving sends the decision', async () => {
  const { el, api, root } = await mount(overview());
  const approve = [...el.querySelectorAll('button')].find((b) => b.textContent === 'Approve');
  await act(async () => { approve.click(); });
  expect(api.decide).toHaveBeenCalledWith(5, 'approve');
  act(() => root.unmount());
});

test('the shop cannot be posted with nothing for sale; new reward blocked at the limit', async () => {
  const data = overview({ rewards: [{ ...overview().rewards[1] }, { ...overview().rewards[1], id: 3 }, { ...overview().rewards[1], id: 4 }],
    redemptions: [], pending: 0 });
  const { el, root } = await mount(data);
  const button = (label) => [...el.querySelectorAll('button')].find((b) => b.textContent.includes(label));
  expect(button('Post in the group').disabled).toBe(true);
  expect(button('New reward').disabled).toBe(true);
  expect(el.textContent).toContain('Nobody has bought anything yet.');
  act(() => root.unmount());
});
