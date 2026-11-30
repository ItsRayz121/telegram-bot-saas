import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { auth } from '../../services/api';
import { generateFingerprint } from '../../utils/fingerprint';
import { completeSignIn } from './session';

// Sends the Google ID token to the API and finishes the sign-in (or hands back a 2FA pending token).
// Used by both the sign-in and sign-up pages: Google creates the account if there isn't one yet.
export default function useGoogleSignIn({ refCode = '' } = {}) {
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [pendingToken, setPendingToken] = useState('');
  const fingerprint = useRef('');

  useEffect(() => { try { fingerprint.current = generateFingerprint(); } catch { /* optional */ } }, []);

  const onCredential = useCallback(async (credential) => {
    setError('');
    setBusy(true);
    try {
      const res = await auth.google({
        credential,
        // The page shows "By continuing, you agree to the Terms…" next to the button.
        tos_accepted: true,
        aup_accepted: true,
        ref: refCode,
        device_fingerprint: fingerprint.current,
      });
      if (res.data.requires_2fa) { setPendingToken(res.data.totp_pending_token); return; }
      completeSignIn(res.data, navigate, { method: 'google' });
    } catch (err) {
      setAttempt((a) => a + 1);
      setError(err.response
        ? (err.response.data?.error || 'Google sign-in did not work. Try again.')
        : 'Cannot reach Telegizer right now. Check your connection and try again.');
    } finally {
      setBusy(false);
    }
  }, [navigate, refCode]);

  return { onCredential, busy, error, attempt, pendingToken, clearPending: () => setPendingToken('') };
}
