import React from 'react';
import { Link as RouterLink } from 'react-router-dom';
import { Box, Paper, Typography } from '@mui/material';
import { alpha } from '@mui/material/styles';
import { EmojiEvents } from '@mui/icons-material';
import { RemovedBadge } from './shared';
import { TgAvatar } from '../tgPhotos';

export const MEDAL = ['#f5c542', '#b8c2cc', '#cd7f32'];
// Columns left to right: second, first, third. First sits in the middle on the tallest step.
const ORDER = [1, 0, 2];
const STEP = [56, 40, 28];

/**
 * Top-three podium card, shared by the Telegram and Discord leaderboards.
 *
 * entries: up to three items, already ranked, each
 *   { key, name, xp, detail?, profile?, removed?, action?, avatar? (address), photo? (tgPhotos key) }
 */
export default function Podium({ entries, label = 'Top contributors' }) {
  if (!entries?.length) return null;
  return (
    <Paper variant="outlined" sx={{ mb: 2, px: { xs: 1, sm: 2 }, pt: 2, overflow: 'hidden' }}>
      <Box
        component="ol" aria-label={label}
        sx={{
          listStyle: 'none', p: 0, m: 0, display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))',
          alignItems: 'end', gap: { xs: 0.75, sm: 1.5 },
        }}
      >
        {ORDER.map((i) => {
          const e = entries[i];
          if (!e) return <Box component="li" key={`empty-${i}`} aria-hidden />;
          const rank = i + 1;
          const size = rank === 1 ? 56 : 44;
          const xp = Number(e.xp || 0).toLocaleString();
          return (
            <Box
              component="li" key={e.key} aria-label={`Rank ${rank}: ${e.name}, ${xp} XP`}
              sx={{ display: 'flex', flexDirection: 'column', alignItems: 'center', minWidth: 0, textAlign: 'center' }}
            >
              {rank === 1 && <EmojiEvents sx={{ color: MEDAL[0], fontSize: 26, mb: 0.25 }} />}
              <Box
                component={e.profile ? RouterLink : 'div'} to={e.profile || undefined}
                sx={{
                  color: 'inherit', textDecoration: 'none', display: 'flex', flexDirection: 'column', alignItems: 'center',
                  minWidth: 0, maxWidth: '100%', borderRadius: 1,
                  '&:hover .podium-name': e.profile ? { textDecoration: 'underline' } : undefined,
                  '&:focus-visible': { outline: '2px solid', outlineColor: 'primary.main', outlineOffset: 2 },
                }}
              >
                <TgAvatar photo={e.photo} {...(e.avatar ? { src: e.avatar } : null)} sx={{
                  width: size, height: size, fontSize: size * 0.42, bgcolor: 'primary.dark', color: 'primary.contrastText',
                  border: '3px solid', borderColor: MEDAL[i],
                }}
                >
                  {(String(e.name).replace(/^@/, '')[0] || '?').toUpperCase()}
                </TgAvatar>
                <Typography className="podium-name" variant="body2" fontWeight={600} noWrap sx={{ mt: 0.75, maxWidth: '100%' }}>
                  {e.name}
                </Typography>
              </Box>
              {e.removed && <RemovedBadge removed={e.removed} />}
              <Typography fontWeight={700} color="primary.main" sx={{ whiteSpace: 'nowrap', fontSize: rank === 1 ? '1.05rem' : '0.95rem' }}>
                {xp}
                <Typography component="span" variant="caption" color="text.secondary"> XP</Typography>
              </Typography>
              {e.detail && (
                <Typography variant="caption" color="text.secondary"
                  sx={{ display: { xs: 'none', sm: 'block' }, lineHeight: 1.3, minHeight: '2.6em', px: 0.5 }}
                >
                  {e.detail}
                </Typography>
              )}
              {e.action && <Box sx={{ mt: 0.25 }}>{e.action}</Box>}
              <Box sx={{
                mt: 0.75, width: '100%', height: STEP[i], borderRadius: '8px 8px 0 0',
                bgcolor: (t) => alpha(MEDAL[i], t.palette.mode === 'dark' ? 0.22 : 0.3),
                borderTop: '3px solid', borderColor: MEDAL[i],
                display: 'grid', placeItems: 'center', fontWeight: 700, color: 'text.primary',
              }}
              >
                {rank}
              </Box>
            </Box>
          );
        })}
      </Box>
    </Paper>
  );
}
