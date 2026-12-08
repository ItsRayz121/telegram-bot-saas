import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';

vi.mock('../../services/guildizerApi', () => ({ default: { get: vi.fn(), post: vi.fn() } }));

import guildizerApi from '../../services/guildizerApi';
import SetupChecklist, { roleStep } from './SetupChecklist';
import { clearBotAccess } from './useBotAccess';

global.IS_REACT_ACT_ENVIRONMENT = true;
const mounted = [];
function render(ui) {
  const el = document.createElement('div');
  document.body.appendChild(el);
  const root = createRoot(el);
  act(() => { root.render(ui); });
  mounted.push([root, el]);
  return el;
}
afterEach(() => {
  while (mounted.length) { const [r, e] = mounted.pop(); act(() => r.unmount()); e.remove(); }
  clearBotAccess();
  vi.clearAllMocks();
});
const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });

function stub(steps, access) {
  guildizerApi.get.mockImplementation((url) => Promise.resolve({
    data: url.endsWith('/bot-access') ? access : steps,
  }));
}

test('roleStep: admin or nothing above is fine, unknown stays unknown', () => {
  expect(roleStep({ admin: true, roles_above: { count: 3 } })).toBe(true);
  expect(roleStep({ admin: false, roles_above: { count: 0 } })).toBe(true);
  expect(roleStep({ admin: false, roles_above: { count: 2 } })).toBe(false);
  expect(roleStep(null)).toBe(null);
});

test('shows progress and opens the right tab', async () => {
  stub({ log_channel: true, moderation: false, welcome: false, dismissed: false, read_only: false },
    { admin: false, roles_above: { count: 1, names: ['VIP'] }, missing_guild: [], channels: {} });
  const onOpen = vi.fn();
  const el = render(<SetupChecklist guildId="7" onOpen={onOpen} />);
  await flush(); await flush();
  expect(el.textContent).toContain('1 of 4 done');
  const open = [...el.querySelectorAll('button')].filter((b) => b.textContent === 'Open');
  expect(open).toHaveLength(3);
  act(() => { open[0].click(); });
  expect(onOpen).toHaveBeenCalledWith('Moderation', 'AutoMod');
});

test('hidden when everything is done or it was dismissed', async () => {
  stub({ log_channel: true, moderation: true, welcome: true, dismissed: false },
    { admin: true, roles_above: { count: 0 }, channels: {} });
  const el = render(<SetupChecklist guildId="8" onOpen={() => {}} />);
  await flush(); await flush();
  expect(el.textContent).toBe('');
  stub({ log_channel: false, moderation: false, welcome: false, dismissed: true }, null);
  const el2 = render(<SetupChecklist guildId="9" onOpen={() => {}} />);
  await flush();
  expect(el2.textContent).toBe('');
});

test('dismiss hides it and saves', async () => {
  stub({ log_channel: false, moderation: false, welcome: false, dismissed: false, read_only: false }, null);
  guildizerApi.post.mockResolvedValue({ data: { dismissed: true } });
  const el = render(<SetupChecklist guildId="10" onOpen={() => {}} />);
  await flush(); await flush();
  act(() => { el.querySelector('[aria-label="Hide checklist"]').click(); });
  expect(el.textContent).toBe('');
  expect(guildizerApi.post).toHaveBeenCalledWith('/api/guilds/10/setup-checklist/dismiss', { dismissed: true });
});
