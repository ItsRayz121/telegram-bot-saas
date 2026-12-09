import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Box, Button, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, Typography,
} from '@mui/material';
import { Forum, LinkOff } from '@mui/icons-material';
import guildizerApi, { guildizerLoginUrl, guildizerUnlinkAccount } from '../../services/guildizerApi';
import DiscordAccount from './DiscordAccount';

// Discord row of Settings > Connections: Connect / Switch / Disconnect, same as Telegram.
export default function DiscordConnection() {
  const navigate = useNavigate();
  const [state, setState] = useState({ loading: true, me: null, error: false });
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let alive = true;
    guildizerApi.get('/auth/me')
      .then(({ data }) => {
        // The admin bridge answers /auth/me without a Discord account behind it.
        if (alive) setState({ loading: false, me: data?.is_bridge_admin ? null : data, error: false });
      })
      .catch((e) => { if (alive) setState({ loading: false, me: null, error: e?.response?.status !== 401 }); });
    return () => { alive = false; };
  }, []);

  if (state.loading) return <CircularProgress size={20} />;

  if (!state.me) {
    return (
      <Box>
        <Typography variant="body2" color="text.secondary" mb={2}>
          {state.error
            ? "Couldn't check your Discord connection just now. Reload the page to try again."
            : 'Connect Discord to manage your servers with Guildizer. One Telegizer account runs both bots.'}
        </Typography>
        <Button variant="contained" startIcon={<Forum />} onClick={() => { window.location.href = guildizerLoginUrl(); }}>
          Connect Discord
        </Button>
      </Box>
    );
  }

  const disconnect = async () => {
    setBusy(true);
    try { await guildizerUnlinkAccount(); } catch { /* still show signed-out */ }
    // Another linked Discord account, if any, takes its place.
    let next = null;
    try { const { data } = await guildizerApi.get('/auth/me'); next = data?.is_bridge_admin ? null : data; } catch { /* none left */ }
    setBusy(false);
    setConfirm(false);
    setState({ loading: false, me: next, error: false });
  };

  return (
    <Box>
      <DiscordAccount me={state.me} showManage={false} />
      <Box sx={{ display: 'flex', gap: 1, mt: 1.5, flexWrap: 'wrap' }}>
        <Button size="small" variant="outlined" onClick={() => navigate('/guildizer')}>Open Discord servers</Button>
        <Button size="small" variant="outlined" color="error" startIcon={<LinkOff />} onClick={() => setConfirm(true)}>
          Disconnect Discord
        </Button>
      </Box>
      <Dialog open={confirm} onClose={() => setConfirm(false)} maxWidth="xs" fullWidth>
        <DialogTitle>Disconnect Discord?</DialogTitle>
        <DialogContent>
          <Typography variant="body2" color="text.secondary">
            This disconnects <b>{state.me?.username ? `@${state.me.username}` : 'this Discord account'}</b>.
            Its servers and their settings stay as they are, and the bot keeps running.
            You'll just need to press Connect Discord to manage them again.
          </Typography>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setConfirm(false)}>Cancel</Button>
          <Button color="error" variant="contained" disabled={busy} onClick={disconnect}>Disconnect</Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}
