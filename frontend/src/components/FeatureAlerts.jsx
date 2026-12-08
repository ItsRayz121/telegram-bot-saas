import React, { useState } from 'react';
import { Box, Button, Typography } from '@mui/material';
import { NotificationsActiveOutlined } from '@mui/icons-material';

/**
 * "Recent alerts" strip shown inside a feature's own settings section, so an
 * admin sees what that feature did without opening the bell or the audit log.
 *
 * Props:
 *   items   [{ id, title, detail?, ts }] newest first
 *   fmt     (ts) => string, the page's timestamp formatter
 *   onSeeAll optional () => void, opens the full log
 *   max     rows shown before "Show more" (default 3)
 */
export default function FeatureAlerts({ items = [], fmt = (t) => t, onSeeAll, max = 3 }) {
  const [more, setMore] = useState(false);
  if (!items.length) return null;
  const shown = more ? items.slice(0, 20) : items.slice(0, max);
  return (
    <Box
      aria-label="Recent alerts"
      sx={{ mt: 2, border: '1px solid', borderColor: 'divider', borderRadius: 2, px: 1.5, py: 1 }}
    >
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, mb: 0.5 }}>
        <NotificationsActiveOutlined sx={{ fontSize: 18, color: 'warning.main' }} aria-hidden />
        <Typography variant="body2" fontWeight={600}>Recent alerts</Typography>
        <Typography variant="caption" color="text.secondary">· last 30 days · {items.length}</Typography>
        {onSeeAll && (
          <Button size="small" onClick={onSeeAll} sx={{ ml: 'auto', minWidth: 0, textTransform: 'none' }}>See all</Button>
        )}
      </Box>
      {shown.map((it) => (
        <Box key={it.id} sx={{ display: 'flex', gap: 1, alignItems: 'baseline', py: 0.5, borderTop: '1px solid', borderColor: 'divider' }}>
          <Box sx={{ flex: 1, minWidth: 0 }}>
            <Typography variant="body2" noWrap title={it.title}>{it.title}</Typography>
            {it.detail && (
              <Typography variant="caption" color="text.secondary" noWrap component="div" title={it.detail}>{it.detail}</Typography>
            )}
          </Box>
          <Typography variant="caption" color="text.disabled" sx={{ whiteSpace: 'nowrap' }}>{fmt(it.ts)}</Typography>
        </Box>
      ))}
      {items.length > max && (
        <Button size="small" onClick={() => setMore((v) => !v)} sx={{ mt: 0.5, textTransform: 'none' }}>
          {more ? 'Show less' : `Show ${Math.min(items.length, 20) - max} more`}
        </Button>
      )}
    </Box>
  );
}
