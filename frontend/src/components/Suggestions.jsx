import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, CircularProgress, Dialog, DialogActions, DialogContent, DialogContentText, DialogTitle,
  FormControlLabel, Stack, Switch, TextField, Typography,
} from '@mui/material';
import { LightbulbOutlined } from '@mui/icons-material';
import { toast } from 'react-toastify';
import EmptyState from './EmptyState';

const errText = (e, fallback) => e?.response?.data?.message || e?.response?.data?.error || fallback;

/** A settings form that loads with its page data. Shared by Suggestions and Birthdays. */
export function useSettingsTab(api, saveError) {
  const [data, setData] = useState(null);
  const [failed, setFailed] = useState(false);
  const [form, setForm] = useState(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback((keepForm) => api.get()
    .then(({ data: d }) => { setData(d); setFailed(false); if (keepForm !== true) setForm(d.settings); })
    .catch(() => setFailed(true)), [api]);
  useEffect(() => { load(); }, [load]);

  const set = (patch) => setForm((f) => ({ ...f, ...patch }));
  const dirty = !!form && JSON.stringify(form) !== JSON.stringify(data?.settings);
  const save = async () => {
    setBusy(true);
    try {
      await api.save(form);
      toast.success('Saved');
      await load();
    } catch (e) {
      toast.error(errText(e, saveError));
    } finally {
      setBusy(false);
    }
  };
  return { data, failed, form, set, dirty, busy, save, load };
}

/** Loading and failed states, or null once there is data to show. */
export function TabPlaceholder({ tab, name }) {
  if (tab.data?.settings) return null;
  if (tab.failed) {
    return <Alert severity="error" action={<Button color="inherit" size="small" onClick={tab.load}>Retry</Button>}>The {name} didn’t load.</Alert>;
  }
  return <Box sx={{ display: 'flex', justifyContent: 'center', py: 4 }}><CircularProgress size={28} aria-label={`Loading ${name}`} /></Box>;
}

/**
 * Suggestions for a Telegram group or a Discord server.
 *   api     { get(), save(settings), decide(id, { decision, reply }) } returning axios responses
 *   place   'group' | 'server'
 *   target  { ready(form), fields(form, set) }: where they are posted
 */
export const SUGGESTIONS_HELP = 'Members write /suggest and their idea. The bot posts it with vote buttons, and you approve or decline it here. Links are refused, and each person can send 5 a day.';

export default function Suggestions({ api, place, target, bare = false }) {
  const tab = useSettingsTab(api, "Couldn't save the settings");
  const { data, form, set } = tab;
  const [asking, setAsking] = useState(null);      // { s, decision, reply }
  const [busy, setBusy] = useState(false);

  if (!data?.settings) return <TabPlaceholder tab={tab} name="suggestions" />;
  const open = data.suggestions.filter((s) => s.status === 'open');
  const answered = data.suggestions.filter((s) => s.status !== 'open');

  const decide = async () => {
    setBusy(true);
    try {
      await api.decide(asking.s.id, { decision: asking.decision, reply: asking.reply });
      toast.success(asking.decision === 'approve' ? 'Suggestion approved' : 'Suggestion declined');
      setAsking(null);
      tab.load(true);
    } catch (e) {
      toast.error(errText(e, "That didn't work. Try again."));
      if (e?.response?.status === 409 || e?.response?.status === 404) { setAsking(null); tab.load(true); }
    } finally {
      setBusy(false);
    }
  };
  const row = (s, i, children) => (
    <Box key={s.id} sx={{ py: 1.5, borderTop: i ? '1px solid' : 0, borderColor: 'divider' }}>
      <Typography variant="body1" sx={{ overflowWrap: 'anywhere', whiteSpace: 'pre-line' }}>{s.text}</Typography>
      {children}
    </Box>
  );
  const byline = (s) => `${s.up} for, ${s.down} against · ${s.name || 'A member'}`;

  return (
    <Box>
      {!bare && (
        <>
          <Typography variant="h6" component="h2" fontWeight={600}>Suggestions</Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>{SUGGESTIONS_HELP}</Typography>
        </>
      )}
      {data.kill_switch && <Alert severity="warning" sx={{ mb: 2 }}>Suggestions are paused for maintenance.</Alert>}

      <Stack spacing={2} useFlexGap sx={{ maxWidth: 480 }}>
        <FormControlLabel control={<Switch checked={form.enabled} onChange={(e) => set({ enabled: e.target.checked })} />} label="Take suggestions" />
        {form.enabled && target.fields(form, set)}
        {tab.dirty && (
          <Button variant="contained" onClick={tab.save} disabled={tab.busy || (form.enabled && !target.ready(form))} sx={{ alignSelf: 'flex-start' }}>
            {tab.busy ? 'Saving…' : 'Save'}
          </Button>
        )}
      </Stack>

      <Typography variant="subtitle2" component="h3" fontWeight={600} sx={{ mt: 3, mb: 1 }}>Waiting for an answer</Typography>
      {!open.length && <EmptyState icon={<LightbulbOutlined />} text={data.settings.enabled ? 'No open suggestions.' : `Turn suggestions on to collect ideas from your ${place}.`} />}
      {open.map((s, i) => row(s, i, (
        <>
          <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere', mt: 0.5 }}>{byline(s)}</Typography>
          <Stack direction="row" spacing={1} sx={{ mt: 1 }}>
            <Button size="small" variant="outlined" onClick={() => setAsking({ s, decision: 'approve', reply: '' })}>Approve</Button>
            <Button size="small" onClick={() => setAsking({ s, decision: 'decline', reply: '' })}>Decline</Button>
          </Stack>
        </>
      )))}

      {answered.length > 0 && (
        <Box sx={{ mt: 3 }}>
          <Typography variant="subtitle2" component="h3" fontWeight={600}>Answered</Typography>
          {answered.map((s, i) => row(s, i, (
            <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere', mt: 0.5 }}>
              {s.status === 'approved' ? 'Approved' : 'Declined'} · {byline(s)}{s.reply && ` · Your reply: ${s.reply}`}
            </Typography>
          )))}
        </Box>
      )}

      <Dialog open={!!asking} onClose={() => !busy && setAsking(null)} fullWidth maxWidth="xs">
        <DialogTitle>{asking?.decision === 'approve' ? 'Approve this suggestion?' : 'Decline this suggestion?'}</DialogTitle>
        <DialogContent>
          <DialogContentText sx={{ mb: 2 }}>Voting closes, and the message in the {place} shows your answer. This can’t be changed later.</DialogContentText>
          <TextField fullWidth multiline minRows={2} label="Reply (optional)" value={asking?.reply || ''} inputProps={{ maxLength: 300 }}
            onChange={(e) => setAsking((a) => ({ ...a, reply: e.target.value }))} />
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setAsking(null)} disabled={busy}>Cancel</Button>
          <Button variant="contained" onClick={decide} disabled={busy}>{asking?.decision === 'approve' ? 'Approve suggestion' : 'Decline suggestion'}</Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}
