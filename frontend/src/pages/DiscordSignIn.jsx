import React, { useEffect, useRef, useState } from 'react';
import { Box, CircularProgress, Link, Typography } from '@mui/material';
import { useNavigate, Link as RouterLink } from 'react-router-dom';
import AuthShell, { LegalLinks } from '../components/auth/AuthShell';
import { FormError, MethodButton, SwitchLine } from '../components/auth/AuthFields';
import TwoFactorStep from '../components/auth/TwoFactorStep';
import { DiscordMark, startDiscordSignIn } from '../components/auth/DiscordButton';
import { completeSignIn, rememberReturnPathIfNone } from '../components/auth/session';
import { auth } from '../services/api';
import { activeDiscordAccount, guildizerConfirmSignin, guildizerLinkAccount } from '../services/guildizerApi';
import { generateFingerprint } from '../utils/fingerprint';
import usePageMeta from '../hooks/usePageMeta';

// Back from Discord after "Continue with Discord" (website button or the bot's
// "Sign up with Discord"): /auth/discord?ticket=... The ticket is single-use and
// expires in two minutes; the API signs in to the linked account or makes one.
// Then the Discord account is linked, so its servers show up straight away.
export default function DiscordSignIn() {
  usePageMeta('Signing in with Discord', 'Finishing your Discord sign-in.');
  const navigate = useNavigate();
  const [error, setError] = useState('');
  const [pendingToken, setPendingToken] = useState('');
  const started = useRef(false);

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
    let ref = '';
    try { ref = sessionStorage.getItem('discord_signin_ref') || ''; sessionStorage.removeItem('discord_signin_ref'); } catch { /* ignore */ }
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
      try {
        const { data } = await auth.discord({
          ticket, tos_accepted: true, ref, device_fingerprint: generateFingerprint(),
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
    })();
  }, [navigate]);

  if (pendingToken) {
    return <TwoFactorStep pendingToken={pendingToken} onBack={() => navigate('/login')} />;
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
