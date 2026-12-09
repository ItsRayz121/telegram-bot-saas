import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Box, Button, CircularProgress, Link, Typography } from '@mui/material';
import { MethodButton } from './AuthFields';
import { auth } from '../../services/api';
import { generateFingerprint } from '../../utils/fingerprint';
import { isTelegramMiniApp } from '../../utils/telegram';
import { completeSignIn } from './session';

// Telegram's paper-plane mark for the "Continue with Telegram" button.
export function TelegramMark({ size = 18 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path
        fill="currentColor"
        d="M21.94 4.3a1.2 1.2 0 0 0-1.62-1.06L2.6 10.08c-1.1.43-1.08 1.99.03 2.38l4.36 1.53 1.7 5.36c.24.75 1.18 1 1.76.46l2.45-2.28 4.6 3.4c.68.5 1.65.12 1.82-.71l2.62-15.92ZM9.5 14.55l-.55 3.3-1.2-3.8 9.88-6.7-8.13 7.2Z"
      />
    </svg>
  );
}

let configPromise = null;
function getTelegramConfig() {
  if (!configPromise) {
    configPromise = auth.telegramConfig()
      .then((r) => r.data || { enabled: false })
      .catch(() => { configPromise = null; return { enabled: false }; });
  }
  return configPromise;
}

// null while checking, then true/false. Off inside the Mini App (already signed in with Telegram there).
export function useTelegramSignInAvailable() {
  const [ok, setOk] = useState(() => (isTelegramMiniApp() ? false : null));
  useEffect(() => {
    if (ok === false) return undefined;
    let alive = true;
    getTelegramConfig().then((c) => { if (alive) setOk(!!c.enabled); });
    return () => { alive = false; };
  }, [ok]);
  return ok;
}

const POLL_MS = 2000;

// "Continue with Telegram": the official bot asks "Sign in on the website?" and the
// page waits for the Yes. onPending2fa gets the 2FA pending token when the account has 2FA.
export default function TelegramButton({ available, refCode = '', label = 'Continue with Telegram', onPending2fa, onError }) {
  const navigate = useNavigate();
  const [req, setReq] = useState(null);       // { token, secret, url, until }
  const [busy, setBusy] = useState(false);
  const timer = useRef(null);
  const polling = useRef(false);
  const active = useRef(null);                // the request being waited on; null after Cancel/unmount
  const fingerprint = useRef('');

  useEffect(() => { try { fingerprint.current = generateFingerprint(); } catch { /* optional */ } }, []);

  const stop = useCallback(() => {
    active.current = null;
    clearTimeout(timer.current);
    timer.current = null;
    setReq(null);
  }, []);

  const fail = useCallback((message) => { stop(); onError?.(message); }, [stop, onError]);

  const poll = useCallback(async (r) => {
    if (polling.current || active.current !== r) return;
    if (Date.now() > r.until) { fail('The Telegram sign-in request expired. Press Continue with Telegram again.'); return; }
    polling.current = true;
    try {
      const { data } = await auth.telegramPoll({
        token: r.token,
        secret: r.secret,
        tos_accepted: true,               // "By continuing, you agree…" sits under the buttons
        aup_accepted: true,
        device_fingerprint: fingerprint.current,
      });
      if (active.current !== r) return;     // cancelled while this check was in flight
      if (data.status === 'pending') {
        timer.current = setTimeout(() => poll(r), POLL_MS);
        return;
      }
      stop();
      if (data.requires_2fa) { onPending2fa?.(data.totp_pending_token); return; }
      completeSignIn(data, navigate, { method: 'telegram' });
    } catch (err) {
      if (active.current !== r) return;
      if (!err.response) {                // offline for a moment: keep waiting
        timer.current = setTimeout(() => poll(r), POLL_MS * 2);
        return;
      }
      fail(err.response.data?.error || 'Telegram sign-in did not work. Try again.');
    } finally {
      polling.current = false;
    }
  }, [fail, navigate, onPending2fa, stop]);

  // Back from the Telegram app: check straight away instead of waiting for the next tick.
  useEffect(() => {
    if (!req) return undefined;
    const onVisible = () => {
      if (document.visibilityState === 'visible') { clearTimeout(timer.current); poll(req); }
    };
    document.addEventListener('visibilitychange', onVisible);
    return () => document.removeEventListener('visibilitychange', onVisible);
  }, [req, poll]);

  useEffect(() => () => { active.current = null; clearTimeout(timer.current); }, []);

  const begin = async () => {
    onError?.('');
    setBusy(true);
    try {
      const { data } = await auth.telegramStart({ ref: refCode });
      const r = { ...data, until: Date.now() + (data.expires_in || 600) * 1000 };
      active.current = r;
      setReq(r);
      timer.current = setTimeout(() => poll(r), POLL_MS);
    } catch (err) {
      onError?.(err.response?.data?.error || 'Cannot reach Telegizer right now. Check your connection and try again.');
    } finally {
      setBusy(false);
    }
  };

  if (!available) return null;

  if (req) {
    return (
      <Box
        role="status"
        sx={{ border: 1, borderColor: 'divider', borderRadius: '4px', p: 1.5, display: 'grid', gap: 1 }}
      >
        <Button
          component="a"
          href={req.url}
          target="_blank"
          rel="noopener noreferrer"
          variant="contained"
          startIcon={<TelegramMark />}
          sx={{ height: 44, borderRadius: '4px', fontWeight: 600 }}
        >
          Open Telegram
        </Button>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
          <CircularProgress size={14} thickness={5} />
          <Typography variant="body2" color="text.secondary" sx={{ flex: 1 }}>
            Tap <b>Yes, sign me in</b> in the Telegizer bot. This page continues by itself.
          </Typography>
          <Link component="button" type="button" variant="body2" onClick={stop} underline="hover">
            Cancel
          </Link>
        </Box>
      </Box>
    );
  }

  return (
    <MethodButton icon={busy ? <CircularProgress size={16} /> : <TelegramMark />} onClick={busy ? undefined : begin}>
      {label}
    </MethodButton>
  );
}
