import React, { useState } from 'react';
import { Box, Button, CircularProgress, Typography } from '@mui/material';
import IssueTip from '../../components/IssueTip';
import useBotAccess from './useBotAccess';

const andList = (items) => (items.length <= 1 ? items.join('')
  : `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`);

// "Moderator" / "Moderator and BD" / "Moderator, BD, Creator and 3 more"
export function rolesList({ count, names }) {
  const extra = count - names.length;
  return andList(extra > 0 ? [...names, `${extra} more`] : names);
}

// "Guildizer’s role is below one of your roles" / "… below 6 of your roles"
export function rolesTitle({ count }) {
  return `Guildizer’s role is below ${count === 1 ? 'one' : count} of your roles`;
}

// Members › Roles: one short line per setup problem that makes moderation silently fail,
// with the details and the fix behind an amber "!" (IssueTip). "Noted" hides a line
// until the condition changes (the owner may keep the role order on purpose).
// Shows nothing when all is well or when Discord can't be reached.
// `show`: 'permissions' (top of the page), 'roles' (inside Level → role milestones), or both.
export default function BotAccessBanner({ guildId, enabled = true, show = 'all' }) {
  const { access, loading, refresh } = useBotAccess(guildId, enabled);
  // Re-render after "Noted" so a now-empty banner collapses.
  const [, bump] = useState(0);
  if (!access) return null;

  const above = access.roles_above || { count: 0, names: [] };
  const missing = access.missing_guild || [];
  if (above.count === 0 && missing.length === 0) return null;

  const recheck = (
    <Button size="small" onClick={refresh} disabled={loading}
      startIcon={loading ? <CircularProgress size={14} color="inherit" /> : null}>
      Check again
    </Button>
  );
  const permSig = missing.map((m) => m.name).sort().join(',');
  const roleSig = `${above.count}:${[...(above.names || [])].sort().join(',')}`;
  const permId = `gz:missingperms:${guildId}`;
  const roleId = `gz:roleorder:${guildId}`;
  const isNoted = (id, sig) => { try { return localStorage.getItem(id) === sig; } catch { return false; } };
  const showPerm = show !== 'roles' && missing.length > 0 && !isNoted(permId, permSig);
  const showRole = show !== 'permissions' && above.count > 0 && !isNoted(roleId, roleSig);
  if (!showPerm && !showRole) return null;

  // A compact warning chip: short label, details and fix behind the "!".
  const Row = ({ children, tip }) => (
    <Box sx={{
      display: 'inline-flex', alignItems: 'center', gap: 0.25, pl: 1.25, pr: 0.25, minHeight: 30, maxWidth: '100%',
      borderRadius: 999, border: 1, borderColor: 'warning.dark', bgcolor: (t) => `${t.palette.warning.main}14`,
    }}>
      <Typography variant="caption" noWrap sx={{ minWidth: 0, color: 'warning.light', fontWeight: 500 }}>{children}</Typography>
      {tip}
    </Box>
  );

  return (
    <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.75, mb: 1.5 }}>
      {showPerm && (
        <Row tip={(
          <IssueTip
            id={permId} signature={permSig} action={recheck} onNoted={() => bump((n) => n + 1)}
            title={`Guildizer is missing ${missing.length === 1 ? 'a permission' : `${missing.length} permissions`}`}
            fix={<Typography variant="body2" color="text.secondary">In Discord: <b>Server Settings → Roles → Guildizer</b>, switch these on, then press Check again.</Typography>}
          >
            {missing.map((m) => (
              <Typography key={m.name} variant="body2" color="text.secondary"><b>{m.name}</b>: needed for {m.used_for}.</Typography>
            ))}
          </IssueTip>
        )}>
          Missing {missing.length === 1 ? 'a permission' : `${missing.length} permissions`}
        </Row>
      )}
      {showRole && (
        <Row tip={(
          <IssueTip
            id={roleId} signature={roleSig} action={recheck} onNoted={() => bump((n) => n + 1)} title={rolesTitle(above)}
            fix={(
              <Typography variant="body2" component="ol" color="text.secondary" sx={{ pl: 2.5, my: 0 }}>
                <li>In Discord, open <b>Server Settings → Roles</b>.</li>
                <li>Drag <b>Guildizer</b> above the roles it should moderate (keep your own admin role above it).</li>
                <li>Come back and press <b>Check again</b>.</li>
              </Typography>
            )}
          >
            {`It can’t moderate or reward members with ${rolesList(above)}. Discord only lets a bot act on members whose highest role is below its own. If that is on purpose, tap Noted.`}
          </IssueTip>
        )}>
          {`Role order · below ${above.count} of your roles`}
        </Row>
      )}
    </Box>
  );
}
