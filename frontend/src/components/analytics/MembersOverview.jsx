import React, { useState } from 'react';
import { Box, Button, Chip, Popover, Typography } from '@mui/material';
import {
  EmptyNote, InsightError, MemberLink, Panel,
  StatGrid, StatTile, TrendChart, memberProfilePath, useInsight,
} from './shared';

const WINDOW_LABEL = { '1d': 'last 24h', '7d': 'last 7 days', '30d': 'last 30 days', all: 'all time' };
const BREAKDOWN_ROWS = [
  { key: '1d', label: 'Last 24 hours' },
  { key: '7d', label: 'Last 7 days' },
  { key: '30d', label: 'Last 30 days' },
  { key: 'all', label: 'All time' },
];

/**
 * Overview above the Members directory. Every number comes from the server over
 * the whole group, scoped to the same period chip the table below uses.
 */
export default function MembersOverview({
  botId, groupId, isOfficial, period, warnedOnly, onToggleWarned, refreshKey, onPickPeriod,
}) {
  const [pop, setPop] = useState(null); // { anchor, kind: 'active' | 'new' }
  const { data, loading, error, reload } = useInsight(botId, groupId, 'members', { period, _r: refreshKey });
  const profile = (userId) => memberProfilePath({ isOfficial, botId, groupId, userId });
  const win = WINDOW_LABEL[period];
  const unknownHint = 'Select a period below';
  const breakdown = pop && data ? (pop.kind === 'active' ? data.active_breakdown : data.new_breakdown) : null;

  if (error && !data) return <InsightError message={error} onRetry={reload} />;

  return (
    <Box sx={{ mb: 2 }} aria-busy={loading}>
      {error && <InsightError message={`${error} - showing the last loaded numbers.`} onRetry={reload} />}
      <StatGrid columns={{ xs: 'repeat(2, minmax(0, 1fr))', sm: 'repeat(3, minmax(0, 1fr))' }}>
        <StatTile label="Total members" value={data?.total_members} loading={loading && !data}
          hint="Per Telegram" />
        <StatTile label="Active members" value={data?.active_members} loading={loading && !data}
          hint={win ? `Sent a message · ${win}` : unknownHint}
          onClick={(e) => setPop({ anchor: e.currentTarget, kind: 'active' })} />
        <StatTile label="New members" value={data?.new_members} loading={loading && !data}
          hint={win ? `Joined · ${win}` : unknownHint}
          onClick={(e) => setPop({ anchor: e.currentTarget, kind: 'new' })} />
        <StatTile label="Left" value={data?.left_members} loading={loading && !data}
          hint={win ? `${data?.removed_members ? `+${data.removed_members} removed · ` : ''}${win}` : unknownHint} />
        <StatTile label="Banned" value={data?.banned_members} loading={loading && !data}
          tone={data?.banned_members ? 'error.main' : undefined}
          hint={win ? `By admins or AutoMod · ${win}` : unknownHint} />
        <StatTile
          label="With active warnings" value={data?.members_with_active_warnings} loading={loading && !data}
          tone={data?.members_with_active_warnings ? 'warning.main' : undefined}
          hint={data ? `${data.active_warning_records} record${data.active_warning_records === 1 ? '' : 's'} · tap to filter` : undefined}
          onClick={onToggleWarned} selected={warnedOnly}
        />
      </StatGrid>

      <Popover
        open={!!pop} anchorEl={pop?.anchor} onClose={() => setPop(null)}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'left' }}
      >
        <Box sx={{ p: 1.5, minWidth: 230 }}>
          <Typography variant="subtitle2" fontWeight={600} sx={{ mb: 0.5 }}>
            {pop?.kind === 'new' ? 'New members' : 'Active members'}
          </Typography>
          <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mb: 1 }}>
            {pop?.kind === 'new' ? 'Everyone who joined, verified or not.' : 'Anyone who sent at least one message.'}
          </Typography>
          {BREAKDOWN_ROWS.map(({ key, label }) => (
            <Button
              key={key} fullWidth size="small" color={period === key ? 'primary' : 'inherit'}
              sx={{ justifyContent: 'space-between', textTransform: 'none' }}
              onClick={() => { if (onPickPeriod) onPickPeriod(key); setPop(null); }}
            >
              <span>{label}</span>
              <strong>{breakdown ? Number(breakdown[key] ?? 0).toLocaleString() : '…'}</strong>
            </Button>
          ))}
        </Box>
      </Popover>

      <Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: { xs: '1fr', lg: '3fr 2fr' } }}>
        <Panel
          title="Member activity"
          subtitle={data ? `Members who earned XP each day, plus new joins · last ${data.series_days} days` : undefined}
          sx={{ mb: 0 }}
        >
          <TrendChart
            series={data?.series || []}
            keys={[
              { key: 'active_contributors', label: 'Members earning XP', color: '#4a9ff5' },
              { key: 'joins', label: 'New members', color: '#4cc38a' },
            ]}
            emptyText={loading ? 'Loading…' : 'No XP or joins recorded in this window.'}
          />
          {data?.series_note && (
            <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 0.5 }}>{data.series_note}</Typography>
          )}
        </Panel>

        <Panel title="Worth a closer look" subtitle="Select a person to open their profile" sx={{ mb: 0 }}>
          <Typography variant="overline" color="text.secondary">Repeated warnings</Typography>
          {!data || data.repeat_warned.length === 0 ? (
            <EmptyNote>{loading && !data ? 'Loading…' : 'Nobody holds more than one active warning.'}</EmptyNote>
          ) : (
            <Box component="ul" sx={{ listStyle: 'none', m: 0, p: 0, display: 'grid', gap: 1, mb: 1.5 }}>
              {data.repeat_warned.map((m) => (
                <Box component="li" key={m.user_id} sx={{ display: 'flex', alignItems: 'center', gap: 1, justifyContent: 'space-between' }}>
                  <MemberLink member={m} profile={profile(m.user_id)} secondary={`${m.warnings} active warnings`} />
                  <Chip size="small" color="warning" variant="outlined" label={`×${m.warnings}`} />
                </Box>
              ))}
            </Box>
          )}
          {data?.repeat_warned?.length > 0 && !warnedOnly && (
            <Button size="small" onClick={onToggleWarned} sx={{ mb: 1 }}>Filter table to members with warnings</Button>
          )}

          <Typography variant="overline" color="text.secondary" sx={{ display: 'block', mt: 0.5 }}>Leading contributors</Typography>
          {!data || data.top_contributors.length === 0 ? (
            <EmptyNote>{loading && !data ? 'Loading…' : 'No XP earned yet.'}</EmptyNote>
          ) : (
            <Box component="ul" sx={{ listStyle: 'none', m: 0, p: 0, display: 'grid', gap: 1 }}>
              {data.top_contributors.slice(0, 3).map((m) => (
                <Box component="li" key={m.user_id} sx={{ display: 'flex', alignItems: 'center', gap: 1, justifyContent: 'space-between' }}>
                  <MemberLink member={m} profile={profile(m.user_id)} secondary={`Level ${m.level}`} />
                  <Typography variant="body2" fontWeight={600} color="primary.main" sx={{ whiteSpace: 'nowrap' }}>
                    {m.xp.toLocaleString()} XP
                  </Typography>
                </Box>
              ))}
            </Box>
          )}
          {data && <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 1 }}>{data.top_contributors_basis}</Typography>}
        </Panel>
      </Box>
    </Box>
  );
}
