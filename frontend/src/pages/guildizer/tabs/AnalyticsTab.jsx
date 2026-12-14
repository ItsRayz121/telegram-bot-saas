import React, { useCallback, useEffect, useState } from 'react';
import {
  Box, Grid, Card, CardContent, Typography, CircularProgress, Alert,
  ToggleButtonGroup, ToggleButton, Stack,
  Chip, IconButton,
} from '@mui/material';
import { Close } from '@mui/icons-material';
import { shortDay } from '../../../components/charts/DailyBars';
import guildizerApi from '../../../services/guildizerApi';
import DailyBars from '../../../components/charts/DailyBars';
import GuildizerCollapsibleCard from '../../../components/guildizer/GuildizerCollapsibleCard';

export default function AnalyticsTab({ guildId, server = null }) {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [data, setData] = useState(null);
  const [days, setDays] = useState(14);
  const [leftDay, setLeftDay] = useState(null);

  const load = useCallback(async (d = days) => {
    try {
      const { data: res } = await guildizerApi.get(`/api/guilds/${guildId}/analytics?days=${d}`);
      setData(res); setError(null);
    } catch { setError('Failed to load analytics.'); }
    setLoading(false);
  }, [guildId, days]);

  useEffect(() => { load(); }, [load]);

  if (loading) return <Box sx={{ display: 'grid', placeItems: 'center', py: 4 }}><CircularProgress /></Box>;
  if (!data) return <Alert severity="warning">{error || 'No data.'}</Alert>;

  const t = data.totals;
  return (
    <Grid container spacing={2}>
      <Grid item xs={12} sx={{ display: 'flex', justifyContent: 'flex-end' }}>
        <ToggleButtonGroup size="small" exclusive value={days} onChange={(_, v) => v && setDays(v)}>
          <ToggleButton value={7}>7d</ToggleButton>
          <ToggleButton value={14}>14d</ToggleButton>
          <ToggleButton value={30}>30d</ToggleButton>
        </ToggleButtonGroup>
      </Grid>

      {server && (
        <Grid item xs={12}>
          <Card variant="outlined" sx={{ borderRadius: 2 }}>
            <CardContent sx={{ py: 1.25, '&:last-child': { pb: 1.25 } }}>
              <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 1 }}>
                <ServerStat label="Members" value={server.members}
                  sub={server.online != null ? `${server.online.toLocaleString()} online` : null} />
                <ServerStat label="Channels" value={server.channels} />
                <ServerStat label="Roles" value={server.roles} />
              </Box>
            </CardContent>
          </Card>
        </Grid>
      )}

      <StatCard label="Messages" value={t.messages} />
      <StatCard label="Joins" value={t.joins} />
      <StatCard label="Leaves" value={t.leaves} />
      <StatCard label="Active today" value={t.actives_today} />

      <Grid item xs={12}>
        <BarsCard id="analytics.overview.messages" title="Messages per day" series={data.series} field="messages" label="Messages" color="#5865F2" />
      </Grid>
      <Grid item xs={12} md={6}>
        <BarsCard id="analytics.overview.joins" title="Joins per day" series={data.series} field="joins" label="Joins" color="#3BA55D" />
      </Grid>
      <Grid item xs={12} md={6}>
        <BarsCard id="analytics.overview.leaves" title="Leaves per day" series={data.series} field="leaves" label="Leaves" color="#ED4245"
          help="Tap a bar to see who left that day."
          onBarClick={(day) => setLeftDay((cur) => (cur === day ? null : day))}>
          <LeftOnDay guildId={guildId} day={leftDay} onClose={() => setLeftDay(null)} />
        </BarsCard>
      </Grid>
      <Grid item xs={12} md={6}>
        <BarsCard id="analytics.overview.mod" title="Moderation actions per day" series={data.series} field="mod_actions" label="Mod actions" color="#FAA61A" />
      </Grid>
      <Grid item xs={12} md={6}>
        <GuildizerCollapsibleCard id="analytics.overview.levels" title="Members by level">
          <Box sx={{ display: 'grid', gap: 1, gridTemplateColumns: 'repeat(auto-fill, minmax(84px, 1fr))' }}>
            {(data.level_distribution || []).map((b) => (
              <Box key={b.label} data-testid="level-tile"
                sx={{ border: 1, borderColor: 'divider', borderRadius: 2, p: 1, textAlign: 'center', opacity: b.members ? 1 : 0.55 }}>
                <Typography variant="h6" fontWeight={700} lineHeight={1.2}>{(b.members || 0).toLocaleString()}</Typography>
                <Typography variant="caption" color="text.secondary">Lvl {b.label}</Typography>
              </Box>
            ))}
          </Box>
        </GuildizerCollapsibleCard>
      </Grid>
    </Grid>
  );
}

// Who left on one day (tap a "Leaves per day" bar). Only members the bot tracked are
// listed, so the list can be shorter than the bar.
function LeftOnDay({ guildId, day, onClose }) {
  const [rows, setRows] = useState(null);
  useEffect(() => {
    if (!day) return undefined;
    let live = true; // a late answer for an earlier bar must not fill this day's list
    setRows(null);
    guildizerApi.get(`/api/guilds/${guildId}/analytics/left?date=${day}`)
      .then(({ data }) => { if (live) setRows(data.members || []); })
      .catch(() => { if (live) setRows(false); });
    return () => { live = false; };
  }, [guildId, day]);
  const STATUS = { left: ['Left', 'default'], kicked: ['Kicked', 'warning'], banned: ['Banned', 'error'] };
  return (
    // Inline under the chart (no pop-up): who left, at what time, and how.
    !day ? null : (
      <Box data-testid="left-on-day" sx={{ mt: 1.5, pt: 1, borderTop: 1, borderColor: 'divider' }}>
        <Box sx={{ display: 'flex', alignItems: 'center' }}>
          <Typography variant="subtitle2" sx={{ flex: 1 }}>Left on {shortDay(day)}</Typography>
          <IconButton size="small" aria-label="Close" onClick={onClose}><Close fontSize="small" /></IconButton>
        </Box>
        {rows === null && <Box sx={{ display: 'grid', placeItems: 'center', py: 1.5 }}><CircularProgress size={20} /></Box>}
        {rows === false && <Alert severity="warning" sx={{ py: 0 }}>Could not load the list.</Alert>}
        {rows && rows.length === 0 && (
          <Typography variant="body2" color="text.secondary">No tracked members left that day (people who never chatted aren&apos;t tracked).</Typography>
        )}
        {rows && rows.map((m) => {
          const [label, color] = STATUS[m.status] || STATUS.left;
          return (
            <Box key={m.user_id} sx={{ display: 'flex', alignItems: 'center', gap: 1, py: 0.5, minWidth: 0 }}>
              <Typography variant="body2" noWrap sx={{ minWidth: 0 }}>{m.username || m.user_id}</Typography>
              <Typography variant="caption" color="text.secondary" sx={{ flexShrink: 0 }}>
                {new Date(m.at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
              </Typography>
              <Box sx={{ flex: 1 }} />
              <Chip size="small" variant="outlined" color={color} label={label} sx={{ flexShrink: 0 }} />
            </Box>
          );
        })}
      </Box>
    )
  );
}

function ServerStat({ label, value, sub = null }) {
  return (
    <Box sx={{ minWidth: 0 }}>
      <Typography variant="caption" color="text.secondary">{label}</Typography>
      <Typography variant="h6" fontWeight={700} lineHeight={1.2}>{(value ?? 0).toLocaleString()}</Typography>
      {sub && <Typography variant="caption" color="text.secondary" noWrap sx={{ display: 'block' }}>{sub}</Typography>}
    </Box>
  );
}

function StatCard({ label, value }) {
  return (
    <Grid item xs={6} md={3}>
      <Card variant="outlined"><CardContent sx={{ textAlign: 'center' }}>
        <Typography variant="h4" fontWeight={600}>{value}</Typography>
        <Typography variant="caption" color="text.secondary">{label}</Typography>
      </CardContent></Card>
    </Grid>
  );
}

function BarsCard({ id, title, series, field, color, label, help, onBarClick, children }) {
  const total = (series || []).reduce((a, d) => a + (Number(d[field]) || 0), 0);
  const avg = series && series.length ? total / series.length : 0;
  return (
    <GuildizerCollapsibleCard id={id} title={title} help={help}>
      <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mb: 1.5 }}>
        Total {total.toLocaleString()} · Avg {avg.toFixed(1)}/day
      </Typography>
      <DailyBars series={series} dateKey="day" keys={[{ key: field, label: label || title, color }]} onBarClick={onBarClick} />
      {children}
    </GuildizerCollapsibleCard>
  );
}
