import React, { useEffect, useRef, useState } from 'react';
import {
  Alert, Box, Button, Chip, CircularProgress, FormControl, FormControlLabel, IconButton, InputLabel,
  MenuItem, Select, Switch, TextField, Tooltip, Typography,
} from '@mui/material';
import { AddPhotoAlternateOutlined, ArrowForward, Bedtime, DeleteOutline, RestartAlt, WbSunnyOutlined } from '@mui/icons-material';
import { toast } from 'react-toastify';
import CollapsibleCard from './CollapsibleCard';
import HelpTip from './HelpTip';
import TimezoneSelect from './TimezoneSelect';
import { MessagePreview, PreviewPanel } from './preview/MessagePreview';
import { settings as api } from '../services/api';

// Mirrors backend/night_mode.py (config defaults, DELETE_ON_OPEN, limits).
const DEFAULT_CLOSE = '🌙 The group is closed for the night and opens again at {open_time}. Stay safe!';
const DEFAULT_OPEN = '☀️ Good morning! The group is open again.';
const DELETE_ON_OPEN = -1;
const CAPTION_LIMIT = 1024;
const TEXT_LIMIT = 4000;
const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const CLOSE_DELETE = [
  [DELETE_ON_OPEN, 'When the group opens'], [0, 'Keep it'], [60, 'After 1 min'], [600, 'After 10 min'],
  [1800, 'After 30 min'], [3600, 'After 1 hour'], [10800, 'After 3 hours'],
];
const OPEN_DELETE = [
  [0, 'Keep it'], [60, 'After 1 min'], [300, 'After 5 min'], [600, 'After 10 min'], [1800, 'After 30 min'],
  [3600, 'After 1 hour'], [10800, 'After 3 hours'], [21600, 'After 6 hours'],
];
const PLACEHOLDERS = ['{open_time}', '{close_time}', '{group}'];

const toMin = (t) => {
  const m = /^(\d{1,2}):(\d{2})$/.exec(String(t || ''));
  return m ? Number(m[1]) * 60 + Number(m[2]) : null;
};

function lengthLabel(start, end) {
  const a = toMin(start); const b = toMin(end);
  if (a == null || b == null || a === b) return null;
  const mins = (b - a + 1440) % 1440;
  const h = Math.floor(mins / 60); const m = mins % 60;
  return `${h ? `${h} h` : ''}${h && m ? ' ' : ''}${m ? `${m} min` : ''}`;
}

function daysLabel(days) {
  if (days.length === 7) return 'Every day';
  if (days.length === 5 && [0, 1, 2, 3, 4].every((d) => days.includes(d))) return 'Weeknights (Mon–Fri)';
  if (days.length === 2 && days.includes(5) && days.includes(6)) return 'Weekends';
  return days.map((d) => DAYS[d]).join(', ');
}

function fill(text, nm, title) {
  return String(text || '').split('{open_time}').join(nm.end).split('{close_time}').join(nm.start)
    .split('{group}').join(title || 'this group');
}

function DeleteSelect({ label, value, options, onChange }) {
  return (
    <FormControl size="small" sx={{ minWidth: 190 }}>
      <InputLabel>{label}</InputLabel>
      <Select label={label} value={value} onChange={(e) => onChange(Number(e.target.value))}>
        {options.map(([v, t]) => <MenuItem key={v} value={v}>{t}</MenuItem>)}
      </Select>
    </FormControl>
  );
}

function NoticeField({ label, value, onChange, max, disabled }) {
  const ref = useRef(null);
  const insert = (ph) => {
    const el = ref.current;
    const pos = el ? el.selectionStart : value.length;
    const next = value.slice(0, pos) + ph + value.slice(pos);
    onChange(next.slice(0, max));
    requestAnimationFrame(() => { if (el) { el.focus(); el.setSelectionRange(pos + ph.length, pos + ph.length); } });
  };
  return (
    <Box>
      <TextField fullWidth multiline minRows={2} maxRows={6} size="small" label={label} value={value} disabled={disabled}
        inputRef={ref} inputProps={{ maxLength: max }} onChange={(e) => onChange(e.target.value)}
        helperText={`${value.length}/${max}${max === CAPTION_LIMIT ? ' (photo caption limit)' : ''}`} />
      <Box sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap', mt: 0.5 }}>
        {PLACEHOLDERS.map((p) => (
          <Chip key={p} size="small" variant="outlined" label={p} disabled={disabled} onClick={() => insert(p)}
            sx={{ fontFamily: 'monospace', fontSize: 11, height: 22 }} />
        ))}
      </Box>
    </Box>
  );
}

/**
 * "Scheduled close": the bot makes the group read-only for a daily window and
 * posts a notice (optionally with a photo). Settings live in settings.night_mode
 * and are saved with the page's Save button; the image uploads straight away.
 */
export default function NightModeCard({ botId, groupId, settingsData, updateSetting, groupTitle }) {
  const raw = settingsData?.night_mode || {};
  const nm = {
    enabled: !!raw.enabled,
    start: raw.start || '00:00',
    end: raw.end || '06:00',
    days: Array.isArray(raw.days) ? raw.days : [0, 1, 2, 3, 4, 5, 6],
    timezone: raw.timezone || '',
    close_message: raw.close_message ?? DEFAULT_CLOSE,
    image_id: raw.image_id ?? null,
    close_delete_after: raw.close_delete_after ?? DELETE_ON_OPEN,
    send_open_message: raw.send_open_message !== false,
    open_message: raw.open_message ?? DEFAULT_OPEN,
    open_delete_after: raw.open_delete_after ?? 3600,
  };
  const set = (key, value) => updateSetting(`night_mode.${key}`, value);
  const tz = nm.timezone || settingsData?.timezone || 'UTC';
  const length = lengthLabel(nm.start, nm.end);
  const sameTime = toMin(nm.start) === toMin(nm.end);
  const captionMax = nm.image_id ? CAPTION_LIMIT : TEXT_LIMIT;

  const [status, setStatus] = useState(null);
  const [imgUrl, setImgUrl] = useState(null);
  const [uploading, setUploading] = useState(false);
  const fileRef = useRef(null);

  useEffect(() => {
    let alive = true;
    api.nightModeStatus(botId, groupId).then((r) => alive && setStatus(r.data)).catch(() => {});
    return () => { alive = false; };
  }, [botId, groupId]);

  useEffect(() => {
    if (!nm.image_id) { setImgUrl(null); return undefined; }
    let url; let alive = true;
    api.getNightImage(botId, groupId, nm.image_id)
      .then((r) => { if (alive) { url = URL.createObjectURL(r.data); setImgUrl(url); } })
      .catch(() => alive && setImgUrl(null));
    return () => { alive = false; if (url) URL.revokeObjectURL(url); };
  }, [botId, groupId, nm.image_id]);

  const onFile = async (e) => {
    const f = e.target.files?.[0];
    e.target.value = '';
    if (!f) return;
    if (f.size > 5 * 1024 * 1024) { toast.error('Images can be up to 5 MB.'); return; }
    setUploading(true);
    try {
      const r = await api.uploadNightImage(botId, groupId, f);
      set('image_id', r.data.id);
      if (nm.close_message.length > CAPTION_LIMIT) set('close_message', nm.close_message.slice(0, CAPTION_LIMIT));
      toast.info('Image added. Press Save to use it.');
    } catch (err) {
      toast.error(err?.response?.data?.error || 'Upload failed');
    } finally {
      setUploading(false);
    }
  };

  // Only the setting changes (applied on Save); the server prunes old uploads.
  const removeImage = () => set('image_id', null);

  const toggleDay = (d) => {
    const next = nm.days.includes(d) ? nm.days.filter((x) => x !== d) : [...nm.days, d].sort();
    set('days', next);
  };

  const badge = !nm.enabled ? null : status?.closed
    ? <Chip size="small" color="warning" icon={<Bedtime sx={{ fontSize: 14 }} />} label="Closed now" sx={{ height: 22 }} />
    : <Chip size="small" color="success" variant="outlined" label="On" sx={{ height: 22 }} />;

  return (
    <CollapsibleCard id="tg.moderation.night_mode" title="Scheduled close" icon={<Bedtime />} badge={badge}
      help="Close the group for part of the day (for example at night). Members can read but not post; admins can still post. The bot posts your notice when it closes and restores the group's own permissions when it opens. The bot must be an admin with 'Ban users' permission.">
      <FormControlLabel
        control={<Switch checked={nm.enabled} onChange={(e) => set('enabled', e.target.checked)} />}
        label="Close the group on a schedule"
      />

      {status?.last_error && nm.enabled && (
        <Alert severity="error" sx={{ mt: 1 }}>{status.last_error}</Alert>
      )}
      {status?.kill_switch && nm.enabled && (
        <Alert severity="warning" sx={{ mt: 1 }}>Scheduled close is paused for maintenance. Groups stay open.</Alert>
      )}

      <Box sx={{ opacity: nm.enabled ? 1 : 0.55, pointerEvents: nm.enabled ? 'auto' : 'none', mt: 1 }}
        aria-disabled={!nm.enabled}>
        {/* When */}
        <Box sx={{ display: 'grid', gap: 1.5, alignItems: 'center',
          gridTemplateColumns: { xs: '1fr auto 1fr', sm: '140px auto 140px minmax(0, 1fr)' } }}>
          <TextField type="time" size="small" label="Close at" value={nm.start} InputLabelProps={{ shrink: true }}
            onChange={(e) => set('start', e.target.value)} />
          <ArrowForward fontSize="small" sx={{ color: 'text.secondary' }} />
          <TextField type="time" size="small" label="Open at" value={nm.end} InputLabelProps={{ shrink: true }}
            onChange={(e) => set('end', e.target.value)} />
          <Box sx={{ gridColumn: { xs: '1 / -1', sm: 'auto' } }}>
            <TimezoneSelect value={tz} onChange={(v) => set('timezone', v)} label="Timezone" />
          </Box>
        </Box>

        <Box sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap', mt: 1.5, alignItems: 'center' }}>
          {DAYS.map((d, i) => (
            <Chip key={d} label={d} size="small" clickable onClick={() => toggleDay(i)}
              color={nm.days.includes(i) ? 'primary' : 'default'} variant={nm.days.includes(i) ? 'filled' : 'outlined'}
              aria-pressed={nm.days.includes(i)} sx={{ minWidth: { xs: 38, sm: 44 }, '& .MuiChip-label': { px: { xs: 0.75, sm: 1.5 } } }} />
          ))}
          <HelpTip title="Days">The days the closing starts. A Friday 23:00 → 07:00 close covers Saturday morning too.</HelpTip>
        </Box>

        <Typography variant="body2" sx={{ mt: 1.25, color: sameTime || !nm.days.length ? 'error.main' : 'text.secondary' }}>
          {sameTime ? 'Close and open times must be different.'
            : !nm.days.length ? 'Pick at least one day.'
              : `${daysLabel(nm.days)} · closed ${nm.start} → ${nm.end} (${tz}) · ${length}`}
        </Typography>

        {/* Closing notice */}
        <Box sx={{ mt: 2.5, display: 'flex', alignItems: 'center', gap: 0.75 }}>
          <Bedtime fontSize="small" sx={{ color: 'text.secondary' }} />
          <Typography variant="subtitle2" fontWeight={600}>Closing notice</Typography>
          <HelpTip title="Closing notice">Posted when the group closes. Leave the text empty and add no image to close silently. With an image the text becomes its caption (max 1024 characters).</HelpTip>
          <Button size="small" startIcon={<RestartAlt fontSize="small" />} sx={{ ml: 'auto', textTransform: 'none' }}
            disabled={nm.close_message === DEFAULT_CLOSE} onClick={() => set('close_message', DEFAULT_CLOSE)}
            aria-label="Reset closing notice to the default text">
            Reset
          </Button>
        </Box>
        <Box sx={{ display: 'grid', gap: 1.5, mt: 1, gridTemplateColumns: { xs: '1fr', sm: 'minmax(0, 1fr) 132px' } }}>
          <NoticeField label="Message" value={nm.close_message} max={captionMax}
            onChange={(v) => set('close_message', v)} />
          <Box>
            <input ref={fileRef} type="file" accept="image/jpeg,image/png,image/webp" hidden onChange={onFile} />
            {imgUrl ? (
              <Box sx={{ position: 'relative', width: 132, height: 96, borderRadius: 1.5, overflow: 'hidden',
                border: 1, borderColor: 'divider' }}>
                <Box component="img" src={imgUrl} alt="Closing notice image"
                  sx={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }} />
                <Tooltip title="Remove image">
                  <IconButton size="small" aria-label="Remove image" onClick={removeImage}
                    sx={{ position: 'absolute', top: 4, right: 4, bgcolor: 'rgba(0,0,0,0.6)', color: '#fff',
                      '&:hover': { bgcolor: 'rgba(0,0,0,0.8)' } }}>
                    <DeleteOutline fontSize="small" />
                  </IconButton>
                </Tooltip>
              </Box>
            ) : (
              <Button variant="outlined" onClick={() => fileRef.current?.click()} disabled={uploading}
                startIcon={uploading ? <CircularProgress size={14} /> : <AddPhotoAlternateOutlined />}
                sx={{ width: 132, height: 96, flexDirection: 'column', gap: 0.5, borderStyle: 'dashed', textTransform: 'none' }}>
                {uploading ? 'Uploading' : 'Add image'}
              </Button>
            )}
          </Box>
        </Box>
        <Box sx={{ mt: 1.5 }}>
          <DeleteSelect label="Delete the notice" value={nm.close_delete_after} options={CLOSE_DELETE}
            onChange={(v) => set('close_delete_after', v)} />
        </Box>

        {/* Opening notice */}
        <Box sx={{ mt: 2.5, display: 'flex', alignItems: 'center', gap: 0.75 }}>
          <WbSunnyOutlined fontSize="small" sx={{ color: 'text.secondary' }} />
          <Typography variant="subtitle2" fontWeight={600}>Opening notice</Typography>
          <Switch size="small" checked={nm.send_open_message} onChange={(e) => set('send_open_message', e.target.checked)}
            inputProps={{ 'aria-label': 'Post an opening notice' }} />
          {nm.send_open_message && (
            <Button size="small" startIcon={<RestartAlt fontSize="small" />} sx={{ ml: 'auto', textTransform: 'none' }}
              disabled={nm.open_message === DEFAULT_OPEN} onClick={() => set('open_message', DEFAULT_OPEN)}
              aria-label="Reset opening notice to the default text">
              Reset
            </Button>
          )}
        </Box>
        {nm.send_open_message && (
          <Box sx={{ display: 'grid', gap: 1.5, mt: 1, gridTemplateColumns: { xs: '1fr', sm: 'minmax(0, 1fr) 190px' }, alignItems: 'start' }}>
            <NoticeField label="Message" value={nm.open_message} max={TEXT_LIMIT} onChange={(v) => set('open_message', v)} />
            <DeleteSelect label="Delete the notice" value={nm.open_delete_after} options={OPEN_DELETE}
              onChange={(v) => set('open_delete_after', v)} />
          </Box>
        )}

        <PreviewPanel label="Preview closing notice">
          <MessagePreview platform="telegram" syntax="none" kind="closing notice"
            text={fill(nm.close_message, nm, groupTitle)}
            media={nm.image_id ? { kind: 'Photo', label: 'closing image' } : undefined}
            destination={`${groupTitle || 'Your group'} · at ${nm.start}${nm.close_delete_after === DELETE_ON_OPEN ? ' · deleted when the group opens' : ''}`} />
        </PreviewPanel>
      </Box>
    </CollapsibleCard>
  );
}
