import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';

vi.mock('../../../services/guildizerApi', () => ({
  __esModule: true,
  default: { get: vi.fn(() => Promise.resolve({ data: {} })), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  guildizerEngagement: { update: vi.fn(() => Promise.resolve({ data: {} })), preview: vi.fn(() => Promise.resolve({ data: {} })) },
  guildizerXVerifyKey: { status: vi.fn(() => Promise.resolve({ data: {} })) },
}));
vi.mock('react-toastify', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));
vi.mock('../../../components/guildizer/GuildizerCollapsibleCard', () => ({
  __esModule: true,
  default: ({ children }) => <div>{children}</div>,
}));

import { guildizerEngagement } from '../../../services/guildizerApi';
import { CampaignEditDialog } from './CampaignsTab';

global.IS_REACT_ACT_ENVIRONMENT = true;

const campaign = {
  id: 7, type: 'social_task', title: 'Follow us', description: '', platform: 'x', task_url: 'https://x.com/a',
  verification_mode: 'manual', reward_xp: 10, status: 'active', channel_id: '1', tasks: [], custom_fields: [],
  settings: { banner_url: 'https://cdn.example.com/b.png', accent_color: '#ff0000' },
};

function setInput(input, value) {
  const proto = Object.getPrototypeOf(input);
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(input, value);
  act(() => { input.dispatchEvent(new Event('input', { bubbles: true })); });
}

test('campaign edit shows the saved banner and accent and sends them back', async () => {
  const el = document.createElement('div');
  document.body.appendChild(el);
  const root = createRoot(el);
  act(() => { root.render(<CampaignEditDialog guildId="9" campaign={campaign} isPaid onClose={() => {}} onSaved={() => {}} />); });
  const banner = [...document.querySelectorAll('input')].find((i) => i.value === 'https://cdn.example.com/b.png');
  expect(banner).toBeTruthy();
  const accent = [...document.querySelectorAll('input[type="color"]')].find((i) => i.value === '#ff0000');
  expect(accent).toBeTruthy();

  setInput(banner, 'http://insecure.example.com/x.png');
  expect(document.body.textContent).toContain('Must start with https://');
  setInput(banner, 'https://cdn.example.com/new.png');

  const save = [...document.querySelectorAll('button')].find((b) => b.textContent.trim() === 'Save changes');
  await act(async () => { save.dispatchEvent(new MouseEvent('click', { bubbles: true })); });
  expect(guildizerEngagement.update).toHaveBeenCalled();
  const payload = guildizerEngagement.update.mock.calls[0][2];
  expect(payload.settings.banner_url).toBe('https://cdn.example.com/new.png');
  expect(payload.settings.accent_color).toBe('#ff0000');
  act(() => root.unmount());
  el.remove();
});
