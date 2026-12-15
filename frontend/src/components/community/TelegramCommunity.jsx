import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, CircularProgress, FormControlLabel, MenuItem, Stack, Switch, TextField, Typography,
} from '@mui/material';
import { EmojiEvents, RocketLaunch } from '@mui/icons-material';
import { toast } from 'react-toastify';
import EmptyState from '../EmptyState';

export const COMMUNITY_HELP = {
  starboard: 'When a message gets enough reactions, the bot forwards it to your Hall of Fame: a topic here, or a channel you and the bot both admin (connect your Telegram account in Settings first). The bot must be an admin of the group to see reactions.',
  boosts: 'When a member boosts the group with Telegram Premium, they get XP and the bot can thank them. Each boost counts once. The bot must be an admin to see boosts.',
  leave: 'A short note when a member leaves on their own. Removals by admins get no note.',
};

const errText = (e, fallback) => e?.response?.data?.message || e?.response?.data?.error || fallback;
const when = (iso) => {
  const d = new Date(iso || '');
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
};
const intIn = (v, lo, hi) => Number.isInteger(v) && v >= lo && v <= hi;

/** Load one settings section, keep a draft, save it. */
function useSection(api) {
  const [data, setData] = useState(null);
  const [form, setForm] = useState(null);
  const [failed, setFailed] = useState(false);
  const [saving, setSaving] = useState(false);
  const load = useCallback(() => api.get()
    .then(({ data: d }) => {
      if (!d?.settings) { setFailed(true); return; }     // a bad response shows Retry, never breaks the tab
      setData(d); setForm(d.settings); setFailed(false);
    })
    .catch(() => setFailed(true)), [api]);
  useEffect(() => { load(); }, [load]);
  const save = async (label) => {
    setSaving(true);
    try {
      const { data: d } = await api.save(form);
      if (d?.settings) { setData(d); setForm(d.settings); }
      toast.success(`${label} saved`);
    } catch (e) {
      toast.error(errText(e, "Couldn't save."));
    } finally {
      setSaving(false);
    }
  };
  const set = (patch) => setForm((f) => ({ ...f, ...patch }));
  const dirty = !!data && JSON.stringify(form) !== JSON.stringify(data.settings);
  const gate = failed && !data
    ? <Alert severity="error" action={<Button color="inherit" size="small" onClick={load}>Retry</Button>}>This didn’t load.</Alert>
    : (!data || !form) && <Box sx={{ display: 'flex', justifyContent: 'center', py: 3 }}><CircularProgress size={24} aria-label="Loading" /></Box>;
  return { data, form, set, save, saving, dirty, gate };
}

const num = (v) => (v === '' ? '' : Number(v));

/** Engagement → Starboard (Telegram). target.fields(form, set) picks the topic. */
export function StarboardCard({ api, Card, target }) {
  const s = useSection(api);
  const body = () => {
    if (s.gate) return s.gate;
    const { form, data, set } = s;
    const ok = intIn(form.threshold, 2, 100) && intIn(form.xp, 0, 500);
    return (
      <Stack spacing={2}>
        {data.kill_switch && <Alert severity="warning">The starboard is paused for maintenance.</Alert>}
        <Box><FormControlLabel control={<Switch checked={!!form.enabled} onChange={(e) => set({ enabled: e.target.checked })} />}
          label="Forward popular messages" /></Box>
        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
          <TextField fullWidth type="number" label="Reactions needed" value={form.threshold} error={!intIn(form.threshold, 2, 100)}
            helperText="2 to 100 people" inputProps={{ min: 2, max: 100, inputMode: 'numeric' }} onChange={(e) => set({ threshold: num(e.target.value) })} />
          <TextField fullWidth label="Only this reaction" value={form.emoji} placeholder="Any" inputProps={{ maxLength: 8 }}
            helperText="Empty = any reaction" onChange={(e) => set({ emoji: e.target.value.trim() })} />
          <TextField fullWidth type="number" label="XP for the author" value={form.xp} error={!intIn(form.xp, 0, 500)}
            helperText="0 to 500" inputProps={{ min: 0, max: 500, inputMode: 'numeric' }} onChange={(e) => set({ xp: num(e.target.value) })} />
        </Stack>
        <TextField label="Hall of Fame channel (optional)" value={form.channel} placeholder="@yourchannel"
          helperText="Empty = post here, in the topic below" inputProps={{ maxLength: 64 }} onChange={(e) => set({ channel: e.target.value.trim() })} />
        {!form.channel && target.fields(form, set)}
        <Box>
          <Button variant="contained" disabled={!s.dirty || !ok || s.saving} onClick={() => s.save('Starboard')}>{s.saving ? 'Saving…' : 'Save'}</Button>
        </Box>
        <Box>
          <Typography variant="subtitle2" fontWeight={600}>Hall of Fame</Typography>
          {!(data.posts || []).length && <EmptyState icon={<EmojiEvents />} text="Nothing forwarded yet." />}
          {(data.posts || []).map((p, i) => (
            <Box key={p.id} sx={{ display: 'flex', alignItems: 'center', gap: 1, py: 0.75, borderTop: i ? '1px solid' : 0, borderColor: 'divider' }}>
              <Typography variant="body2" noWrap title={p.author} sx={{ flex: 1, minWidth: 0 }}>{p.author || 'Member'}</Typography>
              <Typography variant="body2" color="text.secondary" sx={{ flexShrink: 0 }}>{p.count} · {when(p.posted_at)}</Typography>
              {p.link && <Button size="small" href={p.link} target="_blank" rel="noopener noreferrer" sx={{ flexShrink: 0 }}>Open</Button>}
            </Box>
          ))}
        </Box>
      </Stack>
    );
  };
  return <Card id="community.starboard" title="Starboard" help={COMMUNITY_HELP.starboard} status={s.data ? !!s.data.settings.enabled : undefined} defaultOpen>{body()}</Card>;
}

/** Engagement → Boosts (Telegram). */
export function BoostsCard({ api, Card, target }) {
  const s = useSection(api);
  const body = () => {
    if (s.gate) return s.gate;
    const { form, data, set } = s;
    const ok = intIn(form.xp, 0, 5000);
    return (
      <Stack spacing={2}>
        {data.kill_switch && <Alert severity="warning">Boost rewards are paused for maintenance.</Alert>}
        <Box>
          <FormControlLabel control={<Switch checked={!!form.enabled} onChange={(e) => set({ enabled: e.target.checked })} />}
            label="Reward boosts" />
          <FormControlLabel control={<Switch checked={!!form.thank} onChange={(e) => set({ thank: e.target.checked })} />}
            label="Thank them in the group" />
        </Box>
        <TextField type="number" label="XP per boost" value={form.xp} error={!ok} helperText="0 to 5000"
          inputProps={{ min: 0, max: 5000, inputMode: 'numeric' }} onChange={(e) => set({ xp: num(e.target.value) })} />
        {form.thank && (
          <>
            <TextField label="Thank-you message" value={form.message} placeholder={data.default_message} multiline maxRows={3}
              helperText="{name} and {xp} are filled in" inputProps={{ maxLength: 300 }} onChange={(e) => set({ message: e.target.value })} />
            {target.fields(form, set)}
          </>
        )}
        <Box>
          <Button variant="contained" disabled={!s.dirty || !ok || s.saving} onClick={() => s.save('Boost rewards')}>{s.saving ? 'Saving…' : 'Save'}</Button>
        </Box>
        <Box>
          <Typography variant="subtitle2" fontWeight={600}>Recent boosts</Typography>
          {!(data.boosts || []).length && <EmptyState icon={<RocketLaunch />} text="No boosts yet." />}
          {(data.boosts || []).map((b, i) => (
            <Box key={b.id} sx={{ display: 'flex', alignItems: 'center', gap: 1, py: 0.75, borderTop: i ? '1px solid' : 0, borderColor: 'divider' }}>
              <Typography variant="body2" noWrap title={b.name} sx={{ flex: 1, minWidth: 0 }}>{b.name}</Typography>
              <Typography variant="body2" color="text.secondary" sx={{ flexShrink: 0 }}>+{b.xp} XP · {when(b.created_at)}</Typography>
            </Box>
          ))}
        </Box>
      </Stack>
    );
  };
  return <Card id="community.boosts" title="Boost rewards" help={COMMUNITY_HELP.boosts} status={s.data ? !!s.data.settings.enabled : undefined} defaultOpen>{body()}</Card>;
}

const AFTER = [[0, 'Keep it'], [60, 'After 1 minute'], [300, 'After 5 minutes'], [3600, 'After 1 hour']];

/** Members → Welcome: the leave message (Telegram). */
export function LeaveCard({ api, Card }) {
  const s = useSection(api);
  const body = () => {
    if (s.gate) return s.gate;
    const { form, data, set } = s;
    return (
      <Stack spacing={2}>
        {data.kill_switch && <Alert severity="warning">Leave messages are paused for maintenance.</Alert>}
        <Box><FormControlLabel control={<Switch checked={!!form.enabled} onChange={(e) => set({ enabled: e.target.checked })} />}
          label="Post a note when someone leaves" /></Box>
        <TextField label="Message" value={form.message} placeholder={data.default_message} helperText="{name} is filled in"
          inputProps={{ maxLength: 300 }} onChange={(e) => set({ message: e.target.value })} />
        <TextField select label="Remove the note" value={form.delete_after} onChange={(e) => set({ delete_after: e.target.value })}>
          {AFTER.map(([v, l]) => <MenuItem key={v} value={v}>{l}</MenuItem>)}
        </TextField>
        <Box>
          <Button variant="contained" disabled={!s.dirty || s.saving} onClick={() => s.save('Leave message')}>{s.saving ? 'Saving…' : 'Save'}</Button>
        </Box>
      </Stack>
    );
  };
  return <Card id="members.leave" title="Leave message" help={COMMUNITY_HELP.leave} status={s.data ? !!s.data.settings.enabled : undefined}>{body()}</Card>;
}
