import React, { useEffect, useState } from 'react';
import { Box, Button, Tooltip, Typography } from '@mui/material';
import guildizerApi from '../../services/guildizerApi';
import { relativeTime } from '../../utils/teamAccess';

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

export function BotStatusDot({ online }) {
  if (online === null || online === undefined) return null;
  const color = online ? 'success.main' : 'warning.main';
  return (
    <Tooltip title={online
      ? 'Guildizer is online in this server.'
      : "Guildizer hasn't checked in for a few minutes. Your settings are kept and apply as soon as it's back."}>
      <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.5, cursor: 'default' }}>
        <Box component="span" aria-hidden sx={{ width: 7, height: 7, borderRadius: '50%', bgcolor: color }} />
        {online ? 'Bot online' : 'Bot offline'}
      </Box>
    </Tooltip>
  );
}

export function RecentModeration({ events, onSeeAll }) {
  if (!events || events.length === 0) return null;
  return (
    <Box sx={{
      mb: 2.5, px: 1.5, py: 1, border: '1px solid', borderColor: 'divider', borderRadius: 2,
      display: 'flex', gap: 1.5, alignItems: { xs: 'flex-start', sm: 'center' }, flexDirection: { xs: 'column', sm: 'row' },
    }}>
      <Box sx={{ flexGrow: 1, minWidth: 0, width: { xs: '100%', sm: 'auto' } }}>
        <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mb: 0.25 }}>Latest moderation</Typography>
        {events.map((ev) => (
          <Box key={ev.id} sx={{ display: 'flex', gap: 0.75, minWidth: 0 }}>
            <Typography variant="body2" noWrap title={ev.detail || describeAction(ev)} sx={{ minWidth: 0 }}>
              {describeAction(ev)}
            </Typography>
            <Typography variant="body2" color="text.secondary" sx={{ flexShrink: 0 }}>
              · {relativeTime(ev.created_at)}
            </Typography>
          </Box>
        ))}
      </Box>
      <Button size="small" onClick={onSeeAll} sx={{ flexShrink: 0, textTransform: 'none' }}>See audit log</Button>
    </Box>
  );
}
