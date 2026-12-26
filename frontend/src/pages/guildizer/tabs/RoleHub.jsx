import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Box, Typography, TextField, Chip, CircularProgress, Alert, Stack, IconButton, Button, Tooltip, InputAdornment,
  Dialog, DialogTitle, DialogContent, DialogActions, ToggleButtonGroup, ToggleButton, FormControlLabel, Switch,
} from '@mui/material';
import { Refresh, Search, Add, Lock, Close } from '@mui/icons-material';
import guildizerApi from '../../../services/guildizerApi';
import { RoleMembersTable } from './RoleDirectory';
import RoleApplications from './RoleApplications';
import ApprovalQueue from './ApprovalQueue';
import RoleHistory from './RoleHistory';
import CampaignRoleRewards from './CampaignRoleRewards';
import GuildizerCollapsibleCard from '../../../components/guildizer/GuildizerCollapsibleCard';

// Members → Roles: "Option A — Compact Role Hub". One searchable list of the server's
// real roles and HOW each one is given out. It reads the same settings the Welcome
// auto-roles, Self-roles and XP & Roles tabs write — it does not keep a second copy —
// so changing a role's wiring still happens there; the hub links straight to it.
const FILTERS = [
  ['all', 'All'], ['self', 'Self-select'], ['auto', 'Auto on join'], ['level', 'Level reward'], ['unused', 'Not assigned by Guildizer'],
];
const ERR = {
  already_exists: 'A role with that name already exists.',
  name_required: 'Give the role a name.',
  bad_name: "That name can't be used.",
  missing_permission: 'Guildizer needs the Manage Roles permission.',
  role_limit: 'Discord refused (the server may be at its 250-role limit).',
  discord_error: 'Discord rejected it. Try again.',
};
const TILE_LIMIT = 8;   // the grid starts short; "Show all" opens the rest
const fmt = (n) => (n == null ? '—' : n.toLocaleString());

export function CreateRoleDialog({ guildId, open, onClose, onCreated }) {
  const [name, setName] = useState('');
  const [color, setColor] = useState('#5865F2');
  const [hoist, setHoist] = useState(false);
  const [mentionable, setMentionable] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  async function submit() {
    setBusy(true); setErr(null);
    try {
      const { data } = await guildizerApi.post(`/api/guilds/${guildId}/roles/create`, { name, color, hoist, mentionable });
      onCreated?.(data.role); setName(''); onClose();
    } catch (e) {
      const code = e?.response?.data?.error;
      if (code === 'already_exists') onCreated?.(e.response.data.role, true);
      setErr(ERR[code] || "Couldn't create the role.");
    } finally { setBusy(false); }
  }
  return (
    <Dialog open={open} onClose={() => !busy && onClose()} fullWidth maxWidth="xs">
      <DialogTitle>Create Discord role</DialogTitle>
      <DialogContent>
        <TextField autoFocus size="small" fullWidth sx={{ mt: 1 }} label="Role name" value={name} inputProps={{ maxLength: 100 }}
          onChange={(e) => setName(e.target.value)} placeholder="e.g. Active Contributor" />
        <Stack direction="row" alignItems="center" spacing={1.5} sx={{ mt: 2 }}>
          <Typography variant="body2">Colour</Typography>
          <input type="color" value={color} onChange={(e) => setColor(e.target.value)} aria-label="Role colour"
            style={{ width: 48, height: 32, border: 0, background: 'transparent', cursor: 'pointer' }} />
        </Stack>
        <Stack direction="row" spacing={2} sx={{ mt: 1 }}>
          <FormControlLabel control={<Switch size="small" checked={hoist} onChange={(e) => setHoist(e.target.checked)} />} label="Show separately in the member list" />
          <FormControlLabel control={<Switch size="small" checked={mentionable} onChange={(e) => setMentionable(e.target.checked)} />} label="Anyone can @mention" />
        </Stack>
        <Typography variant="caption" color="text.secondary" display="block" mt={1.5}>
          Created through Discord with <b>no permissions</b> — a plain badge. Move it in Server Settings → Roles
          if you want it positioned differently.
        </Typography>
        {err && <Alert severity="error" sx={{ mt: 1.5 }}>{err}</Alert>}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={busy}>Cancel</Button>
        <Button variant="contained" onClick={submit} disabled={busy || !name.trim()}>{busy ? 'Creating…' : 'Create role'}</Button>
      </DialogActions>
    </Dialog>
  );
}

function WiredChips({ usage }) {
  return (
    <Stack direction="row" spacing={0.5} sx={{ flexShrink: 0 }}>
      {usage.self_role_menus.length > 0 && <Chip size="small" variant="outlined" color="primary" label={`Self-select · ${usage.self_role_menus.length} menu${usage.self_role_menus.length > 1 ? 's' : ''}`} />}
      {usage.auto_role && <Chip size="small" variant="outlined" color="success" label="Auto on join" />}
      {usage.level_rewards.length > 0 && <Chip size="small" variant="outlined" color="info" label={`Level ${[...usage.level_rewards].sort((a, b) => a - b).join(', ')}`} />}
    </Stack>
  );
}

export default function RoleHub({ guildId, onNavigate }) {
  const [data, setData] = useState(null);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  const [q, setQ] = useState('');
  const [filter, setFilter] = useState('all');
  const [sel, setSel] = useState(null);
  const [showMembers, setShowMembers] = useState(false);
  const [creating, setCreating] = useState(false);
  const [showAll, setShowAll] = useState(false);
  const detailRef = useRef(null);
  // Tap a role to open its details under the grid; tap it again to close them.
  const pick = (r) => { setShowMembers(false); setSel((cur) => (cur?.id === r.id ? null : r)); };
  useEffect(() => {
    if (sel && detailRef.current?.scrollIntoView) detailRef.current.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }, [sel]);

  const load = useCallback((refresh = false) => {
    setBusy(true);
    return guildizerApi.get(`/api/guilds/${guildId}/roles/overview`, { params: refresh ? { refresh: 1 } : {} })
      .then(({ data: d }) => { setData(d); setErr(null); })
      .catch(() => setErr("Couldn't load roles."))
      .finally(() => setBusy(false));
  }, [guildId]);
  useEffect(() => { load(); }, [load]);

  const rows = useMemo(() => (data?.roles || []).filter((r) => {
    if (r.everyone) return false;
    const u = r.usage;
    const okF = filter === 'all' || (filter === 'self' && u.self_role_menus.length)
      || (filter === 'auto' && u.auto_role) || (filter === 'level' && u.level_rewards.length)
      || (filter === 'unused' && !u.self_role_menus.length && !u.auto_role && !u.level_rewards.length);
    return okF && (!q.trim() || r.name.toLowerCase().includes(q.trim().toLowerCase()));
  }), [data, q, filter]);

  if (err && !data) return <Alert severity="warning" action={<Button size="small" onClick={() => load()}>Retry</Button>}>{err}</Alert>;
  if (!data) return <Box sx={{ py: 3, textAlign: 'center' }}><CircularProgress size={22} /></Box>;

  return (
    <Box>
      <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap sx={{ mb: 1 }}>
        <TextField size="small" placeholder="Search roles" value={q} onChange={(e) => setQ(e.target.value)} sx={{ flex: '1 1 180px' }}
          InputProps={{ startAdornment: <InputAdornment position="start"><Search fontSize="small" /></InputAdornment> }}
          inputProps={{ 'aria-label': 'Search roles' }} />
        <Button size="small" variant="contained" startIcon={<Add />} onClick={() => setCreating(true)}>Create role</Button>
        <Tooltip describeChild title="Re-read from Discord"><span>
          <IconButton onClick={() => load(true)} disabled={busy} aria-label="Refresh roles">{busy ? <CircularProgress size={18} /> : <Refresh />}</IconButton>
        </span></Tooltip>
      </Stack>
      {/* Each filter is its own bordered pill, so a wrapped one still looks like a button. */}
      <ToggleButtonGroup exclusive size="small" value={filter} onChange={(_, v) => v && setFilter(v)} aria-label="Filter roles"
        sx={{ mb: 1.5, display: 'grid', gap: 0.75, width: 'fit-content', maxWidth: '100%',
          // Phones: the long filter runs under the first three, so both rows end at the same edge.
          gridTemplateColumns: { xs: 'repeat(4, auto)', sm: 'repeat(5, auto)' },
          '& .MuiToggleButton-root:last-of-type': { gridColumn: { xs: '1 / span 3', sm: 'auto' } },
          '& .MuiToggleButton-root': {
            textTransform: 'none', px: { xs: 1, sm: 1.25 }, py: 0.4, border: '1px solid !important', borderColor: 'divider', borderRadius: '999px !important', m: '0 !important', whiteSpace: 'nowrap', fontSize: '0.8125rem',
            '&.Mui-selected': { borderColor: 'primary.main' },
          } }}>
        {FILTERS.map(([v, l]) => <ToggleButton key={v} value={v}>{l}</ToggleButton>)}
      </ToggleButtonGroup>
      {data.status === 'unavailable' && <Alert severity="warning" sx={{ mb: 1.5 }}>Member counts unavailable — Discord wouldn&apos;t list members.</Alert>}

      {rows.length === 0 && <Typography variant="body2" color="text.secondary">No roles match.</Typography>}
      {/* Compact tiles: colour, name, member count, and how Guildizer hands it out. */}
      <Box sx={{ display: 'grid', gap: 1, gridTemplateColumns: { xs: 'repeat(2, minmax(0,1fr))', sm: 'repeat(auto-fill, minmax(168px, 1fr))' } }}>
        {(showAll || q.trim() || filter !== 'all' ? rows : rows.slice(0, TILE_LIMIT)).map((r) => {
          const u = r.usage;
          const how = [
            u.self_role_menus.length > 0 && 'Self-select',
            u.auto_role && 'Auto on join',
            u.level_rewards.length > 0 && `Level ${[...u.level_rewards].sort((x, y) => x - y).join(', ')}`,
          ].filter(Boolean).join(' · ');
          return (
            <Box key={r.id} onClick={() => pick(r)} role="button" tabIndex={0} aria-expanded={sel?.id === r.id}
              onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(r); } }}
              aria-label={`${r.name}, ${fmt(r.member_count)} members. Show details`}
              sx={{
                p: 1.25, borderRadius: 1.5, border: '1px solid', borderColor: sel?.id === r.id ? 'primary.main' : 'divider', cursor: 'pointer', minWidth: 0,
                borderLeft: '3px solid', borderLeftColor: r.color || '#99aab5',
                '&:hover, &:focus-visible': { borderColor: 'primary.main', borderLeftColor: r.color || '#99aab5', outline: 'none' },
              }}>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, minWidth: 0 }}>
                <Typography variant="body2" fontWeight={600} noWrap sx={{ flex: 1, minWidth: 0 }}>{r.name}</Typography>
                {!r.assignable && (
                  <Tooltip title={r.managed ? 'Integration role — managed by its app' : 'Carries moderation/management permissions — never auto-assigned'}>
                    <Lock sx={{ fontSize: 15 }} color="warning" />
                  </Tooltip>
                )}
              </Box>
              <Typography variant="h6" fontWeight={600} lineHeight={1.3}>{fmt(r.member_count)}</Typography>
              <Typography variant="caption" color={how ? 'primary.light' : 'text.disabled'} noWrap display="block">
                {how || 'Not given by Guildizer'}
              </Typography>
            </Box>
          );
        })}
      </Box>

      {!showAll && !q.trim() && filter === 'all' && rows.length > TILE_LIMIT && (
        <Button size="small" sx={{ mt: 1 }} onClick={() => setShowAll(true)}>Show all {rows.length} roles</Button>
      )}
      {showAll && rows.length > TILE_LIMIT && (
        <Button size="small" sx={{ mt: 1 }} onClick={() => setShowAll(false)}>Show fewer</Button>
      )}

      {/* Tapping a role opens its details right here, under the grid (no pop-up). */}
      {sel && (
        <Box ref={detailRef} data-testid="role-details" sx={{ mt: 1.5, p: 1.5, borderRadius: 2, border: '1px solid', borderColor: 'primary.main', scrollMarginTop: 96 }}>
          <Stack direction="row" alignItems="center" spacing={1} mb={0.5}>
            <Box sx={{ width: 12, height: 12, borderRadius: '50%', bgcolor: sel.color || '#99aab5', flexShrink: 0 }} aria-hidden />
            <Typography variant="subtitle1" fontWeight={600} noWrap sx={{ flex: 1, minWidth: 0 }}>{sel.name}</Typography>
            <IconButton size="small" aria-label="Close role details" onClick={() => setSel(null)}><Close fontSize="small" /></IconButton>
          </Stack>
          <Typography variant="body2" color="text.secondary" noWrap mb={1}>{fmt(sel.member_count)} members · ID {sel.id}</Typography>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 0 }}>
            <WiredChips usage={sel.usage} />
            {sel.usage.self_role_menus.length > 0 && (
              <Typography variant="caption" color="text.secondary" noWrap title={sel.usage.self_role_menus.join(', ')} sx={{ minWidth: 0 }}>{sel.usage.self_role_menus.join(', ')}</Typography>
            )}
          </Box>
          {!sel.usage.self_role_menus.length && !sel.usage.auto_role && !sel.usage.level_rewards.length && (
            <Typography variant="body2" color="text.secondary">Guildizer doesn&apos;t hand this role out. Staff can still give it in Discord.</Typography>
          )}
          {(sel.usage.unlocks || []).length > 0 && (
            <Box sx={{ mt: 1 }}>
              <Typography variant="caption" color="text.secondary">Also used for:</Typography>
              {sel.usage.unlocks.map((u) => <Typography key={u} variant="body2">• {u}</Typography>)}
            </Box>
          )}
          {!sel.assignable && (
            <Typography variant="caption" color="warning.light" display="block" mt={1}>
              {sel.managed ? 'Integration role: managed by Discord or its app.' : 'Has moderation or management permissions, so Guildizer never gives it out automatically.'}
            </Typography>
          )}
          <Box sx={{ display: 'flex', gap: 0.75, mt: 1.5, '& .MuiButton-root': { flex: { xs: '1 1 auto', sm: '0 0 auto' }, minWidth: 0, px: { xs: 0.75, sm: 1.5 }, whiteSpace: 'nowrap', fontSize: { xs: '0.75rem', sm: '0.8125rem' } } }}>
            <Button size="small" variant="contained" aria-expanded={showMembers} onClick={() => setShowMembers((v) => !v)}>{showMembers ? 'Hide members' : 'View members'}</Button>
            <Button size="small" variant="outlined" onClick={() => onNavigate?.('Self-roles')}>Self-roles</Button>
            <Button size="small" variant="outlined" onClick={() => onNavigate?.('Welcome')}>Auto-roles</Button>
            <Button size="small" variant="outlined" aria-label="Level rewards" onClick={() => onNavigate?.('XP & Roles')}>
              Level<Box component="span" sx={{ display: { xs: 'none', sm: 'inline' } }}>&nbsp;rewards</Box>
            </Button>
          </Box>
          {showMembers && <RoleMembersTable key={sel.id} guildId={guildId} role={sel} />}
        </Box>
      )}

      {/* Everything below is secondary, so it starts folded. */}
      <GuildizerCollapsibleCard id="members.roles.applications" title="Role applications"
        help="Members apply for a role with /applyrole. Staff approve or reject here; approving gives the real Discord role." sx={{ mt: 2 }}>
        <RoleApplications guildId={guildId} safeRoles={(data.roles || []).filter((r) => r.assignable && !r.everyone)} />
      </GuildizerCollapsibleCard>

      <GuildizerCollapsibleCard id="members.roles.staff_approval" title="Staff approval for level ranks">
        <ApprovalQueue guildId={guildId} kinds={['rank']} roleName={(id) => (data.roles.find((r) => r.id === id) || {}).name || id} />
      </GuildizerCollapsibleCard>

      <GuildizerCollapsibleCard id="members.roles.campaign_rewards" title="Campaign reward roles"
        help="A member whose campaign submission is verified gets the role you pick, once, even for multi-task campaigns. Each campaign links back to its settings.">
        <CampaignRoleRewards guildId={guildId} safeRoles={(data.roles || []).filter((r) => r.assignable && !r.everyone)} />
      </GuildizerCollapsibleCard>

      <GuildizerCollapsibleCard id="members.roles.award_history" title="Award history"
        help="Who received which role and where it came from. Roles changed directly in Discord show as “Changed in Discord”. Tap a row to see what changed.">
        <RoleHistory guildId={guildId} />
      </GuildizerCollapsibleCard>

      <CreateRoleDialog guildId={guildId} open={creating} onClose={() => setCreating(false)} onCreated={() => load(true)} />
    </Box>
  );
}
