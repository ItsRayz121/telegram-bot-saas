import React, { useCallback, useEffect, useState } from 'react';
import { Alert, Box, Button, CircularProgress, MenuItem, Select, Stack, Typography } from '@mui/material';
import DailyBars from '../charts/DailyBars';
import guildizerApi from '../../services/guildizerApi';
import GuildizerCollapsibleCard from './GuildizerCollapsibleCard';
import HelpTip from '../HelpTip';

function Tile({ label, value, hint }) {
  return (
    <Box sx={{ border: 1, borderColor: 'divider', borderRadius: 1, p: 1.25, minWidth: 0 }}>
      <Typography variant="caption" color="text.secondary">{label}</Typography>
      <Typography variant="h6" fontWeight={600}>{value}</Typography>
      {hint && <Typography variant="caption" color="text.secondary" display="block">{hint}</Typography>}
    </Box>
  );
}

function Bars({ series, label }) {
  return <Box sx={{ mt: 1 }}><DailyBars series={series} dateKey="date" keys={[{ key: 'count', label: (label || 'events').replace(' per day', ''), color: '#5865F2' }]} height={84} compact ariaLabel={label} /></Box>;
}

const num = (n) => Number(n || 0).toLocaleString();
const SERIES_TITLE = { audit: 'Actions over time', warnings: 'Warnings issued over time', ai: 'AI activity over time' };

// Each kind maps its payload to tiles + an optional list and chart. All numbers come
// from the server over the whole server (not just the rows on screen).
// The Members table's period switch (all / 30d / 7d / 1d) → the summary's window keys.
const PERIOD_KEY = { all: 'all', '30d': '30d', '7d': '7d', '1d': '24h' };
const PERIOD_TEXT = { all: 'all time', '30d': 'last 30 days', '7d': 'last 7 days', '1d': 'today' };

const KINDS = {
  members: {
    ranged: false,
    // Active and New follow the period picked above the table; the others are a count right now.
    tiles: (d, period = '7d') => {
      const k = PERIOD_KEY[period] || '7d';
      const when = PERIOD_TEXT[period] || 'last 7 days';
      const joined = k === 'all' ? d.total : d.new?.[k];
      return [
        ['Total members', num(d.total), 'Everyone in the server'],
        ['Active members', num(d.active?.[k]), `Sent a message · ${when}`],
        ['New members', num(joined), k === 'all' ? 'Joined · all time' : `Joined · ${when}`],
        ['Verified', num(d.verified), 'Right now'],
        ['With a warning', num(d.with_warnings), 'Right now'],
        ['With a wallet', num(d.with_wallet), 'Right now'],
      ];
    },
    lists: (d) => [['Members by level', d.level_distribution.map((b) => `Level ${b.label}: ${num(b.count)}`).join('\n')]],
  },
  audit: {
    ranged: true,
    tiles: (d) => [
      ['Events', num(d.total)],
      ['From AI layers', num(d.ai_events)],
      ['From rules and staff', num(d.rule_events)],
    ],
    lists: (d) => [
      ['By type', d.by_category.map((c) => `${c.category}: ${num(c.count)}`).join('\n') || 'None'],
      ['Most actioned', d.most_actioned_members.map((m) => `${m.username || m.user_id}: ${m.count}`).join('\n') || 'None'],
    ],
    series: (d) => d.series,
  },
  warnings: {
    ranged: true,
    tiles: (d) => [
      ['Warnings on record', num(d.total)],
      ['Members warned', num(d.members_warned)],
      ['In this range', num(d.recent)],
      ['Repeat offenders', num(d.repeat_offenders), '2 or more warnings'],
      ['From automod', num(d.from_automod), `${num(d.from_moderators)} from moderators`],
    ],
    lists: (d) => [['Most warned', d.top_warned.map((m) => `${m.username || m.user_id}: ${m.count}`).join('\n') || 'None']],
    series: (d) => d.series,
  },
  ai: {
    ranged: true,
    tiles: (d) => [
      ['AI requests', num(d.requests)],
      ['Tokens in / out', `${num(d.tokens_in)} / ${num(d.tokens_out)}`],
      ['Moderation decisions', num(d.moderation_decisions), `${num(d.moderation_removals)} removed · ${num(d.moderation_no_action)} no action`],
    ],
    lists: () => [],
    models: (d) => d.by_model.map((m) => `${m.model} · ${num(m.requests)}`).join(', ') || 'None yet',
    series: (d) => d.series,
  },
};

/** Server-side summary strip for a Guildizer analytics sub-tab. Read-only. */
export default function InsightsStrip({ guildId, kind, period }) {
  const cfg = KINDS[kind];
  const [days, setDays] = useState(30);
  const [data, setData] = useState(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    let live = true;
    setData(null);
    setError(false);
    guildizerApi.get(`/api/guilds/${guildId}/insights/${kind}`, { params: cfg.ranged ? { days } : {} })
      .then((r) => { if (live) setData(r.data); })
      .catch(() => { if (live) setError(true); });
    return () => { live = false; };
  }, [guildId, kind, days, cfg.ranged]);

  if (error) return <Alert severity="warning" sx={{ mb: 1.5 }}>Could not load the summary.</Alert>;
  if (!data) return <Box sx={{ display: 'grid', placeItems: 'center', py: 1.5 }}><CircularProgress size={20} /></Box>;
  // A payload missing a field (older backend, partial data) shows the warning instead of crashing the whole page.
  let tiles; let lists; let series;
  try {
    tiles = cfg.tiles(data, period);
    lists = cfg.lists ? cfg.lists(data) : [];
    series = cfg.series ? cfg.series(data) : null;
  } catch {
    return <Alert severity="warning" sx={{ mb: 1.5 }}>Could not load the summary.</Alert>;
  }
  return (
    // The AI tab continues with cards that bring their own gap; adding ours made one gap bigger.
    <Box sx={{ mb: kind === 'ai' ? 0 : 1.5 }}>
      <Box sx={{ display: 'grid', gap: 1, gridTemplateColumns: { xs: 'repeat(2, minmax(0, 1fr))', sm: 'repeat(auto-fit, minmax(140px, 1fr))' },
        // An odd last tile fills its row on a phone instead of leaving a hole.
        '& > :last-child:nth-of-type(odd)': { gridColumn: { xs: '1 / -1', sm: 'auto' } } }}>
        {tiles.map(([label, value, hint]) => <Tile key={label} label={label} value={value} hint={hint} />)}
      </Box>
      <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 0.5, mt: 0.75 }}>
        {lists.map(([label, text]) => (
          <Box key={label} sx={{ display: 'inline-flex', alignItems: 'center', pl: 1, pr: 0.25, borderRadius: 4, border: 1, borderColor: 'divider' }}>
            <Typography variant="caption" color="text.secondary">{label}</Typography>
            <HelpTip kind="info" title={label}>
              <Typography variant="body2" color="text.secondary" sx={{ whiteSpace: 'pre-line' }}>{text}</Typography>
            </HelpTip>
          </Box>
        ))}
        {cfg.models && (
          <Box sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.5, minWidth: 0 }}>
            <Typography variant="caption" color="text.secondary" noWrap>Model: {cfg.models(data)}</Typography>
          </Box>
        )}
        {data.note && <HelpTip kind="info" title="About these numbers">{data.note}</HelpTip>}
        <Box sx={{ flex: 1 }} />
        {cfg.ranged && (
          <Select size="small" value={days} onChange={(e) => setDays(e.target.value)} inputProps={{ 'aria-label': 'Range' }}>
            {[7, 14, 30, 90].map((d) => <MenuItem key={d} value={d}>Last {d} days</MenuItem>)}
          </Select>
        )}
      </Box>
      {series && (
        <GuildizerCollapsibleCard id={`analytics.${kind}.over_time`} title={SERIES_TITLE[kind] || 'Over time'}
          help={`Per day over the last ${days} days.`} sx={{ mt: 1.5 }}>
          <Bars series={series} label={`${kind} per day`} />
        </GuildizerCollapsibleCard>
      )}
    </Box>
  );
}

/** Digest preview: the text the real digest would post. Never sends anything. */
export function DigestPreview({ guildId }) {
  const [label, setLabel] = useState('Daily');
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);

  const load = useCallback((l) => {
    setLoading(true);
    setError(false);
    guildizerApi.get(`/api/guilds/${guildId}/insights/digest-preview`, { params: { label: l } })
      .then((r) => setData(r.data))
      .catch(() => setError(true))
      .finally(() => setLoading(false));
  }, [guildId]);

  // Nothing is built until asked: most visits don't need the preview.
  const [open, setOpen] = useState(false);
  if (!open) {
    return (
      <Box sx={{ mt: 1.5 }}>
        <Button size="small" variant="outlined" onClick={() => { setOpen(true); load(label); }}>Preview digest</Button>
      </Box>
    );
  }

  return (
    <Box sx={{ mt: 2 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', mb: 0.5 }}>
        <Typography variant="subtitle2" fontWeight={600} sx={{ flex: 1 }}>Preview</Typography>
        <Select size="small" value={label} onChange={(e) => { setLabel(e.target.value); load(e.target.value); }}
          inputProps={{ 'aria-label': 'Digest type' }}>
          {['Daily', 'Weekly', 'Monthly'].map((l) => <MenuItem key={l} value={l}>{l}</MenuItem>)}
        </Select>
        <Button size="small" onClick={() => setOpen(false)}>Hide</Button>
      </Box>
      {loading && !data && <CircularProgress size={18} />}
      {error && <Alert severity="warning">Could not build the preview.</Alert>}
      {data && (
        <Box component="pre" sx={{ m: 0, p: 1.5, bgcolor: 'action.hover', borderRadius: 1, whiteSpace: 'pre-wrap',
          wordBreak: 'break-word', fontFamily: 'inherit', fontSize: 13.5 }}>
          {data.text}
        </Box>
      )}
      <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 0.5 }}>
        Nothing is posted.{data && !data.enabled ? ' The digest is switched off.' : ''}
      </Typography>
    </Box>
  );
}
