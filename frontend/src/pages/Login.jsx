import React, { useState } from 'react';
import { Box, TextField, Link } from '@mui/material';
import { useNavigate, Link as RouterLink } from 'react-router-dom';
import AuthShell, { LegalLinks } from '../components/auth/AuthShell';
import { PasswordField, FormError, SubmitButton, SwitchLine } from '../components/auth/AuthFields';
import { toast } from 'react-toastify';
import { auth } from '../services/api';
import usePageMeta from '../hooks/usePageMeta';

// One-shot return path set by the group-invite page. Same-site paths only.
function postLoginPath() {
  try {
    const p = sessionStorage.getItem('post_login_redirect');
    sessionStorage.removeItem('post_login_redirect');
    if (p && /^\/group-team\/join\/[\w-]+$/.test(p)) return p;
  } catch { /* ignore */ }
  return '/dashboard';
}

export default function Login() {
  usePageMeta(
    'Sign In',
    'Sign in to your Telegizer dashboard to manage your Telegram bots, groups, and automations.'
  );
  const navigate = useNavigate();
  const [form, setForm] = useState({ email: '', password: '' });
  const [emailTouched, setEmailTouched] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  // 2FA flow state
  const [requires2FA, setRequires2FA] = useState(false);
  const [pendingToken, setPendingToken] = useState('');
  const [totpCode, setTotpCode] = useState('');
  const [totpLoading, setTotpLoading] = useState(false);

  const handleChange = (e) => setForm({ ...form, [e.target.name]: e.target.value });

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    if (!form.email.trim() || !form.password) {
      setAttempt((a) => a + 1);
      setError('Enter your email and password to sign in.');
      return;
    }
    setLoading(true);
    try {
      const res = await auth.login(form);
      if (res.data.requires_2fa) {
        // Step 2: need TOTP code
        setPendingToken(res.data.totp_pending_token);
        setRequires2FA(true);
      } else {
        localStorage.setItem('token', res.data.token);
        localStorage.setItem('user', JSON.stringify(res.data.user));
        if (!res.data.user.email_verified) {
          navigate('/verify-email');
        } else {
          toast.success('Welcome back!');
          navigate(postLoginPath());
        }
      }
    } catch (err) {
      setAttempt((a) => a + 1);
      if (!err.response) {
        // No response = backend is down / network error / CORS block
        setError('Cannot reach Telegizer right now. Check your connection, wait 30 seconds and try again.');
      } else {
        setError(err.response.data?.error || `Login failed (${err.response.status}). Please try again.`);
      }
    } finally {
      setLoading(false);
    }
  };

  const handleTotpSubmit = async (e) => {
    e.preventDefault();
    if (!totpCode.trim()) return;
    setError('');
    setTotpLoading(true);
    try {
      const res = await auth.verifyTotpLogin({
        totp_pending_token: pendingToken,
        totp_code: totpCode.trim(),
      });
      localStorage.setItem('token', res.data.token);
      localStorage.setItem('user', JSON.stringify(res.data.user));
      if (!res.data.user.email_verified) {
        navigate('/verify-email');
      } else {
        toast.success('Welcome back!');
        navigate(postLoginPath());
      }
    } catch (err) {
      setAttempt((a) => a + 1);
      setError(err.response?.data?.error || 'That code did not work. Codes change every 30 seconds — try the current one.');
    } finally {
      setTotpLoading(false);
    }
  };

  const emailInvalid = emailTouched && form.email !== '' && !/^\S+@\S+\.\S+$/.test(form.email);

  // ── 2FA code entry screen ────────────────────────────────────────────────────
  if (requires2FA) {
    return (
      <AuthShell
        title="Enter your 2FA code"
        subtitle="Open your authenticator app and type the 6-digit code, or use one of your backup codes."
        footer={<LegalLinks />}
      >
        <FormError message={error} attempt={attempt} />
        <form onSubmit={handleTotpSubmit} noValidate>
          <TextField
            fullWidth
            label="Code"
            value={totpCode}
            onChange={(e) => setTotpCode(e.target.value.replace(/\s+/g, ''))}
            inputProps={{ maxLength: 12, inputMode: 'numeric', autoComplete: 'one-time-code', style: { letterSpacing: '0.3em', fontSize: '1.25rem' } }}
            autoFocus
            helperText="This browser stays trusted for 48 hours."
            sx={{ mb: 3 }}
          />
          <SubmitButton loading={totpLoading} busyLabel="Checking code" disabled={totpLoading || !totpCode.trim()}>
            Verify and sign in
          </SubmitButton>
        </form>
        <SwitchLine>
          <Link
            component="button"
            type="button"
            onClick={() => { setRequires2FA(false); setPendingToken(''); setTotpCode(''); setError(''); }}
            underline="hover"
            sx={{ color: 'text.secondary', font: 'inherit' }}
          >
            Use a different account
          </Link>
        </SwitchLine>
      </AuthShell>
    );
  }

  // ── Normal login screen ──────────────────────────────────────────────────────
  return (
    <AuthShell title="Welcome back" subtitle="Sign in to manage your groups and bots." footer={<LegalLinks />}>
      <FormError message={error} attempt={attempt} />
      <form onSubmit={handleSubmit} noValidate>
        <TextField
          fullWidth
          label="Email"
          name="email"
          type="email"
          value={form.email}
          onChange={handleChange}
          onBlur={() => setEmailTouched(true)}
          error={emailInvalid}
          helperText={emailInvalid ? 'Check the email address — it needs an @ and a domain.' : ' '}
          required
          autoFocus
          autoComplete="email"
          inputProps={{ autoCapitalize: 'none', spellCheck: false }}
          sx={{ mb: 1.75 }}
        />
        <PasswordField
          label="Password"
          name="password"
          value={form.password}
          onChange={handleChange}
          required
          autoComplete="current-password"
          helper=" "
          sx={{ mb: 0.5 }}
        />
        <Box sx={{ display: 'flex', justifyContent: 'flex-end', mb: 2.5 }}>
          <Link component={RouterLink} to="/forgot-password" underline="hover" sx={{ fontSize: '0.875rem', color: 'text.secondary' }}>
            Forgot password?
          </Link>
        </Box>
        <SubmitButton loading={loading} busyLabel="Signing in">Sign in</SubmitButton>
      </form>
      <SwitchLine>
        New to Telegizer?{' '}
        <Link component={RouterLink} to="/register" underline="hover" sx={{ color: 'primary.light', fontWeight: 500 }}>
          Create a free account
        </Link>
      </SwitchLine>
    </AuthShell>
  );
}
