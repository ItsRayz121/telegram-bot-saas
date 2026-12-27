import React from 'react';
import { Alert, Box, Typography } from '@mui/material';
import { EmojiEvents } from '@mui/icons-material';
import HelpTip from './HelpTip';
import { PersonPic } from './tgPhotos';

const cell = { px: { xs: 0.75, sm: 1.25 }, py: 0.75, minWidth: 0 };
const num = { ...cell, textAlign: 'right', fontVariantNumeric: 'tabular-nums' };
const COLS = { xs: '32px minmax(0, 1fr) 78px 62px', sm: '48px minmax(0, 1fr) 100px 110px 190px' };
const day = (ts) => (ts ? new Date(ts).toLocaleDateString([], { month: 'short', day: 'numeric' }) : '—');

/** The picked winners, each with their picture. people: [{ id, name, avatar? }] */
export function WinnersAlert({ people }) {
  return (
    <Alert severity="success" icon={<EmojiEvents fontSize="inherit" />} sx={{ mb: 2, '& .MuiAlert-message': { minWidth: 0 } }}>
      <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', columnGap: 1.5, rowGap: 0.75 }}>
        <span>Winners:</span>
        {people.map((p, i) => (
          <Box key={`${p.id}-${i}`} sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.75, minWidth: 0, maxWidth: '100%' }}>
            <PersonPic id={p.id} name={p.name} src={p.avatar} />
            <Box component="span" sx={{ minWidth: 0, overflowWrap: 'anywhere' }}>{p.name}</Box>
          </Box>
        ))}
      </Box>
    </Alert>
  );
}

/**
 * Participants of one campaign, ranked. Fits a phone without sideways scrolling
 * (the date moves under the name there). `action` sits on the same line as the count.
 * rows: [{ id, name, rank, verified, xp, at, avatar? (Discord picture address) }]
 */
export default function LeaderboardTable({ rows, total, rewardXp, action = null }) {
  return (
    <>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mb: 1, minHeight: 32 }}>
        <Typography variant="body2" fontWeight={600} noWrap>{total} participant{total === 1 ? '' : 's'}</Typography>
        <HelpTip title="How the ranking works">
          Ranked by approved submissions{rewardXp ? `. Each one is worth ${rewardXp} XP` : ''}.
        </HelpTip>
        <Box sx={{ ml: 'auto', flexShrink: 0 }}>{action}</Box>
      </Box>
      <Box role="table" aria-label="Campaign leaderboard" sx={{ border: 1, borderColor: 'divider', borderRadius: 1.5, overflow: 'hidden' }}>
        <Box role="row" sx={{ display: 'grid', gridTemplateColumns: COLS, bgcolor: 'action.hover', '& > *': { fontSize: '0.75rem', fontWeight: 600, color: 'text.secondary' } }}>
          <Box role="columnheader" sx={cell}>#</Box>
          <Box role="columnheader" sx={cell}>Participant</Box>
          <Box role="columnheader" sx={num}>Approved</Box>
          <Box role="columnheader" sx={num}>XP</Box>
          <Box role="columnheader" sx={{ ...cell, display: { xs: 'none', sm: 'block' } }}>First completed</Box>
        </Box>
        {rows.map((r) => (
          <Box role="row" key={r.id} sx={{ display: 'grid', gridTemplateColumns: COLS, alignItems: 'center', borderTop: 1, borderColor: 'divider', fontSize: '0.85rem' }}>
            <Box role="cell" sx={{ ...cell, fontWeight: r.rank <= 3 ? 600 : 400, color: r.rank <= 3 ? 'warning.main' : 'text.secondary' }}>{r.rank}</Box>
            <Box role="cell" sx={{ ...cell, display: 'flex', alignItems: 'center', gap: 1 }}>
              <PersonPic id={r.id} name={r.name} src={r.avatar} size={28} />
              <Box sx={{ minWidth: 0 }}>
                <Typography variant="body2" fontWeight={600} noWrap title={r.name}>{r.name}</Typography>
                <Typography variant="caption" color="text.secondary" noWrap sx={{ display: 'block', lineHeight: 1.3 }}>
                  {r.id}<Box component="span" sx={{ display: { sm: 'none' } }}> · {day(r.at)}</Box>
                </Typography>
              </Box>
            </Box>
            <Box role="cell" sx={num}>{r.verified}</Box>
            <Box role="cell" sx={{ ...num, color: r.xp ? 'success.main' : 'text.secondary', fontWeight: 600 }}>{r.xp ? `+${r.xp}` : '—'}</Box>
            <Box role="cell" sx={{ ...cell, display: { xs: 'none', sm: 'block' }, color: 'text.secondary' }}>{r.at ? new Date(r.at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : '—'}</Box>
          </Box>
        ))}
      </Box>
    </>
  );
}
