import React, { useState } from 'react';
import { Alert, Box, Button, CircularProgress, Typography } from '@mui/material';
import { LockOutlined } from '@mui/icons-material';
import guildizerApi from '../../../services/guildizerApi';

const andList = (a) => (a.length <= 1 ? a.join('') : `${a.slice(0, -1).join(', ')} and ${a[a.length - 1]}`);

const ERR = {
  discord_unavailable: "Couldn't reach Discord. Try again in a moment.",
  bot_not_in_server: 'Guildizer is not in this server any more.',
  disabled: 'Creating channels from the dashboard is switched off right now.',
  discord_error: 'Discord refused to create the channel.',
};

// "Create a private channel for me": the bot makes a staff-only text channel (hidden
// from @everyone, visible to the bot and roles with Administrator or Manage Server),
// and the API saves it as this section's channel. Clicking again reuses that channel.
export default function PrivateLogChannel({ guildId, section, onCreated }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);

  async function create() {
    setBusy(true); setErr(null);
    try {
      const { data } = await guildizerApi.post(`/api/guilds/${guildId}/log-channel/create`, { section });
      onCreated?.(data.channel, data.created, data.staff_roles_skipped || []);
    } catch (e) {
      const d = e?.response?.data || {};
      if (d.error === 'missing_permission') {
        setErr(d.missing?.length
          ? `Guildizer needs ${andList(d.missing)} to create a channel. Turn ${d.missing.length === 1 ? 'it' : 'them'} on in Server Settings → Roles → Guildizer, or pick an existing channel.`
          : "Discord didn't let Guildizer create a channel. Check its Manage Channels and Manage Roles permissions.");
      } else if (e?.response?.status === 403) {
        setErr('Only server managers can create channels here.');
      } else {
        setErr(ERR[d.error] || "Couldn't create the channel.");
      }
    } finally { setBusy(false); }
  }

  return (
    <Box sx={{ mt: 1 }}>
      <Button size="small" variant="outlined" onClick={create} disabled={busy}
        startIcon={busy ? <CircularProgress size={14} /> : <LockOutlined fontSize="small" />}>
        Create a private channel for me
      </Button>
      <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 0.5 }}>
        Only your admins and Guildizer can see it. No permissions to set up.
      </Typography>
      {err && <Alert severity="warning" sx={{ mt: 1 }}>{err}</Alert>}
    </Box>
  );
}
