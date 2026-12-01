import React from 'react';
import { Box } from '@mui/material';
import { LOGO_BLUE } from './TelegizerLogo';

/**
 * The Guildizer mark: Telegizer's sibling. Same blue, crease and motion lines,
 * with a guild shield in place of the paper plane. Source of the app icons in
 * public/icons/guildizer-*.
 */
export function GuildizerMark({ size = 20, color = LOGO_BLUE, title }) {
  return (
    <Box
      component="svg"
      viewBox="0 0 24 24"
      width={size}
      height={size}
      role={title ? 'img' : undefined}
      aria-label={title}
      aria-hidden={title ? undefined : 'true'}
      sx={{ display: 'block', flexShrink: 0 }}
    >
      <path d="M13.6 2.6 21 5.4v5.8c0 4.7-3.1 8.5-7.4 10.2-4.3-1.7-7.4-5.5-7.4-10.2V5.4l7.4-2.8Z" fill={color} />
      <path d="M13.6 3.4v17.2" stroke="#0f1012" strokeOpacity="0.45" strokeWidth="1.2" />
      <path d="M1.8 10.5h3M2.8 14h2.4" stroke={color} strokeWidth="1.8" strokeLinecap="round" />
    </Box>
  );
}
