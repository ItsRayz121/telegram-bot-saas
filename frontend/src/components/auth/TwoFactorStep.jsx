import React, { useState } from 'react';
import { TextField, Link } from '@mui/material';
import { useNavigate } from 'react-router-dom';
import { auth } from '../../services/api';
import AuthShell, { LegalLinks } from './AuthShell';
import { FormError, SubmitButton, SwitchLine } from './AuthFields';
import { completeSignIn } from './session';

// Second step for accounts with 2FA, after a password or Google sign-in returned requires_2fa.
export default function TwoFactorStep({ pendingToken, onBack }) {
  const navigate = useNavigate();
  const [code, setCode] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);

  const submit = async (e) => {
    e.preventDefault();
    if (!code.trim()) return;
    setError('');
    setLoading(true);
    try {
      const res = await auth.verifyTotpLogin({ totp_pending_token: pendingToken, totp_code: code.trim() });
      completeSignIn(res.data, navigate);
    } catch (err) {
      setAttempt((a) => a + 1);
      setError(err.response?.data?.error || 'That code did not work. Codes change every 30 seconds — try the current one.');
    } finally {
      setLoading(false);
    }
  };

  return (
    <AuthShell
      title="Enter your 2FA code"
      subtitle="Open your authenticator app and type the 6-digit code, or use one of your backup codes."
      footer={<LegalLinks />}
    >
      <FormError message={error} attempt={attempt} />
      <form onSubmit={submit} noValidate>
        <TextField
          fullWidth
          label="Code"
          value={code}
          onChange={(e) => setCode(e.target.value.replace(/\s+/g, ''))}
          inputProps={{ maxLength: 12, inputMode: 'numeric', autoComplete: 'one-time-code', style: { letterSpacing: '0.3em', fontSize: '1.25rem' } }}
          autoFocus
          helperText="This browser stays trusted for 48 hours."
          sx={{ mb: 3 }}
        />
        <SubmitButton loading={loading} busyLabel="Checking code" disabled={loading || !code.trim()}>
          Verify and sign in
        </SubmitButton>
      </form>
      <SwitchLine>
        <Link component="button" type="button" onClick={onBack} underline="hover" sx={{ color: 'text.secondary', font: 'inherit' }}>
          Use a different account
        </Link>
      </SwitchLine>
    </AuthShell>
  );
}
