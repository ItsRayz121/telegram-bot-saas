import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { settings } from '../services/api';
import NightModeCard from './NightModeCard';

vi.mock('react-toastify', () => ({ toast: { info: vi.fn(), error: vi.fn() } }));
vi.mock('../services/api', () => ({
  settings: {
    nightModeStatus: vi.fn(),
    uploadNightImage: vi.fn(),
    getNightImage: vi.fn(),
  },
}));

global.IS_REACT_ACT_ENVIRONMENT = true;

const mounted = [];
const flush = () => act(async () => { await Promise.resolve(); await Promise.resolve(); });

async function mount(nightMode, update = vi.fn()) {
  const el = document.createElement('div');
  document.body.appendChild(el);
  const root = createRoot(el);
  await act(async () => {
    root.render(<NightModeCard botId="official" groupId="-100" groupTitle="Hub"
      settingsData={{ timezone: 'Asia/Kolkata', night_mode: nightMode }} updateSetting={update} />);
  });
  await flush();
  mounted.push([root, el]);
  return update;
}
afterEach(() => {
  mounted.splice(0).forEach(([r, el]) => { act(() => r.unmount()); el.remove(); });
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

const chipByText = (t) => [...document.querySelectorAll('[role="button"]')].find((b) => b.textContent.trim() === t);

test('summarises the window in the group timezone and shows the live status', async () => {
  settings.nightModeStatus.mockResolvedValue({ data: { closed: true, last_error: null, kill_switch: false } });
  await mount({ enabled: true, start: '23:00', end: '06:30' });
  const text = document.body.textContent;
  expect(text).toContain('Every day · closed 23:00 → 06:30 (Asia/Kolkata) · 7 h 30 min');
  expect(text).toContain('Closed now');
});

test('toggling a day writes the days list; same open/close time is flagged', async () => {
  settings.nightModeStatus.mockResolvedValue({ data: { closed: false } });
  const update = await mount({ enabled: true, start: '06:00', end: '06:00', days: [0, 1] });
  expect(document.body.textContent).toContain('Close and open times must be different.');
  act(() => { chipByText('Tue').click(); });
  expect(update).toHaveBeenCalledWith('night_mode.days', [0]);
  act(() => { chipByText('Fri').click(); });
  expect(update).toHaveBeenCalledWith('night_mode.days', [0, 1, 4]);
});

test('shows the bot error so the admin knows why it did not close', async () => {
  settings.nightModeStatus.mockResolvedValue({ data: { closed: false, last_error: "The bot needs admin rights with 'Ban users' to close the group." } });
  await mount({ enabled: true });
  expect(document.body.textContent).toContain("needs admin rights with 'Ban users'");
});
