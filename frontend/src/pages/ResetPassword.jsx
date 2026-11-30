import React, { useState } from 'react';
import { Box, Link, Typography, Button } from '@mui/material';
import { CheckCircleOutline } from '@mui/icons-material';
import { Link as RouterLink, useSearchParams } from 'react-router-dom';
import { auth } from '../services/api';
import usePageMeta from '../hooks/usePageMeta';
import AuthShell, { LegalLinks } from '../components/auth/AuthShell';
import { PasswordField, FormError, SubmitButton, SwitchLine, Requirement } from '../components/auth/AuthFields';
import { PALETTE } from '../theme';

export default function ResetPassword() {
  usePageMeta('Choose a New Password', 'Choose a new password for your Telegizer account.');
  const [searchParams] = useSearchParams();
  const token = searchParams.get('token') || '';

  const [form, setForm] = useState({ new_password: '', confirm_password: '' });
  const [loading, setLoading] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState('');
  const [expired, setExpired] = useState(false);
  const [attempt, setAttempt] = useState(0);

  const longEnough = form.new_password.length >= 8;
  const matches = form.confirm_password !== '' && form.confirm_password === form.new_password;
  const set = (k) => (e) => setForm((f) => ({ ...f, [k]: e.target.value }));

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    const fail = (msg) => { setAttempt((a) => a + 1); setError(msg); };
    if (!longEnough) { fail('Use a password with 8 or more characters.'); return; }
    if (!matches) { fail('The two passwords are different. Type the same password in both fields.'); return; }
    setLoading(true);
    try {
      await auth.resetPassword({ token, new_password: form.new_password });
      setDone(true);
    } catch (err) {
      const msg = err.response?.data?.error || '';
      if (/invalid or expired/i.test(msg)) {
        setExpired(true);
      } else {
        fail(err.response ? (msg || 'The password could not be changed. Try again.') : 'Cannot reach Telegizer right now. Check your connection and try again.');
      }
    } finally {
      setLoading(false);
    }
  };

  // Missing or expired token: say so and offer the one useful next step.
  if (!token || expired) {
    return (
      <AuthShell
        scene="recover"
        title={token ? 'This reset link has expired' : 'This reset link is incomplete'}
        subtitle={token
          ? 'Reset links work once and for a limited time. Request a new one and use the latest email.'
          : 'The link is missing part of its address — it may have been cut off when copied. Request a new one.'}
        footer={<LegalLinks />}
      >
        <Button fullWidth variant="contained" size="large" component={RouterLink} to="/forgot-password" sx={{ height: 48 }}>
          Send a new reset link
        </Button>
        <SwitchLine>
          <Link component={RouterLink} to="/login" underline="hover" sx={{ color: 'text.secondary' }}>Back to sign in</Link>
        </SwitchLine>
      </AuthShell>
    );
  }

  if (done) {
    return (
      <AuthShell scene="recover" title="Password updated" footer={<LegalLinks />}>
        <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'center', mt: 1, mb: 3, p: 2, borderRadius: '10px', border: `1px solid ${PALETTE.green}40`, bgcolor: `${PALETTE.green}10` }}>
          <CheckCircleOutline sx={{ color: PALETTE.green }} />
          <Typography variant="body2" color="text.secondary">Sign in with your new password.</Typography>
        </Box>
        <Button fullWidth variant="contained" size="large" component={RouterLink} to="/login" sx={{ height: 48 }}>
          Sign in
        </Button>
      </AuthShell>
    );
  }

  return (
    <AuthShell scene="recover" title="Choose a new password" subtitle="Pick something you don't use on other sites." footer={<LegalLinks />}>
      <FormError message={error} attempt={attempt} />
      <form onSubmit={handleSubmit} noValidate>
        <PasswordField
          label="New password"
          name="new_password"
          value={form.new_password}
          onChange={set('new_password')}
          required
          autoFocus
          autoComplete="new-password"
          helper={<Requirement met={longEnough}>8 or more characters</Requirement>}
          sx={{ mb: 2 }}
        />
        <PasswordField
          label="Confirm new password"
          name="confirm_password"
          value={form.confirm_password}
          onChange={set('confirm_password')}
          required
          autoComplete="new-password"
          helper={<Requirement met={matches}>Both passwords match</Requirement>}
          sx={{ mb: 3 }}
        />
        <SubmitButton loading={loading} busyLabel="Saving password">Save new password</SubmitButton>
      </form>
      <SwitchLine>
        <Link component={RouterLink} to="/login" underline="hover" sx={{ color: 'text.secondary' }}>Back to sign in</Link>
      </SwitchLine>
    </AuthShell>
  );
}
