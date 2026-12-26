import React from 'react';
import { Accordion, AccordionDetails } from '@mui/material';
import { useUiPrefs } from '../context/UiPrefsContext';
import CardSummary from './CardSummary';

/**
 * A settings card that collapses/expands like the existing "Extended Rules" and
 * "Language Filter" accordions. Open/closed state is remembered per user (via
 * UiPrefsContext) so a refresh keeps it the way the user left it.
 *
 * Props:
 *   id          unique, stable key for this card (required)
 *   title       string or node shown in the header
 *   badge       optional node rendered after the title (e.g. a Pro badge)
 *   icon        optional icon node shown before the title
 *   status      optional On/Off chip in the header (see StatusChip): true, false,
 *               a count of rules on, or a short string. Visible while collapsed.
 *   help        optional explanation behind a "?" next to the title. Use it
 *               instead of a paragraph of instructions inside the card.
 *   helpKind    'help' (?) or 'info' (i) icon for that explanation.
 *   defaultOpen start expanded the very first time (default: false = closed)
 *   sx          forwarded to the Accordion
 *   children    the card body (shown when expanded)
 */
export default function CollapsibleCard({
  id,
  title,
  badge = null,
  icon = null,
  help = null,
  helpKind = 'help',
  status = null,
  action = null,
  defaultOpen = false,
  sx,
  children,
}) {
  const { ready, isOpen, toggle, highlightId } = useUiPrefs();
  const expanded = ready ? isOpen(id, defaultOpen) : false;
  const highlighted = highlightId === id;
  return (
    <Accordion
      id={`card-${id}`}
      expanded={expanded}
      onChange={() => toggle(id, defaultOpen)}
      disableGutters
      elevation={0}
      sx={{
        mt: 2,
        border: '1px solid',
        borderColor: highlighted ? 'primary.main' : 'divider',
        borderRadius: 2,
        overflow: 'hidden',
        // clip, not hidden: keeps the rounded corners but lets a sticky save bar inside stick.
        '@supports (overflow: clip)': { overflow: 'clip' },
        transition: 'box-shadow .3s, border-color .3s',
        boxShadow: highlighted ? (theme) => `0 0 0 2px ${theme.palette.primary.main}` : 'none',
        // Kill the default MUI accordion divider line + sibling-merge so an
        // expanded card never overlaps or fuses with the card above/below it.
        '&:before': { display: 'none' },
        '&.Mui-expanded': { mt: 2 },
        ...sx,
      }}
    >
      <CardSummary
        title={title} icon={icon} help={help} helpKind={helpKind} status={status} badge={badge} action={action}
        expanded={expanded} onToggle={() => toggle(id, defaultOpen)}
      />
      <AccordionDetails>{children}</AccordionDetails>
    </Accordion>
  );
}
