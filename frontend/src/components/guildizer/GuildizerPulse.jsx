import React, { useEffect, useState } from 'react';
import { Box, Tooltip } from '@mui/material';
import guildizerApi from '../../services/guildizerApi';

// Live bits only where they matter: is the bot up, how many members, what did
// moderation just do. Polled once a minute while the tab is visible; nothing else
// on the dashboard updates by itself.
const POLL_MS = 60000;

export function useGuildPulse(guildId, enabled) {
  const [pulse, setPulse] = useState(null);
  useEffect(() => {
    if (!enabled) return undefined;
    let alive = true;
    let off = false;   // kill switch (404) or no access: stop asking
    const load = async () => {
      if (off || document.visibilityState === 'hidden') return;
      try {
        const { data } = await guildizerApi.get(`/api/guilds/${guildId}/pulse`);
        if (alive) setPulse(data);
      } catch (e) {
        const s = e?.response?.status;
        if (s === 404 || s === 403 || s === 401) { off = true; if (alive) setPulse(null); }
      }
    };
    load();
    const t = setInterval(load, POLL_MS);
    const onVisible = () => { if (document.visibilityState === 'visible') load(); };
    document.addEventListener('visibilitychange', onVisible);
    return () => { alive = false; clearInterval(t); document.removeEventListener('visibilitychange', onVisible); };
  }, [guildId, enabled]);
  return pulse;
}

const VERBS = {
  deleted: 'Deleted a message from', warned: 'Warned', timeout: 'Timed out', kick: 'Kicked',
  ban: 'Banned', unban: 'Unbanned', restricted: 'Restricted', unban_failed: 'Could not unban',
};

export function describeAction(ev) {
  const who = ev.username || 'a member';
  const verb = VERBS[ev.action] || `${(ev.action || 'Action').replace(/_/g, ' ')}:`;
  const why = ev.category && ev.category !== 'moderation' ? ` (${ev.category.replace(/_/g, ' ')})` : '';
  return `${verb} ${who}${why}`;
}

// compact: on phones only the dot shows (the words stay for screen readers and in the tooltip).
export function BotStatusDot({ online, compact = false }) {
  if (online === null || online === undefined) return null;
  const color = online ? 'success.main' : 'warning.main';
  return (
    <Tooltip title={online
      ? 'Guildizer is online in this server.'
      : "Guildizer hasn't checked in for a few minutes. Your settings are kept and apply as soon as it's back."}>
      <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.5, cursor: 'default', position: 'relative' }}>
        <Box component="span" aria-hidden sx={{ width: 7, height: 7, borderRadius: '50%', bgcolor: color }} />
        {/* Compact: on phones the label is read by screen readers only. Sizes are
            strings on purpose: in sx, width: 1 means 100%, which pushed the page sideways. */}
        <Box component="span" sx={compact ? {
          position: { xs: 'absolute', sm: 'static' }, width: { xs: '1px', sm: 'auto' }, height: { xs: '1px', sm: 'auto' },
          overflow: 'hidden', whiteSpace: 'nowrap', clip: { xs: 'rect(0 0 0 0)', sm: 'auto' },
        } : undefined}>
          {online ? 'Bot online' : 'Bot offline'}
        </Box>
      </Box>
    </Tooltip>
  );
}
