import React, { useState } from 'react';
import { Box, Typography, Link } from '@mui/material';
import { Link as RouterLink } from 'react-router-dom';
import { PALETTE } from '../../theme';
import { tie } from './Reveal';

// Questions: the title stays in view on the left while the rows open on the right. The square toggle
// turns 45° and fills, so the plus becomes a cross. The first answer is open; several can be open.

const SPRING = 'cubic-bezier(.25,1,.5,1)';

function Item({ q, a, open, onToggle, i }) {
  const id = `faq-a-${i}`;
  return (
    <Box sx={{ position: 'relative', py: 3, borderBottom: `1px solid ${PALETTE.border1}` }}>
      <Typography component="h3" sx={{ m: 0, font: 'inherit' }}>
      <Box
        component="button"
        type="button"
        id={`${id}-q`}
        aria-expanded={open}
        aria-controls={id}
        onClick={onToggle}
        sx={{
          width: '100%', display: 'flex', alignItems: 'center', gap: 3, p: 0, border: 0, bgcolor: 'transparent', color: 'text.primary',
          textAlign: 'left', font: 'inherit', cursor: 'pointer', userSelect: 'none', WebkitTapHighlightColor: 'transparent',
          '&:focus-visible': { outline: `2px solid ${PALETTE.blue}`, outlineOffset: 4, borderRadius: '4px' },
          '@media (hover: hover)': { '&:hover .qa-icon::after': { borderColor: open ? PALETTE.text1 : PALETTE.text3 } },
        }}
      >
        <Box component="span" sx={{ flex: 1, fontSize: { xs: 17, md: 18 }, lineHeight: 1.3, fontWeight: 600, letterSpacing: '-0.005em' }}>{q}</Box>
        <Box className="qa-icon" aria-hidden="true" sx={{
          position: 'relative', width: 34, height: 34, flex: 'none', borderRadius: '4px', display: 'grid', placeItems: 'center',
          bgcolor: open ? PALETTE.text1 : 'transparent', color: open ? '#111214' : 'text.primary',
          transform: open ? 'rotate(45deg)' : 'none',
          transition: `transform .4s ${SPRING}, background-color .4s ${SPRING}, color .4s ${SPRING}`,
          '&::after': { content: '""', position: 'absolute', inset: 0, border: `1px solid ${open ? PALETTE.text1 : PALETTE.border2}`, borderRadius: 'inherit', transition: `border-color .4s ${SPRING}` },
          '@media (prefers-reduced-motion: reduce)': { transition: 'none' },
        }}>
          <svg width="15" height="15" viewBox="0 0 15 15" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round"><path d="M7.5 1v13M1 7.5h13" /></svg>
        </Box>
      </Box>
      </Typography>
      <Box id={id} sx={{
        display: 'grid', gridTemplateRows: open ? '1fr' : '0fr', transition: `grid-template-rows .4s ${SPRING}`,
        '@media (prefers-reduced-motion: reduce)': { transition: 'none' },
      }}>
        <Box sx={{ overflow: 'hidden', visibility: open ? 'visible' : 'hidden', transition: open ? 'visibility 0s' : 'visibility 0s .4s' }}>
          <Typography sx={{ pt: 1.5, pr: { xs: 0, sm: '58px' }, fontSize: { xs: 16, md: 16.5 }, lineHeight: 1.6, color: 'text.secondary' }}>{tie(a)}</Typography>
        </Box>
      </Box>
    </Box>
  );
}

export default function Questions({ items }) {
  const [open, setOpen] = useState(() => new Set([0]));
  const toggle = (i) => setOpen((cur) => { const n = new Set(cur); if (n.has(i)) n.delete(i); else n.add(i); return n; });
  return (
    <Box component="section" id="faq" sx={{ borderTop: `1px solid ${PALETTE.border1}` }}>
      <Box sx={{
        maxWidth: 1200, mx: 'auto', px: { xs: 2.5, sm: 4 }, py: { xs: 11, md: 14, lg: '152px' }, pb: { lg: '160px' },
        display: 'flex', flexDirection: { xs: 'column', lg: 'row' }, alignItems: { xs: 'stretch', lg: 'flex-start' }, gap: { xs: 4.5, md: 5.5, lg: 8 },
      }}>
        <Box sx={{ position: { lg: 'sticky' }, top: { lg: 120 }, flex: '1 1 0', minWidth: 0, display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 3 }}>
          <Typography component="h2" sx={{ maxWidth: 560, fontSize: { xs: 44, md: 64, lg: 80 }, lineHeight: 0.95, fontWeight: 500, letterSpacing: '-0.04em', textWrap: 'balance' }}>
            Before you make it admin
          </Typography>
          <Typography sx={{ maxWidth: 420, fontSize: { xs: 16, md: 17 }, lineHeight: 1.55, color: 'text.secondary' }}>
            The questions group admins ask first. Something else? A person reads every message.
          </Typography>
          <Link component={RouterLink} to="/contact" sx={{ fontSize: 15, fontWeight: 600, color: 'text.primary', textDecorationThickness: '1px', textUnderlineOffset: '3px', '@media (hover: hover)': { '&:hover': { color: PALETTE.blueLt } } }}>
            Contact us
          </Link>
        </Box>
        <Box sx={{ position: 'relative', flex: '1 1 0', minWidth: 0, borderTop: `1px solid ${PALETTE.border2}` }}>
          {items.map(({ q, a }, i) => <Item key={q} q={q} a={a} i={i} open={open.has(i)} onToggle={() => toggle(i)} />)}
        </Box>
      </Box>
    </Box>
  );
}
