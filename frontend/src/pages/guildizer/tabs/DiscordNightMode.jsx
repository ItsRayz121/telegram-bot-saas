import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Autocomplete, Box, Button, Chip, CircularProgress, FormControlLabel, Stack, Switch, TextField, ToggleButton,
  ToggleButtonGroup, Typography,
} from '@mui/material';
import { toast } from 'react-toastify';
import guildizerApi from '../../../services/guildizerApi';
import GuildizerCollapsibleCard from '../../../components/guildizer/GuildizerCollapsibleCard';
import TimezoneSelect from '../../../components/TimezoneSelect';

export const NIGHT_HELP = 'Chosen channels go read-only for @everyone at night, then open again exactly as they were. Roles allowed to send in a channel (staff) can still write. The bot needs Manage Channels.';
const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const TEXT_TYPES = new Set([0, 5]);
const MAX_CHANNELS = 10;
const errText = (e, fallback) => e?.response?.data?.message || fallback;

/** Night mode for one Discord server (night_mode.py). Saves on its own button. */
export default function DiscordNightMode({ guildId, channels = [] }) {
  const url = `/api/guilds/${guildId}/night-mode`;
  const [data, setData] = useState(null);
  const [form, setForm] = useState(null);
  const [failed, setFailed] = useState(false);
  const [saving, setSaving] = useState(false);

  const load = useCallback(() => guildizerApi.get(url)
    .then(({ data: d }) => {
      if (!d?.settings) { setFailed(true); return; }
      setData(d); setForm(d.settings); setFailed(false);
    })
    .catch(() => setFailed(true)), [url]);
  useEffect(() => { load(); }, [load]);

  const text = channels.filter((c) => TEXT_TYPES.has(c.type));
  const byId = Object.fromEntries(text.map((c) => [String(c.id), c]));

  const body = () => {
    if (failed && !data) {
      return <Alert severity="error" action={<Button color="inherit" size="small" onClick={load}>Retry</Button>}>Night mode didn’t load.</Alert>;
    }
    if (!data || !form) return <Box sx={{ display: 'flex', justifyContent: 'center', py: 3 }}><CircularProgress size={24} aria-label="Loading night mode" /></Box>;
    const set = (patch) => setForm((f) => ({ ...f, ...patch }));
    const same = form.start === form.end;
    const noChannels = form.enabled && !form.channel_ids.length;
    const noDays = form.enabled && !form.days.length;
    const dirty = JSON.stringify(form) !== JSON.stringify(data.settings);
    const save = async () => {
      setSaving(true);
      try {
        const { data: d } = await guildizerApi.put(url, form);
        if (d?.settings) { setData(d); setForm(d.settings); }
        toast.success('Night mode saved');
      } catch (e) {
        toast.error(errText(e, "Couldn't save."));
      } finally {
        setSaving(false);
      }
    };
    return (
      <Stack spacing={2}>
        {data.kill_switch && <Alert severity="warning">Night mode is paused for maintenance. Locked channels still open on time.</Alert>}
        {data.state === 'skipped' && <Alert severity="warning">Tonight was skipped: the bot couldn’t lock a channel. Check that it has Manage Channels.</Alert>}
        {data.state === 'stuck' && <Alert severity="error">The bot couldn’t open the channels again. Give it Manage Channels, then press Save to open them.</Alert>}
        <Box><FormControlLabel control={<Switch checked={!!form.enabled} onChange={(e) => set({ enabled: e.target.checked })} />}
          label="Close channels at night" /></Box>
        <Autocomplete multiple disableCloseOnSelect size="small" options={text}
          value={form.channel_ids.map((id) => byId[id] || { id, name: 'deleted-channel' })}
          getOptionLabel={(c) => `# ${c.name}`} isOptionEqualToValue={(a, b) => String(a.id) === String(b.id)}
          getOptionDisabled={() => form.channel_ids.length >= MAX_CHANNELS}
          onChange={(_, v) => set({ channel_ids: v.map((c) => String(c.id)).slice(0, MAX_CHANNELS) })}
          renderInput={(p) => <TextField {...p} label="Channels" placeholder={form.channel_ids.length ? '' : 'Choose up to 10'}
            error={noChannels} helperText={noChannels ? 'Choose at least one channel.' : undefined} />} />
        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
          <TextField type="time" size="small" label="Closes at" value={form.start} InputLabelProps={{ shrink: true }}
            onChange={(e) => set({ start: e.target.value })} sx={{ minWidth: 140 }} />
          <TextField type="time" size="small" label="Opens at" value={form.end} InputLabelProps={{ shrink: true }}
            onChange={(e) => set({ end: e.target.value })} sx={{ minWidth: 140 }}
            error={same} helperText={same ? 'Must differ from the closing time.' : undefined} />
          <Box sx={{ flex: 1, minWidth: 0 }}>
            <TimezoneSelect label="Time zone" value={form.timezone} onChange={(tz) => set({ timezone: tz })} />
          </Box>
        </Stack>
        <Box>
          <ToggleButtonGroup size="small" value={form.days} aria-label="Nights"
            onChange={(_, v) => set({ days: [...v].sort((a, b) => a - b) })} sx={{ flexWrap: 'wrap' }}>
            {DAYS.map((d, i) => <ToggleButton key={d} value={i} aria-label={d}>{d}</ToggleButton>)}
          </ToggleButtonGroup>
          {noDays && <Typography variant="caption" color="error" sx={{ display: 'block', mt: 0.5 }}>Choose at least one night.</Typography>}
        </Box>
        <Box><FormControlLabel control={<Switch checked={!!form.notify} onChange={(e) => set({ notify: e.target.checked })} />}
          label="Post a notice when closing and opening" /></Box>
        {form.notify && (
          <Stack spacing={2}>
            <TextField size="small" label="Closing notice" multiline minRows={2} value={form.close_message}
              placeholder={data.default_close} inputProps={{ maxLength: 500 }} helperText="{open_time} and {close_time} are filled in."
              onChange={(e) => set({ close_message: e.target.value })} />
            <TextField size="small" label="Opening notice" multiline minRows={2} value={form.open_message}
              placeholder={data.default_open} inputProps={{ maxLength: 500 }}
              onChange={(e) => set({ open_message: e.target.value })} />
          </Stack>
        )}
        <Box>
          <Button variant="contained" onClick={save} disabled={!dirty || saving || same || noChannels || noDays}>
            {saving ? 'Saving…' : 'Save'}
          </Button>
        </Box>
      </Stack>
    );
  };

  const status = data ? !!data.settings.enabled : undefined;
  return (
    <GuildizerCollapsibleCard id="gz.moderation.night_mode" title="Night mode" help={NIGHT_HELP} status={status}
      badge={data?.closed ? <Chip size="small" label="Closed now" /> : null}>
      {body()}
    </GuildizerCollapsibleCard>
  );
}
