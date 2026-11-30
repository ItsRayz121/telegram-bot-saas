// What happens once the API has signed someone in (password, 2FA or Google): store the session the
// way the rest of the app expects, then send them to the right page.
import { toast } from 'react-toastify';
import { track, identify } from '../../services/analytics';

// One-shot return path set by the group-invite page. Same-site paths only.
export function postLoginPath() {
  try {
    const p = sessionStorage.getItem('post_login_redirect');
    sessionStorage.removeItem('post_login_redirect');
    if (p && /^\/group-team\/join\/[\w-]+$/.test(p)) return p;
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
  if (!data.user.email_verified) {
    navigate('/verify-email');
    return;
  }
  toast.success('Welcome back!');
  navigate(postLoginPath());
}
