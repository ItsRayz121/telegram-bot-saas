import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, CircularProgress, Divider, FormControlLabel, IconButton, Stack, Switch, TextField, Typography,
} from '@mui/material';
import { Add, DeleteOutline, LocalFireDepartment } from '@mui/icons-material';
import { toast } from 'react-toastify';
import EmptyState from '../EmptyState';
import TimezoneSelect from '../TimezoneSelect';

export const STREAKS_HELP = 'A member keeps a streak by writing at least once a day. At each milestone the bot can post a short note and give XP. Streaks also show in the digest highlights.';
const MAX = 8;
const errText = (e, fallback) => e?.response?.data?.message || e?.response?.data?.error || fallback;
const okDays = (v) => Number.isInteger(v) && v >= 2 && v <= 365;
const okXp = (v) => Number.isInteger(v) && v >= 0 && v <= 1000;

/**
 * Activity streaks for a Telegram group or a Discord server: one card.
 *   api   { get, save }
 *   Card  the page's collapsible card
 *   withTimezone  Discord keeps the streak time zone here; Telegram uses the group's own
 *   onOpenDigest  opens the digest, where highlights appear
 */
// A response without settings (an older server, a proxy page) shows the Retry alert
// instead of breaking the tab the card sits in.
const tidy = (d) => (d && d.settings ? {
  ...d,
  settings: { ...d.settings, milestones: Array.isArray(d.settings.milestones) ? d.settings.milestones : [] },
  top: Array.isArray(d.top) ? d.top : [],
  best: Array.isArray(d.best) ? d.best : [],
} : null);

export default function Streaks({ api, Card, withTimezone = false, onOpenDigest }) {
  const [data, setData] = useState(null);
  const [form, setForm] = useState(null);
  const [failed, setFailed] = useState(false);
  const [saving, setSaving] = useState(false);

  const load = useCallback(() => api.get()
    .then(({ data: raw }) => {
      const d = tidy(raw);
      if (!d) { setFailed(true); return; }
      setData(d); setForm(d.settings); setFailed(false);
    })
    .catch(() => setFailed(true)), [api]);
  useEffect(() => { load(); }, [load]);

  const body = () => {
    if (failed && !data) {
      return <Alert severity="error" action={<Button color="inherit" size="small" onClick={load}>Retry</Button>}>Streaks didn’t load.</Alert>;
    }
    if (!data || !form) return <Box sx={{ display: 'flex', justifyContent: 'center', py: 3 }}><CircularProgress size={24} aria-label="Loading streaks" /></Box>;
    const set = (patch) => setForm((f) => ({ ...f, ...patch }));
    const ms = form.milestones;
    const setMs = (i, patch) => set({ milestones: ms.map((m, j) => (j === i ? { ...m, ...patch } : m)) });
    const days = ms.map((m) => m.days);
    const dupe = days.some((d, i) => days.indexOf(d) !== i);
    const valid = !dupe && ms.every((m) => okDays(m.days) && okXp(m.xp));
    const dirty = JSON.stringify(form) !== JSON.stringify(data.settings);
    const num = (v) => (v === '' ? '' : Number(v));

    const save = async () => {
      setSaving(true);
      try {
        const sorted = { ...form, milestones: [...ms].sort((a, b) => a.days - b.days) };
        const { data: raw } = await api.save(sorted);
        const d = tidy(raw);
        if (d) { setData(d); setForm(d.settings); }
        toast.success('Streak settings saved');
      } catch (e) {
        toast.error(errText(e, "Couldn't save."));
      } finally {
        setSaving(false);
      }
    };

    return (
      <Stack spacing={2}>
        {data.kill_switch && <Alert severity="warning">Streaks are paused for maintenance.</Alert>}
        <Box>
          <FormControlLabel control={<Switch checked={!!form.enabled} onChange={(e) => set({ enabled: e.target.checked })} />}
            label="Count daily streaks" />
          <FormControlLabel control={<Switch checked={!!form.announce} onChange={(e) => set({ announce: e.target.checked })} />}
            label="Post at milestones" />
        </Box>
        {withTimezone && (
          <TimezoneSelect label="Days start at midnight in" value={form.timezone} onChange={(tz) => set({ timezone: tz })} />
        )}

        <Box>
          <Typography variant="subtitle2" fontWeight={600} sx={{ mb: 1 }}>Milestones</Typography>
          <Stack spacing={1.5}>
            {ms.map((m, i) => (
              // eslint-disable-next-line react/no-array-index-key
              <Stack key={i} direction="row" spacing={1} sx={{ alignItems: 'flex-start' }}>
                <TextField size="small" type="number" label="Days" value={m.days} sx={{ flex: 1 }}
                  error={!okDays(m.days) || days.indexOf(m.days) !== i}
                  helperText={!okDays(m.days) ? '2 to 365' : days.indexOf(m.days) !== i ? 'Used twice' : ''}
                  inputProps={{ min: 2, max: 365, inputMode: 'numeric' }} onChange={(e) => setMs(i, { days: num(e.target.value) })} />
                <TextField size="small" type="number" label="XP" value={m.xp} sx={{ flex: 1 }}
                  error={!okXp(m.xp)} helperText={okXp(m.xp) ? '' : '0 to 1000'}
                  inputProps={{ min: 0, max: 1000, inputMode: 'numeric' }} onChange={(e) => setMs(i, { xp: num(e.target.value) })} />
                <IconButton aria-label={`Remove the ${m.days}-day milestone`} sx={{ mt: 0.5 }}
                  onClick={() => set({ milestones: ms.filter((_, j) => j !== i) })}>
                  <DeleteOutline fontSize="small" />
                </IconButton>
              </Stack>
            ))}
          </Stack>
          <Button size="small" startIcon={<Add />} sx={{ mt: 1 }} disabled={ms.length >= MAX}
            onClick={() => set({ milestones: [...ms, { days: Math.min(365, (Math.max(0, ...days.filter(Number.isInteger)) || 0) + 7), xp: 50 }] })}>
            Add milestone
          </Button>
        </Box>

        <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', alignItems: 'center' }}>
          <Button variant="contained" disabled={!dirty || !valid || saving} onClick={save}>{saving ? 'Saving…' : 'Save'}</Button>
          {onOpenDigest && <Button size="small" onClick={onOpenDigest}>Digest</Button>}
        </Box>

        <Divider />
        <Box>
          <Typography variant="subtitle2" fontWeight={600}>
            Running now{data.active ? ` · ${data.active}` : ''}
          </Typography>
          {!data.top.length && <EmptyState icon={<LocalFireDepartment />} text="No streak of 2 days or more yet." />}
          {data.top.map((p, i) => (
            <Box key={p.id} sx={{ display: 'flex', alignItems: 'center', gap: 1.5, py: 0.75, borderTop: i ? '1px solid' : 0, borderColor: 'divider' }}>
              <Typography variant="body2" color="text.secondary" sx={{ width: 20, textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>{i + 1}</Typography>
              <Typography variant="body2" noWrap title={p.name} sx={{ flex: 1, minWidth: 0 }}>{p.name}</Typography>
              <Typography variant="body2" color="text.secondary" sx={{ flexShrink: 0, fontVariantNumeric: 'tabular-nums' }}>{p.days} days</Typography>
            </Box>
          ))}
          {data.best.length > 0 && (
            <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 1, overflowWrap: 'anywhere' }}>
              Best ever: {data.best.map((p) => `${p.name} ${p.days}d`).join(', ')}
            </Typography>
          )}
        </Box>
      </Stack>
    );
  };

  return (
    <Card id="xp.streaks" title="Activity streaks" help={STREAKS_HELP} status={data ? !!data.settings.enabled : undefined}>
      {body()}
    </Card>
  );
}
