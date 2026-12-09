import React, { useState, useEffect, useRef } from 'react';
import { Box, TextField, Typography, Link, FormControlLabel, Checkbox } from '@mui/material';
import { CardGiftcard } from '@mui/icons-material';
import { useNavigate, useSearchParams, Link as RouterLink } from 'react-router-dom';
import AuthShell, { LegalLinks } from '../components/auth/AuthShell';
import {
  PasswordField, FormError, SubmitButton, SwitchLine, Requirement,
  MethodButton, TermsNote, BackToOptions, StepFade,
} from '../components/auth/AuthFields';
import GoogleButton from '../components/auth/GoogleButton';
import DiscordButton, { useDiscordSignInAvailable } from '../components/auth/DiscordButton';
import TelegramButton, { useTelegramSignInAvailable } from '../components/auth/TelegramButton';
import TwoFactorStep from '../components/auth/TwoFactorStep';
import useGoogleSignIn from '../components/auth/useGoogleSignIn';
import { getGoogleConfig } from '../utils/googleIdentity';
import { isTelegramMiniApp } from '../utils/telegram';
import { PALETTE } from '../theme';
import { toast } from 'react-toastify';
import { auth } from '../services/api';
import { generateFingerprint } from '../utils/fingerprint';
import { track, identify } from '../services/analytics';
import usePageMeta from '../hooks/usePageMeta';

export default function Register() {
  usePageMeta(
    'Create Your Free Account',
    'Create a free Telegizer account — includes a 14-day Pro trial. Connect your Telegram bot and automate moderation in minutes.'
  );
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const refCode = searchParams.get('ref') || '';
  const [googleOk, setGoogleOk] = useState(null); // null = still checking
  const google = useGoogleSignIn({ refCode });
  const discordOk = useDiscordSignInAvailable();
  const telegramOk = useTelegramSignInAvailable();
  const [telegramError, setTelegramError] = useState('');
  const [telegramPending, setTelegramPending] = useState('');
  useEffect(() => {
    let alive = true;
    getGoogleConfig().then((c) => { if (alive) setGoogleOk((v) => (v === null ? !!c.enabled && !isTelegramMiniApp() : v)); });
    return () => { alive = false; };
  }, []);
  // Step 1 offers the methods; ?method=email is the short form. Keep ?ref= across both.
  const emailStep = searchParams.get('method') === 'email' || (googleOk === false && discordOk === false && telegramOk === false);
  const keepRef = refCode ? { ref: refCode } : {};
  const toEmail = () => setSearchParams({ ...keepRef, method: 'email' });
  const toOptions = () => { setError(''); setSearchParams(keepRef); };
  const [form, setForm] = useState({ email: '', password: '', full_name: '' });
  // One checkbox covers ToS + Privacy + AUP (less signup friction); the backend
  // still receives both explicit acceptance flags.
  const [legalAccepted, setLegalAccepted] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [legalError, setLegalError] = useState(false);
  const [touched, setTouched] = useState({});
  const touch = (k) => setTouched((t) => ({ ...t, [k]: true }));
  // Device fingerprint — generated once on mount, sent with registration payload
  const fingerprintRef = useRef('');

  useEffect(() => {
    fingerprintRef.current = generateFingerprint();
  }, []);

  const handleChange = (e) => setForm({ ...form, [e.target.name]: e.target.value });

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    setTouched({ full_name: true, email: true });
    const fail = (msg) => { setAttempt((a) => a + 1); setError(msg); };
    if (!form.full_name.trim() || !form.email.trim()) { fail('Add your name and email to create the account.'); return; }
    if (!/^\S+@\S+\.\S+$/.test(form.email)) { fail('Check the email address — it needs an @ and a domain.'); return; }
    if (form.password.length < 8) { fail('Use a password with 8 or more characters.'); return; }
    if (!legalAccepted) { setLegalError(true); return; }
    setLoading(true);
    try {
      const res = await auth.register({
        ...form,
        ref: refCode,
        device_fingerprint: fingerprintRef.current,
        tos_accepted: true,   // 1-D-05
        aup_accepted: true,
      });
      // Cookies set by server; only persist non-sensitive user data
      if (res.data.user) {
        localStorage.setItem('user', JSON.stringify(res.data.user));
        identify(res.data.user.id, { plan: res.data.user.subscription_tier });
      }
      track('signup_completed', { ref_code: refCode || null });
      toast.success('Account created — your 14-day Pro trial is active! Verify your email to continue.');
      navigate('/verify-email');
    } catch (err) {
      setAttempt((a) => a + 1);
      const code = err.response?.data?.code;
      const msg = err.response?.data?.error;
      if (code === 'IP_SIGNUP_LIMIT') {
        setError(
          'Too many accounts were created from this network. ' +
          'Please try again later or contact support.'
        );
      } else {
        setError(msg || 'Registration failed. Please try again.');
      }
    } finally {
      setLoading(false);
    }
  };

  const emailInvalid = touched.email && form.email !== '' && !/^\S+@\S+\.\S+$/.test(form.email);
  const nameMissing = touched.full_name && !form.full_name.trim();
  const longEnough = form.password.length >= 8;

  if (google.pendingToken || telegramPending) {
    return <TwoFactorStep pendingToken={google.pendingToken || telegramPending} onBack={() => { google.clearPending(); setTelegramPending(''); }} />;
  }

  const inviteBanner = refCode && (
        <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'flex-start', mb: 3, p: 1.75, borderRadius: '10px', border: `1px solid ${PALETTE.green}40`, bgcolor: `${PALETTE.green}10` }}>
          <CardGiftcard sx={{ color: PALETTE.green, fontSize: 20, mt: 0.25 }} />
          <Typography variant="body2" color="text.secondary" sx={{ lineHeight: 1.5 }}>
            <Box component="span" sx={{ color: 'text.primary', fontWeight: 500 }}>A friend invited you.</Box>{' '}
            They get a Pro trial reward when you join.
          </Typography>
        </Box>
  );
  const switchLine = (
    <SwitchLine>
      Already have an account?{' '}
      <Link component={RouterLink} to="/login" underline="hover" sx={{ color: 'primary.light', fontWeight: 500 }}>Sign in</Link>
    </SwitchLine>
  );

  if (!emailStep) {
    return (
      <AuthShell
        scene="register"
        title="Create your free account"
        subtitle="Free plan forever, with Pro free for 14 days. No card needed."
        footer={<LegalLinks />}
      >
        <StepFade stepKey="options">
          {inviteBanner}
          <FormError message={google.error || telegramError} attempt={google.attempt} />
          <Box sx={{ display: 'grid', gap: 1.25 }}>
            <GoogleButton text="signup_with" onCredential={google.onCredential} onAvailability={setGoogleOk} busy={google.busy} />
            <DiscordButton available={discordOk} refCode={refCode} label="Sign up with Discord" />
            <TelegramButton available={telegramOk} refCode={refCode} label="Sign up with Telegram" onPending2fa={setTelegramPending} onError={setTelegramError} />
            <MethodButton onClick={toEmail}>Sign up with email</MethodButton>
          </Box>
          <TermsNote aup />
          {switchLine}
        </StepFade>
      </AuthShell>
    );
  }

  return (
    <AuthShell
      scene="register"
      title={googleOk || discordOk || telegramOk ? 'Sign up with email' : 'Create your free account'}
      subtitle="Free plan forever, with Pro free for 14 days. No card needed."
      footer={<LegalLinks />}
      above={googleOk || discordOk || telegramOk ? <BackToOptions onClick={toOptions}>All sign-up options</BackToOptions> : null}
    >
      <StepFade stepKey="email">
      {inviteBanner}

      <FormError message={error} attempt={attempt} />

      <form onSubmit={handleSubmit} noValidate>
        <TextField
          fullWidth
          label="Your name"
          name="full_name"
          value={form.full_name}
          onChange={handleChange}
          onBlur={() => touch('full_name')}
          error={nameMissing}
          helperText={nameMissing ? 'Add your name so your team knows who you are.' : ' '}
          required
          autoFocus
          autoComplete="name"
          sx={{ mb: 1.75 }}
        />
        <TextField
          fullWidth
          label="Email"
          name="email"
          type="email"
          value={form.email}
          onChange={handleChange}
          onBlur={() => touch('email')}
          error={emailInvalid}
          helperText={emailInvalid ? 'Check the email address — it needs an @ and a domain.' : 'We send a code here to verify it.'}
          required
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
          autoComplete="new-password"
          inputProps={{ 'aria-describedby': 'pw-rule' }}
          helper={<Requirement met={longEnough}><span id="pw-rule">8 or more characters</span></Requirement>}
          sx={{ mb: 2 }}
        />
        <FormControlLabel
          sx={{ mb: 0.5, mr: 0, alignItems: 'flex-start' }}
          control={
            <Checkbox
              checked={legalAccepted}
              onChange={(e) => { setLegalAccepted(e.target.checked); if (e.target.checked) setLegalError(false); }}
              size="small"
              sx={{ pt: 0.25 }}
              inputProps={{ 'aria-invalid': legalError || undefined, 'aria-describedby': legalError ? 'legal-err' : undefined }}
            />
          }
          label={
            <Typography variant="body2" color="text.secondary" sx={{ lineHeight: 1.5 }}>
              {/* target=_blank so reading a policy never destroys the half-filled form */}
              I agree to the{' '}
              <Link href="/terms" target="_blank" rel="noopener" underline="hover" sx={{ color: 'primary.light' }}>Terms</Link>,{' '}
              <Link href="/privacy" target="_blank" rel="noopener" underline="hover" sx={{ color: 'primary.light' }}>Privacy policy</Link>{' '}and{' '}
              <Link href="/acceptable-use" target="_blank" rel="noopener" underline="hover" sx={{ color: 'primary.light' }}>Acceptable use policy</Link>
            </Typography>
          }
        />
        <Typography id="legal-err" role={legalError ? 'alert' : undefined} sx={{ minHeight: 20, fontSize: '0.8125rem', color: PALETTE.red, ml: 4, mb: 2 }}>
          {legalError ? 'Tick the box to accept the terms.' : ''}
        </Typography>
        <SubmitButton loading={loading} busyLabel="Creating your account">Create account</SubmitButton>
      </form>

      {switchLine}
      </StepFade>
    </AuthShell>
  );
}
