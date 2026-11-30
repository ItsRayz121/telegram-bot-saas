import React, { useState } from 'react';
import { Box, TextField, Link, Typography, Button } from '@mui/material';
import { MarkEmailReadOutlined } from '@mui/icons-material';
import { Link as RouterLink } from 'react-router-dom';
import { auth } from '../services/api';
import usePageMeta from '../hooks/usePageMeta';
import AuthShell, { LegalLinks } from '../components/auth/AuthShell';
import { FormError, SubmitButton, SwitchLine } from '../components/auth/AuthFields';
import { PALETTE } from '../theme';

const EMAIL_RE = /^\S+@\S+\.\S+$/;

export default function ForgotPassword() {
  usePageMeta('Reset Password', 'Reset your Telegizer account password.');
  const [email, setEmail] = useState('');
  const [touched, setTouched] = useState(false);
  const [loading, setLoading] = useState(false);
  const [sent, setSent] = useState(false);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);

  const emailInvalid = touched && email !== '' && !EMAIL_RE.test(email);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    setTouched(true);
    if (!EMAIL_RE.test(email.trim())) {
      setAttempt((a) => a + 1);
      setError('Enter the email address you signed up with.');
      return;
    }
    setLoading(true);
    try {
      await auth.forgotPassword({ email: email.trim() });
      setSent(true);
    } catch (err) {
      setAttempt((a) => a + 1);
      setError(err.response
        ? (err.response.data?.error || 'The reset link could not be sent. Try again in a minute.')
        : 'Cannot reach Telegizer right now. Check your connection and try again.');
    } finally {
      setLoading(false);
    }
  };

  if (sent) {
    return (
      <AuthShell scene="recover" title="Check your inbox" footer={<LegalLinks />}>
        <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'flex-start', mt: 1, mb: 3, p: 2, borderRadius: '10px', border: `1px solid ${PALETTE.border2}`, bgcolor: PALETTE.bg2 }}>
          <MarkEmailReadOutlined sx={{ color: PALETTE.green, mt: 0.25 }} />
          <Typography variant="body2" color="text.secondary" sx={{ lineHeight: 1.6 }}>
            If an account exists for <Box component="span" sx={{ color: 'text.primary', fontWeight: 500, wordBreak: 'break-all' }}>{email.trim()}</Box>,
            a reset link is on its way. Open it to choose a new password.
          </Typography>
        </Box>
        <Button fullWidth variant="contained" size="large" component={RouterLink} to="/login" sx={{ height: 48 }}>
          Back to sign in
        </Button>
        <SwitchLine>
          No email after a few minutes? Check spam, or{' '}
          <Link component="button" type="button" underline="hover" onClick={() => { setSent(false); setError(''); }} sx={{ color: 'primary.light', font: 'inherit', verticalAlign: 'baseline' }}>
            send it again
          </Link>
        </SwitchLine>
      </AuthShell>
    );
  }

  return (
    <AuthShell
      scene="recover"
      title="Reset your password"
      subtitle="Enter the email you signed up with and we'll send you a link to choose a new password."
      footer={<LegalLinks />}
    >
      <FormError message={error} attempt={attempt} />
      <form onSubmit={handleSubmit} noValidate>
        <TextField
          fullWidth
          label="Email"
          type="email"
          name="email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          onBlur={() => setTouched(true)}
          error={emailInvalid}
          helperText={emailInvalid ? 'Check the email address — it needs an @ and a domain.' : ' '}
          required
          autoFocus
          autoComplete="email"
          inputProps={{ autoCapitalize: 'none', spellCheck: false }}
          sx={{ mb: 2 }}
        />
        <SubmitButton loading={loading} busyLabel="Sending link">Send reset link</SubmitButton>
      </form>
      <SwitchLine>
        Remembered it?{' '}
        <Link component={RouterLink} to="/login" underline="hover" sx={{ color: 'primary.light', fontWeight: 500 }}>Back to sign in</Link>
      </SwitchLine>
    </AuthShell>
  );
}
