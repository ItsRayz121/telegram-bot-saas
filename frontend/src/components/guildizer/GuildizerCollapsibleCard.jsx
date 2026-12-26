import React, { useEffect, useRef } from 'react';
import {
  Accordion,
  AccordionSummary,
  AccordionDetails,
  Box,
  Typography,
} from '@mui/material';
import { ExpandMore } from '@mui/icons-material';
import { useSearchParams } from 'react-router-dom';
import { useGuildizerUiPrefs } from '../../context/GuildizerUiPrefsContext';
import HelpTip from '../HelpTip';
import StatusChip from '../StatusChip';

/**
 * Guildizer settings card that collapses/expands like the existing accordions,
 * with per-user persisted open/closed state. Isolated copy of Telegizer's
 * CollapsibleCard (same API, Guildizer context).
 *
 * Props: id (required), title, badge, icon, help (text behind a "?" next to the
 * title), status (On/Off chip, see StatusChip), defaultOpen (default false), sx, children.
 */
export default function GuildizerCollapsibleCard({
  id,
  title,
  badge = null,
  icon = null,
  help = null,
  status = null,
  action = null,
  defaultOpen = false,
  sx,
  children,
}) {
  const { ready, isOpen, toggle } = useGuildizerUiPrefs();
  // Deep-link focus: ?focus=<id> auto-opens this card, scrolls to it and pulses
  // it briefly, so the AI Activity status chips (and other deep-links) can land
  // the user right on the relevant setting.
  const [params] = useSearchParams();
  const focused = params.get('focus') === id;
  const ref = useRef(null);
  useEffect(() => {
    if (focused && ref.current) {
      ref.current.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
  }, [focused]);

  const expanded = focused || (ready ? isOpen(id, defaultOpen) : false);
  // One gap between cards everywhere (12px). Per-card mt/mb are ignored so cards that
  // also sit in a spaced Grid no longer stack two gaps; the Grid's own gap is used there.
  // sx={{ mt: 0 }} is kept, for a card placed in a container that already spaces it.
  // eslint-disable-next-line no-unused-vars
  const { mt, mb: _mb, ...restSx } = sx || {};
  const flush = mt === 0 ? { mt: 0, '&.Mui-expanded': { mt: 0 } } : {};
  return (
    <Accordion
      ref={ref}
      expanded={expanded}
      onChange={() => toggle(id, defaultOpen)}
      disableGutters
      elevation={0}
      sx={{
        mt: 1.5,
        mb: 0,
        border: '1px solid',
        borderColor: focused ? 'primary.main' : 'divider',
        borderRadius: 2,
        overflow: 'hidden',
        '@supports (overflow: clip)': { overflow: 'clip' },
        // Kill the default MUI accordion divider line + sibling-merge so an
        // expanded card never overlaps or fuses with the card above/below it.
        '&:before': { display: 'none' },
        '&.Mui-expanded': { mt: 1.5 },
        '.MuiGrid-item > &, .MuiGrid-item > &.Mui-expanded': { mt: 0 },
        ...(focused ? {
          animation: 'gzPulse 1.2s ease-in-out 2',
          '@keyframes gzPulse': {
            '0%, 100%': { boxShadow: 'none' },
            '50%': { boxShadow: 'none' },
          },
        } : {}),
        ...restSx,
        ...flush,
      }}
    >
      <AccordionSummary expandIcon={<ExpandMore />}>
        <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', columnGap: 1, rowGap: 0.5, width: '100%', minWidth: 0, pr: 0.5 }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, minWidth: 0, maxWidth: '100%', '& .MuiChip-root': { flexShrink: 0, ml: 0 } }}>
            {icon && <Box sx={{ display: 'flex', color: 'primary.main', '& svg': { fontSize: 22 } }}>{icon}</Box>}
            {typeof title === 'string' ? (
              <Typography fontWeight={600} sx={{ minWidth: 0, lineHeight: 1.3, fontSize: { xs: '0.9375rem', sm: '1rem' } }}>{title}</Typography>
            ) : (
              title
            )}
            {help && <HelpTip title={typeof title === 'string' ? title : undefined}>{help}</HelpTip>}
            <StatusChip status={status} />
            {badge}
          </Box>
          {action && (
            <Box
              sx={{ ml: 'auto', display: 'flex', alignItems: 'center' }}
              onClick={(e) => e.stopPropagation()}
              onFocus={(e) => e.stopPropagation()}
            >
              {action}
            </Box>
          )}
        </Box>
      </AccordionSummary>
      <AccordionDetails>{children}</AccordionDetails>
    </Accordion>
  );
}
