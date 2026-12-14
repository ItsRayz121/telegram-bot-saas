import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';

vi.mock('../../../services/guildizerApi', () => ({ default: { get: vi.fn(), put: vi.fn(), post: vi.fn() } }));
vi.mock('../../../context/GuildizerUiPrefsContext', () => ({
  useGuildizerUiPrefs: () => ({ ready: true, isOpen: () => true, toggle: () => {} }),
}));
vi.mock('../../../components/guildizer/GuildizerCommandCard', () => ({ default: () => null, GZ_LEVELING_COMMANDS: [] }));
import guildizerApi from '../../../services/guildizerApi';
import LevelingTab from './LevelingTab';

global.IS_REACT_ACT_ENVIRONMENT = true;
let root; let el;
afterEach(() => { act(() => root.unmount()); el.remove(); });
const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });

const CFG = {
  levels_enabled: true, xp_per_message: 10, xp_cooldown_seconds: 60, announce_level_up: true, levelup_message: '',
  voice: { xp_per_minute: 1, min_humans: 3 },
  leveling2: {
    penalty_warn_mode: 'fixed', penalty_warn: 1,
    rank_card: { bg_color_start: '#111111', bg_color_end: '#222222', accent_color: '#5865F2' },
    role_rewards: [{ level: 1, role_id: 'm' }, { level: 5, role_id: 'm' }],
  },
};

async function mount() {
  guildizerApi.get.mockImplementation((url) => Promise.resolve({
    data: url.endsWith('/leveling') ? CFG : { roles: [{ id: 'm', name: 'Moderator', assignable: true }] },
  }));
  el = document.createElement('div'); document.body.appendChild(el);
  root = createRoot(el);
  act(() => { root.render(<MemoryRouter><LevelingTab guildId="1" roles={[{ id: 'm', name: 'Moderator' }]} /></MemoryRouter>); });
  await flush();
}

test('rank card style shows a live preview in the chosen colours', async () => {
  await mount();
  const preview = el.querySelector('[data-testid="rank-card-preview"]');
  expect(preview).not.toBeNull();
  expect(preview.getAttribute('style') || '').toContain('linear-gradient');
  expect(preview.textContent).toContain('Level');
});

test('each milestone is one framed block holding level, XP, role and delete', async () => {
  await mount();
  const rows = el.querySelectorAll('[data-testid="milestone-row"]');
  expect(rows.length).toBe(2);
  expect(rows[1].querySelector('[aria-label="XP for milestone 2"]').value).toBe('400');   // XP is editable, beside the level
  expect(rows[1].querySelectorAll('[aria-label="Delete milestone"]')).toHaveLength(1);
});

test('XP penalties read as one row per action with the XP it costs', async () => {
  await mount();
  const rows = el.querySelectorAll('[data-testid="penalty-row"]');
  expect(rows.length).toBe(4);
  expect(rows[0].textContent).toContain('Warn');
  expect(rows[0].textContent).toContain('−1 XP');
  // The long explanation is behind the "?", not on the page.
  expect(el.textContent).not.toContain('XP never drops below 0');
});
