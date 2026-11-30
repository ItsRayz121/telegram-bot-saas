import api, { auth } from './api';

// Answer every request with a 401 so we can see what the response interceptor does with it.
function reply401() {
  api.defaults.adapter = (config) => Promise.reject(Object.assign(new Error('401'), {
    config, response: { status: 401, data: { error: 'Invalid credentials' }, config, headers: {} },
  }));
}

describe('401 handling on auth endpoints', () => {
  beforeEach(() => {
    localStorage.setItem('user', '{"id":1}');
    reply401();
  });

  it('a wrong password reaches the login form instead of reloading the page', async () => {
    await expect(auth.login({ email: 'a@b.c', password: 'x' })).rejects.toMatchObject({ response: { status: 401 } });
    expect(localStorage.getItem('user')).toBe('{"id":1}'); // session not cleared, no redirect
  });

  it('a wrong 2FA code stays on the code step', async () => {
    await expect(auth.verifyTotpLogin({ totp_pending_token: 't', totp_code: '1' })).rejects.toBeTruthy();
    expect(localStorage.getItem('user')).toBe('{"id":1}');
  });

  it('a mistyped current password does not log the user out', async () => {
    await expect(auth.changePassword({ current_password: 'x', new_password: 'y' })).rejects.toBeTruthy();
    expect(localStorage.getItem('user')).toBe('{"id":1}');
  });

  it('the public Google config lookup never clears a session', async () => {
    await expect(auth.googleConfig()).rejects.toBeTruthy();
    expect(localStorage.getItem('user')).toBe('{"id":1}');
  });

  it('other auth endpoints still clear an expired session', async () => {
    await expect(api.post('/api/auth/2fa/setup')).rejects.toBeTruthy();
    expect(localStorage.getItem('user')).toBeNull();
  });
});
