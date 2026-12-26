import React, { useState } from 'react';
import { Link as RouterLink } from 'react-router-dom';
import { Box, Button, Typography } from '@mui/material';
import { WarningAmber } from '@mui/icons-material';
import { InsightError, Loading, Panel, PeriodChips, StatGrid, StatTile, TrendChart } from '../../components/analytics/shared';
import { FactRow } from '../../components/KeyValueTable';
import { CampaignCard, Freshness, useWorkspace, usePolled } from './common';

const PERIODS = [{ key: '7', label: '7 days' }, { key: '30', label: '30 days' }, { key: '90', label: '90 days' }];

function AttentionRow({ a, ws, first }) {
  const to = a.campaign_id ? ws.paths.detail(a.campaign_id) : ws.paths.review;
  const label = {
    post_failed: `${ws.noun === 'server' ? 'Server' : 'Group'} post failed`, not_posted: 'Not posted yet', stale_reviews: 'Reviews waiting',
    flagged_pending: 'Possible duplicates', ending_soon: 'Ending soon',
  }[a.kind] || a.kind;
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, py: 0.75, borderTop: first ? 'none' : '1px solid', borderColor: 'divider' }}>
      <WarningAmber fontSize="small" sx={{ color: a.kind === 'post_failed' ? 'error.main' : 'warning.main', flexShrink: 0 }} />
      <Box sx={{ flex: 1, minWidth: 0 }}>
        <Typography variant="body2" noWrap title={a.title || undefined}><strong>{label}</strong>{a.title ? ` · ${a.title}` : ''}</Typography>
        <Typography variant="caption" color="text.secondary" sx={{ display: 'block', lineHeight: 1.35 }}>{a.detail}</Typography>
      </Box>
      <Button size="small" component={RouterLink} to={to} sx={{ flexShrink: 0 }}>{a.campaign_id ? 'Open' : 'Review'}</Button>
    </Box>
  );
}

export default function Overview() {
  const ws = useWorkspace();
  const [days, setDays] = useState('30');
  const { data, loading, error, at, stale, reload } = usePolled(
    () => ws.api.overview({ days }), [ws.api, days, ws.tick], { enabled: ws.ready });
  const t = data?.totals;

  if (error && !data) return <InsightError message={error} onRetry={reload} />;

  const tile = { textDecoration: 'none', color: 'inherit', display: 'block', minWidth: 0, '&:focus-visible': { outline: '2px solid', outlineColor: 'primary.main', borderRadius: 1 } };
  return (
    <Box aria-busy={loading}>
      <Freshness at={at} stale={stale} tz={ws.tz} />
      <StatGrid columns="repeat(3, minmax(0, 1fr))" gap={1}>
        <Box component={RouterLink} to={`${ws.paths.list}?status=active`} sx={tile}><StatTile label="Active" value={t?.active_campaigns} loading={loading && !data} /></Box>
        <Box component={RouterLink} to={ws.paths.review} sx={tile}><StatTile label="Pending" value={t?.pending_review} loading={loading && !data} tone={t?.pending_review ? 'warning.main' : undefined} /></Box>
        <Box component={RouterLink} to={`${ws.paths.review}?status=verified`} sx={tile}><StatTile label="Approved" value={t?.approved_submissions} loading={loading && !data} /></Box>
      </StatGrid>

      <Panel collapseId="campaigns.attention" defaultOpen title="Needs attention"
        subtitle={`Posts that failed or were never sent, campaigns ending soon, possible duplicates, and submissions waiting more than ${data?.stale_review_hours || 24} hours. That limit is only a reminder.`}>
        {!data ? <Loading /> : data.attention.length === 0 ? (
          <Typography variant="body2" color="text.secondary">All clear.</Typography>
        ) : data.attention.map((a, i) => <AttentionRow key={`${a.kind}-${a.campaign_id || i}`} a={a} ws={ws} first={i === 0} />)}
      </Panel>

      <Panel collapseId="campaigns.trend" defaultOpen title="Submissions and decisions"
        subtitle={data ? `${data.series_note || ''} ${t.approved_unique_participants} ${t.approved_unique_participants === 1 ? 'person has' : 'people have'} an approved submission.`.trim() : undefined}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', mb: 1.5 }}>
          <FactRow sx={{ flex: '1 1 200px' }} cells={[['Submitted', data?.series_totals.submitted.toLocaleString()], ['Decisions', data?.series_totals.decisions.toLocaleString()]]} />
          <PeriodChips value={days} options={PERIODS} onChange={setDays} ariaLabel="Chart period" />
        </Box>
        <TrendChart series={data?.series || []} height={180}
          keys={[{ key: 'submitted', label: 'New submissions', color: '#4a9ff5' }, { key: 'decisions', label: 'Review decisions', color: '#4cc38a' }]}
          emptyText={loading && !data ? 'Loading…' : 'Nothing in this period.'} />
      </Panel>

      <Panel collapseId="campaigns.active" defaultOpen title="Active campaigns" action={<Button size="small" component={RouterLink} to={ws.paths.list}>See all</Button>}>
        {!data ? <Loading /> : data.running.length === 0 ? (
          <Typography variant="body2" color="text.secondary">None running.</Typography>
        ) : (
          <Box sx={{ display: 'grid', gap: 1, gridTemplateColumns: { xs: 'minmax(0, 1fr)', md: 'repeat(2, minmax(0, 1fr))' } }}>
            {data.running.map((c) => <CampaignCard key={c.id} c={c} ws={ws} />)}
          </Box>
        )}
      </Panel>
    </Box>
  );
}
