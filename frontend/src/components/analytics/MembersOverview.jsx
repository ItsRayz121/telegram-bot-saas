import React from 'react';
import { Box } from '@mui/material';
import { InsightError, Panel, StatGrid, StatTile, TrendChart, useInsight } from './shared';

const WINDOW_LABEL = { '1d': 'last 24h', '7d': 'last 7 days', '30d': 'last 30 days', all: 'all time' };

/**
 * Overview above the Members directory. Every number comes from the server over
 * the whole group, scoped to the same period chip the table below uses. Each tile
 * (except Total) filters the list below to the members behind its number; Total
 * clears the filter.
 */
export default function MembersOverview({
  botId, groupId, period, filter = '', onPickFilter, refreshKey,
}) {
  const { data, loading, error, reload } = useInsight(botId, groupId, 'members', { period, _r: refreshKey });
  const win = WINDOW_LABEL[period] || 'select a period';
  const pick = (f) => () => onPickFilter && onPickFilter(f);
  const busy = loading && !data;

  if (error && !data) return <InsightError message={error} onRetry={reload} />;

  return (
    <Box sx={{ mb: 2 }} aria-busy={loading}>
      {error && <InsightError message={`${error} - showing the last loaded numbers.`} onRetry={reload} />}
      <StatGrid columns={{ xs: 'repeat(2, minmax(0, 1fr))', sm: 'repeat(3, minmax(0, 1fr))' }}>
        <StatTile label="Total members" value={data?.total_members} loading={busy}
          hint={filter ? 'Tap to show everyone' : 'Per Telegram'}
          onClick={filter ? () => onPickFilter && onPickFilter(filter) : undefined} />
        <StatTile label="Active members" value={data?.active_members} loading={busy}
          hint={`Sent a message · ${win}`} onClick={pick('active')} selected={filter === 'active'} />
        <StatTile label="New members" value={data?.new_members} loading={busy}
          hint={`Joined · ${win}`} onClick={pick('new')} selected={filter === 'new'} />
        <StatTile label="Left" value={data?.left_members} loading={busy}
          hint={`${data?.removed_members ? `+${data.removed_members} removed · ` : ''}${win}`}
          onClick={pick('left')} selected={filter === 'left'} />
        <StatTile label="Banned" value={data?.banned_members} loading={busy}
          tone={data?.banned_members ? 'error.main' : undefined}
          hint={`By admins or AutoMod · ${win}`} onClick={pick('banned')} selected={filter === 'banned'} />
        <StatTile
          label="With active warnings" value={data?.members_with_active_warnings} loading={busy}
          tone={data?.members_with_active_warnings ? 'warning.main' : undefined}
          hint={data ? `${data.active_warning_records} record${data.active_warning_records === 1 ? '' : 's'}` : undefined}
          onClick={pick('warned')} selected={filter === 'warned'}
        />
      </StatGrid>

      <Panel
        collapseId="analytics.members.activity"
        title="Member activity"
        subtitle={data ? `Members who earned XP each day, plus new joins, over the last ${data.series_days} days. ${data.series_note || ''}` : undefined}
        sx={{ mt: 2, mb: 0, '&.Mui-expanded': { mt: 2 } }}
      >
        <TrendChart
          series={data?.series || []}
          keys={[
            { key: 'active_contributors', label: 'Members earning XP', color: '#4a9ff5' },
            { key: 'joins', label: 'New members', color: '#4cc38a' },
          ]}
          emptyText={loading ? 'Loading…' : 'No XP or joins recorded in this window.'}
        />
      </Panel>
    </Box>
  );
}
