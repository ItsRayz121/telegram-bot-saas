import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, Avatar, Box, Button, CircularProgress, TextField, Typography } from '@mui/material';
import { useParams } from 'react-router-dom';
import AuthShell, { LegalLinks } from '../components/auth/AuthShell';
import { MethodButton, SubmitButton } from '../components/auth/AuthFields';
import { DiscordMark } from '../components/auth/DiscordButton';
import guildizerApi, { GUILDIZER_API_URL } from '../services/guildizerApi';
import usePageMeta from '../hooks/usePageMeta';

const SIGN_IN_ERRORS = { cancelled: 'You cancelled the Discord sign-in.' };
const day = (iso) => new Date(iso).toLocaleDateString([], { day: 'numeric', month: 'long', year: 'numeric' });

// Public page where someone banned from a Discord server asks to be let back in:
// /appeal/<server id>. Discord tells us who they are; the proof comes back after "#"
// and is kept in memory only.
export default function BanAppealPage() {
  const { guildId } = useParams();
  usePageMeta('Appeal a ban', 'Ask a Discord server to lift your ban.');
  const [server, setServer] = useState(null);
  const [loadError, setLoadError] = useState('');
  const [signInError, setSignInError] = useState('');
  const [who, setWho] = useState('');
  const [st, setSt] = useState(null);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const token = useRef(null);

  if (token.current === null) {
    token.current = new URLSearchParams(window.location.hash.slice(1)).get('t') || '';
  }

  const failed = useCallback((e) => {
    if (e.response?.status === 401) {
      token.current = '';
      setSt(null);
      setWho('');
      setSignInError('Your sign-in has expired. Continue with Discord again.');
    } else if (e.response?.status === 429) {
      setError('Too many tries. Wait a minute.');
    } else {
      setError('Couldn’t reach the server. Check your connection and try again.');
    }
  }, []);

  const check = useCallback(async () => {
    setError('');
    try {
      const { data } = await guildizerApi.post(`/api/appeals/${guildId}/state`, { token: token.current });
      setWho(data.name || 'you');
      setSt(data);
    } catch (e) { failed(e); }
  }, [guildId, failed]);

  useEffect(() => {
    const err = new URLSearchParams(window.location.search).get('error');
    if (err) setSignInError(SIGN_IN_ERRORS[err] || 'The Discord sign-in didn’t work. Try again.');
    // Keep the proof out of history, screenshots and copied links.
    if (window.location.hash || err) window.history.replaceState(null, '', window.location.pathname);
    guildizerApi.get(`/api/appeals/${guildId}`)
      .then(({ data }) => { setServer(data); if (token.current) check(); })
      .catch((e) => setLoadError(e.response?.status === 404
        ? 'This server doesn’t take ban appeals here. Try reaching its staff another way.'
        : 'Couldn’t load this page. Check your connection and reload.'));
  }, [guildId, check]);

  const send = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      const { data } = await guildizerApi.post(`/api/appeals/${guildId}`, { token: token.current, text });
      if (data.state === 'too_short') setError(`Write at least ${server.text_min} characters.`);
      else setSt(data);
    } catch (err) { failed(err); } finally { setBusy(false); }
  };

  const name = server?.server.name;
  const done = {
    open: 'Your appeal was sent. Come back to this page later to see the answer.',
    accepted: `Your appeal was accepted and the ban is lifted. You can join ${name} again.`,
    declined: `Your appeal was declined.${st?.until ? ` You can send another one after ${day(st.until)}.` : ''}`,
    not_banned: `This Discord account isn’t banned from ${name}.`,
    off: 'This server has stopped taking ban appeals.',
    unavailable: 'Discord didn’t answer. Try again in a minute.',
    full: 'This server has too many open appeals right now. Try again later.',
  }[st?.state];

  if (loadError) {
    return <AuthShell title="No appeals here" subtitle={loadError} footer={<LegalLinks />} />;
  }
  if (!server) {
    return (
      <AuthShell title="Appeal a ban" footer={<LegalLinks />}>
        <Box role="status" aria-label="Loading"><CircularProgress size={20} /></Box>
      </AuthShell>
    );
  }
  const { id, icon } = server.server;
  return (
    <AuthShell title="Appeal your ban" subtitle={who ? `Signed in as ${who}.` : ''} footer={<LegalLinks />}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mb: 2.5 }}>
        <Avatar src={icon ? `https://cdn.discordapp.com/icons/${id}/${icon}.png?size=96` : undefined} alt="">{name.slice(0, 1)}</Avatar>
        <Typography fontWeight={600} sx={{ minWidth: 0, overflowWrap: 'anywhere' }}>{name}</Typography>
      </Box>

      {signInError && !st && <Alert severity="warning" sx={{ mb: 2 }}>{signInError}</Alert>}
      {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}

      {!token.current && !st && (
        <>
          <Typography variant="body2" color="text.secondary" mb={2}>
            Sign in with the Discord account that was banned. We only read its name and ID.
          </Typography>
          <MethodButton icon={<DiscordMark />} onClick={() => window.location.assign(`${GUILDIZER_API_URL}/auth/discord/appeal/${guildId}`)}>
            Continue with Discord
          </MethodButton>
        </>
      )}
      {token.current && !st && !error && <Box role="status" aria-label="Checking your ban"><CircularProgress size={20} /></Box>}
      {token.current && (error || st?.state === 'unavailable') && st?.state !== 'can' && <Button onClick={check}>Try again</Button>}

      {st?.state === 'can' && (
        <Box component="form" onSubmit={send}>
          {st.ban_reason && <Typography variant="body2" color="text.secondary" mb={2} sx={{ overflowWrap: 'anywhere' }}>Ban reason: {st.ban_reason}</Typography>}
          <TextField fullWidth multiline minRows={5} required label={st.question || 'Why should the ban be lifted?'} value={text}
            inputProps={{ maxLength: server.text_max }} helperText={`${text.length} of ${server.text_max}. The server's staff will read this.`}
            onChange={(e) => setText(e.target.value)} sx={{ mb: 2 }} />
          <SubmitButton loading={busy} busyLabel="Sending" disabled={text.trim().length < server.text_min}>Send appeal</SubmitButton>
        </Box>
      )}
      {done && (
        <Alert severity={st.state === 'accepted' ? 'success' : 'info'}>
          {done}
          {st.reply && <Box sx={{ mt: 1, overflowWrap: 'anywhere' }}>The staff wrote: {st.reply}</Box>}
        </Alert>
      )}
    </AuthShell>
  );
}
