import React from 'react';
import {
  Box, Button, FormControl, FormControlLabel, IconButton, InputLabel, MenuItem, Select,
  Switch, TextField, Typography,
} from '@mui/material';
import { Add, DeleteOutline } from '@mui/icons-material';
import CollapsibleCard from './CollapsibleCard';
import { formatDuration } from './DurationPicker';

// The one warning-escalation editor. It writes moderation.escalation_steps, which
// both bots read through backend/warning_policy.py. Older groups may still run on
// "Warning thresholds" (max_warnings) or the single-threshold "Warning escalation"
// card; this card shows whichever is live as ladder steps and converts it to the
// ladder on the first edit, so there is only ever one policy.

const DEFAULT_STEPS = [
  { at_warning: 3, action: 'mute', duration_minutes: 60, time_window_hours: null },
  { at_warning: 4, action: 'mute', duration_minutes: 1440, time_window_hours: null },
  { at_warning: 5, action: 'tempban', duration_hours: 720, time_window_hours: null },
  { at_warning: 6, action: 'ban', time_window_hours: null },
];
const MUTE_MIN = [5, 10, 30, 60, 120, 360, 720, 1440, 4320, 10080];
const BAN_HRS = [1, 6, 12, 24, 72, 168, 720, 2160];
const WINDOWS = [1, 6, 12, 24, 48, 72, 168, 720];
const ACTION_LABEL = { mute: 'Mute', tempban: 'Temp ban', kick: 'Kick', ban: 'Ban' };

export function ladderView(mod = {}, we = {}) {
  if (mod.escalation_enabled) return { on: true, legacy: false, steps: mod.escalation_steps || [] };
  if (we.enabled && (we.action_type || 'mute') !== 'none') {
    return {
      on: true,
      legacy: true,
      steps: [{
        at_warning: we.warning_threshold ?? 3,
        action: we.action_type || 'mute',
        duration_minutes: we.mute_duration_minutes ?? 60,
        time_window_hours: we.time_window_hours === undefined ? 24 : (we.time_window_hours || null),
      }],
    };
  }
  const wa = mod.warning_action || 'mute';
  if (wa !== 'none') {
    return {
      on: true,
      legacy: true,
      steps: [{ at_warning: mod.max_warnings || 3, action: wa, duration_minutes: mod.mute_duration_minutes || 60, time_window_hours: null }],
    };
  }
  return { on: false, legacy: false, steps: [] };
}

function withValue(list, v) {
  return [...new Set([...list, ...(Number.isFinite(Number(v)) && v ? [Number(v)] : [])])].sort((a, b) => a - b);
}

function StepRow({ step, onChange, onDelete }) {
  const action = step.action || 'mute';
  const dur = action === 'mute'
    ? { key: 'duration_minutes', unit: 60, list: withValue(MUTE_MIN, step.duration_minutes), value: step.duration_minutes || 60 }
    : action === 'tempban'
      ? { key: 'duration_hours', unit: 3600, list: withValue(BAN_HRS, step.duration_hours), value: step.duration_hours || 24 }
      : null;
  return (
    <Box sx={{
      display: 'grid', alignItems: 'center', gap: 1,
      gridTemplateColumns: { xs: '72px minmax(0,1fr) minmax(0,1fr) 36px', sm: '84px repeat(2, minmax(0,1fr)) 36px' },
    }}>
      <TextField
        size="small" type="number" label="At #" value={step.at_warning ?? ''}
        inputProps={{ min: 1, 'aria-label': 'At warning number' }}
        // Empty while typing is allowed (so 3 can be replaced by 5); blur puts back 1.
        onChange={(e) => onChange({ at_warning: e.target.value === '' ? '' : Math.max(1, parseInt(e.target.value, 10) || 1) })}
        onBlur={() => { if (step.at_warning === '' || step.at_warning == null) onChange({ at_warning: 1 }); }}
      />
      <FormControl size="small">
        <InputLabel>Action</InputLabel>
        <Select label="Action" value={action} onChange={(e) => onChange({ action: e.target.value })}>
          {Object.entries(ACTION_LABEL).map(([k, v]) => <MenuItem key={k} value={k}>{v}</MenuItem>)}
        </Select>
      </FormControl>
      {dur ? (
        <FormControl size="small">
          <InputLabel>For</InputLabel>
          <Select label="For" value={Number(dur.value)} onChange={(e) => onChange({ [dur.key]: Number(e.target.value) })}>
            {dur.list.map((v) => <MenuItem key={v} value={v}>{formatDuration(v * dur.unit)}</MenuItem>)}
          </Select>
        </FormControl>
      ) : (
        <TextField size="small" label="For" value={action === 'ban' ? 'Permanent' : 'Can rejoin'} disabled />
      )}
      <IconButton
        aria-label="Remove step" size="small" onClick={onDelete}
        sx={{ color: 'text.secondary', '&:hover': { color: 'error.main' } }}
      >
        <DeleteOutline fontSize="small" />
      </IconButton>
    </Box>
  );
}

// One "Counting" choice for the whole ladder: 'all', a number of hours, or
// 'mixed' when older steps were saved with different windows.
export function sharedWindow(steps = []) {
  const set = new Set(steps.map((s) => (s.time_window_hours ? Number(s.time_window_hours) : 'all')));
  if (set.size === 0) return 'all';
  return set.size === 1 ? [...set][0] : 'mixed';
}

export default function WarningEscalationCard({ mod = {}, we = {}, updateSetting }) {
  const view = ladderView(mod, we);
  const steps = view.steps;
  const win = sharedWindow(steps);
  const winHours = win === 'all' || win === 'mixed' ? null : win;

  // Every edit writes the ladder and switches the older configs off, so the
  // bots never run two policies on one warning.
  const save = (next) => {
    updateSetting('moderation.escalation_steps', next);
    if (!mod.escalation_enabled) updateSetting('moderation.escalation_enabled', true);
    if (we.enabled) updateSetting('warning_escalation.enabled', false);
  };
  const toggle = (on) => {
    if (on) {
      save(steps.length ? steps : DEFAULT_STEPS);
    } else {
      updateSetting('moderation.escalation_enabled', false);
      updateSetting('warning_escalation.enabled', false);
      updateSetting('moderation.warning_action', 'none');
    }
  };
  const sorted = steps.map((s, i) => ({ s, i })).sort((a, b) => (a.s.at_warning || 0) - (b.s.at_warning || 0));

  return (
    <CollapsibleCard
      id="tg.moderation.warning_escalation"
      title="Warning escalation"
      status={view.on}
      help={(
        <Typography variant="body2" color="text.secondary">
          Every warning adds up, from /warn and from AutoMod rules with "Warn user" on. When a member
          reaches a step, the bot takes that action. Only the highest step reached runs, once per warning.
          "Counting" decides which warnings add up: all active ones, or only recent ones. Admins are never warned.
        </Typography>
      )}
    >
      <FormControlLabel
        sx={{ mb: view.on ? 1.5 : 0 }}
        control={<Switch checked={view.on} onChange={(e) => toggle(e.target.checked)} />}
        label={view.on ? 'Escalate automatically' : 'Off · warnings are recorded, no automatic action'}
      />
      {view.on && (
        <>
          {steps.length > 0 && (
            <FormControl size="small" sx={{ mb: 1.5, minWidth: 220 }}>
              <InputLabel>Counting</InputLabel>
              <Select
                label="Counting" value={win}
                onChange={(e) => {
                  const h = e.target.value === 'all' ? null : Number(e.target.value);
                  save(steps.map((x) => ({ ...x, time_window_hours: h })));
                }}
              >
                <MenuItem value="all">All active warnings</MenuItem>
                {withValue(WINDOWS, winHours).map((h) => (
                  <MenuItem key={h} value={h}>Last {formatDuration(h * 3600)}</MenuItem>
                ))}
                {win === 'mixed' && <MenuItem value="mixed" disabled>Different per step</MenuItem>}
              </Select>
            </FormControl>
          )}
          <Box sx={{ display: 'grid', gap: 1.25 }}>
            {sorted.map(({ s, i }) => (
              <StepRow
                key={i}
                step={s}
                onChange={(patch) => save(steps.map((x, j) => (j === i ? { ...x, ...patch } : x)))}
                onDelete={() => save(steps.filter((_, j) => j !== i))}
              />
            ))}
          </Box>
          {steps.length === 0 && (
            <Typography variant="body2" color="text.secondary">No steps. Warnings are recorded but nothing happens.</Typography>
          )}
          <Button
            size="small" startIcon={<Add />} sx={{ mt: 1.25 }}
            onClick={() => {
              const last = Math.max(0, ...steps.map((s) => s.at_warning || 0));
              save([...steps, { at_warning: last + 1, action: 'mute', duration_minutes: 60, time_window_hours: winHours }]);
            }}
          >
            Add step
          </Button>
          {view.legacy && (
            <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1 }}>
              Showing your earlier warning setting as a step. Any change saves it in this format.
            </Typography>
          )}
        </>
      )}
    </CollapsibleCard>
  );
}
