import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { vi } from 'vitest';

vi.mock('../../../services/guildizerApi', () => ({ default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));
import guildizerApi from '../../../services/guildizerApi';
import TrustedBots from './TrustedBots';
import LogChannelCheck from './LogChannelCheck';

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
afterEach(() => { mounted.splice(0).forEach(([r, el]) => { act(() => r.unmount()); el.remove(); }); vi.clearAllMocks(); });
const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });

test('Trusted bots: Add opens an inline search row, not a popup', async () => {
  guildizerApi.get.mockResolvedValue({ data: { trusted: [], installed: [{ id: '123456789012345678', name: 'MEE6' }], members_ok: true } });
  const el = render(<TrustedBots guildId="1" />);
  await flush();
  const add = [...el.querySelectorAll('button')].find((b) => b.textContent.includes('Add'));
  act(() => { add.click(); });
  expect(document.querySelector('[role="dialog"]')).toBeNull();
  expect(el.querySelector('input[aria-label="Search a bot by name or ID"]')).not.toBeNull();
  expect([...el.querySelectorAll('button')].some((b) => b.textContent === 'Trust')).toBe(true);
});

test('Log channel check: a private channel the bot can post in is one short line', async () => {
  guildizerApi.post.mockResolvedValue({ data: { public: false, channel: { name: 'bgw-nexus-reports-logs' }, bot: { missing: [] } } });
  const el = render(<LogChannelCheck guildId="1" channelId="9" />);
  await flush();
  expect(el.textContent).toContain('Private');
  expect(el.textContent).not.toContain('is not visible to @everyone');
  expect(el.textContent).toContain('Send test');
});
