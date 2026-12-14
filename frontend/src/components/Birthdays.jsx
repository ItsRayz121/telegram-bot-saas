import React from 'react';
import { Alert, Box, Button, FormControlLabel, MenuItem, Stack, Switch, TextField, Typography } from '@mui/material';
import { CakeOutlined } from '@mui/icons-material';
import EmptyState from './EmptyState';
import { TabPlaceholder, useSettingsTab } from './Suggestions';

const hourText = (h) => `${String(h).padStart(2, '0')}:00`;
const daysText = (n) => (n === 0 ? 'Today' : n === 1 ? 'Tomorrow' : `In ${n} days`);

/**
 * Birthday greetings for a Telegram group or a Discord server.
 *   api     { get(), save(settings) } returning axios responses
 *   place   'group' | 'server'
 *   usage   how a member saves their date, for the intro line
 *   target  { ready(form), fields(form, set) }: where it is posted, plus what only this platform has
 */
export const birthdaysHelp = (usage) => `${usage ? `${usage} ` : ''}The bot congratulates them once a year, with one message for everyone born that day. The birth year is never asked for.`;

export default function Birthdays({ api, place, usage, target, bare = false }) {
  const tab = useSettingsTab(api, "Couldn't save the settings");
  const { data, form, set } = tab;
  if (!data?.settings) return <TabPlaceholder tab={tab} name="birthdays" />;

  return (
    <Box>
      {!bare && (
        <>
          <Typography variant="h6" component="h2" fontWeight={600}>Birthdays</Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>{birthdaysHelp(usage)}</Typography>
        </>
      )}
      {data.kill_switch && <Alert severity="warning" sx={{ mb: 2 }}>Birthdays are paused for maintenance.</Alert>}

      <Stack spacing={2} useFlexGap sx={{ maxWidth: 480 }}>
        <FormControlLabel control={<Switch checked={form.enabled} onChange={(e) => set({ enabled: e.target.checked })} />} label="Congratulate members" />
        {form.enabled && (
          <>
            {target.fields(form, set)}
            <TextField select label="Post at" value={form.hour} onChange={(e) => set({ hour: Number(e.target.value) })}
              helperText={form.timezone === undefined ? `Time in your ${place}’s timezone, ${data.timezone || 'UTC'}.` : ''}>
              {Array.from({ length: 24 }, (_, h) => <MenuItem key={h} value={h}>{hourText(h)}</MenuItem>)}
            </TextField>
            <TextField label="Message (optional)" multiline minRows={2} value={form.message} placeholder={data.default_message}
              InputLabelProps={{ shrink: true }} inputProps={{ maxLength: 500 }} helperText="{names} becomes the members’ names."
              onChange={(e) => set({ message: e.target.value })} />
          </>
        )}
        {tab.dirty && (
          <Button variant="contained" onClick={tab.save} disabled={tab.busy || (form.enabled && !target.ready(form))} sx={{ alignSelf: 'flex-start' }}>
            {tab.busy ? 'Saving…' : 'Save'}
          </Button>
        )}
      </Stack>

      <Typography variant="subtitle2" component="h3" fontWeight={600} sx={{ mt: 3, mb: 1 }}>
        Coming up{data.total > data.upcoming.length ? ` (next ${data.upcoming.length} of ${data.total})` : ''}
      </Typography>
      {!data.upcoming.length && <EmptyState icon={<CakeOutlined />} text={`Nobody in this ${place} has saved a birthday.`} />}
      {data.upcoming.map((b, i) => (
        <Box key={b.id} sx={{ display: 'flex', gap: 1.5, py: 1, borderTop: i ? '1px solid' : 0, borderColor: 'divider' }}>
          <Typography variant="body2" sx={{ flex: 1, minWidth: 0, overflowWrap: 'anywhere' }}>{b.name}</Typography>
          <Typography variant="body2" color="text.secondary" sx={{ flexShrink: 0 }}>{b.date} · {daysText(b.days)}</Typography>
        </Box>
      ))}
    </Box>
  );
}
