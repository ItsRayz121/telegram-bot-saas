import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { vi } from 'vitest';

vi.mock('../services/api', () => ({ auth: {}, totp: {}, billing: {}, userSettings: {}, telegramAccount: {}, googleCalendar: {}, referrals: {}, team: {}, groupTeam: {} }));
vi.mock('../services/guildizerApi', () => ({ guildizerUnlinkAccount: vi.fn(), default: { get: vi.fn() } }));
vi.mock('./guildizer/DiscordConnection', () => ({ default: () => null }));
vi.mock('../components/AccountGroups', () => ({ default: () => null }));
vi.mock('react-router-dom', () => ({ useNavigate: () => () => {} }));
const { Section, SignInMethods } = await import('./Settings');

global.IS_REACT_ACT_ENVIRONMENT = true;
function mount(ui) {
  const el = document.createElement('div'); document.body.appendChild(el);
  const root = createRoot(el);
  act(() => { root.render(ui); });
  return { el, done: () => { act(() => root.unmount()); el.remove(); } };
}

test('a collapsible section starts folded, opens on tap and keeps its help behind ?', () => {
  localStorage.clear();
  const { el, done } = mount(<Section id="privacy" title="Data & privacy" help="Download a copy of your data." collapsible>Body text</Section>);
  expect(el.textContent).not.toContain('Body text');
  expect(el.querySelector('[aria-label="Help: Data & privacy"]')).not.toBeNull();
  act(() => { el.querySelector('button[aria-expanded="false"]').click(); });
  expect(el.textContent).toContain('Body text');
  done();
});

test('sign-in methods show Discord connected or not', () => {
  const user = { email: 'a@b.c', auth_provider: 'email', telegram_connected: true };
  let m = mount(<SignInMethods user={user} discord="connected" />);
  expect(m.el.textContent).toContain('Discord');
  expect(m.el.querySelector('[data-state="discord-connected"]')).not.toBeNull();
  m.done();
  m = mount(<SignInMethods user={user} discord="missing" />);
  expect(m.el.querySelector('[data-state="discord-missing"]')).not.toBeNull();
  m.done();
});
