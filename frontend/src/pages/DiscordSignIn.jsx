import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Box, CircularProgress, Link, Typography } from '@mui/material';
import { useNavigate, Link as RouterLink } from 'react-router-dom';
import AuthShell, { LegalLinks } from '../components/auth/AuthShell';
import { FormError, MethodButton, SubmitButton, SwitchLine } from '../components/auth/AuthFields';
import TwoFactorStep from '../components/auth/TwoFactorStep';
import { DiscordMark, startDiscordSignIn } from '../components/auth/DiscordButton';
import { completeSignIn, rememberReturnPathIfNone } from '../components/auth/session';
import { auth, liveSessionUser } from '../services/api';
import { activeDiscordAccount, guildizerConfirmSignin, guildizerLinkAccount } from '../services/guildizerApi';
import { generateFingerprint } from '../utils/fingerprint';
import { toast } from 'react-toastify';
import usePageMeta from '../hooks/usePageMeta';

// The Discord name inside a ticket, for display only (the payload is signed, not secret).
export function ticketDiscordName(ticket) {
  try {
    const part = ticket.split('.')[0].replace(/-/g, '+').replace(/_/g, '/');
    const body = JSON.parse(atob(part + '='.repeat((4 - (part.length % 4)) % 4)));
    return body.u ? `@${body.u}` : (body.n || 'your Discord account');
  } catch {
    return 'your Discord account';
  }
}

const accountLabel = (u) => u?.email || (u?.telegram_username ? `@${u.telegram_username} (Telegram)` : u?.full_name) || 'this account';

// Back from Discord after "Continue with Discord" (website button or the bot's
// "Sign up with Discord"): /auth/discord?ticket=... The ticket is single-use and
// expires in two minutes; the API signs in to the linked account or makes one.
// Then the Discord account is linked, so its servers show up straight away.
// Already signed in here: ask first, naming both accounts. On a shared computer the
// signed-in account may be someone else's, and linking must never happen silently.
export default function DiscordSignIn() {
  usePageMeta('Signing in with Discord', 'Finishing your Discord sign-in.');
  const navigate = useNavigate();
  const [error, setError] = useState('');
  const [pendingToken, setPendingToken] = useState('');
  const [choice, setChoice] = useState(null);   // { discord, account } while asking
  const [busy, setBusy] = useState(false);
  const started = useRef(false);
  const ticketRef = useRef('');
  const refRef = useRef('');

  const signIn = useCallback(async () => {
    try {
      const { data } = await auth.discord({
        ticket: ticketRef.current, tos_accepted: true, ref: refRef.current, device_fingerprint: generateFingerprint(),
      });
      // Show the Discord account just used, not one picked earlier in this browser.
      activeDiscordAccount.set('');
      if (data.requires_2fa) {
        // Link on the Discord page after the code (its ?connected=1 does that).
        rememberReturnPathIfNone('/guildizer?connected=1');
        setPendingToken(data.totp_pending_token);
        return;
      }
      localStorage.setItem('token', data.token);
      try { await guildizerLinkAccount(); } catch { /* the Discord page links on its next connect */ }
      rememberReturnPathIfNone('/guildizer');
      completeSignIn(data, navigate, { method: 'discord' });
    } catch (err) {
      setError(err.response?.data?.error
        || (err.response ? `Discord sign-in failed (${err.response.status}). Try again.`
          : 'Cannot reach Telegizer right now. Check your connection and try again.'));
    }
  }, [navigate]);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const params = new URLSearchParams(window.location.search);
    const ticket = params.get('ticket') || '';
    // Keep the ticket out of history, screenshots and referrers.
    window.history.replaceState(null, '', '/auth/discord');
    if (!ticket) {
      setError('This sign-in link is missing its Discord details. Try Continue with Discord again.');
      return;
    }
    ticketRef.current = ticket;
    try { refRef.current = sessionStorage.getItem('discord_signin_ref') || ''; sessionStorage.removeItem('discord_signin_ref'); } catch { /* ignore */ }
    (async () => {
      try {
        await guildizerConfirmSignin(ticket);
      } catch (err) {
        setError(err.response?.status === 403
          ? 'This sign-in link was started on another device or browser. Press Continue with Discord here to sign in.'
          : (err.response ? 'That Discord sign-in link has expired. Try Continue with Discord again.'
            : 'Cannot reach Telegizer right now. Check your connection and try again.'));
        return;
      }
      const user = await liveSessionUser();
      if (user) {
        setChoice({ discord: ticketDiscordName(ticket), account: accountLabel(user) });
        return;
      }
      await signIn();
    })();
  }, [signIn]);

  const connectHere = async () => {
    setBusy(true);
    try {
      await guildizerLinkAccount();
      activeDiscordAccount.set('');
      toast.success('Discord connected to your account.');
      navigate('/guildizer', { replace: true });
    } catch {
      setBusy(false);
      setChoice(null);
      setError("Couldn't connect Discord to your account. Open Settings and press Connect Discord.");
    }
  };

  const useOtherAccount = async () => {
    setBusy(true);
    // Sign this browser out of the website account (not of Discord), then sign in with Discord.
    try { await auth.logout(); } catch { /* the local session is cleared below anyway */ }
    ['token', 'refresh_token', 'user'].forEach((k) => localStorage.removeItem(k));
    setChoice(null);
    await signIn();
  };

  if (pendingToken) {
    return <TwoFactorStep pendingToken={pendingToken} onBack={() => navigate('/login')} />;
  }

  if (choice && !error) {
    return (
      <AuthShell
        title="Connect Discord to this account?"
        subtitle={`You're signed in as ${choice.account}.`}
        footer={<LegalLinks />}
      >
        <Typography variant="body2" color="text.secondary" mb={2.5}>
          <b>{choice.discord}</b> will be added to <b>{choice.account}</b>, and its servers will show up there.
          If this isn't your account, use a different one.
        </Typography>
        <Box sx={{ display: 'grid', gap: 1.25 }}>
          <SubmitButton type="button" loading={busy} busyLabel="Connecting" onClick={connectHere}>
            Connect to this account
          </SubmitButton>
          <MethodButton icon={<DiscordMark />} onClick={busy ? undefined : useOtherAccount}>
            Use a different account
          </MethodButton>
        </Box>
      </AuthShell>
    );
  }

  return (
    <AuthShell
      title={error ? "Couldn't sign in with Discord" : 'Signing you in'}
      subtitle={error ? '' : 'Finishing your Discord sign-in. This takes a second.'}
      footer={<LegalLinks />}
    >
      {error ? (
        <>
          <FormError message={error} attempt={1} />
          <MethodButton icon={<DiscordMark />} onClick={() => startDiscordSignIn()}>Try Continue with Discord again</MethodButton>
          <SwitchLine>
            <Link component={RouterLink} to="/login" underline="hover" sx={{ color: 'primary.light', fontWeight: 500 }}>
              Other ways to sign in
            </Link>
          </SwitchLine>
        </>
      ) : (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }} role="status">
          <CircularProgress size={20} />
          <Typography variant="body2" color="text.secondary">Connecting your Discord account</Typography>
        </Box>
      )}
    </AuthShell>
  );
}
