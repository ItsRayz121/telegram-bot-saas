import React from 'react';
import { Chip } from '@mui/material';

/**
 * A small On / Off chip for a section header, so a collapsed card still says
 * whether the feature is running. Every chip has the same width.
 *
 * Props:
 *   status  true -> "On", false -> "Off", a number -> "<n> on" (0 -> "Off"),
 *           a string -> shown as is (e.g. "Partial"). null/undefined -> nothing.
 */
export default function StatusChip({ status, sx }) {
  if (status === null || status === undefined) return null;
  let label;
  let on;
  if (typeof status === 'number') {
    on = status > 0;
    label = on ? `${status} on` : 'Off';
  } else if (typeof status === 'string') {
    on = true;
    label = status;
  } else {
    on = !!status;
    label = on ? 'On' : 'Off';
  }
  return (
    <Chip
      size="small"
      label={label}
      color={on ? 'success' : 'default'}
      variant={on ? 'filled' : 'outlined'}
      aria-label={`Status: ${label}`}
      sx={{
        height: 22, minWidth: 48, fontSize: 11, fontWeight: 600,
        '& .MuiChip-label': { px: 1 },
        ...sx,
      }}
    />
  );
}
