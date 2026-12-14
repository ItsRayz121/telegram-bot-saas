import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogContentText, DialogTitle, Divider,
  FormControlLabel, MenuItem, Stack, Switch, TextField, Typography,
} from '@mui/material';
import { ContentCopy, MarkEmailReadOutlined } from '@mui/icons-material';
import { toast } from 'react-toastify';
import HelpTip from './HelpTip';
import EmptyState from './EmptyState';

const WAITS = [0, 7, 14, 30, 90, 180, 365];
const when = (iso) => {
  const d = new Date(iso || '');
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
};
const errText = (e, fallback) => e?.response?.data?.message || e?.response?.data?.error || fallback;

/**
 * Ban appeals for a Telegram group or a Discord server. The switches are part of the
 * page's settings (saved with its Save button); answers are sent straight away.
 *   api    { list(), decide(id, { decision, reply }) } returning axios responses
 *   value  the settings section; onChange(patch)
 *   saved  whether appeals were on when the page was last saved
 *   place  'group' | 'server'
 */
export default function BanAppeals({ api, value, onChange, saved, place, questionMax, dmHelp, linkHelp }) {
  const [data, setData] = useState(null);
  const [failed, setFailed] = useState(false);
  const [asking, setAsking] = useState(null);      // { appeal, accept }
  const [reply, setReply] = useState('');
  const [busy, setBusy] = useState(false);
  const on = !!value.enabled;

  const load = useCallback(() => api.list()
    .then(({ data: d }) => { setData(d); setFailed(false); })
    .catch(() => setFailed(true)), [api]);
  useEffect(() => { load(); }, [load, saved]);

  const ask = (appeal, accept) => { setReply(''); setAsking({ appeal, accept }); };
  const decide = async () => {
    setBusy(true);
    try {
      await api.decide(asking.appeal.id, { decision: asking.accept ? 'accept' : 'decline', reply: reply.trim() });
      toast.success(asking.accept ? 'Ban lifted' : 'Appeal declined');
      setAsking(null);
      load();
    } catch (e) {
      toast.error(errText(e, "Couldn't save your answer"));
      if (e?.response?.status === 409) load();
    } finally {
      setBusy(false);
    }
  };
  const copy = () => navigator.clipboard.writeText(data.link).then(() => toast.success('Link copied'), () => toast.error("Couldn't copy"));

  const open = data?.open || [];
  const decided = data?.decided || [];
  const wait = value.wait_days ?? 30;

  return (
    <Box>
      <FormControlLabel label="Let banned people appeal" control={<Switch checked={on} onChange={(e) => onChange({ enabled: e.target.checked })} />} />
      {on && data?.kill_switch && <Alert severity="warning" sx={{ mt: 1.5 }}>Appeals are paused for maintenance.</Alert>}

      {on && (
        <>
          <Box sx={{ display: 'flex', alignItems: 'center' }}>
            <FormControlLabel sx={{ mr: 0 }} label="Message people when they’re banned"
              control={<Switch checked={value.dm_on_ban !== false} onChange={(e) => onChange({ dm_on_ban: e.target.checked })} />} />
            {dmHelp && <HelpTip title="Message on ban">{dmHelp}</HelpTip>}
          </Box>
          <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2} sx={{ mt: 2 }}>
            <TextField size="small" fullWidth label="Question" value={value.question || ''} placeholder="Why should the ban be lifted?"
              inputProps={{ maxLength: questionMax }} InputLabelProps={{ shrink: true }}
              onChange={(e) => onChange({ question: e.target.value })} />
            <TextField select size="small" fullWidth label="After a declined appeal" value={wait}
              onChange={(e) => onChange({ wait_days: Number(e.target.value) })}>
              {[...new Set([...WAITS, wait])].sort((a, b) => a - b).map((d) => (
                <MenuItem key={d} value={d}>{d ? `Wait ${d} days` : 'Can appeal again at once'}</MenuItem>
              ))}
            </TextField>
          </Stack>
        </>
      )}

      {on && saved && data?.link && (
        <Box sx={{ mt: 2 }}>
          <Box sx={{ display: 'flex', alignItems: 'center' }}>
            <Typography variant="subtitle2" fontWeight={600}>Appeal link</Typography>
            {linkHelp && <HelpTip title="Appeal link">{linkHelp}</HelpTip>}
          </Box>
          <Stack direction="row" spacing={1} alignItems="center" sx={{ mt: 0.5 }}>
            <Typography variant="body2" sx={{ flex: 1, minWidth: 0, overflowWrap: 'anywhere' }}>{data.link}</Typography>
            <Button size="small" startIcon={<ContentCopy />} onClick={copy} sx={{ flexShrink: 0 }}>Copy</Button>
          </Stack>
        </Box>
      )}

      {failed && (
        <Alert severity="error" sx={{ mt: 2 }} action={<Button color="inherit" size="small" onClick={load}>Retry</Button>}>The appeals didn’t load.</Alert>
      )}
      {(saved || open.length > 0 || decided.length > 0) && data && (
        <>
          <Divider sx={{ my: 2 }} />
          <Typography variant="subtitle2" fontWeight={600} sx={{ mb: 1 }}>Waiting for an answer{open.length ? ` (${open.length})` : ''}</Typography>
          {!open.length && <EmptyState icon={<MarkEmailReadOutlined />} text="No appeals waiting." />}
          {open.map((a, i) => (
            <Box key={a.id} sx={{ py: 1.5, borderTop: i ? '1px solid' : 0, borderColor: 'divider' }}>
              <Typography variant="body2" fontWeight={600} sx={{ overflowWrap: 'anywhere' }}>{a.name || `ID ${a.user_id}`}</Typography>
              <Typography variant="caption" color="text.secondary" display="block" sx={{ overflowWrap: 'anywhere' }}>
                {when(a.created_at)} · ID {a.user_id}{a.ban_reason ? ` · Banned for: ${a.ban_reason}` : ''}
              </Typography>
              <Typography variant="body2" sx={{ mt: 0.75, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{a.text}</Typography>
              <Stack direction="row" spacing={1} sx={{ mt: 1 }}>
                <Button size="small" variant="contained" onClick={() => ask(a, true)}>Accept</Button>
                <Button size="small" onClick={() => ask(a, false)}>Decline</Button>
              </Stack>
            </Box>
          ))}
          {decided.length > 0 && (
            <Box component="details" sx={{ mt: 2 }}>
              <Typography component="summary" variant="subtitle2" fontWeight={600} sx={{ cursor: 'pointer', minHeight: 32 }}>Answered</Typography>
              {decided.map((a) => (
                <Typography key={a.id} variant="body2" color="text.secondary" sx={{ py: 0.5, overflowWrap: 'anywhere' }}>
                  {a.name || `ID ${a.user_id}`}: {a.status === 'accepted' ? 'accepted' : 'declined'}, {when(a.decided_at)}{a.reply ? `. You wrote: ${a.reply}` : ''}
                </Typography>
              ))}
            </Box>
          )}
        </>
      )}

      <Dialog open={!!asking} onClose={() => !busy && setAsking(null)} fullWidth maxWidth="xs">
        <DialogTitle>{asking?.accept ? 'Accept this appeal?' : 'Decline this appeal?'}</DialogTitle>
        <DialogContent>
          <DialogContentText sx={{ mb: 2, overflowWrap: 'anywhere' }}>
            {asking?.accept
              ? `${asking.appeal.name || 'This person'} is unbanned and can join the ${place} again.`
              : `${asking?.appeal.name || 'This person'} stays banned.`}
          </DialogContentText>
          <TextField fullWidth multiline minRows={2} label="Message to them (optional)" value={reply}
            inputProps={{ maxLength: 300 }} onChange={(e) => setReply(e.target.value)} />
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setAsking(null)} disabled={busy}>Cancel</Button>
          <Button variant="contained" onClick={decide} disabled={busy}>{asking?.accept ? 'Accept and unban' : 'Decline'}</Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}
