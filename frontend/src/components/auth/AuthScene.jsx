import React from 'react';
import { Box, Typography } from '@mui/material';
import { Telegram } from '@mui/icons-material';
import { PALETTE, FONT_MONO } from '../../theme';

// One short, one-shot scene for the auth pages: a scam message lands, Telegizer strikes and removes it,
// a real member is verified and welcomed, and their question gets answered. It plays once on load and
// then holds still. Pure CSS (no timers), so it costs nothing after it finishes; reduced motion shows
// the finished state straight away. Decorative — the panel is aria-hidden.

const mono = { fontFamily: FONT_MONO, letterSpacing: 0 };

const ROWS = [
  { kind: 'msg', who: 'claim_drop', text: 'Claim 5,000 $BASE free today only: t.me/+x9Kq…', at: 0.25, struck: 1.35 },
  { kind: 'note', text: 'Telegizer removed a scam link · claim_drop banned', tone: 'red', at: 1.7 },
  { kind: 'note', text: 'maria joined · passed verification', tone: 'green', at: 2.4 },
  { kind: 'bot', text: 'Welcome, Maria. Rules are pinned — ask me anything.', at: 2.9 },
  { kind: 'msg', who: 'maria', text: 'when is the snapshot?', at: 3.6 },
  { kind: 'bot', text: 'Friday, 18:00 UTC. Details are in the pinned post.', at: 4.2, tag: 'AI answer' },
];

const CAPTION = {
  login: 'Signed out or asleep, your groups keep running.',
  register: 'Your group, five minutes after you sign up.',
  recover: 'Locked out for a minute? Your bots keep moderating.',
};

function Avatar({ letter, bot }) {
  return (
    <Box sx={{
      width: 28, height: 28, borderRadius: '50%', flexShrink: 0, display: 'grid', placeItems: 'center',
      bgcolor: bot ? PALETTE.blue : PALETTE.bg4, color: bot ? '#0f1012' : PALETTE.text2, fontSize: 12, fontWeight: 600,
    }}>
      {bot ? <Telegram sx={{ fontSize: 16 }} /> : letter}
    </Box>
  );
}

function Row({ row }) {
  const enter = { animationDelay: `${row.at}s` };
  if (row.kind === 'note') {
    const color = row.tone === 'red' ? PALETTE.red : PALETTE.green;
    return (
      <Box className="as-row" style={enter} sx={{ alignSelf: 'center', px: 1.25, py: 0.5, borderRadius: '6px', bgcolor: `${color}14`, border: `1px solid ${color}33` }}>
        <Typography sx={{ ...mono, fontSize: 12, color }}>{row.text}</Typography>
      </Box>
    );
  }
  const bot = row.kind === 'bot';
  return (
    <Box className="as-row" style={enter} sx={{ display: 'flex', gap: 1, alignItems: 'flex-end', maxWidth: '88%' }}>
      <Avatar letter={bot ? null : row.who[0].toUpperCase()} bot={bot} />
      <Box
        className={row.struck ? 'as-spam' : undefined}
        style={row.struck ? { '--as-struck': `${row.struck}s` } : undefined}
        sx={{ position: 'relative', px: 1.5, py: 1, borderRadius: '10px', color: PALETTE.text1, bgcolor: bot ? PALETTE.bg3 : PALETTE.bg2, border: `1px solid ${PALETTE.border1}` }}
      >
        <Typography sx={{ fontSize: 12, fontWeight: 500, color: bot ? PALETTE.blueLt : PALETTE.text2, mb: 0.25 }}>
          {bot ? 'Telegizer' : row.who}
          {row.tag && <Box component="span" sx={{ ...mono, ml: 1, fontSize: 11, color: PALETTE.text3 }}>{row.tag}</Box>}
        </Typography>
        {/* A real line-through, so a message that wraps is struck on every line. */}
        <Typography className={row.struck ? 'as-strike' : undefined} sx={{ fontSize: 14, lineHeight: 1.45, color: PALETTE.text1, ...(row.struck ? { textDecorationLine: 'line-through', textDecorationThickness: '1.5px', textDecorationColor: 'transparent' } : {}) }}>{row.text}</Typography>
      </Box>
    </Box>
  );
}

export default function AuthScene({ variant = 'login' }) {
  return (
    <Box sx={{
      width: '100%', maxWidth: 440,
      '@keyframes asIn': { from: { opacity: 0, transform: 'translateY(8px)' }, to: { opacity: 1, transform: 'none' } },
      '@keyframes asStrike': { to: { textDecorationColor: PALETTE.red } },
      // Dim by colour, not opacity: opacity would drop the struck text below 4.5:1 contrast.
      '@keyframes asDim': { to: { color: PALETTE.text3 } },
      '& .as-spam p': { color: 'inherit' },
      '& .as-row': { animation: 'asIn 0.34s cubic-bezier(0.22,1,0.36,1) both' },
      '& .as-strike': { animation: 'asStrike 0.25s ease-out forwards', animationDelay: 'var(--as-struck)' },
      '& .as-spam': { animation: 'asDim 0.3s ease-out forwards', animationDelay: 'calc(var(--as-struck) + 0.2s)' },
      '@media (prefers-reduced-motion: reduce)': {
        '& .as-row, & .as-strike': { animation: 'none' },
        '& .as-strike': { textDecorationColor: PALETTE.red },
        '& .as-spam': { animation: 'none', color: PALETTE.text3 },
      },
    }}>
      <Box sx={{ borderRadius: '14px', border: `1px solid ${PALETTE.border2}`, bgcolor: PALETTE.bg0, overflow: 'hidden', boxShadow: '0 24px 60px rgba(0,0,0,0.35)' }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, px: 2, height: 56, borderBottom: `1px solid ${PALETTE.border1}`, bgcolor: PALETTE.bg1 }}>
          <Box sx={{ width: 32, height: 32, borderRadius: '50%', bgcolor: '#2c4a63', color: '#cfe4f7', display: 'grid', placeItems: 'center', fontSize: 13, fontWeight: 600 }}>B</Box>
          <Box sx={{ flex: 1, minWidth: 0 }}>
            <Typography sx={{ fontSize: 14, fontWeight: 500 }}>Base builders</Typography>
            <Typography sx={{ ...mono, fontSize: 12, color: PALETTE.text3 }}>12,847 members · example group</Typography>
          </Box>
        </Box>
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.25, p: 2, minHeight: 380, justifyContent: 'flex-end' }}>
          {ROWS.map((row) => <Row key={row.text} row={row} />)}
        </Box>
      </Box>
      <Typography sx={{ mt: 3, fontSize: '1.0625rem', color: PALETTE.text2, lineHeight: 1.5 }}>{CAPTION[variant] || CAPTION.login}</Typography>
    </Box>
  );
}
