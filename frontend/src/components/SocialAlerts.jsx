import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, CircularProgress, Dialog, DialogActions, DialogContent, DialogContentText, DialogTitle,
  IconButton, Link, MenuItem, Stack, Switch, TextField, Typography,
} from '@mui/material';
import { Add, DeleteOutlined, EditOutlined, RssFeed, YouTube, LiveTv, AlternateEmail } from '@mui/icons-material';
import { toast } from 'react-toastify';
import EmptyState from './EmptyState';

const KINDS = {
  youtube: { label: 'YouTube channel', source: 'Channel link or @name', example: '@mychannel', icon: YouTube, every: 'Checked every 10 minutes.' },
  rss: { label: 'Blog or news (RSS)', source: 'Website or feed link', example: 'https://example.com/feed', icon: RssFeed, every: 'Checked every 15 minutes.' },
  x: { label: 'X account', source: 'X handle', example: '@myproject', icon: AlternateEmail, every: 'Checked every 30 minutes, about 48 requests a day on your twitterapi.io key. Replies and reposts are skipped.' },
  twitch: { label: 'Twitch channel', source: 'Channel name', example: 'mychannel', icon: LiveTv, every: 'Posts within a few minutes of going live.' },
};
const when = (iso) => {
  const d = new Date(iso || '');
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
};
const errText = (e, fallback) => e?.response?.data?.message || e?.response?.data?.error || fallback;

/**
 * Social alerts for a Telegram group or a Discord server (YouTube, RSS, X, Twitch).
 *   api          { list(), create(body), update(id, body), remove(id), test(id) } returning axios responses
 *   place        'group' | 'server'
 *   target       { empty, ready(form), fields(form, set), text(alert) }: where alerts are posted
 *   campaignsUrl the page where the twitterapi.io key is added
 *   billingUrl   the upgrade page
 */
export default function SocialAlerts({ api, place, target, campaignsUrl, billingUrl }) {
  const [data, setData] = useState(null);
  const [failed, setFailed] = useState(false);
  const [form, setForm] = useState(null);          // the open dialog; form.id set = editing
  const [formError, setFormError] = useState('');
  const [removing, setRemoving] = useState(null);
  const [busy, setBusy] = useState('');

  const load = useCallback(() => api.list()
    .then(({ data: d }) => { setData(d); setFailed(false); })
    .catch(() => setFailed(true)), [api]);
  useEffect(() => { load(); }, [load]);

  const run = async (key, fn, done, fallback, onError = toast.error) => {
    setBusy(key);
    try {
      await fn();
      if (done) toast.success(done);
      await load();
      return true;
    } catch (e) {
      onError(errText(e, fallback));
      return false;
    } finally {
      setBusy('');
    }
  };

  if (failed && !data) {
    return <Alert severity="error" action={<Button color="inherit" size="small" onClick={load}>Retry</Button>}>The alerts didn’t load.</Alert>;
  }
  if (!data?.alerts) return <Box sx={{ display: 'flex', justifyContent: 'center', py: 4 }}><CircularProgress size={28} aria-label="Loading alerts" /></Box>;

  const { alerts, limit } = data;
  const active = alerts.filter((a) => a.active).length;
  const full = active >= limit;
  const set = (patch) => setForm((f) => ({ ...f, ...patch }));
  const openForm = (alert) => {
    setFormError('');
    setForm(alert ? { ...alert } : { kind: data.kinds[0], source: '', template: '', ...target.empty });
  };
  const kind = form ? KINDS[form.kind] : null;
  const needsKey = form && !form.id && form.kind === 'x' && !data.has_x_key;
  const ready = form && !needsKey && target.ready(form) && (form.id || form.source.trim());
  const save = async () => {
    setFormError('');
    const ok = await run('save', () => (form.id ? api.update(form.id, form) : api.create(form)),
      form.id ? 'Alert saved' : 'Alert added. New posts appear from now on.', "Couldn't save the alert", setFormError);
    if (ok) setForm(null);
  };

  return (
    <Box>
      <Box sx={{ display: 'flex', alignItems: 'flex-start', gap: 1.5, flexWrap: 'wrap', mb: 2 }}>
        <Box sx={{ flex: '1 1 220px', minWidth: 0 }}>
          <Typography variant="h6" component="h2" fontWeight={600}>Social alerts</Typography>
          <Typography variant="body2" color="text.secondary">
            The bot posts here when a channel, website or account you follow has something new. {active} of {limit} active.
          </Typography>
        </Box>
        <Button variant="contained" startIcon={<Add />} onClick={() => openForm(null)} disabled={full}>Add alert</Button>
      </Box>

      {data.kill_switch && <Alert severity="warning" sx={{ mb: 2 }}>Social alerts are paused for maintenance.</Alert>}
      {full && alerts.length > 0 && (
        <Alert severity="info" sx={{ mb: 2 }} action={limit < 10 && billingUrl ? <Button color="inherit" size="small" href={billingUrl}>Upgrade</Button> : null}>
          {limit < 10 ? `Your plan includes ${limit} active alert per ${place}. Pro includes 10.` : `You've reached ${limit} active alerts in this ${place}.`}
        </Alert>
      )}
      {failed && <Alert severity="error" sx={{ mb: 2 }} action={<Button color="inherit" size="small" onClick={load}>Retry</Button>}>The list couldn’t be refreshed.</Alert>}

      {!alerts.length && <EmptyState icon={<RssFeed />} text="No alerts yet." />}
      <Box component="ul" sx={{ listStyle: 'none', m: 0, p: 0 }}>
        {alerts.map((a, i) => {
          const Icon = KINDS[a.kind]?.icon || RssFeed;
          const switching = busy === `switch${a.id}`;
          return (
            <Box component="li" key={a.id} sx={{ py: 1.5, borderTop: i ? '1px solid' : 0, borderColor: 'divider' }}>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
                <Icon aria-hidden sx={{ color: 'text.secondary', flexShrink: 0 }} />
                <Box sx={{ flex: 1, minWidth: 0 }}>
                  <Typography variant="body1" fontWeight={600} sx={{ overflowWrap: 'anywhere' }}>{a.name}</Typography>
                  <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>
                    {[KINDS[a.kind]?.label, target.text(a), a.last_posted_at && `Last post ${when(a.last_posted_at)}`].filter(Boolean).join(' · ')}
                  </Typography>
                </Box>
                <Switch checked={a.active} disabled={switching} inputProps={{ 'aria-label': `Alerts for ${a.name}` }}
                  onChange={() => run(`switch${a.id}`, () => api.update(a.id, { active: !a.active }), '', "Couldn't change the alert")} />
              </Box>
              {a.last_error && (
                <Alert severity={a.active ? 'warning' : 'error'} sx={{ mt: 1 }}>
                  {a.last_error} {a.active ? 'The bot will try again by itself.' : 'Paused. Switch it on to try again.'}
                </Alert>
              )}
              <Stack direction="row" spacing={0.5} sx={{ mt: 0.5, ml: { xs: -0.75, sm: 4 } }}>
                <Button size="small" disabled={!!busy}
                  onClick={() => run(`test${a.id}`, () => api.test(a.id), 'Test message sent', "Couldn't send the test")}>
                  {busy === `test${a.id}` ? 'Sending…' : 'Send test'}
                </Button>
                <IconButton aria-label={`Edit ${a.name}`} onClick={() => openForm(a)}><EditOutlined fontSize="small" /></IconButton>
                <IconButton aria-label={`Delete ${a.name}`} onClick={() => setRemoving(a)}><DeleteOutlined fontSize="small" /></IconButton>
              </Stack>
            </Box>
          );
        })}
      </Box>

      <Dialog open={!!form} onClose={() => !busy && setForm(null)} fullWidth maxWidth="sm">
        <DialogTitle>{form?.id ? `Edit ${form.name}` : 'Add an alert'}</DialogTitle>
        {form && (
          <DialogContent>
            <Stack spacing={2} sx={{ pt: 1 }}>
              {!form.id && (
                <TextField select label="Follow" value={form.kind} onChange={(e) => set({ kind: e.target.value })} helperText={needsKey ? '' : kind.every}>
                  {data.kinds.map((k) => <MenuItem key={k} value={k}>{KINDS[k].label}</MenuItem>)}
                </TextField>
              )}
              {needsKey && (
                <Alert severity="info">
                  X alerts use your own twitterapi.io key. <Link href={campaignsUrl}>Add it under Campaigns</Link>, then come back here.
                </Alert>
              )}
              {!form.id && !needsKey && (
                <TextField label={kind.source} value={form.source} placeholder={kind.example} InputLabelProps={{ shrink: true }}
                  inputProps={{ maxLength: 500, autoCapitalize: 'none', autoCorrect: 'off', spellCheck: false }}
                  onChange={(e) => set({ source: e.target.value })} />
              )}
              {!needsKey && target.fields(form, set)}
              {!needsKey && (
                <TextField label="Message (optional)" multiline minRows={2} value={form.template || ''} InputLabelProps={{ shrink: true }}
                  placeholder={data.default_templates?.[form.kind]} inputProps={{ maxLength: 500 }}
                  helperText="{name}, {title} and {link} are filled in for you."
                  onChange={(e) => set({ template: e.target.value })} />
              )}
              {formError && <Alert severity="error">{formError}</Alert>}
            </Stack>
          </DialogContent>
        )}
        <DialogActions>
          <Button onClick={() => setForm(null)} disabled={busy === 'save'}>Cancel</Button>
          <Button variant="contained" onClick={save} disabled={!ready || busy === 'save'}>
            {busy === 'save' ? (form?.id ? 'Saving…' : 'Checking…') : (form?.id ? 'Save' : 'Add alert')}
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog open={!!removing} onClose={() => !busy && setRemoving(null)} fullWidth maxWidth="xs">
        <DialogTitle>Delete this alert?</DialogTitle>
        <DialogContent>
          <DialogContentText sx={{ overflowWrap: 'anywhere' }}>The bot stops posting about {removing?.name}. Messages it already sent stay.</DialogContentText>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setRemoving(null)} disabled={busy === 'remove'}>Cancel</Button>
          <Button color="error" variant="contained" disabled={busy === 'remove'}
            onClick={async () => { if (await run('remove', () => api.remove(removing.id), 'Alert deleted', "Couldn't delete the alert")) setRemoving(null); }}>
            Delete
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}
