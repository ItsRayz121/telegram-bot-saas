import React from 'react';
import { Box, Select, MenuItem, Switch, Typography } from '@mui/material';

const label = (a) => a.charAt(0).toUpperCase() + a.slice(1);

/**
 * One moderation rule on one line: switch, name, action and (optionally) "warn the member".
 * Columns are fixed, so the rows of a list line up like a table, also on a phone.
 *   columns: put <RuleHead warn /> above the rows for the column names.
 */
const grid = (warn) => ({
  display: 'grid', alignItems: 'center', columnGap: 1,
  gridTemplateColumns: warn
    ? { xs: 'minmax(0, 1fr) 84px 44px', sm: 'minmax(0, 1fr) 120px 72px' }
    : { xs: 'minmax(0, 1fr) 92px', sm: 'minmax(0, 1fr) 120px' },
});

export function RuleHead({ title = 'Block', warn = false }) {
  const head = { fontWeight: 600, color: 'text.secondary' };
  return (
    <Box sx={{ ...grid(warn), pb: 0.5, borderBottom: 1, borderColor: 'divider' }}>
      <Typography variant="caption" sx={head}>{title}</Typography>
      <Typography variant="caption" sx={head}>Action</Typography>
      {warn && <Typography variant="caption" sx={{ ...head, textAlign: 'center' }}>Warn</Typography>}
    </Box>
  );
}

export default function RuleRow({ name, enabled, onEnabled, action, actions, onAction, warn, onWarn }) {
  const hasWarn = !!onWarn;
  return (
    <Box data-testid="rule-row" sx={{ ...grid(hasWarn), minHeight: 44, borderBottom: 1, borderColor: 'divider', '&:last-of-type': { borderBottom: 0 } }}>
      <Box component="label" sx={{ display: 'flex', alignItems: 'center', gap: 0.75, minWidth: 0, cursor: 'pointer' }}>
        <Switch size="small" checked={!!enabled} onChange={(e) => onEnabled(e.target.checked)} />
        <Typography variant="body2" sx={{ minWidth: 0, lineHeight: 1.25 }}>{name}</Typography>
      </Box>
      <Select size="small" disabled={!enabled} value={action} onChange={(e) => onAction(e.target.value)}
        inputProps={{ 'aria-label': `Action for ${name}` }}
        sx={{ height: 32, fontSize: 13, '& .MuiSelect-select': { pl: 1, pr: '24px !important' }, '& .MuiSelect-icon': { right: 2 } }}>
        {actions.map((a) => <MenuItem key={a} value={a}>{label(a)}</MenuItem>)}
      </Select>
      {hasWarn && (
        <Box sx={{ display: 'grid', placeItems: 'center' }}>
          <Switch size="small" disabled={!enabled} checked={!!warn} onChange={(e) => onWarn(e.target.checked)}
            inputProps={{ 'aria-label': `Warn the member: ${name}` }} />
        </Box>
      )}
    </Box>
  );
}
