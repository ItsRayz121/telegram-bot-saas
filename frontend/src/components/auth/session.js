// What happens once the API has signed someone in (password, 2FA or Google): store the session the
// way the rest of the app expects, then send them to the right page.
import { toast } from 'react-toastify';
import { track, identify } from '../../services/analytics';

// One-shot return path, same-site paths only: the group-invite page, or a Guildizer page
// someone opened while logged out (e.g. "Connect your Discord" from the bot's DM card).
const RETURN_PATHS = [/^\/group-team\/join\/[\w-]+$/, /^\/guildizer(\/[\w-]+)*\/?(\?[\w=&-]*)?$/];

export function isSafeReturnPath(p) {
  return !!p && RETURN_PATHS.some((re) => re.test(p));
}

export function rememberReturnPath(p) {
  if (!isSafeReturnPath(p)) return;
  try { sessionStorage.setItem('post_login_redirect', p); } catch { /* ignore */ }
}

// Same, but keeps a return path that is already waiting (e.g. a Guildizer page from the bot).
export function rememberReturnPathIfNone(p) {
  try { if (sessionStorage.getItem('post_login_redirect')) return; } catch { return; }
  rememberReturnPath(p);
}

export function postLoginPath() {
  try {
    const p = sessionStorage.getItem('post_login_redirect');
    sessionStorage.removeItem('post_login_redirect');
    if (isSafeReturnPath(p)) return p;
  } catch { /* ignore */ }
  return '/dashboard';
}

export function completeSignIn(data, navigate, { method = 'email' } = {}) {
  localStorage.setItem('token', data.token);
  localStorage.setItem('user', JSON.stringify(data.user));
  if (data.created) {
    identify(data.user.id, { plan: data.user.subscription_tier });
    track('signup_completed', { method });
    toast.success('Account created — your 14-day Pro trial is active.');
    navigate(postLoginPath()); // keeps a pending group-invite return path
    return;
  }
  // Accounts made in Telegram or with Discord may have no email: nothing to verify.
  if (!data.user.email_verified && data.user.email) {
    navigate('/verify-email');
    return;
  }
  toast.success('Welcome back!');
  navigate(postLoginPath());
}
