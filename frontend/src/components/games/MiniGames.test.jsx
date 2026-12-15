import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import MiniGames from './MiniGames';

vi.mock('react-toastify', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

global.IS_REACT_ACT_ENVIRONMENT = true;

const Card = ({ title, children }) => <section aria-label={title}><h2>{title}</h2>{children}</section>;
const base = { kinds: ['unscramble', 'number'], open_minutes: [2, 5, 10], settings: { words: [], only_mine: false }, builtin_words: 68, kill_switch: false };

async function mount(data) {
  const api = { get: vi.fn().mockResolvedValue({ data }), start: vi.fn().mockResolvedValue({}), stop: vi.fn().mockResolvedValue({}), saveWords: vi.fn() };
  const el = document.createElement('div');
  document.body.appendChild(el);
  await act(async () => { createRoot(el).render(<MiniGames api={api} Card={Card} target={{ fields: () => null }} />); });
  await act(async () => { await Promise.resolve(); });
  return { el, api };
}
const button = (el, label) => [...el.querySelectorAll('button')].find((b) => b.textContent.includes(label));

test('starts the chosen game; past games show the answer and winner', async () => {
  const { el, api } = await mount({ ...base, games: [{ id: 1, kind: 'unscramble', answer: 'garden', status: 'won', winner_name: 'Ann', created_at: '2026-12-14T09:00:00Z' }] });
  expect(el.textContent).toContain('GARDEN · Ann');
  await act(async () => { button(el, 'Guess the number').click(); });
  await act(async () => { button(el, 'Start game').click(); });
  expect(api.start).toHaveBeenCalledWith({ kind: 'number', minutes: 5, xp: 30 });
});

test('a live game can only be stopped', async () => {
  const { el, api } = await mount({ ...base, games: [{ id: 4, kind: 'number', answer: null, status: 'live', ends_at: '2026-12-14T09:05:00Z' }] });
  expect(button(el, 'Start game')).toBeUndefined();
  await act(async () => { button(el, 'Stop').click(); });
  expect(api.stop).toHaveBeenCalledWith(4);
});
