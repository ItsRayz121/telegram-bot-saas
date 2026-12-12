import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, Chip, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, Divider,
  Pagination, Paper, Stack, Tab, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, Tabs,
  TextField, Typography,
} from '@mui/material';
import { Add } from '@mui/icons-material';
import { toast } from 'react-toastify';
import { admin } from '../../services/api';

const STATUS = {
  reported: { label: 'Reported', color: 'info' },
  suspected: { label: 'Suspected', color: 'warning' },
  confirmed: { label: 'Confirmed', color: 'error' },
  cleared: { label: 'Cleared', color: 'success' },
};
const KIND = { automod: 'AutoMod spam ban', admin: 'Admin spam ban', report: 'Report', vouch: 'Not a spammer' };
const VIEWS = [
  { key: 'queue', label: 'To review' },
  { key: 'confirmed', label: 'Confirmed' },
  { key: 'cleared', label: 'Cleared' },
];
const when = (iso) => {
  if (!iso) return '—';
  const d = new Date(/Z$|[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`);
  return Number.isNaN(d.getTime()) ? '—' : d.toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
};
const errText = (e, fallback) => e?.response?.data?.error || fallback;

/**
 * Review queue for the Telegizer-wide spam list. Suspected (several owners banned
 * them for spam) and reported people wait here; confirming lets groups with
 * auto-ban remove them, clearing undoes the list's bans.
 */
export default function SpamListAdminTab({ onAdminError, canManage }) {
  const [view, setView] = useState('queue');
  const [page, setPage] = useState(1);
  const [q, setQ] = useState('');
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [open, setOpen] = useState(null);      // { entry, evidence }
  const [note, setNote] = useState('');
  const [adding, setAdding] = useState(null);  // { user_id, name, note }
  const [busy, setBusy] = useState(false);

  const load = useCallback(async (v = view, p = page, search = q) => {
    setLoading(true);
    try {
      const res = await admin.getSpamList({ status: v, page: p, q: search.trim() || undefined });
      setData(res.data);
    } catch (e) {
      onAdminError(e, 'Failed to load the spam list');
    } finally {
      setLoading(false);
    }
  }, [onAdminError, view, page, q]);

  useEffect(() => {
    const t = setTimeout(() => load(view, page, q), q ? 300 : 0);
    return () => clearTimeout(t);
  }, [view, page, q]); // eslint-disable-line react-hooks/exhaustive-deps

  const openEntry = async (id) => {
    setNote('');
    try {
      const res = await admin.getSpamEntry(id);
      setOpen(res.data);
    } catch (e) {
      onAdminError(e, 'Failed to load the evidence');
    }
  };

  const decide = async (action) => {
    setBusy(true);
    try {
      await admin.decideSpamEntry(open.entry.id, action, { note: note.trim() });
      toast.success(action === 'confirm' ? 'Confirmed. Groups with auto-ban will remove them.' : 'Cleared. The list\u2019s bans are being lifted.');
      setOpen(null);
      load();
    } catch (e) {
      toast.error(errText(e, 'That didn\u2019t work'));
    } finally {
      setBusy(false);
    }
  };

  const add = async () => {
    setBusy(true);
    try {
      await admin.addSpammer({ user_id: adding.user_id.trim(), name: adding.name.trim(), note: adding.note.trim() });
      toast.success('Added as a confirmed spammer');
      setAdding(null);
      load();
    } catch (e) {
      toast.error(errText(e, 'Couldn\u2019t add them'));
    } finally {
      setBusy(false);
    }
  };

  const counts = data?.counts || {};
  const tabCount = (key) => (key === 'queue' ? (counts.reported || 0) + (counts.suspected || 0) : counts[key] || 0);
  const entries = data?.entries || [];
  const pages = data ? Math.ceil(data.total / data.per_page) : 0;
  const disputes = (open?.evidence || []).filter((e) => e.kind === 'vouch').length;

  return (
    <Box>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2, maxWidth: 760 }}>
        Someone is suspected once {data?.min_owners ?? 3} separate owners ban them for spam within 30 days; a single report
        puts them here too. Nothing happens to suspected people. Confirming lets groups that switched on auto-ban remove
        them; clearing lifts every ban the list made.
      </Typography>
      {data?.kill_switch && <Alert severity="warning" sx={{ mb: 2 }}>SPAM_LIST_ENABLED is off: nothing is recorded or removed.</Alert>}

      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5} alignItems={{ sm: 'center' }} sx={{ mb: 2 }}>
        <Tabs value={view} onChange={(_, v) => { setView(v); setPage(1); }} sx={{ flex: 1, minHeight: 0 }}>
          {VIEWS.map((v) => <Tab key={v.key} value={v.key} label={`${v.label} (${tabCount(v.key)})`} sx={{ minHeight: 40 }} />)}
        </Tabs>
        <TextField size="small" label="Search name or ID" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} />
        {canManage && <Button variant="outlined" startIcon={<Add />} onClick={() => setAdding({ user_id: '', name: '', note: '' })}>Add</Button>}
      </Stack>

      {loading && !data ? <Box display="flex" justifyContent="center" mt={4}><CircularProgress /></Box> : (
        <TableContainer component={Paper} sx={{ border: '1px solid', borderColor: 'divider', overflowX: 'auto' }}>
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell>Person</TableCell>
                <TableCell>Status</TableCell>
                <TableCell align="right">Owners</TableCell>
                <TableCell>Last signal</TableCell>
                <TableCell>Reviewed</TableCell>
                <TableCell align="right" />
              </TableRow>
            </TableHead>
            <TableBody>
              {entries.length === 0 ? (
                <TableRow><TableCell colSpan={6} align="center"><Typography color="text.secondary" py={3}>
                  {view === 'queue' ? 'Nothing to review.' : 'Nobody here.'}
                </Typography></TableCell></TableRow>
              ) : entries.map((e) => (
                <TableRow key={e.id} hover>
                  <TableCell>
                    <Typography variant="body2" fontWeight={500} sx={{ overflowWrap: 'anywhere' }}>{e.name || '—'}</Typography>
                    <Typography variant="caption" color="text.secondary" sx={{ fontFamily: 'monospace' }}>{e.user_id}</Typography>
                  </TableCell>
                  <TableCell><Chip size="small" variant="outlined" color={STATUS[e.status]?.color} label={STATUS[e.status]?.label || e.status} /></TableCell>
                  <TableCell align="right">{e.owner_count}</TableCell>
                  <TableCell>{when(e.last_signal_at)}</TableCell>
                  <TableCell>{e.reviewed_at ? when(e.reviewed_at) : '—'}</TableCell>
                  <TableCell align="right"><Button size="small" onClick={() => openEntry(e.id)}>Review</Button></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
      )}
      {pages > 1 && <Pagination sx={{ mt: 2 }} count={pages} page={page} onChange={(_, p) => setPage(p)} />}

      <Dialog open={!!open} onClose={() => setOpen(null)} fullWidth maxWidth="md">
        {open && (
          <>
            <DialogTitle>
              {open.entry.name || `ID ${open.entry.user_id}`}{' '}
              <Chip size="small" variant="outlined" color={STATUS[open.entry.status]?.color} label={STATUS[open.entry.status]?.label} />
            </DialogTitle>
            <DialogContent dividers>
              <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5 }}>
                Telegram ID <Box component="span" sx={{ fontFamily: 'monospace' }}>{open.entry.user_id}</Box>
                {' · '}{open.entry.owner_count} owner{open.entry.owner_count === 1 ? '' : 's'} counting now
                {open.entry.applied_count ? ` · banned by the list in ${open.entry.applied_count} group${open.entry.applied_count === 1 ? '' : 's'}` : ''}
              </Typography>
              {open.entry.review_note && (
                <Alert severity="info" sx={{ mb: 1.5 }}>Last review ({when(open.entry.reviewed_at)}): {open.entry.review_note}</Alert>
              )}
              {disputes > 0 && (
                <Alert severity="warning" sx={{ mb: 1.5 }}>
                  {disputes} owner{disputes === 1 ? '' : 's'} marked this person as not a spammer.
                </Alert>
              )}
              <TableContainer sx={{ overflowX: 'auto' }}>
                <Table size="small">
                  <TableHead>
                    <TableRow>
                      <TableCell>What</TableCell>
                      <TableCell>Reason / note</TableCell>
                      <TableCell>Group</TableCell>
                      <TableCell>Owner</TableCell>
                      <TableCell>When</TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {open.evidence.map((ev, i) => (
                      <TableRow key={i} sx={{ opacity: ev.counts || ev.kind === 'vouch' ? 1 : 0.55 }}>
                        <TableCell sx={{ whiteSpace: 'nowrap' }}>{KIND[ev.kind] || ev.kind}{!ev.counts && ev.kind !== 'vouch' ? ' (not counted)' : ''}</TableCell>
                        <TableCell sx={{ overflowWrap: 'anywhere', maxWidth: 280 }}>{ev.reason || '—'}</TableCell>
                        <TableCell sx={{ overflowWrap: 'anywhere' }}>{ev.group || '—'}</TableCell>
                        <TableCell sx={{ overflowWrap: 'anywhere' }}>{ev.owner || `#${ev.owner_id}`}</TableCell>
                        <TableCell sx={{ whiteSpace: 'nowrap' }}>{when(ev.created_at)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </TableContainer>
              {canManage && (
                <>
                  <Divider sx={{ my: 2 }} />
                  <TextField fullWidth size="small" label="Review note" value={note} onChange={(e) => setNote(e.target.value)}
                    inputProps={{ maxLength: 500 }} helperText="Required to confirm. Kept with the decision." />
                </>
              )}
            </DialogContent>
            <DialogActions>
              <Button onClick={() => setOpen(null)}>Close</Button>
              {canManage && open.entry.status !== 'cleared' && (
                <Button disabled={busy} onClick={() => decide('clear')}>Clear</Button>
              )}
              {canManage && open.entry.status !== 'confirmed' && (
                <Button variant="contained" color="error" disabled={busy || note.trim().length < 5} onClick={() => decide('confirm')}>
                  Confirm spammer
                </Button>
              )}
            </DialogActions>
          </>
        )}
      </Dialog>

      <Dialog open={!!adding} onClose={() => setAdding(null)} fullWidth maxWidth="sm">
        <DialogTitle>Add a confirmed spammer</DialogTitle>
        {adding && (
          <DialogContent>
            <Stack spacing={1.5} sx={{ mt: 1 }}>
              <TextField size="small" label="Telegram ID" value={adding.user_id} inputProps={{ inputMode: 'numeric', maxLength: 15 }}
                onChange={(e) => setAdding({ ...adding, user_id: e.target.value.replace(/\D/g, '') })} />
              <TextField size="small" label="Name (optional)" value={adding.name} onChange={(e) => setAdding({ ...adding, name: e.target.value })} />
              <TextField size="small" label="Why" value={adding.note} inputProps={{ maxLength: 500 }}
                onChange={(e) => setAdding({ ...adding, note: e.target.value })} />
            </Stack>
          </DialogContent>
        )}
        <DialogActions>
          <Button onClick={() => setAdding(null)}>Cancel</Button>
          <Button variant="contained" color="error" disabled={busy || !adding?.user_id || (adding?.note || '').trim().length < 5} onClick={add}>
            Add
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}
