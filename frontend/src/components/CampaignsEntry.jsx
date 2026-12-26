import React from 'react';
import { Link as RouterLink } from 'react-router-dom';
import { Box, Button, Card, CardContent, Typography } from '@mui/material';
import { engagementWs } from '../services/api';
import { usePolled } from '../pages/campaigns/common';
import HelpTip from './HelpTip';
import { StatGrid, StatTile } from './analytics/shared';

/** Entry point inside the group's Community tab: headline numbers + links into the campaign workspace. */
export default function CampaignsEntry({ botId, groupId, isOfficial }) {
  const base = isOfficial ? `/groups/${groupId}/campaigns` : `/bot/${botId}/group/${groupId}/campaigns`;
  const { data, loading, error } = usePolled(() => engagementWs.overview(botId, groupId, { days: 7 }), [botId, groupId], { intervalMs: 0 });
  const t = data?.totals;
  return (
    <Card variant="outlined">
      <CardContent>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mb: 1.5 }}>
          <Typography variant="h6" fontWeight={600} component="h2">Engagement campaigns</Typography>
          <HelpTip title="Engagement campaigns">
            Social tasks, content submissions, giveaways, raids and proof collection. The campaign workspace holds the overview, the campaign list, the review queue and exports. Raids are a campaign type, so they live there too.
          </HelpTip>
        </Box>
        {error && !data ? (
          <Typography variant="body2" color="error">Couldn't load the campaign summary. You can still open the workspace.</Typography>
        ) : (
          <StatGrid columns="repeat(3, minmax(0, 1fr))" gap={1}>
            <StatTile label="Active" value={t?.active_campaigns} loading={loading && !data} />
            <StatTile label="Pending" value={t?.pending_review} loading={loading && !data} tone={t?.pending_review ? 'warning.main' : undefined} />
            <StatTile label="Approved" value={t?.approved_submissions} loading={loading && !data} />
          </StatGrid>
        )}
        <Box sx={{ display: 'grid', gap: 1, gridTemplateColumns: { xs: 'repeat(2, minmax(0, 1fr))', md: 'repeat(3, minmax(0, 220px))' }, '& .MuiButton-root': { whiteSpace: 'nowrap', px: 1 } }}>
          <Button variant="contained" component={RouterLink} to={base}>Open workspace</Button>
          <Button variant="outlined" component={RouterLink} to={`${base}/new`}>New campaign</Button>
          <Button variant="outlined" component={RouterLink} to={`${base}/review`} sx={{ gridColumn: { xs: 'span 2', md: 'auto' } }}>Review queue{t?.pending_review ? ` (${t.pending_review})` : ''}</Button>
        </Box>
      </CardContent>
    </Card>
  );
}
