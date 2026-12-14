import React, { useCallback, useEffect, useState } from 'react';
import { Box, Typography, Stack, Chip, Button, CircularProgress } from '@mui/material';
import ExpandMoreRounded from '@mui/icons-material/ExpandMoreRounded';
import guildizerApi from '../../../services/guildizerApi';

// Read-only award trail: who received which role and where it came from (level reward,
// self-selected, application, staff grant/revoke). Roles changed directly in Discord (or by
// another bot) show as "Changed in Discord" a few seconds after the change.
// "Added VIP; Removed Unverified (changed in Discord)" -> ["Added VIP", "Removed Unverified"]
export function changeParts(detail) {
  return String(detail || '').replace(/\s*\(changed in Discord\)\s*$/i, '').split(/;\s*/).filter(Boolean);
}

// One line per award; tap it to see exactly what changed, for whom and when.
function HistoryRow({ e }) {
  const [open, setOpen] = useState(false);
  const parts = changeParts(e.detail);
  return (
    <Box sx={{ borderRadius: 1, border: '1px solid', borderColor: open ? 'primary.main' : 'divider', minWidth: 0 }}>
      <Box component="button" type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open}
        sx={{
          all: 'unset', boxSizing: 'border-box', width: '100%', display: 'flex', alignItems: 'center', gap: 1, px: 1, py: 0.5,
          cursor: 'pointer', minWidth: 0, '&:focus-visible': { outline: '2px solid', outlineColor: 'primary.main', borderRadius: 1 },
        }}>
        <Chip size="small" variant="outlined" label={e.source} sx={{ flexShrink: 0, maxWidth: '45%' }} />
        <Typography variant="body2" noWrap sx={{ flex: 1, minWidth: 0 }}>{e.username || e.user_id || '—'}</Typography>
        <Typography variant="caption" color="text.secondary" sx={{ flexShrink: 0 }}>
          {e.at ? new Date(e.at).toLocaleDateString(undefined, { month: 'short', day: 'numeric' }) : ''}
        </Typography>
        <ExpandMoreRounded sx={{ fontSize: 18, color: 'text.disabled', flexShrink: 0, transition: 'transform .15s', transform: open ? 'rotate(180deg)' : 'none' }} />
      </Box>
      {open && (
        <Box sx={{ px: 1.25, pb: 1 }}>
          {parts.length ? parts.map((p) => (
            <Typography key={p} variant="body2" sx={{ color: p.startsWith('Removed') ? 'error.light' : p.startsWith('Added') ? 'success.light' : 'text.primary', overflowWrap: 'anywhere' }}>
              {p}
            </Typography>
          )) : <Typography variant="body2" color="text.secondary">No details recorded.</Typography>}
          <Typography variant="caption" color="text.secondary" display="block" mt={0.5}>
            {e.user_id ? `Member ID ${e.user_id}` : ''}{e.at ? `${e.user_id ? ' · ' : ''}${new Date(e.at).toLocaleString()}` : ''}
          </Typography>
        </Box>
      )}
    </Box>
  );
}

export default function RoleHistory({ guildId }) {
  const [rows, setRows] = useState(null);
  const [total, setTotal] = useState(0);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  const load = useCallback((offset = 0) => {
    setBusy(true);
    return guildizerApi.get(`/api/guilds/${guildId}/roles/history`, { params: { limit: 20, offset } })
      .then(({ data }) => { setRows((r) => (offset ? [...(r || []), ...data.events] : data.events)); setTotal(data.total); setFailed(false); })
      .catch(() => setFailed(true)).finally(() => setBusy(false));
  }, [guildId]);
  useEffect(() => { load(0); }, [load]);

  return (
    <Box>
      {failed && <Typography variant="body2" color="error">Couldn&apos;t load history.</Typography>}
      {!rows && !failed && <CircularProgress size={18} />}
      {rows && rows.length === 0 && <Typography variant="body2" color="text.secondary">No role changes recorded yet.</Typography>}
      <Stack spacing={0.5}>
        {rows?.map((e) => <HistoryRow key={e.id} e={e} />)}
      </Stack>
      {rows && rows.length < total && <Button size="small" disabled={busy} onClick={() => load(rows.length)}>Load more</Button>}
    </Box>
  );
}
