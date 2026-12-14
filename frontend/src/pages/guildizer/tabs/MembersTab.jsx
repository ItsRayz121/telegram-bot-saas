import React, { useCallback, useEffect, useState } from 'react';
import {
  Box, Card, CardContent, Typography, TextField, MenuItem, CircularProgress,
  Alert, Stack, Chip, IconButton, Collapse, Button, Table, TableHead, TableBody, FormControlLabel, Switch,
  TableRow, TableCell, ToggleButtonGroup, ToggleButton, InputAdornment, Paper, useTheme, Avatar,
} from '@mui/material';
import useMediaQuery from '@mui/material/useMediaQuery';
import { ExpandMore, ExpandLess, Download, Search, Add } from '@mui/icons-material';
import guildizerApi from '../../../services/guildizerApi';
import { downloadCsv } from './csv';
import InsightsStrip from '../../../components/guildizer/InsightsStrip';
import { RemovedBadge } from '../../../components/analytics/shared';

const SORTS = [
  { value: 'xp', label: 'XP' },
  { value: 'messages', label: 'Messages' },
  { value: 'last_seen', label: 'Last seen' },
];
const PERIODS = [
  { value: 'all', label: 'All Time' },
  { value: '30d', label: '30 Days' },
  { value: '7d', label: '7 Days' },
  { value: '1d', label: 'Today' },
];

export default function MembersTab({ guildId }) {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [members, setMembers] = useState([]);
  const [total, setTotal] = useState(0);
  const [search, setSearch] = useState(() => new URLSearchParams(window.location.search).get('search') || '');
  const [sort, setSort] = useState('xp');
  const [period, setPeriod] = useState('all');
  const [warnedOnly, setWarnedOnly] = useState(false);
  const [matching, setMatching] = useState(0);
  const [loadingMore, setLoadingMore] = useState(false);
  const [exporting, setExporting] = useState(false);
  const theme = useTheme();
  const phone = useMediaQuery(theme.breakpoints.down('md'));

  const load = useCallback(async (s = search) => {
    try {
      const { data } = await guildizerApi.get(
        `/api/guilds/${guildId}/members?search=${encodeURIComponent(s)}&sort=${sort}&period=${period}&limit=200${warnedOnly ? '&has_warnings=1' : ''}`,
      );
      setMembers(data.members || []); setTotal(data.total); setMatching(data.total_matching ?? data.members.length); setError(null);
    } catch { setError('Failed to load members.'); }
    setLoading(false);
  }, [guildId, search, sort, period, warnedOnly]);

  // The table loads 200 at a time; this appends the next page (same filters) so servers with
  // more than 200 tracked members can reach everyone, not only whoever a search finds.
  const loadMore = async () => {
    setLoadingMore(true);
    try {
      const { data } = await guildizerApi.get(
        `/api/guilds/${guildId}/members?search=${encodeURIComponent(search)}&sort=${sort}&period=${period}&limit=200&offset=${members.length}${warnedOnly ? '&has_warnings=1' : ''}`,
      );
      setMembers((m) => {
        const seen = new Set(m.map((x) => x.user_id));
        return [...m, ...data.members.filter((x) => !seen.has(x.user_id))];
      });
    } catch { setError('Could not load more members.'); }
    setLoadingMore(false);
  };

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [guildId, sort, period, warnedOnly]);

  const periodXp = period !== 'all';
  const xpLabel = period === '1d' ? 'XP (Today)' : period === '7d' ? 'XP (7d)' : period === '30d' ? 'XP (30d)' : 'XP';

  // Exports EVERY member matching the current search / filters, not just the rows
  // on screen: the list is walked page by page from the server.
  const exportCsv = async () => {
    setExporting(true);
    try {
      const all = [];
      for (let offset = 0; offset < 200000; offset += 200) {
        const { data } = await guildizerApi.get(
          `/api/guilds/${guildId}/members?search=${encodeURIComponent(search)}&sort=${sort}&period=${period}&limit=200&offset=${offset}${warnedOnly ? '&has_warnings=1' : ''}`,
        );
        all.push(...data.members);
        if (data.members.length < 200) break;
      }
      const headers = ['Name', 'User ID', xpLabel, 'Level', 'Warnings', 'Role', 'Status', 'Wallet', 'Wallet Address'];
      const rows = all.map((m) => [
        m.username || '', m.user_id, periodXp ? (m.xp_period ?? 0) : m.xp, m.level,
        m.warnings ?? 0, m.role || '', m.verified ? 'Verified' : 'Unverified',
        m.has_wallet ? 'Yes' : 'No', m.wallet || '',
      ]);
      downloadCsv(`members_${guildId}_${period}.csv`, headers, rows);
    } catch { setError('Export failed. Try again.'); }
    setExporting(false);
  };

  if (loading) return <Box sx={{ display: 'grid', placeItems: 'center', py: 4 }}><CircularProgress /></Box>;

  return (
    <Card variant="outlined"><CardContent>
      <InsightsStrip guildId={guildId} kind="members" period={period} />
      <Stack direction={{ xs: 'column', md: 'row' }} justifyContent="space-between" alignItems={{ md: 'center' }} spacing={1} mb={1}>
        <Typography variant="h6" fontWeight={600}>Members ({total} tracked{matching !== total ? `, ${matching} shown` : ''})</Typography>
        <Box sx={{ display: 'grid', gap: 1, gridTemplateColumns: { xs: '1fr 1fr', md: 'auto auto auto' }, alignItems: 'center' }}>
          {/* Periods take the full row on phones, split evenly, so they match the row below. */}
          <ToggleButtonGroup size="small" exclusive value={period} onChange={(_, v) => v && setPeriod(v)}
            sx={{ gridColumn: { xs: '1 / -1', md: 'auto' }, display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)' }}>
            {PERIODS.map((p) => <ToggleButton key={p.value} value={p.value} sx={{ px: 1.2, whiteSpace: 'nowrap' }}>{p.label}</ToggleButton>)}
          </ToggleButtonGroup>
          <FormControlLabel sx={{ mr: 0, ml: 0 }} control={<Switch size="small" checked={warnedOnly} onChange={(e) => setWarnedOnly(e.target.checked)} />} label="With warnings" />
          <Button size="small" variant="outlined" startIcon={<Download />} onClick={exportCsv} disabled={!members.length || exporting}>
            {exporting ? 'Exporting…' : `Export CSV (${matching})`}
          </Button>
        </Box>
      </Stack>

      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1} mb={1}>
        <TextField size="small" fullWidth placeholder="Search name, @username, ID, wallet…" value={search}
          onChange={(e) => setSearch(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && load()}
          InputProps={{ startAdornment: <InputAdornment position="start"><Search fontSize="small" /></InputAdornment> }} />
        <TextField select size="small" label="Sort by" value={sort} onChange={(e) => setSort(e.target.value)} sx={{ minWidth: 140 }}>
          {SORTS.map((s) => <MenuItem key={s.value} value={s.value}>{s.label}</MenuItem>)}
        </TextField>
      </Stack>

      {error && <Alert severity="warning" sx={{ mb: 1 }}>{error}</Alert>}
      {members.length === 0 ? (
        <Typography variant="body2" color="text.secondary" sx={{ py: 2 }}>No tracked members yet. Members appear here once they chat.</Typography>
      ) : phone ? (
        <Stack spacing={1}>
          {members.map((m) => <MemberCard key={m.user_id} guildId={guildId} member={m} periodXp={periodXp} xpLabel={xpLabel} onSaved={load} />)}
          {members.length < matching && (
            <Button size="small" onClick={loadMore} disabled={loadingMore}>
              {loadingMore ? 'Loading…' : `Show more (${members.length} of ${matching})`}
            </Button>
          )}
        </Stack>
      ) : (
        <Box sx={{ overflowX: 'auto' }}>
          <Table size="small" sx={{ minWidth: 760 }}>
            <TableHead>
              <TableRow>
                <TableCell>USER</TableCell>
                <TableCell align="right">{xpLabel.toUpperCase()}</TableCell>
                <TableCell align="right">LEVEL</TableCell>
                <TableCell align="right">WARNINGS</TableCell>
                <TableCell>ROLE</TableCell>
                <TableCell>STATUS</TableCell>
                <TableCell>WALLET</TableCell>
                <TableCell>WALLET ADDRESS</TableCell>
                <TableCell />
              </TableRow>
            </TableHead>
            <TableBody>
              {members.map((m) => (
                <MemberRow key={m.user_id} guildId={guildId} member={m} periodXp={periodXp} onSaved={load} />
              ))}
            </TableBody>
          </Table>
          {members.length < matching && (
            <Box sx={{ textAlign: 'center', py: 1 }}>
              <Button size="small" onClick={loadMore} disabled={loadingMore}>
                {loadingMore ? 'Loading…' : `Show more (${members.length} of ${matching})`}
              </Button>
            </Box>
          )}
        </Box>
      )}
    </CardContent></Card>
  );
}

const shortWallet = (w) => (w && w.length > 14 ? `${w.slice(0, 6)}…${w.slice(-4)}` : w);

// Phone layout, compact: avatar, name and ID on one line; XP, level and status chips right under
// it. Wallet and admin notes stay hidden until "Add wallet" / "Add note" (or the chevron) is used.
function MemberCard({ guildId, member, periodXp, xpLabel, onSaved }) {
  const [open, setOpen] = useState(false);
  const xp = periodXp ? (member.xp_period ?? 0) : member.xp;
  return (
    <Paper variant="outlined" data-testid="member-card" sx={{ p: 1, borderRadius: 2 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 0 }}>
        <Avatar src={member.avatar_url || undefined} alt="" sx={{ width: 32, height: 32, fontSize: 14 }}>
          {(member.username || '?')[0].toUpperCase()}
        </Avatar>
        <Box sx={{ flex: 1, minWidth: 0 }}>
          <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 0.75, minWidth: 0 }}>
            <Typography variant="body2" fontWeight={600} noWrap sx={{ minWidth: 0, flexShrink: 1 }}>{member.username || member.user_id}</Typography>
            <Typography variant="caption" color="text.disabled" noWrap sx={{ minWidth: 0, flexShrink: 2 }}>{member.user_id}</Typography>
            <RemovedBadge removed={member.removed} />
          </Box>
          <Stack direction="row" spacing={0.5} useFlexGap flexWrap="wrap" sx={{ mt: 0.25, '& .MuiChip-root': { height: 20, fontSize: 11.5 } }}>
            <Chip size="small" label={`${(xp || 0).toLocaleString()} ${xpLabel}`} />
            <Chip size="small" variant="outlined" label={`Lv ${member.level}`} />
            {member.warnings > 0 && <Chip size="small" color="warning" label={`${member.warnings} warn`} />}
            <Chip size="small" variant="outlined" color={member.verified ? 'success' : 'default'} label={member.verified ? 'Verified' : 'Unverified'} />
            {member.role && <Chip size="small" variant="outlined" label={member.role} />}
            {member.wallet && <Chip size="small" variant="outlined" color="info" label={shortWallet(member.wallet)} sx={{ fontFamily: 'monospace' }} />}
          </Stack>
        </Box>
        <IconButton size="small" aria-label={open ? 'Hide details' : 'Show details'} onClick={() => setOpen((v) => !v)}>
          {open ? <ExpandLess /> : <ExpandMore />}
        </IconButton>
      </Box>
      <Collapse in={open} unmountOnExit>
        <MemberDetails guildId={guildId} member={member} onSaved={onSaved} />
      </Collapse>
    </Paper>
  );
}

function MemberDetails({ guildId, member, onSaved }) {
  const [notes, setNotes] = useState(member.admin_notes || '');
  const [wallet, setWallet] = useState(member.wallet || '');
  // Empty fields stay folded behind a small "Add" button so the details stay short.
  const [showWallet, setShowWallet] = useState(!!member.wallet);
  const [showNotes, setShowNotes] = useState(!!member.admin_notes);
  const [busy, setBusy] = useState(false);
  const dirty = notes !== (member.admin_notes || '') || wallet !== (member.wallet || '');

  async function save() {
    setBusy(true);
    try {
      await guildizerApi.put(`/api/guilds/${guildId}/members/${member.user_id}`, { admin_notes: notes, wallet });
      await onSaved();
    } catch { /* parent reload surfaces issues */ }
    setBusy(false);
  }

  return (
    <Box sx={{ pt: 1, pb: 0.5 }}>
      <Typography variant="caption" color="text.secondary" display="block" mb={0.75}>
        {member.messages} messages · {member.voice_minutes || 0} voice min · last seen {member.last_seen ? new Date(member.last_seen).toLocaleString() : 'never'}
      </Typography>
      {(showWallet || showNotes) && (
        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1} alignItems="stretch" sx={{ mb: 0.75 }}>
          {showWallet && (
            <TextField size="small" label="Wallet address" value={wallet} inputProps={{ maxLength: 120 }} autoFocus={!member.wallet}
              onChange={(e) => setWallet(e.target.value)} sx={{ minWidth: { sm: 240 } }} />
          )}
          {showNotes && (
            <TextField fullWidth multiline minRows={1} size="small" label="Admin notes" autoFocus={!member.admin_notes && !showWallet}
              value={notes} inputProps={{ maxLength: 2000 }} onChange={(e) => setNotes(e.target.value)} />
          )}
        </Stack>
      )}
      <Stack direction="row" spacing={0.5} alignItems="center" flexWrap="wrap" useFlexGap>
        {!showWallet && <Button size="small" startIcon={<Add />} onClick={() => setShowWallet(true)}>Add wallet</Button>}
        {!showNotes && <Button size="small" startIcon={<Add />} onClick={() => setShowNotes(true)}>Add note</Button>}
        {(showWallet || showNotes) && (
          <Button size="small" variant="outlined" disabled={busy || !dirty} onClick={save}>Save</Button>
        )}
      </Stack>
    </Box>
  );
}

function MemberRow({ guildId, member, periodXp, onSaved }) {
  const [open, setOpen] = useState(false);
  const xp = periodXp ? (member.xp_period ?? 0) : member.xp;
  return (
    <>
      <TableRow hover sx={{ '& > td': { borderBottom: open ? 'none' : undefined } }}>
        <TableCell>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 0 }}>
            <Avatar src={member.avatar_url || undefined} alt="" sx={{ width: 28, height: 28, fontSize: 13 }}>
              {(member.username || '?')[0].toUpperCase()}
            </Avatar>
            <Box sx={{ minWidth: 0 }}>
              <Box sx={{ display: 'flex', alignItems: 'center', minWidth: 0 }}>
                <Typography variant="body2" fontWeight={600} noWrap>{member.username || member.user_id}</Typography>
                <RemovedBadge removed={member.removed} />
              </Box>
              <Typography variant="caption" color="text.secondary">{member.user_id}</Typography>
            </Box>
          </Box>
        </TableCell>
        <TableCell align="right">{(xp || 0).toLocaleString()}</TableCell>
        <TableCell align="right">{member.level}</TableCell>
        <TableCell align="right">{member.warnings ? <Chip size="small" color="warning" label={member.warnings} /> : '0'}</TableCell>
        <TableCell>{member.role ? <Chip size="small" variant="outlined" label={member.role} /> : '—'}</TableCell>
        <TableCell><Chip size="small" variant="outlined" color={member.verified ? 'success' : 'default'} label={member.verified ? 'Verified' : 'Unverified'} /></TableCell>
        <TableCell><Chip size="small" variant="outlined" color={member.has_wallet ? 'info' : 'default'} label={member.has_wallet ? 'Yes' : 'No'} /></TableCell>
        <TableCell>
          {member.wallet
            ? <Typography variant="caption" sx={{ fontFamily: 'monospace' }}>{shortWallet(member.wallet)}</Typography>
            : '—'}
        </TableCell>
        <TableCell padding="checkbox">
          <IconButton size="small" onClick={() => setOpen((v) => !v)}>{open ? <ExpandLess /> : <ExpandMore />}</IconButton>
        </TableCell>
      </TableRow>
      <TableRow>
        <TableCell colSpan={9} sx={{ py: 0, border: 0 }}>
          <Collapse in={open} unmountOnExit>
            <MemberDetails guildId={guildId} member={member} onSaved={onSaved} />
          </Collapse>
        </TableCell>
      </TableRow>
    </>
  );
}
