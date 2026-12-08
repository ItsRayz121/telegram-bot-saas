import React from 'react';
import { Box, Typography } from '@mui/material';

/**
 * Compact empty state: an icon, one line of text and one action, on a single
 * row (it wraps under the text on a narrow phone). Use it instead of a big
 * illustration or a paragraph when a list has nothing in it yet.
 *
 * Props: icon (element), text (string|node), action (element, e.g. a Button), sx
 */
export default function EmptyState({ icon = null, text, action = null, sx }) {
  return (
    <Box
      sx={{
        display: 'flex', alignItems: 'center', gap: 1.5, flexWrap: 'wrap',
        border: '1px dashed', borderColor: 'divider', borderRadius: 2, px: 2, py: 1.5,
        ...sx,
      }}
    >
      {icon && (
        <Box aria-hidden sx={{ display: 'flex', color: 'text.secondary', '& svg': { fontSize: 22 } }}>{icon}</Box>
      )}
      <Typography variant="body2" color="text.secondary" sx={{ flex: '1 1 160px', minWidth: 0 }}>
        {text}
      </Typography>
      {action && <Box sx={{ flexShrink: 0 }}>{action}</Box>}
    </Box>
  );
}
