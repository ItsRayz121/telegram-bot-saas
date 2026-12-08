import React from 'react';
import { Box, Typography } from '@mui/material';
import { ArrowForward } from '@mui/icons-material';

/**
 * A short "A → B → C" row of labels: how a feature works, without a paragraph.
 * nowrap: keep the chain on one line; long labels shorten with "…" (full text on hover).
 */
export function FlowSteps({ steps = [], sx, nowrap = false }) {
  if (!steps.length) return null;
  return (
    <Box component="ol" aria-label="How it works" sx={{
      listStyle: 'none', m: 0, p: 0, display: 'flex', alignItems: 'center', flexWrap: nowrap ? 'nowrap' : 'wrap', gap: 0.75, minWidth: 0, ...sx,
    }}
    >
      {steps.map((label, i) => (
        <Box component="li" key={label} sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.75, minWidth: 0, flexShrink: nowrap ? 1 : 0 }}>
          {i > 0 && <ArrowForward aria-hidden sx={{ fontSize: 16, color: 'text.disabled', flexShrink: 0 }} />}
          <Box component="span" title={label} sx={{
            px: 1.25, py: 0.5, borderRadius: 1.5, border: 1, borderColor: 'divider',
            typography: 'caption', color: 'text.secondary', whiteSpace: 'nowrap',
            ...(nowrap ? { overflow: 'hidden', textOverflow: 'ellipsis', minWidth: 0, maxWidth: 220 } : {}),
          }}
          >
            {label}
          </Box>
        </Box>
      ))}
    </Box>
  );
}

/**
 * A compact empty state that shows how the feature works as a small flow
 * (A → B → C) instead of a paragraph, plus one action.
 *
 * Props: title, steps (array of short labels), action (node)
 */
export default function FlowEmptyState({ title, steps = [], action = null }) {
  return (
    <Box sx={{
      border: '1px dashed', borderColor: 'divider', borderRadius: 2, px: 2, py: 2.5,
      display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 1.25, textAlign: 'center',
    }}
    >
      <Typography variant="subtitle2" fontWeight={600}>{title}</Typography>
      <FlowSteps steps={steps} sx={{ justifyContent: 'center' }} />
      {action}
    </Box>
  );
}
