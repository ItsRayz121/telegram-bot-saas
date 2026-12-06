import React, { useMemo, useState, useEffect } from 'react';
import {
  Box, FormControl, FormHelperText, InputLabel, MenuItem, Select, Stack, Typography,
} from '@mui/material';

/**
 * Pick a length of time instead of typing a raw number of seconds or minutes.
 *
 * Two looks:
 *   variant="select" (default)  one dropdown of common values ("Never", "30 sec",
 *                               "1 hour"…). Fits in a table cell or a form row.
 *   variant="clock"             days / hours / minutes / seconds wheels, like
 *                               setting a timer. For repeat intervals.
 *
 * The stored value keeps its unit (`unit="seconds"` or `"minutes"`), so no
 * setting changes shape. A saved value that is not in the list still shows.
 *
 * Props:
 *   value, onChange(number), label, helperText
 *   unit        'seconds' (default) | 'minutes'
 *   presets     list of values in `unit` for the dropdown (sensible default)
 *   zeroLabel   text for 0, e.g. "Never" or "Send once"; omit to hide 0
 *   min, max    in `unit`; presets outside are dropped
 *   fields      clock only: which wheels, e.g. ['d','h','m'] (default h, m, s)
 *   size, fullWidth, disabled, sx
 */

const SEC = { d: 86400, h: 3600, m: 60, s: 1 };

export function formatDuration(seconds, { short = false } = {}) {
  let n = Math.max(0, Math.round(Number(seconds) || 0));
  if (!n) return '0';
  const parts = [];
  for (const [k, size, one, many] of [
    ['d', 86400, 'day', 'days'], ['h', 3600, 'hour', 'hours'],
    ['m', 60, 'min', 'min'], ['s', 1, 'sec', 'sec'],
  ]) {
    const q = Math.floor(n / size);
    if (q) {
      parts.push(short ? `${q}${k}` : `${q} ${q === 1 ? one : many}`);
      n -= q * size;
    }
  }
  return parts.join(' ');
}

const DEFAULT_PRESETS_SECONDS = [5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 21600, 43200, 86400];
const DEFAULT_PRESETS_MINUTES = [5, 10, 15, 30, 60, 120, 180, 360, 720, 1440, 2880, 10080];

function SelectPicker({
  value, onChange, label, helperText, unit, presets, zeroLabel, min, max, size, fullWidth, disabled, sx, ariaLabel,
}) {
  const factor = unit === 'minutes' ? 60 : 1;
  const options = useMemo(() => {
    const base = (presets || (unit === 'minutes' ? DEFAULT_PRESETS_MINUTES : DEFAULT_PRESETS_SECONDS))
      .filter((v) => (min == null || v >= min) && (max == null || v <= max));
    const list = zeroLabel ? [0, ...base] : base;
    const cur = Number(value);
    // A saved value outside the list (even 0) is kept, so the field never shows blank.
    if (Number.isFinite(cur) && !list.includes(cur)) list.push(cur);
    return [...new Set(list)].sort((a, b) => a - b);
  }, [presets, unit, min, max, zeroLabel, value]);

  const text = (v) => (v === 0 ? (zeroLabel || (unit === 'minutes' ? '0 min' : '0 sec')) : formatDuration(v * factor));
  const cur = Number.isFinite(Number(value)) ? Number(value) : (zeroLabel ? 0 : options[0]);
  return (
    <FormControl size={size} fullWidth={fullWidth} disabled={disabled} sx={sx}>
      {label && <InputLabel>{label}</InputLabel>}
      <Select
        value={cur}
        label={label}
        onChange={(e) => onChange(Number(e.target.value))}
        inputProps={{ 'aria-label': ariaLabel || label }}
        MenuProps={{ PaperProps: { sx: { maxHeight: 320 } } }}
      >
        {options.map((v) => <MenuItem key={v} value={v}>{text(v)}</MenuItem>)}
      </Select>
      {helperText && <FormHelperText>{helperText}</FormHelperText>}
    </FormControl>
  );
}

const WHEEL = {
  d: { label: 'Days', max: 30 },
  h: { label: 'Hours', max: 23 },
  m: { label: 'Minutes', max: 59 },
  s: { label: 'Seconds', max: 59 },
};

function ClockPicker({ value, onChange, label, helperText, unit, zeroLabel, fields, disabled, sx }) {
  const factor = unit === 'minutes' ? 60 : 1;
  const total = Math.max(0, Math.round((Number(value) || 0) * factor));
  const keys = fields || (unit === 'minutes' ? ['d', 'h', 'm'] : ['h', 'm', 's']);

  // Split the total across the visible wheels; the largest wheel takes the rest.
  const split = useMemo(() => {
    let rest = total;
    const out = {};
    keys.forEach((k) => {
      out[k] = Math.floor(rest / SEC[k]);
      rest -= out[k] * SEC[k];
    });
    return out;
  }, [total, keys.join(',')]); // eslint-disable-line react-hooks/exhaustive-deps

  const [parts, setParts] = useState(split);
  useEffect(() => { setParts(split); }, [split]);

  const update = (k, v) => {
    const next = { ...parts, [k]: v };
    setParts(next);
    const secs = keys.reduce((acc, key) => acc + (Number(next[key]) || 0) * SEC[key], 0);
    onChange(unit === 'minutes' ? Math.round(secs / 60) : secs);
  };

  return (
    <Box sx={sx}>
      {label && <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mb: 1.5 }}>{label}</Typography>}
      <Stack direction="row" spacing={1} alignItems="center">
        {keys.map((k, i) => {
          // The largest wheel absorbs any overflow, so a big saved value still shows.
          const max = i === 0 ? Math.max(WHEEL[k].max, parts[k] || 0) : WHEEL[k].max;
          return (
            <FormControl key={k} size="small" sx={{ flex: 1, minWidth: 0 }} disabled={disabled}>
              <InputLabel>{WHEEL[k].label}</InputLabel>
              <Select
                value={parts[k] || 0}
                label={WHEEL[k].label}
                onChange={(e) => update(k, Number(e.target.value))}
                inputProps={{ 'aria-label': `${label ? `${label}: ` : ''}${WHEEL[k].label}` }}
                MenuProps={{ PaperProps: { sx: { maxHeight: 280 } } }}
              >
                {Array.from({ length: max + 1 }, (_, n) => <MenuItem key={n} value={n}>{n}</MenuItem>)}
              </Select>
            </FormControl>
          );
        })}
      </Stack>
      <FormHelperText sx={{ mx: 1.75 }}>
        {total === 0 && zeroLabel ? zeroLabel : `= ${formatDuration(total)}`}
        {helperText ? ` · ${helperText}` : ''}
      </FormHelperText>
    </Box>
  );
}

export default function DurationPicker({
  variant = 'select', unit = 'seconds', size = 'medium', fullWidth = true, ...rest
}) {
  return variant === 'clock'
    ? <ClockPicker unit={unit} {...rest} />
    : <SelectPicker unit={unit} size={size} fullWidth={fullWidth} {...rest} />;
}
