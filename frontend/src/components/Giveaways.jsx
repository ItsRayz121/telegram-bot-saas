import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, CircularProgress, Dialog, DialogActions, DialogContent, DialogContentText, DialogTitle,
  MenuItem, Stack, TextField, Typography,
} from '@mui/material';
import { Add, CardGiftcard } from '@mui/icons-material';
import { toast } from 'react-toastify';
import EmptyState from './EmptyState';

const LENGTHS = [[60, '1 hour'], [360, '6 hours'], [720, '12 hours'], [1440, '1 day'], [4320, '3 days'], [10080, '1 week'], [20160, '2 weeks'], [43200, '30 days']];
const EMPTY = { prize: '', details: '', winner_count: 1, length: 1440, until: '', min_level: '' };
const when = (iso) => {
  const d = new Date(iso || '');
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
};
const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
const errText = (e, fallback) => e?.response?.data?.message || e?.response?.data?.error || fallback;

/** Minutes from now until the chosen end, or null when it isn't usable (5 minutes to 60 days). */
export function minutesFor(form, now = Date.now()) {
  if (form.length !== 'date') return Number(form.length);
  const m = Math.round((new Date(form.until).getTime() - now) / 60000);
  return m >= 5 && m <= 86400 ? m : null;
}

/**
 * Giveaways for a Telegram group or a Discord server.
 *   api        { list(), create(body), act(id, 'end' | 'cancel' | 'reroll', body) } returning axios responses
 *   place      'group' | 'server'
 *   target     { empty, ready(form), fields(form, set), text(giveaway) }: where it is posted
 *   billingUrl the upgrade page
 */
export default function Giveaways({ api, place, target, billingUrl, bare = false }) {
  const [data, setData] = useState(null);
  const [failed, setFailed] = useState(false);
  const [form, setForm] = useState(null);
  const [formError, setFormError] = useState('');
  const [asking, setAsking] = useState(null);      // { action, g, winner }
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => api.list()
    .then(({ data: d }) => { setData(d); setFailed(false); })
    .catch(() => setFailed(true)), [api]);
  useEffect(() => { load(); }, [load]);

  if (failed && !data) {
    return <Alert severity="error" action={<Button color="inherit" size="small" onClick={load}>Retry</Button>}>The giveaways didn’t load.</Alert>;
  }
  if (!data?.giveaways) return <Box sx={{ display: 'flex', justifyContent: 'center', py: 4 }}><CircularProgress size={28} aria-label="Loading giveaways" /></Box>;

  const running = data.giveaways.filter((g) => g.status === 'active');
  const past = data.giveaways.filter((g) => g.status !== 'active');
  const { limit } = data;
  const full = running.length >= limit;
  const set = (patch) => setForm((f) => ({ ...f, ...patch }));
  const winners = Number(form?.winner_count);
  const level = Number(form?.min_level || 0);
  const ready = form && form.prize.trim() && target.ready(form) && minutesFor(form)
    && winners >= 1 && winners <= 20 && level >= 0 && level <= 500;

  const start = async () => {
    setBusy(true);
    setFormError('');
    try {
      await api.create({ ...form, winner_count: winners, min_level: level, minutes: minutesFor(form) });
      toast.success('Giveaway posted');
      setForm(null);
      load();
    } catch (e) {
      setFormError(errText(e, "Couldn't start the giveaway"));
    } finally {
      setBusy(false);
    }
  };
  const act = async () => {
    const { action, g, winner } = asking;
    setBusy(true);
    try {
      const { data: d } = await api.act(g.id, action, winner ? { user_id: winner.id } : undefined);
      if (d?.warning) toast.warn(`A new winner was picked, but the bot couldn't post it. ${d.warning}`);
      else toast.success({ end: 'Winners picked', cancel: 'Giveaway cancelled', reroll: 'New winner picked' }[action]);
      setAsking(null);
      load();
    } catch (e) {
      toast.error(errText(e, "That didn't work. Try again."));
      if (e?.response?.status === 409) { setAsking(null); load(); }
    } finally {
      setBusy(false);
    }
  };
  const ask = asking && {
    end: { title: 'End this giveaway now?', text: `${plural(asking.g.winner_count, 'winner')} will be picked from ${asking.g.entries} ${asking.g.entries === 1 ? 'entry' : 'entries'} and announced in the ${place}.`, yes: 'End and pick' },
    cancel: { title: 'Cancel this giveaway?', text: 'Nobody wins, and the message says it was cancelled. This can’t be undone.', yes: 'Cancel giveaway', no: 'Keep it', color: 'error' },
    reroll: { title: 'Pick a new winner?', text: `${asking.winner?.name} loses their place, and somebody else who entered is picked and announced.`, yes: 'Pick new winner' },
  }[asking.action];

  return (
    <Box>
      <Box sx={{ display: 'flex', alignItems: 'flex-start', gap: 1.5, flexWrap: 'wrap', mb: 2 }}>
        <Box sx={{ flex: '1 1 220px', minWidth: 0 }}>
          {/* bare: the page's card already shows the title and the explanation (behind its "?"). */}
          {!bare && <Typography variant="h6" component="h2" fontWeight={600}>Giveaways</Typography>}
          <Typography variant="body2" color="text.secondary">
            {bare ? '' : 'Members press one button to enter. The bot picks the winners when the time is up. '}{running.length} of {limit} running.
          </Typography>
        </Box>
        <Button variant="contained" startIcon={<Add />} disabled={full}
          onClick={() => { setFormError(''); setForm({ ...EMPTY, ...target.empty }); }}>New giveaway</Button>
      </Box>

      {data.kill_switch && <Alert severity="warning" sx={{ mb: 2 }}>Giveaways are paused for maintenance.</Alert>}
      {full && (
        <Alert severity="info" sx={{ mb: 2 }} action={limit < 10 && billingUrl ? <Button color="inherit" size="small" href={billingUrl}>Upgrade</Button> : null}>
          {limit < 10 ? `Your plan includes ${limit} running giveaway per ${place}. Pro includes 10.` : `You've reached ${limit} running giveaways in this ${place}.`}
        </Alert>
      )}
      {failed && <Alert severity="error" sx={{ mb: 2 }} action={<Button color="inherit" size="small" onClick={load}>Retry</Button>}>The list couldn’t be refreshed.</Alert>}

      {!running.length && <EmptyState icon={<CardGiftcard />} text="No giveaway is running." />}
      {running.map((g, i) => (
        <Box key={g.id} sx={{ py: 1.5, borderTop: i ? '1px solid' : 0, borderColor: 'divider' }}>
          <Typography variant="body1" fontWeight={600} sx={{ overflowWrap: 'anywhere' }}>{g.prize}</Typography>
          <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>
            {[`${g.entries} entered`, plural(g.winner_count, 'winner'), `Ends ${when(g.ends_at)}`, target.text(g), g.min_level && `Level ${g.min_level}+`].filter(Boolean).join(' · ')}
          </Typography>
          <Stack direction="row" spacing={1} sx={{ mt: 1 }}>
            <Button size="small" variant="outlined" onClick={() => setAsking({ action: 'end', g })}>End now</Button>
            <Button size="small" onClick={() => setAsking({ action: 'cancel', g })}>Cancel</Button>
          </Stack>
        </Box>
      ))}

      {past.length > 0 && (
        <Box sx={{ mt: 3 }}>
          <Typography variant="subtitle2" component="h3" fontWeight={600}>Finished</Typography>
          {past.map((g, i) => (
            <Box key={g.id} sx={{ py: 1.5, borderTop: i ? '1px solid' : 0, borderColor: 'divider' }}>
              <Typography variant="body2" fontWeight={600} sx={{ overflowWrap: 'anywhere' }}>{g.prize}</Typography>
              <Typography variant="body2" color="text.secondary">
                {g.status === 'cancelled' ? 'Cancelled' : `Ended ${when(g.ended_at)} · ${g.entries} entered${g.winners.length ? '' : ' · No winner'}`}
              </Typography>
              {g.winners.map((w) => (
                <Box key={w.id} sx={{ display: 'flex', alignItems: 'center', gap: 1, mt: 0.5 }}>
                  <Typography variant="body2" sx={{ flex: 1, minWidth: 0, overflowWrap: 'anywhere' }}>{w.name}</Typography>
                  <Button size="small" aria-label={`Pick someone instead of ${w.name}`} onClick={() => setAsking({ action: 'reroll', g, winner: w })} sx={{ flexShrink: 0 }}>Reroll</Button>
                </Box>
              ))}
            </Box>
          ))}
        </Box>
      )}

      <Dialog open={!!form} onClose={() => !busy && setForm(null)} fullWidth maxWidth="sm">
        <DialogTitle>New giveaway</DialogTitle>
        {form && (
          <DialogContent>
            <Stack spacing={2} sx={{ pt: 1 }}>
              <TextField label="Prize" value={form.prize} inputProps={{ maxLength: 200 }} onChange={(e) => set({ prize: e.target.value })} />
              <TextField label="Details (optional)" multiline minRows={2} value={form.details} inputProps={{ maxLength: 500 }}
                onChange={(e) => set({ details: e.target.value })} />
              <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
                <TextField fullWidth select label="Runs for" value={form.length} onChange={(e) => set({ length: e.target.value })}>
                  {LENGTHS.map(([m, label]) => <MenuItem key={m} value={m}>{label}</MenuItem>)}
                  <MenuItem value="date">Until a date</MenuItem>
                </TextField>
                <TextField fullWidth type="number" label="Winners" value={form.winner_count} inputProps={{ min: 1, max: 20, inputMode: 'numeric' }}
                  error={!(winners >= 1 && winners <= 20)} helperText={winners >= 1 && winners <= 20 ? '' : '1 to 20'}
                  onChange={(e) => set({ winner_count: e.target.value })} />
              </Stack>
              {form.length === 'date' && (
                <TextField type="datetime-local" label="Ends at (your time)" value={form.until} InputLabelProps={{ shrink: true }}
                  error={!!form.until && !minutesFor(form)} helperText={form.until && !minutesFor(form) ? 'Pick a time within the next 60 days.' : ''}
                  onChange={(e) => set({ until: e.target.value })} />
              )}
              {target.fields(form, set)}
              <TextField type="number" label="Minimum level (optional)" value={form.min_level} inputProps={{ min: 0, max: 500, inputMode: 'numeric' }}
                helperText="Keeps out accounts that only joined for the prize." onChange={(e) => set({ min_level: e.target.value })} />
              {formError && <Alert severity="error">{formError}</Alert>}
            </Stack>
          </DialogContent>
        )}
        <DialogActions>
          <Button onClick={() => setForm(null)} disabled={busy}>Cancel</Button>
          <Button variant="contained" onClick={start} disabled={!ready || busy}>{busy ? 'Posting…' : 'Post giveaway'}</Button>
        </DialogActions>
      </Dialog>

      <Dialog open={!!asking} onClose={() => !busy && setAsking(null)} fullWidth maxWidth="xs">
        <DialogTitle>{ask?.title}</DialogTitle>
        <DialogContent><DialogContentText sx={{ overflowWrap: 'anywhere' }}>{ask?.text}</DialogContentText></DialogContent>
        <DialogActions>
          <Button onClick={() => setAsking(null)} disabled={busy}>{ask?.no || 'Cancel'}</Button>
          <Button variant="contained" color={ask?.color || 'primary'} onClick={act} disabled={busy}>{ask?.yes}</Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}
