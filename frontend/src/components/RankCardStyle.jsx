import React from 'react';
import { Box, Button, Typography } from '@mui/material';
import BotAvatar, { useBotIdentity } from './BotAvatar';

const PRESETS = [
  { name: 'Clean', start: '#ffffff', end: '#ffffff', accent: '#2563eb' },
  { name: 'Midnight', start: '#0b1b3d', end: '#1e3a8a', accent: '#38bdf8' },
  { name: 'Sunset', start: '#f59e0b', end: '#db2777', accent: '#ffffff' },
  { name: 'Forest', start: '#064e3b', end: '#065f46', accent: '#facc15' },
  { name: 'Graphite', start: '#111827', end: '#374151', accent: '#a78bfa' },
];

// Same rule as backend rank_card.palette(): WCAG luminance of the gradient mid-point.
function luma(hex) {
  const n = parseInt(hex.slice(1), 16);
  const ch = (c) => { c /= 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; };
  return 0.2126 * ch((n >> 16) & 255) + 0.7152 * ch((n >> 8) & 255) + 0.0722 * ch(n & 255);
}
function mid(a, b) {
  const pa = parseInt(a.slice(1), 16), pb = parseInt(b.slice(1), 16);
  const m = [16, 8, 0].map((s) => Math.round((((pa >> s) & 255) + ((pb >> s) & 255)) / 2));
  return `#${m.map((v) => v.toString(16).padStart(2, '0')).join('')}`;
}

function Swatch({ label, value, onChange }) {
  return (
    <Box component="label" sx={{ display: 'flex', flexDirection: 'column', gap: 0.5, cursor: 'pointer', minWidth: 0 }}>
      <Typography variant="caption" color="text.secondary" noWrap>{label}</Typography>
      <Box sx={{ position: 'relative', height: 36, borderRadius: 1.5, border: '1px solid', borderColor: 'divider', bgcolor: value, display: 'flex', alignItems: 'center', px: 1 }}>
        <Typography variant="caption" sx={{ fontFamily: 'monospace', color: luma(value) > 0.4 ? '#0b1b3d' : '#fff' }}>{value}</Typography>
        <input type="color" aria-label={label} value={value} onChange={(e) => onChange(e.target.value)}
          style={{ position: 'absolute', inset: 0, opacity: 0, width: '100%', height: '100%', cursor: 'pointer' }} />
      </Box>
    </Box>
  );
}

export default function RankCardStyle({ rankCard = {}, updateSetting }) {
  const bot = useBotIdentity();
  const start = rankCard.bg_color_start || '#ffffff';
  const end = rankCard.bg_color_end || start;
  const accent = rankCard.accent_color || '#2563eb';
  const dark = luma(mid(start, end)) < 0.35;
  const text = dark ? '#ffffff' : '#0b1b3d';
  const sub = dark ? '#b0bace' : '#475573';
  const track = dark ? 'rgba(255,255,255,0.18)' : '#e2e8f4';
  const set = (k, v) => updateSetting(`levels.rank_card.${k}`, v);
  const apply = (p) => { set('bg_color_start', p.start); set('bg_color_end', p.end); set('accent_color', p.accent); };

  return (
    <Box sx={{ display: 'grid', gap: 1.5, gridTemplateColumns: { xs: '1fr', md: 'minmax(0,1fr) 300px' }, alignItems: 'start' }}>
      <Box sx={{ display: 'grid', gap: 1.5 }}>
        <Box sx={{ display: 'grid', gap: 1, gridTemplateColumns: 'repeat(3, minmax(0,1fr))' }}>
          <Swatch label="Background start" value={start} onChange={(v) => set('bg_color_start', v)} />
          <Swatch label="Background end" value={end} onChange={(v) => set('bg_color_end', v)} />
          <Swatch label="Accent" value={accent} onChange={(v) => set('accent_color', v)} />
        </Box>
        <Box sx={{ display: 'flex', gap: 0.75, flexWrap: 'wrap' }}>
          {PRESETS.map((p) => {
            const active = p.start === start && p.end === end && p.accent === accent;
            return (
              <Button key={p.name} size="small" variant={active ? 'contained' : 'outlined'} onClick={() => apply(p)}
                sx={{ textTransform: 'none', gap: 0.75, py: 0.25 }}>
                <Box sx={{ width: 14, height: 14, borderRadius: '50%', border: '1px solid rgba(127,127,127,0.5)', background: `linear-gradient(135deg, ${p.start}, ${p.end})` }} />
                {p.name}
              </Button>
            );
          })}
        </Box>
      </Box>

      {/* Approximate preview; the bot renders the real image with the same colors. */}
      <Box aria-label="Rank card preview" sx={{ borderRadius: 2, p: 1.5, background: `linear-gradient(135deg, ${start}, ${end})`, border: '1px solid', borderColor: 'divider', display: 'flex', gap: 1.25, alignItems: 'center' }}>
        <BotAvatar name={bot.name || 'Telegizer'} src={bot.avatar} size={44} sx={{ border: `2px solid ${accent}` }} />
        <Box sx={{ flex: 1, minWidth: 0 }}>
          <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
            <Typography variant="body2" fontWeight={700} sx={{ color: text }} noWrap>Member</Typography>
            <Typography variant="caption" fontWeight={700} sx={{ color: accent }}>LVL 7</Typography>
          </Box>
          <Typography variant="caption" sx={{ color: sub }}>Rank #3 · 1,240 / 2,000 XP</Typography>
          <Box sx={{ mt: 0.5, height: 6, borderRadius: 3, bgcolor: track, overflow: 'hidden' }}>
            <Box sx={{ width: '62%', height: '100%', bgcolor: accent, borderRadius: 3 }} />
          </Box>
        </Box>
      </Box>
    </Box>
  );
}
