import React, { useEffect, useState } from 'react';
import { Box, TextField, Link } from '@mui/material';
import { useNavigate, useSearchParams, Link as RouterLink } from 'react-router-dom';
import AuthShell, { LegalLinks } from '../components/auth/AuthShell';
import {
  PasswordField, FormError, SubmitButton, SwitchLine,
  MethodButton, TermsNote, BackToOptions, StepFade,
} from '../components/auth/AuthFields';
import GoogleButton from '../components/auth/GoogleButton';
import DiscordButton, { useDiscordSignInAvailable } from '../components/auth/DiscordButton';
import TelegramButton, { useTelegramSignInAvailable } from '../components/auth/TelegramButton';
import TwoFactorStep from '../components/auth/TwoFactorStep';
import useGoogleSignIn from '../components/auth/useGoogleSignIn';
import { completeSignIn } from '../components/auth/session';
import { auth } from '../services/api';
import { getGoogleConfig } from '../utils/googleIdentity';
import { isTelegramMiniApp } from '../utils/telegram';
import usePageMeta from '../hooks/usePageMeta';

const EMAIL_RE = /^\S+@\S+\.\S+$/;

// ?error= from a cancelled or failed "Continue with Discord".
const DISCORD_ERRORS = {
  access_denied: 'Discord sign-in was cancelled. Pick a way to sign in.',
  discord_signin_off: 'Discord sign-in is turned off right now. Use another way to sign in.',
  default: "Discord sign-in didn't finish. Try again, or use another way to sign in.",
};

// Sign in. Step 1 offers the methods (Google, or email). Step 2 (?method=email) is a short email +
// password form. If Google sign-in is unavailable the page goes straight to the email form.
export default function Login() {
  usePageMeta(
    'Sign In',
    'Sign in to your Telegizer dashboard to manage your Telegram bots, groups, and automations.'
  );
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const [googleOk, setGoogleOk] = useState(null); // null = still checking
  const google = useGoogleSignIn();
  const discordOk = useDiscordSignInAvailable();
  const telegramOk = useTelegramSignInAvailable();
  const [telegramError, setTelegramError] = useState('');
  // Landing straight on ?method=email: still find out whether to offer "All sign-in options".
  useEffect(() => {
    let alive = true;
    getGoogleConfig().then((c) => { if (alive) setGoogleOk((v) => (v === null ? !!c.enabled && !isTelegramMiniApp() : v)); });
    return () => { alive = false; };
  }, []);

  const [form, setForm] = useState({ email: '', password: '' });
  const [emailTouched, setEmailTouched] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [pendingToken, setPendingToken] = useState('');

  // Straight to the email form only when neither one-click method is available.
  const emailStep = params.get('method') === 'email' || (googleOk === false && discordOk === false && telegramOk === false);
  const discordError = DISCORD_ERRORS[params.get('error')] || (params.get('error') ? DISCORD_ERRORS.default : '');
  const toEmail = () => setParams({ method: 'email' });
  const toOptions = () => { setError(''); setParams({}); };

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
      if (res.data.requires_2fa) setPendingToken(res.data.totp_pending_token);
      else completeSignIn(res.data, navigate);
    } catch (err) {
      setAttempt((a) => a + 1);
      if (!err.response) {
        setError('Cannot reach Telegizer right now. Check your connection, wait 30 seconds and try again.');
      } else {
        setError(err.response.data?.error || `Sign-in failed (${err.response.status}). Please try again.`);
      }
    } finally {
      setLoading(false);
    }
  };

  const twoFactorToken = pendingToken || google.pendingToken;
  if (twoFactorToken) {
    return <TwoFactorStep pendingToken={twoFactorToken} onBack={() => { setPendingToken(''); google.clearPending(); setError(''); }} />;
  }

  const switchLine = (
    <SwitchLine>
      New to Telegizer?{' '}
      <Link component={RouterLink} to="/register" underline="hover" sx={{ color: 'primary.light', fontWeight: 500 }}>
        Create a free account
      </Link>
    </SwitchLine>
  );

  if (!emailStep) {
    return (
      <AuthShell title="Sign in to Telegizer" subtitle="Welcome back. Choose how you'd like to sign in." footer={<LegalLinks />}>
        <StepFade stepKey="options">
          <FormError message={google.error || telegramError || discordError} attempt={google.attempt} />
          <Box sx={{ display: 'grid', gap: 1.25 }}>
            <GoogleButton text="continue_with" onCredential={google.onCredential} onAvailability={setGoogleOk} busy={google.busy} />
            <DiscordButton available={discordOk} />
            <TelegramButton available={telegramOk} onPending2fa={setPendingToken} onError={setTelegramError} />
            <MethodButton onClick={toEmail}>Continue with email</MethodButton>
          </Box>
          <TermsNote />
          {switchLine}
        </StepFade>
      </AuthShell>
    );
  }

  const emailInvalid = emailTouched && form.email !== '' && !EMAIL_RE.test(form.email);
  return (
    <AuthShell
      title={googleOk || discordOk || telegramOk ? 'Sign in with email' : 'Welcome back'}
      subtitle="Enter the email and password for your Telegizer account."
      footer={<LegalLinks />}
      above={googleOk || discordOk || telegramOk ? <BackToOptions onClick={toOptions} /> : null}
    >
      <StepFade stepKey="email">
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
        {switchLine}
      </StepFade>
    </AuthShell>
  );
}
