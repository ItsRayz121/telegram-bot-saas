import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { toast } from 'react-toastify';
import {
  Box, Button, Chip, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, Typography,
} from '@mui/material';
import { Add, Forum, LinkOff } from '@mui/icons-material';
import guildizerApi, {
  activeDiscordAccount, guildListCache, guildizerLinkedAccounts, guildizerLoginUrl, guildizerMakePrimary, guildizerUnlinkAccount,
} from '../../services/guildizerApi';
import DiscordAccount, { SwitchAccountDialog } from './DiscordAccount';
import AccountGroups from '../../components/AccountGroups';

// Discord row of Settings > Connections: Connect / Switch / Disconnect, same as Telegram.
export default function DiscordConnection() {
  const navigate = useNavigate();
  const [state, setState] = useState({ loading: true, me: null, error: false });
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [accounts, setAccounts] = useState([]);
  const [addOpen, setAddOpen] = useState(false);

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

  // Every Discord account on this Telegizer account, with the servers each one manages.
  useEffect(() => {
    if (!state.me?.id) return undefined;
    let alive = true;
    guildizerLinkedAccounts()
      .then(({ data }) => { if (alive) setAccounts(Array.isArray(data?.accounts) ? data.accounts : []); })
      .catch(() => {});
    return () => { alive = false; };
  }, [state.me?.id]);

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

  const makePrimary = async (id) => {
    setBusy(true);
    try {
      await guildizerMakePrimary(id);
      activeDiscordAccount.set('');          // follow the primary instead of this browser's pick
      guildListCache.clear();
      window.location.reload();
    } catch {
      setBusy(false);
      toast.error("Couldn't change the primary Discord account. Try again.");
    }
  };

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
      {accounts.length > 0 && (
        <Box component="ul" sx={{ listStyle: 'none', p: 0, m: 0, mt: 1.5 }}>
          {accounts.map((a, i) => (
            <Box component="li" key={a.id}
              sx={{ display: 'flex', alignItems: 'flex-start', gap: 1, py: 0.75, borderBottom: 1, borderColor: 'divider' }}>
              <Box sx={{ flex: 1, minWidth: 0 }}>
                <Typography variant="body2" fontWeight={500} noWrap>
                  {a.global_name || a.username}
                  {a.username && <Typography component="span" variant="body2" color="text.secondary"> @{a.username}</Typography>}
                </Typography>
                <AccountGroups items={a.servers || []} noun="server" emptyText="No servers with Guildizer yet" />
              </Box>
              <Box sx={{ display: 'flex', gap: 0.5, alignItems: 'center', flexShrink: 0 }}>
                {/* The server lists the primary (newest link) first; `current` is this
                    browser's pick, which can differ after "switch account". */}
                {i === 0 && accounts.length > 1 && (
                  <Chip size="small" color="primary" label="Primary" title="The account every device opens with" />
                )}
                {a.current && i !== 0 && <Chip size="small" variant="outlined" label="Shown here" />}
                {i !== 0 && (
                  <Button size="small" disabled={busy} onClick={() => makePrimary(a.id)}>Make primary</Button>
                )}
              </Box>
            </Box>
          ))}
        </Box>
      )}
      <Box sx={{ display: 'flex', gap: 1, mt: 1.5, flexWrap: 'wrap' }}>
        <Button size="small" variant="outlined" startIcon={<Add />} onClick={() => setAddOpen(true)}>
          Add another Discord account
        </Button>
        <Button size="small" variant="outlined" onClick={() => navigate('/guildizer')}>Open Discord servers</Button>
        <Button size="small" variant="outlined" color="error" startIcon={<LinkOff />} onClick={() => setConfirm(true)}>
          Disconnect Discord
        </Button>
      </Box>
      <SwitchAccountDialog open={addOpen} onClose={() => setAddOpen(false)} me={state.me} />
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
