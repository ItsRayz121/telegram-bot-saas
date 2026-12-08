import {
  isSafeReturnPath, rememberReturnPath, rememberReturnPathIfNone, postLoginPath, completeSignIn,
} from './session';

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

test('a waiting return path is kept by rememberReturnPathIfNone', () => {
  rememberReturnPath('/guildizer/referrals');
  rememberReturnPathIfNone('/guildizer');
  expect(postLoginPath()).toBe('/guildizer/referrals');
  rememberReturnPathIfNone('/guildizer');
  expect(postLoginPath()).toBe('/guildizer');
});

test('an account with no email (Telegram or Discord) is not sent to verify its email', () => {
  const navigate = vi.fn();
  completeSignIn({ token: 't', user: { id: 1, email: null, email_verified: false } }, navigate);
  expect(navigate).toHaveBeenCalledWith('/dashboard');
  completeSignIn({ token: 't', user: { id: 2, email: 'a@b.c', email_verified: false } }, navigate);
  expect(navigate).toHaveBeenLastCalledWith('/verify-email');
});
