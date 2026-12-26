import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, Chip, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, List, ListItem,
  ListItemButton, ListItemText, Typography,
} from '@mui/material';
import { PeopleAlt } from '@mui/icons-material';
import { toast } from 'react-toastify';
import HelpTip from './HelpTip';
import GroupTeamDialog from './GroupTeamDialog';
import { botSharing } from '../services/botSharing';

const NOUN = { telegram: 'group', discord: 'server' };
const count = (n, platform) => `${n} ${NOUN[platform]}${n === 1 ? '' : 's'}`;

function ShareHelp({ platform }) {
  const noun = NOUN[platform];
  return (
    <HelpTip title="Sharing a whole bot">
      {`Someone you trust gets every ${noun} a bot looks after for you, including ones you add later. `
        + `You make a one-use code and they enter it under "Join with access code". To share a single ${noun}, use ${
          platform === 'discord' ? 'that server\'s Settings › Team' : 'that group\'s Team button'}. They never see your ${
          platform === 'discord' ? 'payment history' : 'billing'} or bot tokens.`}
    </HelpTip>
  );
}

function BotRows({ platform, onPick, reload = 0 }) {
  const [state, setState] = useState({ bots: null, error: '', paused: false });
  useEffect(() => {
    let live = true;
    setState({ bots: null, error: '' });
    botSharing[platform].bots()
      .then((r) => { if (live) setState({ bots: r.data?.bots || [], error: '', paused: !!r.data?.paused }); })
      .catch((e) => {
        if (!live) return;
        const missing = platform === 'discord' && e?.response?.status === 401;
        setState({ bots: [], error: missing ? 'Connect your Discord account first.' : e?.response?.data?.error || 'Could not load your bots.' });
      });
    return () => { live = false; };
  }, [platform, reload]);

  if (!state.bots) return <CircularProgress size={22} sx={{ m: 1 }} />;
  if (state.error) return <Alert severity="info">{state.error}</Alert>;
  if (!state.bots.length) return <Typography variant="body2" color="text.secondary">{`No bot with a ${NOUN[platform]} yet.`}</Typography>;
  return (
    <List dense disablePadding>
      {state.paused && <Alert severity="info" sx={{ mb: 1 }}>Sharing is paused right now. You can still remove people.</Alert>}
      {state.bots.map((b) => (
        <ListItemButton key={b.key} onClick={() => onPick({ ...b, platform })} sx={{ borderRadius: 1.5, gap: 1 }}>
          <ListItemText primary={b.label} primaryTypographyProps={{ noWrap: true, fontWeight: 600 }}
            secondary={`${count(b.group_count, platform)}${b.people ? ` · shared with ${b.people}` : ''}`} />
          <Chip size="small" variant="outlined" label={b.kind === 'official' ? 'Official' : 'Custom'} />
        </ListItemButton>
      ))}
    </List>
  );
}

/** "Share a whole bot": pick one of your bots, then manage who has it. Same on Telegram and Discord. */
export function ShareBotButton({ platform = 'telegram' }) {
  const [open, setOpen] = useState(false);
  const [bot, setBot] = useState(null);
  return (
    <>
      <Button size="small" variant="text" startIcon={<PeopleAlt fontSize="small" />} onClick={() => setOpen(true)}
        sx={{ whiteSpace: 'nowrap', textTransform: 'none', fontSize: '0.8rem' }}>
        Share a whole bot
      </Button>
      <Dialog open={open} onClose={() => setOpen(false)} maxWidth="xs" fullWidth>
        <DialogTitle sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
          Share a whole bot <ShareHelp platform={platform} />
        </DialogTitle>
        <DialogContent>
          {open && <BotRows platform={platform} onPick={(b) => { setOpen(false); setBot(b); }} />}
        </DialogContent>
        <DialogActions><Button onClick={() => setOpen(false)}>Close</Button></DialogActions>
      </Dialog>
      <GroupTeamDialog bot={bot} open={!!bot} onClose={() => setBot(null)} />
    </>
  );
}

function SharedWithMe({ platform }) {
  const [rows, setRows] = useState([]);
  const load = useCallback(() => {
    botSharing[platform].mine().then((r) => setRows(r.data?.bots || [])).catch(() => setRows([]));
  }, [platform]);
  useEffect(load, [load]);
  const leave = async (row) => {
    if (!window.confirm(`Leave "${row.label}"? You lose access to its ${NOUN[platform]}s until the owner shares it again.`)) return;
    try { await botSharing[platform].botLeave(row); toast.success('You left'); load(); }
    catch (e) { toast.error(e?.response?.data?.error || 'Could not leave. Try again.'); }
  };
  if (!rows.length) return null;
  return (
    <Box sx={{ mt: 1 }}>
      <Typography variant="caption" color="text.secondary">Shared with you</Typography>
      <List dense disablePadding>
        {rows.map((r) => (
          <ListItem key={r.id ?? r.bot_key} sx={{ px: 2 }} secondaryAction={<Button size="small" color="error" onClick={() => leave(r)}>Leave</Button>}>
            <ListItemText primary={r.label} primaryTypographyProps={{ noWrap: true }}
              secondary={`${r.role} · ${count(r.group_count, platform)}${r.owner_name ? ` · from ${r.owner_name}` : ''}`} />
          </ListItem>
        ))}
      </List>
    </Box>
  );
}

/** Account Settings: every bot on both platforms, who has it, and what others shared with you. */
export function SharingSettings() {
  const [bot, setBot] = useState(null);
  const [reload, setReload] = useState(0);
  return (
    <>
      <Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: { xs: 'minmax(0, 1fr)', md: 'repeat(2, minmax(0, 1fr))' } }}>
        {['telegram', 'discord'].map((p) => (
          <Box key={p}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mb: 0.5 }}>
              <Typography variant="body2" fontWeight={600}>{p === 'telegram' ? 'Telegram bots' : 'Discord bots'}</Typography>
              <ShareHelp platform={p} />
            </Box>
            <BotRows platform={p} onPick={setBot} reload={reload} />
            <SharedWithMe platform={p} />
          </Box>
        ))}
      </Box>
      <GroupTeamDialog bot={bot} open={!!bot} onClose={() => { setBot(null); setReload((n) => n + 1); }} />
    </>
  );
}
