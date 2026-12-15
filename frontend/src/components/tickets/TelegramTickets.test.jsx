import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import TelegramTickets from './TelegramTickets';

vi.mock('react-toastify', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

global.IS_REACT_ACT_ENVIRONMENT = true;

const Card = ({ title, badge, children }) => (
  <section aria-label={title}><h2>{title}</h2>{typeof badge === 'string' ? <span>{badge}</span> : badge}{children}</section>
);
const target = { fields: () => null };
const T = { id: 3, name: '@ann', subject: 'My deposit is missing', status: 'open', unread: true, last_at: '2026-12-14T10:00:00Z' };
const DATA = {
  settings: { enabled: true, intro: '', topic_id: null }, kill_switch: false,
  link: 'https://t.me/my_bot?start=tk_-5003', open: [T], closed: [], unread: 1,
};
const THREAD = { ticket: { ...T, unread: false }, messages: [{ id: 1, from_staff: false, author: '@ann', text: 'My deposit is missing', created_at: T.last_at }] };

async function mount() {
  const api = {
    get: vi.fn().mockResolvedValue({ data: DATA }),
    thread: vi.fn().mockResolvedValue({ data: THREAD }),
    reply: vi.fn().mockResolvedValue({ data: { ...THREAD, messages: [...THREAD.messages, { id: 2, from_staff: true, author: 'Sam', text: 'On it', created_at: T.last_at }] } }),
    setStatus: vi.fn().mockResolvedValue({ data: { ticket: { ...T, status: 'closed' } } }),
  };
  const el = document.createElement('div');
  document.body.appendChild(el);
  const root = createRoot(el);
  await act(async () => { root.render(<TelegramTickets api={api} Card={Card} target={target} />); });
  await act(async () => { await Promise.resolve(); });
  return { el, api, root };
}

const btn = (label) => [...document.querySelectorAll('button')].find((b) => b.textContent.includes(label));

test('lists open tickets with the new marker and the link', async () => {
  const { el, root } = await mount();
  expect(el.textContent).toContain('1 new');
  expect(el.textContent).toContain('My deposit is missing');
  expect(el.querySelector('input[value="https://t.me/my_bot?start=tk_-5003"]')).not.toBeNull();
  act(() => root.unmount());
});

test('opening a ticket shows the thread and sends an answer', async () => {
  const { api, root } = await mount();
  await act(async () => { btn('@ann').click(); });
  await act(async () => { await Promise.resolve(); });
  expect(api.thread).toHaveBeenCalledWith(3);
  expect(document.body.textContent).toContain('Member ·');
  const box = document.querySelector('[role="dialog"] textarea:not([aria-hidden])');
  const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set;
  await act(async () => { setter.call(box, 'On it'); box.dispatchEvent(new Event('input', { bubbles: true })); });
  await act(async () => { btn('Send').click(); });
  expect(api.reply).toHaveBeenCalledWith(3, 'On it');
  expect(document.body.textContent).toContain('Sam ·');
  act(() => root.unmount());
});
