import React, { useState, useEffect } from 'react';
import {
  Box, Card, CardContent, Typography, Button, TextField, Grid,
  Switch, FormControlLabel, Dialog, DialogTitle, DialogContent,
  DialogActions, IconButton, Chip, Paper, Tooltip, CircularProgress, Stack,
} from '@mui/material';
import { Add, AutoDelete, Delete, Edit, Schedule, Repeat, AccessTime, Save } from '@mui/icons-material';
import { Alert } from '@mui/material';
import { toast } from 'react-toastify';
import { settings } from '../services/api';
import TimezoneSelect, { formatInTimezone } from './TimezoneSelect';
import { MessagePreview, PreviewPanel } from './preview/MessagePreview';
import { utcToLocalInput, checkSchedule, relativeFromNow, formatInterval } from '../utils/schedule';
import DurationPicker, { formatDuration } from './DurationPicker';

const statusOf = (m) => (m.not_sent ? 'Not sent' : m.is_sent ? 'Sent' : 'Scheduled');

export default function ScheduledMessages({ botId, groupId, defaultTimezone }) {
  const [messages, setMessages] = useState([]);
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState(null);   // the saved schedule being edited (null = creating)
  const [saving, setSaving] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(null);   // the schedule awaiting delete confirmation
  const [deleting, setDeleting] = useState(false);
  const [loaded, setLoaded] = useState(false);   // false until the first list response: no "empty" flash while loading

  const browserTz = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  const initialTz = defaultTimezone || browserTz;

  const emptyForm = {
    title: '', message_text: '', send_at: '', timezone: initialTz,
    repeat_interval: '', stop_date: '', pin_message: false,
    auto_delete_after: '', link_preview_enabled: true,
  };
  const [form, setForm] = useState(emptyForm);

  const load = async () => {
    try {
      const res = await settings.getScheduledMessages(botId, groupId);
      // Custom-bot groups answer { scheduled_messages: [...] }; official groups answer a bare list.
      setMessages(Array.isArray(res.data) ? res.data : (res.data.scheduled_messages || []));
    } catch (e) {
      toast.error(e.response?.data?.error || 'Failed to load scheduled messages');
    } finally { setLoaded(true); }
  };

  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { load(); }, [botId, groupId]);

  // Keep default timezone in sync if the group setting changes
  useEffect(() => {
    setForm(prev => (editing ? prev : { ...prev, timezone: defaultTimezone || browserTz }));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [defaultTimezone]);

  const payloadFrom = (f) => ({
    title: f.title,
    message_text: f.message_text,
    timezone: f.timezone,
    stop_date: f.stop_date || null,   // on edit this is dropped unless changed (see handleSaveEdit)
    repeat_interval: f.repeat_interval ? parseInt(f.repeat_interval, 10) : null,
    auto_delete_after: f.auto_delete_after ? parseInt(f.auto_delete_after, 10) : null,
    pin_message: f.pin_message,
    link_preview_enabled: f.link_preview_enabled,
  });

  const closeDialog = () => { setOpen(false); setEditing(null); setForm(emptyForm); };

  const handleCreate = async () => {
    if (!form.title || !form.message_text || !form.send_at) {
      toast.error('Title, message and send time are required');
      return;
    }
    if (saving) return;   // a double-click must not create the schedule twice
    setSaving(true);
    try {
      await settings.createScheduledMessage(botId, groupId, {
        ...payloadFrom(form),
        send_at: form.send_at,          // raw local datetime — backend converts with timezone
      });
      toast.success('Scheduled message created');
      closeDialog();
      load();
    } catch (e) {
      // Dialog stays open with what was typed, so nothing is lost and the person can retry.
      toast.error(e.response?.data?.error || 'Failed to create. Nothing was scheduled; your changes are still here.');
    } finally { setSaving(false); }
  };

  const openEdit = (m) => {
    const tz = m.timezone || 'UTC';
    const f = {
      title: m.title || '',
      message_text: m.message_text || '',
      send_at: utcToLocalInput(m.send_at, tz),
      timezone: tz,
      repeat_interval: m.repeat_interval ? String(m.repeat_interval) : '',
      stop_date: utcToLocalInput(m.stop_date, tz),
      pin_message: !!m.pin_message,
      auto_delete_after: m.auto_delete_after ? String(m.auto_delete_after) : '',
      link_preview_enabled: m.link_preview_enabled !== false,
    };
    setEditing({ ...m, initial: f });
    setForm(f);
    setOpen(true);
  };

  const handleSaveEdit = async () => {
    if (!form.title.trim() || !form.message_text.trim() || !form.send_at) {
      toast.error('Title, message and send time are required');
      return;
    }
    // Only send the time when the person changed it (or its timezone): otherwise a
    // text-only edit would re-submit a rounded time and could be rejected as "in the past".
    const timeChanged = form.send_at !== editing.initial.send_at || form.timezone !== editing.initial.timezone;
    const body = payloadFrom(form);
    if (timeChanged) body.send_at = form.send_at;
    // Same rule for the stop date: an untouched stop date is not re-converted, so nothing shifts.
    if (form.stop_date === editing.initial.stop_date && form.timezone === editing.initial.timezone) delete body.stop_date;
    setSaving(true);
    try {
      await settings.updateScheduledMessage(botId, groupId, editing.id, body);
      toast.success('Scheduled message updated');
      closeDialog();
      load();
    } catch (e) {
      // Dialog stays open with the person's edits; the saved schedule is untouched.
      toast.error(e.response?.data?.error || 'Failed to save changes');
      if (e.response?.data?.code === 'ALREADY_SENT') load();
    } finally { setSaving(false); }
  };

  const handleDelete = async () => {
    if (!confirmDelete || deleting) return;
    setDeleting(true);
    try {
      await settings.deleteScheduledMessage(botId, groupId, confirmDelete.id);
      toast.success('Deleted');
      setMessages(prev => prev.filter(m => m.id !== confirmDelete.id));
      setConfirmDelete(null);
    } catch (e) { toast.error(e.response?.data?.error || 'Failed to delete. The schedule is still active.'); }
    finally { setDeleting(false); }
  };

  // Early, honest feedback on the form. The server still validates and has the final say.
  const timeChanged = !editing || form.send_at !== editing.initial.send_at || form.timezone !== editing.initial.timezone;
  const check = checkSchedule({ ...form, timeChanged }, Date.now());
  const blocked = check.errors.length > 0;

  return (
    <Box>
      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 2 }}>
        <Typography variant="h6" fontWeight={600}>Scheduled messages</Typography>
        <Button variant="contained" startIcon={<Add />} onClick={() => { setEditing(null); setForm(emptyForm); setOpen(true); }}>Schedule message</Button>
      </Box>

      {!loaded ? (
        <Card><CardContent sx={{ display: 'flex', justifyContent: 'center' }}><CircularProgress size={22} aria-label="Loading scheduled messages" /></CardContent></Card>
      ) : messages.length === 0 ? (
        <Card><CardContent><Typography color="text.secondary" align="center">No scheduled messages yet.</Typography></CardContent></Card>
      ) : (
        // A card per schedule: everything fits on a phone, nothing hides off-screen.
        <Stack spacing={1}>
          {messages.map(m => (
            <Paper key={m.id} variant="outlined" sx={{ px: 1.5, py: 1.25, borderRadius: 2 }}>
              {/* Line 1: status dot, title, actions. Line 2: when · how often · cleanup. */}
              <Stack direction="row" alignItems="center" spacing={1}>
                <Tooltip title={statusOf(m)}>
                  <Box aria-label={statusOf(m)} sx={{
                    width: 8, height: 8, borderRadius: '50%', flexShrink: 0,
                    bgcolor: m.not_sent ? 'error.main' : m.is_sent ? 'success.main' : 'warning.main',
                  }}
                  />
                </Tooltip>
                <Typography variant="body2" fontWeight={600} noWrap sx={{ flex: 1, minWidth: 0 }}>{m.title}</Typography>
                {m.not_sent && (
                  <Tooltip title={m.repeat_interval
                    ? 'Your bot was off when this was due. It continues at its next scheduled time once the bot is running again.'
                    : 'Your bot was off when this was due. Start the bot, then edit this message and pick a new time.'}>
                    <Chip label="Not sent" size="small" variant="outlined" color="error" sx={{ height: 22 }} />
                  </Tooltip>
                )}
                {m.tz_review && (
                  <Tooltip title="Saved before timezone handling was corrected. The stored time is unchanged; open Edit to check it reads right.">
                    <Chip label="Check time" size="small" variant="outlined" color="warning" sx={{ height: 22 }} />
                  </Tooltip>
                )}
                <Tooltip describeChild title={m.is_sent ? 'Already sent — can no longer be edited' : 'Edit'}>
                  <span>
                    <IconButton size="small" aria-label="Edit scheduled message" disabled={!!m.is_sent}
                      onClick={() => openEdit(m)}><Edit fontSize="small" /></IconButton>
                  </span>
                </Tooltip>
                <Tooltip title="Delete">
                  <IconButton size="small" aria-label="Delete scheduled message" onClick={() => setConfirmDelete(m)}
                    sx={{ color: 'text.secondary', '&:hover': { color: 'error.main' } }}><Delete fontSize="small" /></IconButton>
                </Tooltip>
              </Stack>
              {/* Line 1: when it sends. Line 2: auto-delete on the left, repeat on the right. */}
              <Box sx={{
                display: 'grid', gridTemplateColumns: 'minmax(0,1fr) auto', alignItems: 'center', columnGap: 1.5, rowGap: 0.5, mt: 0.5, pl: 2,
                color: 'text.secondary', '& svg': { fontSize: 15 },
              }}
              >
                <Tooltip title={`${m.timezone} · UTC ${m.send_at}`}>
                  <Box sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.5, gridColumn: '1 / -1', minWidth: 0 }}>
                    <AccessTime /><Typography variant="caption" color="text.primary" noWrap>{formatInTimezone(m.send_at, m.timezone)} <Box component="span" sx={{ color: 'text.secondary' }}>({m.timezone || 'UTC'})</Box></Typography>
                  </Box>
                </Tooltip>
                {m.auto_delete_after ? (
                  <Tooltip title={`The post is deleted ${formatDuration(m.auto_delete_after)} after it is sent`}>
                    <Box sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.5 }}>
                      <AutoDelete /><Typography variant="caption">{formatDuration(m.auto_delete_after)}</Typography>
                    </Box>
                  </Tooltip>
                ) : <Box />}
                <Box sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.5, justifySelf: 'end', color: m.repeat_interval ? 'primary.main' : 'inherit' }}>
                  <Repeat /><Typography variant="caption">{m.repeat_interval ? `Every ${formatInterval(m.repeat_interval)}` : 'Once'}</Typography>
                </Box>
              </Box>
            </Paper>
          ))}
        </Stack>
      )}

      <Dialog open={open} onClose={saving ? undefined : closeDialog} maxWidth="sm" fullWidth>
        <DialogTitle>{editing ? 'Edit scheduled message' : 'Schedule a Message'}</DialogTitle>
        <DialogContent>
          {editing?.tz_review && (
            <Alert severity="warning" sx={{ mt: 0.5, mb: 1 }}>
              This schedule was saved before timezone handling was corrected, so the time you typed may have been stored as UTC
              instead of {editing.timezone}. Its stored send time ({formatInTimezone(editing.send_at, 'UTC')} UTC) is unchanged and
              is what will be used. If the time shown below is not what you meant, change the date and time and save.
            </Alert>
          )}
          {editing && (
            <Alert severity="info" sx={{ mt: 0.5 }}>
              {editing.repeat_interval
                ? 'Changes apply to future sends only. Messages already sent stay as they were.'
                : 'This message has not been sent yet. Saving updates it in place and does not send it now.'}
              {' '}A new send time must be in the future.
            </Alert>
          )}
          <Grid container spacing={2} sx={{ mt: 0.5 }}>
            <Grid item xs={12}>
              <TextField fullWidth label="Title" value={form.title} onChange={e => setForm(p => ({ ...p, title: e.target.value }))} />
            </Grid>
            <Grid item xs={12}>
              <TextField fullWidth multiline rows={4} label="Message text (Markdown supported)" value={form.message_text} onChange={e => setForm(p => ({ ...p, message_text: e.target.value }))} />
            </Grid>
            <Grid item xs={12}>
              {/* Preview only: renders this draft locally. The scheduler posts the text as-is (Telegram Markdown). */}
              <PreviewPanel>
                <MessagePreview platform="telegram" syntax="none" kind="scheduled message" text={form.message_text}
                  buttons={editing?.buttons || undefined} linkPreview={form.link_preview_enabled}
                  media={editing?.media_url ? { kind: 'Media', label: editing.media_url.split('/').pop() } : undefined}
                  destination="Posted to the group at the scheduled time" notes={form.pin_message ? ['This message will also be pinned when it is posted.'] : []} />
              </PreviewPanel>
            </Grid>
            <Grid item xs={12} sm={6}>
              <TextField fullWidth type="datetime-local" label="Send at" InputLabelProps={{ shrink: true }}
                value={form.send_at} onChange={e => setForm(p => ({ ...p, send_at: e.target.value }))} />
            </Grid>
            <Grid item xs={12}>
              {(() => {
                const iso = timeChanged ? check.iso : editing.send_at;
                if (!iso) return <Typography variant="caption" color="text.secondary">Pick a date and time to see when it will be sent.</Typography>;
                const rel = relativeFromNow(iso);
                return (
                  <Typography variant="caption" color="text.secondary" data-testid="next-send" aria-live="polite">
                    Next send: <strong>{formatInTimezone(iso, form.timezone)} ({form.timezone})</strong> = {formatInTimezone(iso, 'UTC')} UTC
                    {rel ? ` · ${rel}` : ''}
                    {form.repeat_interval && Number(form.repeat_interval) > 0 ? `, then every ${formatInterval(form.repeat_interval)}` : ' (once)'}
                    {editing && !timeChanged ? ' · unchanged' : ''}
                  </Typography>
                );
              })()}
              {check.errors.map(msg => <Alert key={msg} severity="error" sx={{ mt: 1, py: 0 }}>{msg}</Alert>)}
              {check.warnings.map(msg => <Alert key={msg} severity="warning" sx={{ mt: 1, py: 0 }}>{msg}</Alert>)}
            </Grid>
            <Grid item xs={12} sm={6}>
              <TimezoneSelect
                value={form.timezone}
                onChange={tz => setForm(p => ({ ...p, timezone: tz }))}
                label="Timezone"
              />
            </Grid>
            <Grid item xs={12}>
              <DurationPicker
                // Hours and days only: the server needs a repeat of at least 60 minutes.
                variant="clock" unit="minutes" fields={['d', 'h']}
                label="Repeat every" zeroLabel="Send once (no repeat)"
                value={Number(form.repeat_interval) || 0}
                onChange={v => setForm(p => ({ ...p, repeat_interval: v ? String(v) : '' }))}
              />
            </Grid>
            <Grid item xs={12} sm={6}>
              <TextField fullWidth type="datetime-local" label="Stop repeating at" InputLabelProps={{ shrink: true }}
                value={form.stop_date} onChange={e => setForm(p => ({ ...p, stop_date: e.target.value }))} />
            </Grid>
            <Grid item xs={12} sm={6}>
              <DurationPicker
                label="Delete it after" zeroLabel="Never"
                value={Number(form.auto_delete_after) || 0}
                onChange={v => setForm(p => ({ ...p, auto_delete_after: v ? String(v) : '' }))}
              />
            </Grid>
            <Grid item xs={6}>
              <FormControlLabel control={<Switch checked={form.pin_message} onChange={e => setForm(p => ({ ...p, pin_message: e.target.checked }))} />} label="Pin message" />
            </Grid>
            <Grid item xs={6}>
              <FormControlLabel control={<Switch checked={form.link_preview_enabled} onChange={e => setForm(p => ({ ...p, link_preview_enabled: e.target.checked }))} />} label="Link preview" />
            </Grid>
          </Grid>
        </DialogContent>
        <DialogActions>
          <Button onClick={closeDialog} disabled={saving}>Cancel</Button>
          {editing ? (
            <Button variant="contained" startIcon={<Save />} onClick={handleSaveEdit} disabled={saving || blocked}>
              {saving ? 'Saving…' : 'Save changes'}
            </Button>
          ) : (
            <Button variant="contained" startIcon={<Schedule />} onClick={handleCreate} disabled={saving || blocked}>
              {saving ? 'Scheduling…' : 'Schedule'}
            </Button>
          )}
        </DialogActions>
      </Dialog>

      <Dialog open={Boolean(confirmDelete)} onClose={deleting ? undefined : () => setConfirmDelete(null)} maxWidth="xs" fullWidth>
        <DialogTitle>Delete this scheduled message?</DialogTitle>
        <DialogContent>
          <Typography variant="body2">
            “{confirmDelete?.title}” will no longer be posted{confirmDelete?.repeat_interval ? ' (including its future repeats)' : ''}.
            This can’t be undone. Messages that were already sent stay in the chat.
          </Typography>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setConfirmDelete(null)} disabled={deleting}>Keep it</Button>
          <Button color="error" variant="contained" onClick={handleDelete} disabled={deleting}>{deleting ? 'Deleting…' : 'Delete'}</Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}
