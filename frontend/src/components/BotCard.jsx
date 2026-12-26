import React from 'react';
import { Box, Card, Chip, Typography } from '@mui/material';
import BotAvatar from './BotAvatar';
import { FactRow } from './KeyValueTable';

/**
 * One bot, the same card on Telegram and Discord, for our shared bots and for custom ones.
 *
 *   name, avatar, photo, brand   shown with the picture (see BotAvatar)
 *   status                { label, color } chip on the right of the name
 *   meta                  short facts under the name, joined with " · " (falsy ones are skipped)
 *   help                  node beside the name (a HelpTip)
 *   stats                 [[label, value, tone?], …] shown as one row of small boxes
 *   actions               buttons, always on one line; put icon buttons last
 *   children              warnings, if any
 */
export default function BotCard({ name, avatar, photo, brand, status, meta = [], help = null, stats, actions, children, sx }) {
  return (
    <Card variant="outlined" sx={{ p: 1.5, borderRadius: 2, height: '100%', minWidth: 0, display: 'flex', flexDirection: 'column', gap: 1.25, ...sx }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25, minWidth: 0 }}>
        <BotAvatar name={name} src={avatar} photo={photo} brand={brand} size={40} />
        <Box sx={{ flex: 1, minWidth: 0 }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.25, minWidth: 0 }}>
            <Typography fontWeight={600} noWrap title={name} sx={{ lineHeight: 1.3 }}>{name}</Typography>
            {help}
          </Box>
          <Typography variant="caption" color="text.secondary" noWrap display="block" sx={{ lineHeight: 1.4 }}>
            {meta.filter(Boolean).join(' · ')}
          </Typography>
        </Box>
        {status && <Chip size="small" color={status.color} variant={status.color === 'default' ? 'outlined' : 'filled'} label={status.label} sx={{ flexShrink: 0 }} />}
      </Box>
      {stats && <FactRow cells={stats} />}
      {children}
      {actions && (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, mt: 'auto', minWidth: 0,
          '& .MuiButton-root': { flex: '1 1 0', minWidth: 0, whiteSpace: 'nowrap', px: 1, fontSize: '0.8125rem' },
          '& .MuiIconButton-root': { flexShrink: 0 } }}>
          {actions}
        </Box>
      )}
    </Card>
  );
}
