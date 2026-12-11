import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogContentText, DialogTitle, Divider,
  FormControlLabel, IconButton, Stack, Switch, TextField, Tooltip, Typography,
} from '@mui/material';
import { Add, Block, LockOpen } from '@mui/icons-material';
import { toast } from 'react-toastify';
import EmptyState from './EmptyState';

const errText = (e, fallback) => e?.response?.data?.message || e?.response?.data?.error || fallback;
const day = (iso) => {
  const d = new Date(/Z$|[+-]\d\d:\d\d$/.test(iso || '') ? iso : `${iso}Z`);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleDateString([], { day: 'numeric', month: 'short', year: 'numeric' });
};

/**
 * Shared ban list, for Telegram groups and Discord servers. The switch is part of the
 * page's settings (saved with its Save button); the list is saved as it changes.
 *   api      { list(params), add(body), remove(id) } returning axios responses
 *   enabled  switch value on the page; saved = the value last saved
 *   place    'group' | 'server'
 */
export default function SharedBans({ api, enabled, saved, onToggle, place, idHelp }) {
  const [data, setData] = useState(null);
  const [failed, setFailed] = useState(false);
  const [page, setPage] = useState(1);
  const [q, setQ] = useState('');
  const [form, setForm] = useState(null);
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState(null);

  const load = useCallback((p = 1, search = '') => api.list({ page: p, q: search || undefined })
    .then(({ data: d }) => {
      setFailed(false);
      setPage(p);
      setData((old) => (p > 1 && old ? { ...d, bans: [...old.bans, ...(d.bans || [])] } : d));
    })
    .catch(() => setFailed(true)), [api]);

  useEffect(() => {
    const t = setTimeout(() => load(1, q.trim()), q ? 300 : 0);
    return () => clearTimeout(t);
  }, [load, q, saved]);

  const add = async () => {
    setBusy(true);
    try {
      const { data: d } = await api.add({ user_id: form.user_id.trim(), reason: form.reason.trim() });
      toast.success(d.already_listed ? 'Already on the list' : `Banned in your sharing ${place}s`);
      setForm(null);
      await load(1, q.trim());
    } catch (e) {
      toast.error(errText(e, "Couldn't add this person"));
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    setBusy(true);
    try {
      await api.remove(confirm.id);
      toast.success(`Unbanned in your sharing ${place}s`);
      setConfirm(null);
      await load(1, q.trim());
    } catch (e) {
      toast.error(errText(e, "Couldn't remove this person"));
    } finally {
      setBusy(false);
    }
  };

  const owner = data?.is_owner !== false;
  const count = data?.group_count || 0;
  const bans = data?.bans || [];

  return (
    <Box>
      <FormControlLabel
        control={<Switch checked={!!enabled} disabled={!owner} onChange={(e) => onToggle(e.target.checked)} />}
        label={`Share bans with my other ${place}s`}
      />
      {!owner && (
        <Typography variant="body2" color="text.secondary">
          Only the {place} owner can change this, because it also affects their other {place}s.
        </Typography>
      )}
      {data?.kill_switch && (
        <Alert severity="warning" sx={{ mt: 1.5 }}>Shared bans are paused for maintenance. Bans stay in this {place} for now.</Alert>
      )}
      {owner && !!saved && count === 1 && (
        <Alert severity="info" sx={{ mt: 1.5 }}>This is the only {place} sharing bans. Switch it on in another {place} too.</Alert>
      )}
      {owner && !!saved && count > 1 && (
        <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5, overflowWrap: 'anywhere' }}>
          {count} {place}s share this list: {(data.groups || []).join(', ')}
        </Typography>
      )}
      {failed && (
        <Alert severity="error" sx={{ mt: 1.5 }} action={<Button color="inherit" size="small" onClick={() => load(1, q.trim())}>Retry</Button>}>
          The ban list didn’t load.
        </Alert>
      )}

      {owner && !!saved && data && (
        <>
          <Divider sx={{ my: 2 }} />
          <Stack direction="row" alignItems="center" spacing={1} sx={{ mb: 1 }}>
            <Typography variant="subtitle2" fontWeight={600} sx={{ flex: 1 }}>
              Banned people{data.total ? ` (${data.total})` : ''}
            </Typography>
            {!form && <Button size="small" variant="outlined" startIcon={<Add />} onClick={() => setForm({ user_id: '', reason: '' })}>Add</Button>}
          </Stack>

          {form && (
            <Box component="form" onSubmit={(e) => { e.preventDefault(); add(); }} sx={{ mb: 2 }}>
              <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5}>
                <TextField autoFocus size="small" fullWidth label="User ID" value={form.user_id} helperText={idHelp}
                  inputProps={{ inputMode: 'numeric', maxLength: 20 }}
                  onChange={(e) => setForm({ ...form, user_id: e.target.value.replace(/\D/g, '') })} />
                <TextField size="small" fullWidth label="Reason (optional)" value={form.reason} inputProps={{ maxLength: 300 }}
                  onChange={(e) => setForm({ ...form, reason: e.target.value })} />
              </Stack>
              <Stack direction="row" spacing={1} sx={{ mt: 1 }}>
                <Button type="submit" variant="contained" disabled={busy || !form.user_id}>Ban everywhere</Button>
                <Button onClick={() => setForm(null)}>Cancel</Button>
              </Stack>
            </Box>
          )}

          {(data.total > 8 || q) && (
            <TextField size="small" fullWidth label="Search by name or ID" value={q} onChange={(e) => setQ(e.target.value)} sx={{ mb: 1 }} />
          )}

          {bans.length === 0 ? (
            <EmptyState icon={<Block />} text={q ? 'Nobody matches.' : 'Nobody yet. The next permanent ban shows up here.'} />
          ) : (
            <Box component="ul" sx={{ listStyle: 'none', p: 0, m: 0 }}>
              {bans.map((b) => (
                <Box component="li" key={b.id} sx={{ display: 'flex', alignItems: 'center', gap: 1, py: 1, borderBottom: '1px solid', borderColor: 'divider' }}>
                  <Box sx={{ flex: 1, minWidth: 0 }}>
                    <Typography variant="body2" fontWeight={600} sx={{ overflowWrap: 'anywhere' }}>{b.name || `ID ${b.user_id}`}</Typography>
                    <Typography variant="caption" color="text.secondary" sx={{ display: 'block', overflowWrap: 'anywhere' }}>
                      {[b.reason, b.source ? `from ${b.source}` : null, day(b.created_at)].filter(Boolean).join(' · ')}
                    </Typography>
                  </Box>
                  <Tooltip title="Unban everywhere">
                    <IconButton aria-label={`Unban ${b.name || b.user_id}`} onClick={() => setConfirm(b)}><LockOpen fontSize="small" /></IconButton>
                  </Tooltip>
                </Box>
              ))}
            </Box>
          )}
          {data.total > bans.length && bans.length > 0 && (
            <Button size="small" sx={{ mt: 1 }} onClick={() => load(page + 1, q.trim())}>Show more</Button>
          )}
        </>
      )}

      <Dialog open={!!confirm} onClose={() => setConfirm(null)}>
        <DialogTitle>Unban {confirm?.name || confirm?.user_id}?</DialogTitle>
        <DialogContent>
          <DialogContentText>They can join your sharing {place}s again.</DialogContentText>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setConfirm(null)}>Cancel</Button>
          <Button variant="contained" disabled={busy} onClick={remove}>Unban everywhere</Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}
