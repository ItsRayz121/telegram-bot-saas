import React from 'react';
import { AccordionSummary, Box, Typography } from '@mui/material';
import { ExpandMore } from '@mui/icons-material';
import HelpTip from './HelpTip';
import StatusChip from './StatusChip';

/**
 * Header row of a collapsible card: icon, title, "?", chips, action.
 *
 * The whole row stays clickable. When it also holds a "?" or an action, the row itself is a
 * plain box and the title is the real button: a button inside a button is announced wrongly
 * by screen readers, and some of them can't reach the inner one.
 */
export default function CardSummary({ title, icon, help, helpKind = 'help', status, badge, action, expanded, onToggle }) {
  const nested = Boolean(help || action);
  const text = typeof title === 'string' ? (
    <Typography fontWeight={600} sx={{ minWidth: 0, lineHeight: 1.3, fontSize: { xs: '0.9375rem', sm: '1rem' } }}>{title}</Typography>
  ) : title;
  return (
    <AccordionSummary expandIcon={<ExpandMore />} {...(nested ? { role: undefined, tabIndex: -1, 'aria-expanded': undefined } : {})}>
      {/* Title, "?" and chips stay on one line; only the action may drop below on a narrow screen. */}
      <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', columnGap: 1, rowGap: 0.5, width: '100%', minWidth: 0, pr: 0.5 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, minWidth: 0, maxWidth: '100%', '& .MuiChip-root': { flexShrink: 0, ml: 0 } }}>
          {icon && <Box sx={{ display: 'flex', color: 'primary.main', '& svg': { fontSize: 22 } }}>{icon}</Box>}
          {nested ? (
            <Box
              component="button" type="button" aria-expanded={expanded}
              onClick={(e) => { e.stopPropagation(); onToggle(); }}
              sx={{ all: 'unset', cursor: 'pointer', minWidth: 0, '&:focus-visible': { outline: '2px solid', outlineColor: 'primary.main', outlineOffset: 2, borderRadius: 0.5 } }}
            >
              {text}
            </Box>
          ) : text}
          {help && <HelpTip kind={helpKind} title={typeof title === 'string' ? title : undefined}>{help}</HelpTip>}
          <StatusChip status={status} />
          {badge}
        </Box>
        {action && (
          <Box sx={{ ml: 'auto', display: 'flex', alignItems: 'center' }} onClick={(e) => e.stopPropagation()} onFocus={(e) => e.stopPropagation()}>
            {action}
          </Box>
        )}
      </Box>
    </AccordionSummary>
  );
}
