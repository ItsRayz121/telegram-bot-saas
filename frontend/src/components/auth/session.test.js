import { isSafeReturnPath, rememberReturnPath, postLoginPath } from './session';

vi.mock('react-toastify', () => ({ toast: { success: vi.fn() } }));
vi.mock('../../services/analytics', () => ({ track: vi.fn(), identify: vi.fn() }));

beforeEach(() => sessionStorage.clear());

test('only same-site invite and Guildizer paths are allowed', () => {
  expect(isSafeReturnPath('/guildizer')).toBe(true);
  expect(isSafeReturnPath('/guildizer/servers/123?tab=Settings')).toBe(true);
  expect(isSafeReturnPath('/group-team/join/abc-1')).toBe(true);
  expect(isSafeReturnPath('//evil.com/guildizer')).toBe(false);
  expect(isSafeReturnPath('https://evil.com')).toBe(false);
  expect(isSafeReturnPath('/admin')).toBe(false);
  expect(isSafeReturnPath('/guildizer/../admin')).toBe(false);
});

test('a Guildizer link opened while logged out is where sign-in lands, once', () => {
  rememberReturnPath('/guildizer');
  expect(postLoginPath()).toBe('/guildizer');
  expect(postLoginPath()).toBe('/dashboard');
  rememberReturnPath('/settings/billing');
  expect(postLoginPath()).toBe('/dashboard');
});
