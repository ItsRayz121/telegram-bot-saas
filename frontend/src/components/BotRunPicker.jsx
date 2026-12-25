import React, { useState } from 'react';
import { Alert, Box, Button, Card, CardContent, Checkbox, FormControlLabel, Stack, Typography } from '@mui/material';
import { toast } from 'react-toastify';
import { customBots } from '../services/api';

const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

/** For accounts with more bots than their plan runs: the owner picks which ones stay on. */
export default function BotRunPicker({ bots, limit, onSaved }) {
  // Moved bots have handed their groups over, and switched-off ones need support: neither can be picked.
  const choices = bots.filter((b) => b.status === 'active' || (b.status === 'paused' && b.pause_reason !== 'moved'));
  const running = choices.filter((b) => b.status === 'active');
  const over = running.length > limit;
  const [open, setOpen] = useState(false);
  const [picked, setPicked] = useState(null);
  const [saving, setSaving] = useState(false);

  if (!(limit > 0) || choices.length <= limit) return null;

  // Too many running: suggest the busiest ones. Otherwise start from what runs now.
  const suggested = [...running]
    .sort((a, b) => (b.linked_groups_count || 0) - (a.linked_groups_count || 0))
    .slice(0, limit).map((b) => b.id);
  const keep = picked || suggested;
  const pausing = running.filter((b) => !keep.includes(b.id));
  const starting = choices.filter((b) => b.status === 'paused' && keep.includes(b.id));
  const full = keep.length >= limit;

  const toggle = (id) => setPicked(keep.includes(id) ? keep.filter((k) => k !== id) : [...keep, id]);

  const save = async () => {
    setSaving(true);
    try {
      const { data } = await customBots.chooseRunning(keep);
      if (data.failed?.length) {
        toast.error(`Could not start ${data.failed.map((n) => `@${n}`).join(', ')}. Check that the token is still valid.`);
      } else {
        toast.success('Saved. Your chosen bots are running.');
      }
      setPicked(null);
      setOpen(false);
      onSaved?.();
    } catch (err) {
      toast.error(err.response?.data?.error || 'Could not save your choice. Please try again.');
    } finally {
      setSaving(false);
    }
  };

  if (!over && !open) {
    return (
      <Button size="small" variant="outlined" sx={{ mb: 2 }} onClick={() => setOpen(true)}>
        Choose which bots run
      </Button>
    );
  }

  return (
    <Card variant="outlined" sx={{ mb: 2 }}>
      <CardContent>
        <Typography variant="h6" component="h2" fontWeight={600}>Choose which bots run</Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5 }}>
          Your plan runs {plural(limit, 'custom bot')} at a time and you have {plural(running.length, 'bot')} running.
          The others pause and keep their groups, settings and member XP. You can change this later.
        </Typography>
        <Stack role="group" aria-label="Bots to keep running">
          {choices.map((b) => {
            const checked = keep.includes(b.id);
            return (
              <FormControlLabel
                key={b.id}
                sx={{ mr: 0, py: 0.25 }}
                control={<Checkbox checked={checked} disabled={saving || (!checked && full)} onChange={() => toggle(b.id)} />}
                label={(
                  <Box sx={{ minWidth: 0 }}>
                    <Typography variant="body2" fontWeight={600} sx={{ overflowWrap: 'anywhere' }}>@{b.bot_username}</Typography>
                    <Typography variant="caption" color="text.secondary">
                      {plural(b.linked_groups_count || 0, 'group')} · {b.status === 'active' ? 'running' : 'paused'}
                    </Typography>
                  </Box>
                )}
              />
            );
          })}
        </Stack>
        <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1 }} aria-live="polite">
          {keep.length} of {limit} chosen{full ? '. Untick one to pick another.' : ''}
        </Typography>
        {pausing.length > 0 && (
          <Alert severity="warning" sx={{ mt: 1.5 }}>
            {pausing.map((b) => `@${b.bot_username}`).join(', ')} will stop moderating {pausing.length === 1 ? 'its' : 'their'} groups
            until you switch {pausing.length === 1 ? 'it' : 'them'} back on.
          </Alert>
        )}
        <Stack direction="row" spacing={1} sx={{ mt: 2 }} flexWrap="wrap" useFlexGap>
          <Button variant="contained" onClick={save}
            disabled={saving || keep.length === 0 || (!pausing.length && !starting.length)}>
            {saving ? 'Saving…' : 'Save choice'}
          </Button>
          {!over && <Button disabled={saving} onClick={() => { setOpen(false); setPicked(null); }}>Cancel</Button>}
        </Stack>
      </CardContent>
    </Card>
  );
}
