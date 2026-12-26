import React from 'react';
import { Box, Typography } from '@mui/material';

/** Two-column facts as a small bordered table. rows: [[label, value], …]; falsy rows are skipped. */
export default function KeyValueTable({ rows, labelWidth = { xs: '38%', sm: 200 }, sx }) {
  return (
    <Box component="dl" sx={{ m: 0, border: 1, borderColor: 'divider', borderRadius: 1.5, overflow: 'hidden', ...sx }}>
      {rows.filter(Boolean).map(([k, v], i) => (
        <Box key={k} sx={{ display: 'flex', borderTop: i ? '1px solid' : 'none', borderColor: 'divider' }}>
          <Typography component="dt" variant="body2" color="text.secondary"
            sx={{ width: labelWidth, flexShrink: 0, px: 1.25, py: 0.75, borderRight: 1, borderColor: 'divider' }}>{k}</Typography>
          <Typography component="dd" variant="body2" sx={{ m: 0, px: 1.25, py: 0.75, minWidth: 0, flex: 1, overflowWrap: 'anywhere' }}>{v ?? '—'}</Typography>
        </Box>
      ))}
    </Box>
  );
}

/** A few short facts side by side in one bordered row. cells: [[label, value, tone?], …] */
export function FactRow({ cells, sx }) {
  const list = cells.filter(Boolean);
  return (
    <Box component="dl" sx={{ m: 0, display: 'grid', gridTemplateColumns: `repeat(${list.length}, minmax(0, 1fr))`, border: 1, borderColor: 'divider', borderRadius: 1.5, overflow: 'hidden', ...sx }}>
      {list.map(([k, v, tone], i) => (
        <Box key={k} sx={{ px: 1, py: 0.75, minWidth: 0, borderLeft: i ? '1px solid' : 'none', borderColor: 'divider' }}>
          <Typography component="dt" variant="caption" color="text.secondary" noWrap sx={{ display: 'block', lineHeight: 1.3 }}>{k}</Typography>
          <Typography component="dd" variant="body2" fontWeight={600} sx={{ m: 0, color: tone, overflowWrap: 'anywhere', lineHeight: 1.35 }}>{v ?? '—'}</Typography>
        </Box>
      ))}
    </Box>
  );
}
