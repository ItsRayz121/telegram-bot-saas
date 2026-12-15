import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, Checkbox, Chip, CircularProgress, Dialog, DialogActions, DialogContent, DialogContentText,
  DialogTitle, FormControlLabel, IconButton, MenuItem, Stack, Switch, TextField, ToggleButton, ToggleButtonGroup,
  Typography,
} from '@mui/material';
import { Add, DeleteOutline, Download, EditOutlined, ReceiptLong, Storefront } from '@mui/icons-material';
import { toast } from 'react-toastify';
import EmptyState from '../EmptyState';

export const REWARDS_HELP = {
  rewards: 'Members spend the XP they earned. Spending never lowers their XP, level or rank.',
  shop: 'One message with a button per reward. It updates by itself when you change a reward or stock runs out.',
  requests: 'Rewards that need your approval wait here with the points held. Declining gives the points back.',
};

const KIND_LABEL = { custom: 'Handed over by you', role: 'Role', whitelist: 'Whitelist spot', giveaway: 'Giveaway entry' };
const KIND_HELP = {
  custom: 'You hand it over yourself. Turn on approval to see each request first.',
  role: 'The bot gives the role at once. Roles with staff permissions are refused.',
  whitelist: 'The member’s saved wallet goes with the request, ready to export.',
  giveaway: 'Buys one entry into a running giveaway.',
};
const STATUS = { pending: ['Waiting', 'warning'], done: ['Done', 'success'], declined: ['Declined', 'default'] };

const errText = (e, fallback) => e?.response?.data?.message || e?.response?.data?.error || fallback;
const when = (iso) => {
  const d = new Date(iso || '');
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
};
const num = (v) => (v === '' || v === null || v === undefined ? '' : Number(v));
const inRange = (v, lo, hi, optional) => (optional && v === '') || (Number.isInteger(v) && v >= lo && v <= hi);
const EMPTY = { name: '', details: '', kind: 'custom', cost: 100, stock: '', per_member: '', needs_approval: false,
  active: true, role_id: '', role_days: '', giveaway_id: '' };

/**
 * Rewards shop for a Telegram group or a Discord server.
 *   api     { get, create, update, remove, postShop, decide, exportCsv }
 *   place   'group' | 'server'
 *   Card    the page's collapsible card (CollapsibleCard or GuildizerCollapsibleCard)
 *   target  where the shop is posted: fromShop(shop) → form fields; ready(form); fields(form, set)
 *   roles   Discord roles, for role rewards
 *   onOpenGiveaways / onOpenXp   open the related tabs
 */
export default function Rewards({ api, place, Card, target, roles = [], billingUrl, onOpenGiveaways, onOpenXp }) {
  const [data, setData] = useState(null);
  const [failed, setFailed] = useState(false);
  const [editing, setEditing] = useState(null);      // null | 'new' | reward
  const [removing, setRemoving] = useState(null);
  const [shopForm, setShopForm] = useState(null);
  const [filter, setFilter] = useState('pending');
  const [busy, setBusy] = useState('');

  const load = useCallback(() => api.get()
    .then(({ data: d }) => {
      if (!Array.isArray(d?.rewards) || !Array.isArray(d?.redemptions) || !d?.shop) { setFailed(true); return null; }
      setData(d); setFailed(false); return d;
    })
    .catch(() => setFailed(true)), [api]);
  useEffect(() => {
    load().then((d) => {
      if (!d) return;
      setShopForm(target.fromShop(d.shop));
      if (!d.pending) setFilter('all');
    });
  }, [load]); // eslint-disable-line react-hooks/exhaustive-deps

  if (failed && !data) {
    return <Alert severity="error" action={<Button color="inherit" size="small" onClick={load}>Retry</Button>}>Rewards didn’t load.</Alert>;
  }
  if (!data || !shopForm) return <Box sx={{ display: 'flex', justifyContent: 'center', py: 4 }}><CircularProgress size={28} aria-label="Loading rewards" /></Box>;

  const full = data.rewards.length >= data.limit;
  const kinds = data.kinds.filter((k) => k !== 'giveaway' || data.giveaways.length || editing?.kind === 'giveaway');
  const rows = filter === 'pending' ? data.redemptions.filter((x) => x.status === 'pending') : data.redemptions;
  const forSale = data.rewards.filter((r) => r.active).length;

  const run = async (key, fn, ok) => {
    setBusy(key);
    try {
      const res = await fn();
      const warning = res?.data?.warning;
      if (warning) toast.warning(warning);
      else if (ok) toast.success(ok);
      await load();
      return res || true;
    } catch (e) {
      toast.error(errText(e, "That didn't work. Try again."));
      if (e?.response?.status === 404 || e?.response?.status === 409) load();
      return null;
    } finally {
      setBusy('');
    }
  };

  const download = () => run('csv', async () => {
    const res = await api.exportCsv();
    const url = URL.createObjectURL(new Blob([res.data], { type: 'text/csv' }));
    const a = document.createElement('a');
    a.href = url;
    a.download = 'reward-redemptions.csv';
    a.click();
    URL.revokeObjectURL(url);
  });

  const roleName = (id) => roles.find((r) => String(r.id) === String(id))?.name;
  const line = (r) => [
    `${r.cost.toLocaleString()} points`,
    r.kind === 'role' ? `@${roleName(r.role_id) || 'deleted role'}${r.role_days ? ` for ${r.role_days}d` : ''}` : KIND_LABEL[r.kind],
    r.stock === null || r.stock === undefined ? '' : r.stock > 0 ? `${r.stock.toLocaleString()} left` : 'Sold out',
    r.per_member ? `${r.per_member.toLocaleString()} per member` : '',
    r.needs_approval ? 'Needs approval' : '',
  ].filter(Boolean).join(' · ');

  return (
    <>
      {data.kill_switch && <Alert severity="warning" sx={{ mt: 2 }}>Buying is paused for maintenance.</Alert>}

      {/* ── Rewards ───────────────────────────────────────────────── */}
      <Card id="rewards.list" title="Rewards" help={REWARDS_HELP.rewards} defaultOpen
        badge={`${data.rewards.length} of ${data.limit}`}>
        <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', alignItems: 'center', mb: 1 }}>
          <Button variant="contained" startIcon={<Add />} disabled={full} onClick={() => setEditing('new')}>New reward</Button>
          {full && billingUrl && <Button size="small" href={billingUrl}>Upgrade for more</Button>}
          {onOpenXp && <Button size="small" onClick={onOpenXp}>XP settings</Button>}
        </Box>
        {!data.rewards.length && <EmptyState icon={<Storefront />} text="No rewards yet." />}
        {data.rewards.map((r, i) => (
          <Box key={r.id} sx={{ display: 'flex', alignItems: 'flex-start', gap: 1, py: 1.25, borderTop: i ? '1px solid' : 0, borderColor: 'divider' }}>
            <Box sx={{ flex: 1, minWidth: 0 }}>
              <Typography variant="body1" fontWeight={600} sx={{ overflowWrap: 'anywhere', color: r.active ? 'text.primary' : 'text.secondary' }}>
                {r.name}{!r.active && ' (hidden)'}
              </Typography>
              <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>{line(r)}</Typography>
            </Box>
            <IconButton size="small" aria-label={`Edit ${r.name}`} onClick={() => setEditing(r)}><EditOutlined fontSize="small" /></IconButton>
            <IconButton size="small" aria-label={`Delete ${r.name}`} onClick={() => setRemoving(r)}><DeleteOutline fontSize="small" /></IconButton>
          </Box>
        ))}
      </Card>

      {/* ── Shop message ──────────────────────────────────────────── */}
      <Card id="rewards.shop" title="Shop message" help={REWARDS_HELP.shop} status={!!data.shop.posted}>
        <Stack spacing={2}>
          {target.fields(shopForm, (patch) => setShopForm((f) => ({ ...f, ...patch })))}
          {data.shop.posted && data.shop.posted_at && (
            <Typography variant="body2" color="text.secondary">Posted {when(data.shop.posted_at)}. Posting again replaces it.</Typography>
          )}
          <Box>
            <Button variant="contained" startIcon={busy === 'shop' ? <CircularProgress size={16} /> : <Storefront />}
              disabled={!forSale || !target.ready(shopForm) || busy === 'shop'}
              onClick={() => run('shop', () => api.postShop(shopForm), data.shop.posted ? 'Shop replaced' : 'Shop posted')}>
              {data.shop.posted ? 'Post again' : `Post in the ${place}`}
            </Button>
          </Box>
          {!forSale && <Typography variant="caption" color="text.secondary">Add a reward for sale first.</Typography>}
        </Stack>
      </Card>

      {/* ── Requests & log ────────────────────────────────────────── */}
      <Card id="rewards.log" title="Requests" help={REWARDS_HELP.requests}
        badge={data.pending ? <Chip size="small" color="warning" label={`${data.pending} waiting`} /> : null}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', mb: 1 }}>
          <ToggleButtonGroup size="small" exclusive value={filter} onChange={(_, v) => v && setFilter(v)} aria-label="Which requests">
            <ToggleButton value="pending">Waiting · {data.pending}</ToggleButton>
            <ToggleButton value="all">All</ToggleButton>
          </ToggleButtonGroup>
          <Box sx={{ flex: 1 }} />
          <Button size="small" startIcon={<Download />} disabled={!data.redemptions.length || busy === 'csv'} onClick={download}>CSV</Button>
        </Box>
        {!rows.length && <EmptyState icon={<ReceiptLong />} text={filter === 'pending' ? 'Nothing waiting.' : 'Nobody has bought anything yet.'} />}
        {rows.map((x, i) => (
          <Box key={x.id} sx={{ py: 1.25, borderTop: i ? '1px solid' : 0, borderColor: 'divider' }}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
              <Typography variant="body2" fontWeight={600} noWrap title={x.name} sx={{ flex: 1, minWidth: 0 }}>{x.name}</Typography>
              <Chip size="small" variant="outlined" color={STATUS[x.status][1]} label={STATUS[x.status][0]} />
            </Box>
            <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>
              {[x.reward, `${x.cost.toLocaleString()} points`, when(x.created_at)].join(' · ')}
            </Typography>
            {x.wallet && (
              <Typography variant="caption" color="text.secondary" sx={{ display: 'block', fontFamily: 'monospace', overflowWrap: 'anywhere' }}>{x.wallet}</Typography>
            )}
            {x.status === 'pending' && (
              <Stack direction="row" spacing={1} sx={{ mt: 1 }}>
                <Button size="small" variant="contained" disabled={busy === `x${x.id}`}
                  onClick={() => run(`x${x.id}`, () => api.decide(x.id, 'approve'), 'Approved')}>Approve</Button>
                <Button size="small" disabled={busy === `x${x.id}`}
                  onClick={() => run(`x${x.id}`, () => api.decide(x.id, 'decline'), 'Declined, points given back')}>Decline</Button>
              </Stack>
            )}
          </Box>
        ))}
      </Card>

      <RewardDialog open={!!editing} initial={editing === 'new' ? null : editing} kinds={kinds} roles={roles}
        giveaways={data.giveaways} onOpenGiveaways={onOpenGiveaways} onClose={() => setEditing(null)}
        onSave={async (body) => {
          if (editing === 'new') await api.create(body);
          else await api.update(editing.id, body);
          toast.success(editing === 'new' ? 'Reward added' : 'Reward saved');
          setEditing(null);
          load();
        }} />

      <Dialog open={!!removing} onClose={() => busy !== 'rm' && setRemoving(null)} fullWidth maxWidth="xs">
        <DialogTitle>Delete this reward?</DialogTitle>
        <DialogContent>
          <DialogContentText sx={{ overflowWrap: 'anywhere' }}>
            {removing?.name} leaves the shop. Past requests stay in the log.
          </DialogContentText>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setRemoving(null)} disabled={busy === 'rm'}>Keep it</Button>
          <Button variant="contained" color="error" disabled={busy === 'rm'}
            onClick={async () => { if (await run('rm', () => api.remove(removing.id), 'Reward deleted')) setRemoving(null); }}>
            Delete
          </Button>
        </DialogActions>
      </Dialog>
    </>
  );
}

function RewardDialog({ open, initial, kinds, roles, giveaways, onOpenGiveaways, onClose, onSave }) {
  const [form, setForm] = useState(EMPTY);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!open) return;
    setForm(initial ? { ...EMPTY, ...initial, stock: num(initial.stock), per_member: num(initial.per_member),
      role_days: num(initial.role_days), giveaway_id: initial.giveaway_id || '', role_id: initial.role_id || '' } : EMPTY);
    setError('');
  }, [open, initial]);
  if (!open) return null;
  const set = (patch) => setForm((f) => ({ ...f, ...patch }));
  const numField = (key) => (e) => set({ [key]: e.target.value === '' ? '' : Number(e.target.value) });
  const picks = roles.filter((r) => r.name !== '@everyone' && !r.managed);
  const roleKnown = picks.some((r) => String(r.id) === String(form.role_id));
  const giveawayKnown = giveaways.some((g) => String(g.id) === String(form.giveaway_id));

  const okCost = inRange(form.cost, 1, 1000000);
  const okStock = inRange(form.stock, 0, 100000, true);
  const okPer = inRange(form.per_member, 1, 1000, true);
  const okDays = inRange(form.role_days, 1, 365, true);
  const ok = form.name.trim() && okCost && okStock && okPer
    && (form.kind !== 'role' || (roleKnown && okDays)) && (form.kind !== 'giveaway' || giveawayKnown);

  const save = async () => {
    setBusy(true);
    setError('');
    const blank = (v) => (v === '' ? null : v);
    try {
      await onSave({ ...form, name: form.name.trim(), stock: blank(form.stock), per_member: blank(form.per_member),
        role_days: blank(form.role_days), role_id: form.kind === 'role' ? form.role_id : null,
        giveaway_id: form.kind === 'giveaway' ? form.giveaway_id : null });
    } catch (e) {
      setError(errText(e, "Couldn't save the reward."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open onClose={() => !busy && onClose()} fullWidth maxWidth="sm">
      <DialogTitle>{initial ? 'Edit reward' : 'New reward'}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <TextField label="Name" value={form.name} inputProps={{ maxLength: 80 }} onChange={(e) => set({ name: e.target.value })} autoFocus />
          <TextField label="Details (optional)" value={form.details} multiline maxRows={4} inputProps={{ maxLength: 300 }}
            onChange={(e) => set({ details: e.target.value })} />
          <TextField select label="What members get" value={form.kind} helperText={KIND_HELP[form.kind]}
            onChange={(e) => set({ kind: e.target.value })}>
            {kinds.map((k) => <MenuItem key={k} value={k}>{KIND_LABEL[k]}</MenuItem>)}
          </TextField>
          {form.kind === 'role' && (
            <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
              <TextField fullWidth select label="Role" value={roleKnown ? form.role_id : ''}
                error={!!form.role_id && !roleKnown} helperText={form.role_id && !roleKnown ? 'That role doesn’t exist any more.' : ''}
                onChange={(e) => set({ role_id: e.target.value })}>
                {picks.map((r) => <MenuItem key={r.id} value={r.id}>@{r.name}</MenuItem>)}
              </TextField>
              <TextField fullWidth type="number" label="Days (empty = keep)" value={form.role_days} error={!okDays}
                helperText={okDays ? '' : '1 to 365'} inputProps={{ min: 1, max: 365, inputMode: 'numeric' }} onChange={numField('role_days')} />
            </Stack>
          )}
          {form.kind === 'giveaway' && (
            giveaways.length ? (
              <TextField select label="Giveaway" value={giveawayKnown ? form.giveaway_id : ''}
                error={!!form.giveaway_id && !giveawayKnown} helperText={form.giveaway_id && !giveawayKnown ? 'That giveaway has ended.' : ''}
                onChange={(e) => set({ giveaway_id: e.target.value })}>
                {giveaways.map((g) => <MenuItem key={g.id} value={g.id}>{g.name}</MenuItem>)}
              </TextField>
            ) : (
              <Alert severity="info" action={onOpenGiveaways && <Button color="inherit" size="small" onClick={onOpenGiveaways}>Giveaways</Button>}>
                No giveaway is running.
              </Alert>
            )
          )}
          <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
            <TextField fullWidth type="number" label="Price in points" value={form.cost} error={!okCost}
              helperText={okCost ? '' : '1 to 1,000,000'} inputProps={{ min: 1, inputMode: 'numeric' }} onChange={numField('cost')} />
            <TextField fullWidth type="number" label="Stock (empty = no limit)" value={form.stock} error={!okStock}
              helperText={okStock ? '' : '0 to 100,000'} inputProps={{ min: 0, inputMode: 'numeric' }} onChange={numField('stock')} />
            <TextField fullWidth type="number" label="Per member (empty = no limit)" value={form.per_member} error={!okPer}
              helperText={okPer ? '' : '1 to 1,000'} inputProps={{ min: 1, inputMode: 'numeric' }} onChange={numField('per_member')} />
          </Stack>
          <Box>
            <FormControlLabel control={<Checkbox checked={!!form.needs_approval} onChange={(e) => set({ needs_approval: e.target.checked })} />}
              label="I approve each request" />
            <FormControlLabel control={<Switch checked={!!form.active} onChange={(e) => set({ active: e.target.checked })} />}
              label="For sale" />
          </Box>
          {error && <Alert severity="error">{error}</Alert>}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={busy}>Cancel</Button>
        <Button variant="contained" onClick={save} disabled={!ok || busy}>{busy ? 'Saving…' : 'Save'}</Button>
      </DialogActions>
    </Dialog>
  );
}
