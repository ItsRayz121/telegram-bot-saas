import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { BoostsCard, LeaveCard, StarboardCard } from './TelegramCommunity';

vi.mock('react-toastify', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

global.IS_REACT_ACT_ENVIRONMENT = true;

const Card = ({ title, children }) => <section aria-label={title}><h2>{title}</h2>{children}</section>;
const target = { fields: () => <span>topic picker</span> };

async function mount(node) {
  const el = document.createElement('div');
  document.body.appendChild(el);
  const root = createRoot(el);
  await act(async () => { root.render(node); });
  await act(async () => { await Promise.resolve(); });
  return { el, root };
}
const api = (data) => ({ get: vi.fn().mockResolvedValue({ data }), save: vi.fn().mockResolvedValue({ data }) });

test('starboard hides the topic picker when a channel is set, and lists the Hall of Fame', async () => {
  const data = { settings: { enabled: true, emoji: '⭐', threshold: 5, topic_id: null, channel: '-1009', xp: 20 }, kill_switch: false,
    posts: [{ id: 1, count: 7, author: 'Ann', posted_at: '2026-12-14T10:00:00Z', link: 'https://t.me/c/5003/50' }] };
  const { el, root } = await mount(<StarboardCard api={api(data)} Card={Card} target={target} />);
  expect(el.textContent).not.toContain('topic picker');
  expect(el.textContent).toContain('Ann');
  expect(el.querySelector('a[href="https://t.me/c/5003/50"]')).not.toBeNull();
  act(() => root.unmount());
});

test('boosts and leave cards render their settings and lists', async () => {
  const b = await mount(<BoostsCard Card={Card} target={target} api={api({ settings: { enabled: true, xp: 100, thank: true, message: '', topic_id: null },
    kill_switch: false, default_message: '🚀 {name} boosted the group! +{xp} XP', boosts: [{ id: 1, name: 'Ann', xp: 100, created_at: '2026-12-14T10:00:00Z' }] })} />);
  expect(b.el.textContent).toContain('+100 XP');
  expect(b.el.textContent).toContain('topic picker');
  act(() => b.root.unmount());
  const l = await mount(<LeaveCard Card={Card} api={api({ settings: { enabled: false, message: '', delete_after: 300 }, kill_switch: true, default_message: '👋 {name} left the group.' })} />);
  expect(l.el.textContent).toContain('paused for maintenance');
  act(() => l.root.unmount());
});
