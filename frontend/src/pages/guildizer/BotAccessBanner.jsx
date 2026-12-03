import React, { useState } from 'react';
import { Alert, AlertTitle, Box, Button, CircularProgress, Collapse, Typography } from '@mui/material';
import useBotAccess from './useBotAccess';

const andList = (items) => (items.length <= 1 ? items.join('')
  : `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`);

// "… with the VIP role" / "… with the VIP and OG roles" / "… with VIP, OG, Level 50 and 2 more roles"
export function rolesTitle({ count, names }) {
  const extra = count - names.length;
  const items = extra > 0 ? [...names, `${extra} more`] : names;
  return `Guildizer can’t moderate or reward members with ${extra > 0 ? '' : 'the '}${andList(items)} role${count === 1 ? '' : 's'}`;
}

// Top of a server's dashboard: tells the owner about the two setup problems that make
// moderation silently fail, and how to fix each in Discord. Shows nothing when all is well
// or when Discord can't be reached (the rest of the page still works).
export default function BotAccessBanner({ guildId, enabled = true }) {
  const { access, loading, refresh } = useBotAccess(guildId, enabled);
  const [open, setOpen] = useState(false);
  if (!access) return null;

  const above = access.roles_above || { count: 0, names: [] };
  const missing = access.missing_guild || [];
  if (above.count === 0 && missing.length === 0) return null;

  const recheck = (
    <Button size="small" color="inherit" onClick={refresh} disabled={loading}
      startIcon={loading ? <CircularProgress size={14} color="inherit" /> : null}>
      Check again
    </Button>
  );

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1, mb: 2 }}>
      {missing.length > 0 && (
        <Alert severity="warning" action={recheck}>
          <AlertTitle>Guildizer is missing {missing.length === 1 ? 'a permission' : `${missing.length} permissions`}</AlertTitle>
          {missing.map((m) => (
            <Typography key={m.name} variant="body2"><b>{m.name}</b>: needed for {m.used_for}.</Typography>
          ))}
          <Typography variant="body2" sx={{ mt: 1 }}>
            In Discord: <b>Server Settings → Roles → Guildizer</b>, switch these on, then press Check again.
          </Typography>
        </Alert>
      )}
      {above.count > 0 && (
        <Alert severity="warning" action={missing.length > 0 ? null : recheck}>
          <AlertTitle>{rolesTitle(above)}</AlertTitle>
          <Typography variant="body2">
            Discord only lets a bot act on members whose highest role is below its own, even with Administrator.
          </Typography>
          <Button size="small" color="inherit" sx={{ mt: 0.5, px: 0 }} onClick={() => setOpen((o) => !o)}>
            {open ? 'Hide steps' : 'How to fix'}
          </Button>
          <Collapse in={open}>
            <Typography variant="body2" component="ol" sx={{ pl: 2.5, my: 0.5 }}>
              <li>In Discord, open <b>Server Settings → Roles</b>.</li>
              <li>Drag <b>Guildizer</b> above the roles it should moderate (keep your own admin role above it).</li>
              <li>Come back and press <b>Check again</b>.</li>
            </Typography>
          </Collapse>
        </Alert>
      )}
    </Box>
  );
}
