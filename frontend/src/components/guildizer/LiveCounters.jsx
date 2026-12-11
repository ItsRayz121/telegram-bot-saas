import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, CircularProgress, Dialog, DialogActions, DialogContent, DialogContentText, DialogTitle,
  MenuItem, Stack, TextField, Typography,
} from '@mui/material';
import { Add, Numbers } from '@mui/icons-material';
import { toast } from 'react-toastify';
import guildizerApi from '../../services/guildizerApi';
import EmptyState from '../EmptyState';

const KINDS = [['members', 'All members', 'Members'], ['online', 'Members online', 'Online'], ['boosts', 'Server boosts', 'Boosts'], ['role', 'Members with a role', '']];
const errText = (e, fallback) => e?.response?.data?.message || e?.response?.data?.error || fallback;
const nameOf = (c) => `${c.label}: ${Number(c.value || 0).toLocaleString('en-US')}`;

/** Locked voice channels whose name shows a live number (backend counters.py). */
export default function LiveCounters({ guildId, roles = [] }) {
  const url = `/api/guilds/${guildId}/counters`;
  const [data, setData] = useState(null);
  const [failed, setFailed] = useState(false);
  const [form, setForm] = useState(null);
  const [formError, setFormError] = useState('');
  const [removing, setRemoving] = useState(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => guildizerApi.get(url)
    .then(({ data: d }) => { setData(d); setFailed(false); })
    .catch(() => setFailed(true)), [url]);
  useEffect(() => { load(); }, [load]);

  if (failed && !data) {
    return <Alert severity="error" action={<Button color="inherit" size="small" onClick={load}>Retry</Button>}>The counters didn’t load.</Alert>;
  }
  if (!data?.counters) return <Box sx={{ display: 'flex', justifyContent: 'center', py: 4 }}><CircularProgress size={28} aria-label="Loading counters" /></Box>;

  const set = (patch) => setForm((f) => ({ ...f, ...patch }));
  const fallback = form && (form.kind === 'role' ? roles.find((r) => r.id === form.role_id)?.name || 'Role name' : KINDS.find(([k]) => k === form.kind)[2]);
  const run = async (job, done) => {
    setBusy(true);
    try {
      await job();
      toast.success(done);
      setRemoving(null);
      load();
    } catch (e) {
      toast.error(errText(e, "That didn't work. Try again."));
    } finally {
      setBusy(false);
    }
  };
  const create = async () => {
    setBusy(true);
    setFormError('');
    try {
      await guildizerApi.post(url, form);
      toast.success('Counter added');
      setForm(null);
      load();
    } catch (e) {
      setFormError(errText(e, "Couldn't add the counter"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Box>
      <Box sx={{ display: 'flex', alignItems: 'flex-start', gap: 1.5, flexWrap: 'wrap', mb: 2 }}>
        <Box sx={{ flex: '1 1 220px', minWidth: 0 }}>
          <Typography variant="h6" component="h2" fontWeight={600}>Live counters</Typography>
          <Typography variant="body2" color="text.secondary">
            Locked voice channels at the top of your server that show a number. They update every 10 minutes. {data.counters.length} of {data.limit} used.
          </Typography>
        </Box>
        <Button variant="contained" startIcon={<Add />} disabled={data.counters.length >= data.limit}
          onClick={() => { setFormError(''); setForm({ kind: 'members', role_id: '', label: '' }); }}>Add counter</Button>
      </Box>
      {data.kill_switch && <Alert severity="warning" sx={{ mb: 2 }}>Counters are paused for maintenance.</Alert>}

      {!data.counters.length && <EmptyState icon={<Numbers />} text="No counters in this server." />}
      {data.counters.map((c, i) => (
        <Box key={c.id} sx={{ py: 1.5, borderTop: i ? '1px solid' : 0, borderColor: 'divider' }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <Typography variant="body1" sx={{ flex: 1, minWidth: 0, overflowWrap: 'anywhere' }}>{nameOf(c)}</Typography>
            <Button size="small" aria-label={`Remove ${c.label}`} onClick={() => setRemoving(c)} sx={{ flexShrink: 0 }}>Remove</Button>
          </Box>
          {c.problem && (
            <Alert severity="error" sx={{ mt: 1 }} action={(
              <Button color="inherit" size="small" disabled={busy} onClick={() => run(() => guildizerApi.post(`${url}/${c.id}/retry`), 'Checked again')}>Try again</Button>
            )}>It stopped updating. {c.problem}</Alert>
          )}
        </Box>
      ))}

      <Dialog open={!!form} onClose={() => !busy && setForm(null)} fullWidth maxWidth="xs">
        <DialogTitle>Add counter</DialogTitle>
        {form && (
          <DialogContent>
            <Stack spacing={2} sx={{ pt: 1 }}>
              <TextField select label="Count" value={form.kind} onChange={(e) => set({ kind: e.target.value })}>
                {KINDS.map(([k, label]) => <MenuItem key={k} value={k}>{label}</MenuItem>)}
              </TextField>
              {form.kind === 'role' && (
                <TextField select label="Role" value={form.role_id} onChange={(e) => set({ role_id: e.target.value })}>
                  {roles.filter((r) => r.name !== '@everyone').map((r) => <MenuItem key={r.id} value={r.id}>@{r.name}</MenuItem>)}
                </TextField>
              )}
              <TextField label="Name (optional)" value={form.label} placeholder={fallback} InputLabelProps={{ shrink: true }} inputProps={{ maxLength: 60 }}
                helperText={`The channel will look like “${form.label.trim() || fallback}: 1,204”.`} onChange={(e) => set({ label: e.target.value })} />
              {formError && <Alert severity="error">{formError}</Alert>}
            </Stack>
          </DialogContent>
        )}
        <DialogActions>
          <Button onClick={() => setForm(null)} disabled={busy}>Cancel</Button>
          <Button variant="contained" onClick={create} disabled={busy || (form?.kind === 'role' && !form.role_id)}>{busy ? 'Adding…' : 'Add counter'}</Button>
        </DialogActions>
      </Dialog>

      <Dialog open={!!removing} onClose={() => !busy && setRemoving(null)} fullWidth maxWidth="xs">
        <DialogTitle>Remove this counter?</DialogTitle>
        <DialogContent><DialogContentText sx={{ overflowWrap: 'anywhere' }}>The channel “{removing && nameOf(removing)}” is deleted from your server.</DialogContentText></DialogContent>
        <DialogActions>
          <Button onClick={() => setRemoving(null)} disabled={busy}>Cancel</Button>
          <Button variant="contained" color="error" disabled={busy} onClick={() => run(() => guildizerApi.delete(`${url}/${removing.id}`), 'Counter removed')}>Remove counter</Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}
