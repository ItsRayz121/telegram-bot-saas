import React, { useCallback, useEffect, useState } from 'react';
import { Box, Typography, Stack, TextField, MenuItem, Chip, Alert, CircularProgress, FormControlLabel, Switch, IconButton, Tooltip } from '@mui/material';
import { OpenInNew } from '@mui/icons-material';
import { useSearchParams } from 'react-router-dom';
import guildizerApi from '../../../services/guildizerApi';

const ERR = {
  role_not_assignable: 'That role carries moderation or management permissions, so it cannot be a reward.',
  unknown_role: 'That role is not in this server (try refreshing).',
};

// Members → Roles → Campaign reward roles. Pick a role per campaign: every member whose
// submission is VERIFIED receives it once (granted by the bot within about 30 seconds). Plain
// roles only; the campaign itself is configured in Engagement → Campaigns, untouched.
export default function CampaignRoleRewards({ guildId, safeRoles }) {
  const [rows, setRows] = useState(null);
  const [msg, setMsg] = useState(null);
  const [includePast, setIncludePast] = useState(false);
  const [, setParams] = useSearchParams();

  const load = useCallback(() => guildizerApi.get(`/api/guilds/${guildId}/roles/campaign-rewards`)
    .then(({ data }) => setRows(data.campaigns || [])).catch(() => setMsg({ sev: 'warning', text: "Couldn't load campaigns." })), [guildId]);
  useEffect(() => { load(); }, [load]);

  async function setRole(c, roleId) {
    setMsg(null);
    try {
      await guildizerApi.put(`/api/guilds/${guildId}/roles/campaign-rewards/${c.id}`, { role_id: roleId, include_past: includePast });
      setMsg({ sev: 'success', text: roleId ? `Verified members of "${c.title}" will receive the role.` : 'Reward role removed.' });
    } catch (e) { setMsg({ sev: 'error', text: ERR[e?.response?.data?.error] || "Couldn't save." }); }
    load();
  }

  return (
    <Box>
      <FormControlLabel control={<Switch size="small" checked={includePast} onChange={(e) => setIncludePast(e.target.checked)} />}
        label="Also give it to members verified earlier" />
      {msg && <Alert severity={msg.sev} sx={{ my: 1 }} onClose={() => setMsg(null)}>{msg.text}</Alert>}
      {!rows && <CircularProgress size={18} />}
      {rows && rows.length === 0 && <Typography variant="body2" color="text.secondary">No campaigns yet.</Typography>}
      <Stack spacing={0.75} sx={{ mt: 1 }}>
        {rows?.map((c) => (
          <Box key={c.id} sx={{ p: 1, borderRadius: 2, border: '1px solid', borderColor: 'divider', display: 'grid', gap: 1 }}>
            <Stack direction="row" spacing={1} alignItems="center" sx={{ minWidth: 0 }}>
              <Typography variant="body2" sx={{ flex: 1, minWidth: 0 }} noWrap title={c.title}>{c.title}</Typography>
              <Chip size="small" variant="outlined" label={c.status} />
              <Tooltip title="Open campaign">
                <IconButton size="small" aria-label={`Open campaign ${c.title}`}
                  onClick={() => setParams({ tab: 'Engagement', sub: 'Campaigns', campaign: String(c.id) })}>
                  <OpenInNew sx={{ fontSize: 16 }} />
                </IconButton>
              </Tooltip>
            </Stack>
            <TextField select size="small" label="Reward role" value={c.role_id || ''} fullWidth
              onChange={(e) => setRole(c, e.target.value)}>
              <MenuItem value="">— none —</MenuItem>
              {safeRoles.map((r) => <MenuItem key={r.id} value={r.id}>{r.name}</MenuItem>)}
              {c.role_id && !safeRoles.some((r) => r.id === c.role_id) && <MenuItem value={c.role_id}>{c.role_id}</MenuItem>}
            </TextField>
          </Box>
        ))}
      </Stack>
    </Box>
  );
}
