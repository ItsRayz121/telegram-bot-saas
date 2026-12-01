import React, { useCallback, useEffect, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { Box, Button, CircularProgress, Stack, Typography } from '@mui/material';
import { OpenInNew } from '@mui/icons-material';
import { GuildizerMark } from '../components/GuildizerLogo';
import {
  startActivity, installExternalLinkHandler, openExternal, activityContext,
} from '../utils/discordActivity';

// Shell for the Guildizer dashboard running inside Discord (Activity). Replaces the
// website's AppLayout: no Telegizer sidebar and no email login. It signs in with
// Discord, then renders the page with a slim header.

const SITE = process.env.REACT_APP_SITE_URL || 'https://telegizer.com';

const ERRORS = {
  disabled: {
    title: "Guildizer can't open inside Discord right now",
    body: 'You can still manage your server from the dashboard on the web.',
    retry: false,
  },
  declined: {
    title: 'Guildizer needs access to your Discord account',
    body: 'It reads your username and your server list so it can show the servers you manage. Nothing is posted for you.',
    retry: true,
  },
  failed: {
    title: "Couldn't sign you in",
    body: 'Check your connection and try again.',
    retry: true,
  },
};

function Centered({ children }) {
  return (
    <Box sx={{ minHeight: '100dvh', display: 'grid', placeItems: 'center', px: 3, bgcolor: 'background.default' }}>
      <Box sx={{ maxWidth: 420, textAlign: 'center' }}>{children}</Box>
    </Box>
  );
}

function webUrlFor(pathname) {
  return pathname.startsWith('/guildizer') ? `${SITE}${pathname}` : `${SITE}/guildizer`;
}

export default function ActivityLayout({ children }) {
  const [state, setState] = useState(() => {
    const ctx = activityContext();
    return ctx ? { status: 'ready', ctx, error: null } : { status: 'loading', ctx: null, error: null };
  });
  const { pathname } = useLocation();

  const run = useCallback(() => {
    setState({ status: 'loading', ctx: null, error: null });
    startActivity()
      .then((ctx) => setState({ status: 'ready', ctx, error: null }))
      .catch((e) => setState({ status: 'error', ctx: null, error: ERRORS[e?.kind] ? e.kind : 'failed' }));
  }, []);

  useEffect(() => {
    installExternalLinkHandler();
    if (!activityContext()) run();
  }, [run]);

  if (state.status === 'loading') {
    return (
      <Centered>
        <CircularProgress size={28} />
        <Typography variant="body2" color="text.secondary" sx={{ mt: 2 }}>Signing you in with Discord…</Typography>
      </Centered>
    );
  }

  if (state.status === 'error') {
    const e = ERRORS[state.error];
    return (
      <Centered>
        <Typography variant="h6" fontWeight={600}>{e.title}</Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mt: 1, mb: 3 }}>{e.body}</Typography>
        <Stack direction="row" spacing={1} justifyContent="center">
          {e.retry && <Button variant="contained" onClick={run}>Try again</Button>}
          <Button variant={e.retry ? 'text' : 'contained'} endIcon={<OpenInNew fontSize="small" />}
            onClick={() => openExternal(webUrlFor(pathname))}>
            Open on the web
          </Button>
        </Stack>
      </Centered>
    );
  }

  return (
    <>
      <Box sx={{ minHeight: '100dvh', bgcolor: 'background.default' }}>
        <Box component="header" sx={{
          display: 'flex', alignItems: 'center', gap: 1, px: { xs: 2, md: 3 }, py: 1,
          borderBottom: '1px solid', borderColor: 'divider',
        }}>
          <GuildizerMark size={20} />
          <Typography variant="subtitle2" fontWeight={600} sx={{ flexGrow: 1 }}>Guildizer</Typography>
          <Button size="small" variant="text" color="inherit" endIcon={<OpenInNew sx={{ fontSize: 16 }} />}
            onClick={() => openExternal(webUrlFor(pathname))}
            sx={{ color: 'text.secondary', fontSize: '0.8rem' }}>
            Open on the web
          </Button>
        </Box>
        <Box component="main" sx={{ pb: 4 }}>{children}</Box>
      </Box>
    </>
  );
}
