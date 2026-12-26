import React, { useState, useEffect, useCallback } from 'react';
import {
  Box, Typography, Card, CardContent, Button, Chip, Grid,
  TextField, InputAdornment, Select, MenuItem, FormControl,
  InputLabel, CircularProgress, Alert, Stack, Divider,
  Drawer, IconButton, Tooltip, LinearProgress,
  Table, TableBody, TableCell, TableHead, TableRow, TableContainer, Paper,
  useMediaQuery, useTheme,
} from '@mui/material';
import {
  ArrowBack, Search, People, Refresh,
  Close, Edit, Save, Warning, VerifiedUser, Message,
  EmojiEvents, Label, FileDownload,
} from '@mui/icons-material';
import { useParams, useNavigate, useSearchParams, useLocation } from 'react-router-dom';
import { toast } from 'react-toastify';
import { crm as crmApi, engagement as engagementApi, insights as insightsApi } from '../services/api';
import api from '../services/api';
import { TgAvatar } from '../components/tgPhotos';

const TAG_COLORS = {
  VIP: 'warning',
  Lead: 'info',
  Partner: 'secondary',
  Ambassador: 'primary',
  'At Risk': 'error',
  Inactive: 'default',
  Spammer: 'error',
  New: 'success',
};

const ALL_TAGS = ["VIP", "Lead", "Partner", "Ambassador", "At Risk", "Inactive", "Spammer", "New"];

function ScoreBar({ score }) {
  if (score == null) return <Typography variant="caption" color="text.disabled">—</Typography>;
  const color = score >= 70 ? 'success' : score >= 40 ? 'warning' : 'error';
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: { xs: 70, sm: 100 } }}>
      <LinearProgress
        variant="determinate" value={score} color={color}
        sx={{ flex: 1, height: 6, borderRadius: 3 }}
      />
      <Typography variant="caption" fontWeight={600} color={`${color}.main`} sx={{ minWidth: 28 }}>
        {score}
      </Typography>
    </Box>
  );
}

function MemberAvatar({ member }) {
  const initials = (member.first_name?.[0] || member.username?.[0] || '?').toUpperCase();
  const color = member.engagement_score >= 70 ? '#4cc38a'
    : member.engagement_score >= 40 ? '#d97706' : '#6b7280';
  return (
    <TgAvatar photo={`u:${member.telegram_user_id}`} sx={{ width: 32, height: 32, fontSize: '0.8rem', bgcolor: color }}>
      {initials}
    </TgAvatar>
  );
}

// ── Member detail drawer ──────────────────────────────────────────────────────

function MemberDrawer({ member, groupId, botId, open, onClose, onUpdated }) {
  const [tags, setTags] = useState(member?.crm_tags || []);
  const [notes, setNotes] = useState(member?.crm_notes || '');
  const [saving, setSaving] = useState(false);
  const [campaignSubs, setCampaignSubs] = useState(null);  // null = loading, [] = none
  const [ctx, setCtx] = useState({ data: null, loading: false, error: null });

  useEffect(() => {
    if (member) {
      setTags(member.crm_tags || []);
      setNotes(member.crm_notes || '');
    }
  }, [member]);

  useEffect(() => {
    let cancelled = false;
    if (member?.telegram_user_id) {
      setCampaignSubs(null);
      engagementApi.memberSubmissions(botId, groupId, member.telegram_user_id)
        .then((res) => { if (!cancelled) setCampaignSubs(res.data.submissions || []); })
        .catch(() => { if (!cancelled) setCampaignSubs([]); });
    }
    return () => { cancelled = true; };
  }, [member, botId, groupId]);

  // Warnings, moderation history and XP windows for THIS group only (server-side scoped).
  useEffect(() => {
    let cancelled = false;
    if (!open || !member?.telegram_user_id) return undefined;
    setCtx({ data: null, loading: true, error: null });
    insightsApi.member(botId || 'official', groupId, member.telegram_user_id)
      .then((r) => { if (!cancelled) setCtx({ data: r.data, loading: false, error: null }); })
      .catch((e) => { if (!cancelled) setCtx({ data: null, loading: false, error: e?.response?.data?.error || 'Could not load moderation history' }); });
    return () => { cancelled = true; };
  }, [open, member?.telegram_user_id, botId, groupId]);

  if (!member) return null;

  const toggleTag = (tag) => {
    setTags(prev => prev.includes(tag) ? prev.filter(t => t !== tag) : [...prev, tag]);
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      const res = await crmApi.updateMember(groupId, member.telegram_user_id, { crm_tags: tags, crm_notes: notes }, botId);
      onUpdated(res.data);
      toast.success('Saved');
    } catch {
      toast.error('Save failed');
    } finally {
      setSaving(false);
    }
  };

  const displayName = member.first_name || member.username || `User ${member.telegram_user_id}`;

  return (
    <Drawer anchor="right" open={open} onClose={onClose}
      PaperProps={{ sx: { width: { xs: '100%', sm: 420 }, p: 3, bgcolor: 'background.default' } }}>
      <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 3 }}>
        <Typography variant="h6" fontWeight={600}>Member profile</Typography>
        <IconButton aria-label="Close" onClick={onClose}><Close /></IconButton>
      </Box>

      {/* Identity */}
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 2, mb: 3 }}>
        <TgAvatar photo={`u:${member.telegram_user_id}`} sx={{ width: 52, height: 52, fontSize: '1.3rem', bgcolor: 'primary.main' }}>
          {displayName[0]?.toUpperCase()}
        </TgAvatar>
        <Box>
          <Typography fontWeight={600} fontSize="1rem">{displayName}</Typography>
          {member.username && <Typography variant="caption" color="text.secondary">@{member.username}</Typography>}
        </Box>
      </Box>

      {/* Engagement score */}
      <Card sx={{ mb: 2.5 }}>
        <CardContent sx={{ p: 2 }}>
          <Typography variant="caption" color="text.secondary" fontWeight={600} display="block" mb={1}>
            Engagement score
          </Typography>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 2 }}>
            <Typography variant="h3" fontWeight={600}
              color={member.engagement_score >= 70 ? 'success.main' : member.engagement_score >= 40 ? 'warning.main' : 'error.main'}>
              {member.engagement_score ?? '—'}
            </Typography>
            <Box sx={{ flex: 1 }}>
              <LinearProgress
                variant="determinate"
                value={member.engagement_score || 0}
                color={member.engagement_score >= 70 ? 'success' : member.engagement_score >= 40 ? 'warning' : 'error'}
                sx={{ height: 8, borderRadius: 4 }}
              />
            </Box>
          </Box>
        </CardContent>
      </Card>

      {/* Stats grid */}
      <Grid container spacing={1.5} mb={2.5}>
        {[
          { icon: <Message sx={{ fontSize: 14 }} />, label: 'Messages', value: (member.message_count || 0).toLocaleString() },
          { icon: <EmojiEvents sx={{ fontSize: 14 }} />, label: 'XP / Level', value: `${member.xp || 0} / L${member.level || 1}` },
          { icon: <Warning sx={{ fontSize: 14 }} />, label: 'Active warnings', value: ctx.data ? ctx.data.active_warnings : (member.warnings || 0) },
          { icon: <VerifiedUser sx={{ fontSize: 14 }} />, label: 'Verified', value: member.is_verified ? 'Yes' : 'No' },
        ].map(s => (
          <Grid item xs={6} key={s.label}>
            <Box sx={{ bgcolor: 'rgba(255,255,255,0.04)', borderRadius: 1.5, p: 1.5 }}>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, color: 'text.secondary', mb: 0.5 }}>
                {s.icon}
                <Typography variant="caption" color="text.secondary">{s.label}</Typography>
              </Box>
              <Typography variant="body2" fontWeight={600}>{s.value}</Typography>
            </Box>
          </Grid>
        ))}
      </Grid>

      <Typography variant="caption" color="text.disabled" display="block" mb={2}>
        Joined {member.joined_at ? new Date(member.joined_at).toLocaleDateString() : 'unknown'}
        {member.last_message_at && ` · Last active ${new Date(member.last_message_at).toLocaleDateString()}`}
      </Typography>

      <Divider sx={{ mb: 2 }} />

      {/* Behaviour in context: contribution, warnings and moderation history for this group */}
      <Typography variant="subtitle2" fontWeight={600} mb={1.5}>
        <Warning sx={{ fontSize: 14, mr: 0.5, verticalAlign: 'middle' }} />
        Contribution &amp; moderation
      </Typography>
      {ctx.loading ? (
        <Box sx={{ display: 'flex', justifyContent: 'center', py: 2 }}><CircularProgress size={20} /></Box>
      ) : ctx.error ? (
        <Alert severity="error" sx={{ mb: 2 }}>{ctx.error}</Alert>
      ) : ctx.data && (
        <Box sx={{ mb: 2.5 }}>
          {ctx.data.xp && (
            <Typography variant="caption" color="text.secondary" display="block" mb={1}>
              XP earned: {ctx.data.xp.xp_1d.toLocaleString()} today · {ctx.data.xp.xp_7d.toLocaleString()} in 7 days · {ctx.data.xp.xp_30d.toLocaleString()} in 30 days · {ctx.data.xp.lifetime.toLocaleString()} lifetime
            </Typography>
          )}
          {ctx.data.warnings.length === 0 && ctx.data.moderation_events.length === 0 ? (
            <Typography variant="caption" color="text.secondary">No warnings or moderation actions on record for this member.</Typography>
          ) : (
            <Stack spacing={1}>
              {[
                ...ctx.data.warnings.map((w) => ({
                  key: `w${w.id}`, at: w.created_at, title: w.active ? 'Warning' : 'Warning (removed)',
                  text: w.reason, by: w.moderator, color: w.active ? 'warning' : 'default', evidence: w.message_text,
                })),
                ...ctx.data.moderation_events.filter((e) => e.action !== 'warn').map((e) => ({
                  key: `e${e.id}`, at: e.timestamp, title: e.action, text: e.reason,
                  by: e.automatic ? `AutoMod${e.rule ? ` · ${e.rule}` : ''}` : e.moderator, color: 'error', evidence: e.message_text,
                })),
              ].sort((a, b) => String(b.at).localeCompare(String(a.at))).slice(0, 25).map((r) => (
                <Box key={r.key} sx={{ bgcolor: 'rgba(255,255,255,0.04)', borderRadius: 1.5, p: 1.25 }}>
                  <Box sx={{ display: 'flex', justifyContent: 'space-between', gap: 1, alignItems: 'center' }}>
                    <Chip size="small" label={r.title} color={r.color} variant={r.color === 'default' ? 'outlined' : 'filled'} />
                    <Typography variant="caption" color="text.disabled">{new Date(/(Z|[+-]\d\d:?\d\d)$/.test(r.at) ? r.at : `${r.at}Z`).toLocaleString()}</Typography>
                  </Box>
                  {r.text && <Typography variant="body2" sx={{ mt: 0.5, wordBreak: 'break-word' }}>{r.text}</Typography>}
                  {r.evidence && <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 0.5, whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>Message: {r.evidence}</Typography>}
                  <Typography variant="caption" color="text.disabled">By {r.by || 'unknown'}</Typography>
                </Box>
              ))}
              {(ctx.data.warnings.length + ctx.data.moderation_events.length) > 25 && (
                <Typography variant="caption" color="text.secondary">Showing the 25 most recent entries.</Typography>
              )}
            </Stack>
          )}
        </Box>
      )}

      <Divider sx={{ mb: 2 }} />

      {/* Tags */}
      <Typography variant="subtitle2" fontWeight={600} mb={1.5}>
        <Label sx={{ fontSize: 14, mr: 0.5, verticalAlign: 'middle' }} />
        Tags
      </Typography>
      <Stack direction="row" flexWrap="wrap" gap={1} mb={2.5}>
        {ALL_TAGS.map(tag => (
          <Chip
            key={tag}
            label={tag}
            size="small"
            color={tags.includes(tag) ? TAG_COLORS[tag] || 'primary' : 'default'}
            variant={tags.includes(tag) ? 'filled' : 'outlined'}
            onClick={() => toggleTag(tag)}
            sx={{ cursor: 'pointer', fontSize: '0.72rem' }}
          />
        ))}
      </Stack>

      {/* Notes */}
      <Typography variant="subtitle2" fontWeight={600} mb={1}>
        <Edit sx={{ fontSize: 14, mr: 0.5, verticalAlign: 'middle' }} />
        Notes
      </Typography>
      <TextField
        fullWidth multiline rows={4}
        placeholder="Internal notes visible only to you…"
        value={notes}
        onChange={e => setNotes(e.target.value)}
        sx={{ mb: 2.5 }}
      />

      <Button
        fullWidth variant="contained" startIcon={saving ? <CircularProgress size={16} /> : <Save />}
        onClick={handleSave} disabled={saving}
      >
        Save changes
      </Button>

      {/* Campaign submission history */}
      <Divider sx={{ my: 2.5 }} />
      <Typography variant="subtitle2" fontWeight={600} mb={1.5}>
        <EmojiEvents sx={{ fontSize: 14, mr: 0.5, verticalAlign: 'middle' }} />
        Campaign submissions
      </Typography>
      {campaignSubs === null ? (
        <Box sx={{ display: 'flex', justifyContent: 'center', py: 2 }}><CircularProgress size={20} /></Box>
      ) : campaignSubs.length === 0 ? (
        <Typography variant="caption" color="text.secondary">No campaign submissions yet.</Typography>
      ) : (
        <Stack spacing={1.5}>
          {campaignSubs.map((s) => {
            const proof = Object.entries(s.payload || {}).filter(([, v]) => v !== '' && v != null && v !== '[screenshot]');
            const statusColor = s.status === 'verified' ? 'success' : s.status === 'rejected' ? 'error' : 'warning';
            return (
              <Box key={s.id} sx={{ bgcolor: 'rgba(255,255,255,0.04)', borderRadius: 1.5, p: 1.5 }}>
                <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 1 }}>
                  <Typography variant="body2" fontWeight={600}>{s.campaign_title || `Campaign #${s.campaign_id}`}</Typography>
                  <Chip size="small" label={s.status} color={statusColor} />
                </Box>
                {proof.map(([k, v]) => (
                  <Typography key={k} variant="caption" display="block" color="text.secondary">{k}: {String(v)}</Typography>
                ))}
                {s.file_id && <Typography variant="caption" display="block" color="text.secondary">screenshot attached</Typography>}
                <Typography variant="caption" display="block" color="text.disabled">
                  {new Date(s.created_at).toLocaleString()}
                  {s.rewarded ? ` · +${s.reward_xp} XP` : ''}
                </Typography>
                {s.status === 'rejected' && s.review_reason && (
                  <Typography variant="caption" display="block" color="error.main">Reason: {s.review_reason}</Typography>
                )}
              </Box>
            );
          })}
        </Stack>
      )}
    </Drawer>
  );
}

// ── Overview cards ────────────────────────────────────────────────────────────

function OverviewCards({ overview, computing, onCompute }) {
  if (!overview) return null;
  const tiers = overview.tier_breakdown || {};
  return (
    <Grid container spacing={2} mb={3}>
      {[
        { label: 'Total Members', value: overview.total, color: 'primary.main' },
        { label: 'Avg Score', value: overview.avg_score, color: overview.avg_score >= 50 ? 'success.main' : 'warning.main' },
        { label: 'New This Week', value: overview.new_this_week, color: 'info.main' },
        { label: 'Champions (80+)', value: tiers['Champions (80+)'] || 0, color: 'success.main' },
      ].map(s => (
        <Grid item xs={6} sm={3} key={s.label}>
          <Card>
            <CardContent sx={{ p: 1.5, '&:last-child': { pb: 1.5 }, textAlign: 'center' }}>
              <Typography variant="h5" fontWeight={600} color={s.color}>{s.value}</Typography>
              <Typography variant="caption" color="text.secondary">{s.label}</Typography>
            </CardContent>
          </Card>
        </Grid>
      ))}

      {/* Tag breakdown */}
      {Object.keys(overview.tag_breakdown || {}).length > 0 && (
        <Grid item xs={12}>
          <Card>
            <CardContent sx={{ p: 1.5, '&:last-child': { pb: 1.5 } }}>
              <Typography variant="caption" color="text.secondary" fontWeight={600} display="block" mb={1}>Tagged members</Typography>
              <Stack direction="row" flexWrap="wrap" gap={1}>
                {Object.entries(overview.tag_breakdown).map(([tag, count]) => (
                  <Chip key={tag} label={`${tag} · ${count}`} size="small"
                    color={TAG_COLORS[tag] || 'default'} sx={{ fontSize: '0.6875rem' }} />
                ))}
              </Stack>
            </CardContent>
          </Card>
        </Grid>
      )}

      {overview.scores_computed < overview.total && (
        <Grid item xs={12}>
          <Alert severity="info" action={
            <Button size="small" onClick={onCompute} disabled={computing}>
              {computing ? <CircularProgress size={16} /> : 'Compute now'}
            </Button>
          } sx={{ fontSize: '0.75rem' }}>
            {overview.total - overview.scores_computed} members haven't been scored yet.
            Compute engagement scores to unlock sorting and tier breakdown.
          </Alert>
        </Grid>
      )}
    </Grid>
  );
}

// ── Main page ─────────────────────────────────────────────────────────────────

export default function GroupCRM() {
  const { id: botId, groupId } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const theme = useTheme();
  const isXs = useMediaQuery(theme.breakpoints.down('sm'));

  const [group, setGroup] = useState(null);
  const [overview, setOverview] = useState(null);
  const [members, setMembers] = useState([]);
  const [total, setTotal] = useState(0);
  const [pages, setPages] = useState(1);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [computing, setComputing] = useState(false);

  const [search, setSearch] = useState('');
  const [searchInput, setSearchInput] = useState('');
  const [tagFilter, setTagFilter] = useState('');
  const [sort, setSort] = useState('score');
  const [timeRange, setTimeRange] = useState('all');
  const [verifiedFilter, setVerifiedFilter] = useState('');
  const [warningsFilter, setWarningsFilter] = useState('');

  const [selectedMember, setSelectedMember] = useState(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [searchParams, setSearchParams] = useSearchParams();
  const deepLinkId = searchParams.get('member');

  // /…/crm?member=<telegram user id> opens that member's profile (used by
  // "View profile" links across Analytics). The lookup is scoped to this group
  // server-side, so an id from another group simply isn't found.
  useEffect(() => {
    if (!deepLinkId) return undefined;
    let cancelled = false;
    crmApi.getMember(groupId, deepLinkId, botId)
      .then((r) => { if (!cancelled) { setSelectedMember(r.data); setDrawerOpen(true); } })
      .catch(() => {
        if (cancelled) return;
        toast.error('That member is not in this group');
        setSearchParams({}, { replace: true });
      });
    return () => { cancelled = true; };
  }, [deepLinkId, groupId, botId, setSearchParams]);

  // Browser Back/Forward removing ?member= must close the drawer too.
  useEffect(() => { if (!deepLinkId) setDrawerOpen(false); }, [deepLinkId]);

  // Back returns to wherever the user actually came from (Analytics → Members, Leaderboard, …).
  // history.state.idx > 0 means this tab has an earlier in-app entry; with no origin
  // (deep link, refresh in a new tab) fall back to this group's Analytics → Members.
  const goBack = () => {
    if (window.history.state && window.history.state.idx > 0) { navigate(-1); return; }
    const base = botId ? `/bot/${botId}/group/${groupId}` : `/groups/${groupId}`;
    navigate(`${base}?tab=analytics&sub=Members`, { replace: true });
  };

  const closeDrawer = () => {
    setDrawerOpen(false);
    if (!searchParams.get('member')) return;
    // Opened from a row here → undo that history step; arrived via a deep link → replace it.
    if (location.state?.drawer) navigate(-1);
    else setSearchParams({}, { replace: true });
  };

  // Debounce search
  useEffect(() => {
    const t = setTimeout(() => setSearch(searchInput), 350);
    return () => clearTimeout(t);
  }, [searchInput]);

  useEffect(() => {
    (botId ? api.get(`/api/bots/${botId}/groups/${groupId}/settings`) : api.get(`/api/telegram-groups/${groupId}`))
      .then(r => setGroup(r.data)).catch(() => {});
    crmApi.overview(groupId, botId).then(r => setOverview(r.data)).catch(() => {});
  }, [groupId, botId]);

  const fetchMembers = useCallback((p = 1) => {
    setLoading(true);
    const params = { page: p, sort };
    if (search) params.q = search;
    if (tagFilter) params.tag = tagFilter;
    if (verifiedFilter) params.is_verified = verifiedFilter;
    if (warningsFilter) params.has_warnings = warningsFilter;
    if (timeRange && timeRange !== 'all') params.period = timeRange;

    crmApi.members(groupId, params, botId)
      .then(r => {
        setMembers(r.data.members || []);
        setTotal(r.data.total);
        setPages(r.data.pages);
        setPage(p);
      })
      .catch(() => {})
      .finally(() => setLoading(false));
  }, [groupId, botId, search, tagFilter, sort, verifiedFilter, warningsFilter, timeRange]);

  const exportCRMCsv = useCallback(async () => {
    try {
      const params = { page: 1, per_page: 9999, sort };
      if (search) params.q = search;
      if (tagFilter) params.tag = tagFilter;
      if (verifiedFilter) params.is_verified = verifiedFilter;
      if (warningsFilter) params.has_warnings = warningsFilter;
      if (timeRange && timeRange !== 'all') params.period = timeRange;
      const r = await crmApi.members(groupId, params, botId);
      const all = r.data.members || [];
      const headers = ['Name', 'Username', 'Telegram ID', 'Score', 'Messages', 'XP', 'Level', 'Warnings', 'Tags', 'Joined'];
      const rows = all.map(m => [
        m.first_name || '',
        m.username ? `@${m.username}` : '',
        m.telegram_user_id || '',
        m.engagement_score ?? 0,
        m.message_count ?? 0,
        m.xp ?? 0,
        m.level ?? 0,
        m.warnings ?? 0,
        (m.crm_tags || []).join('; '),
        m.joined_at ? new Date(m.joined_at).toLocaleDateString() : '',
      ]);
      const csv = [headers, ...rows].map(r => r.map(v => `"${String(v).replace(/"/g, '""')}"`).join(',')).join('\n');
      const blob = new Blob([csv], { type: 'text/csv' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a'); a.href = url; a.download = `crm_${groupId}.csv`; a.click();
      URL.revokeObjectURL(url);
    } catch { toast.error('Export failed'); }
  }, [groupId, botId, search, tagFilter, sort, verifiedFilter, warningsFilter, timeRange]);

  useEffect(() => { fetchMembers(1); }, [fetchMembers]);

  const handleCompute = async () => {
    setComputing(true);
    try {
      const res = await crmApi.computeScores(groupId, botId);
      toast.success(`Scored ${res.data.updated} members`);
      crmApi.overview(groupId, botId).then(r => setOverview(r.data)).catch(() => {});
      fetchMembers(page);
    } catch {
      toast.error('Compute failed');
    } finally {
      setComputing(false);
    }
  };

  const handleMemberClick = (member) => {
    setSelectedMember(member);
    setDrawerOpen(true);
    // A history step, so Back closes the profile and a refresh/shared link reopens it.
    setSearchParams({ member: String(member.telegram_user_id) }, { state: { drawer: true } });
  };

  const handleMemberUpdated = (updated) => {
    setMembers(prev => prev.map(m => m.telegram_user_id === updated.telegram_user_id ? updated : m));
    setSelectedMember(updated);
  };

  return (
    <Box sx={{ p: { xs: 2, md: 4 }, maxWidth: 1100, mx: 'auto' }}>
      {/* Header */}
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mb: 3, flexWrap: 'wrap' }}>
        <IconButton aria-label="Back" size="small" onClick={goBack}>
          <ArrowBack />
        </IconButton>
        <Box sx={{ flex: 1 }}>
          <Typography variant="h5" fontWeight={600}>Community CRM</Typography>
          <Typography variant="caption" color="text.secondary">
            {group?.name || groupId} — member engagement, tags & notes
          </Typography>
        </Box>
        <Tooltip describeChild title="Recompute all engagement scores">
          <span>
            <Button
              variant="outlined" size="small"
              startIcon={computing ? <CircularProgress size={14} /> : <Refresh />}
              onClick={handleCompute} disabled={computing}
            >
              Compute scores
            </Button>
          </span>
        </Tooltip>
      </Box>

      {/* Overview */}
      <OverviewCards overview={overview} computing={computing} onCompute={handleCompute} />

      {/* Filters */}
      <Card sx={{ mb: 2 }}>
        <CardContent sx={{ p: 2 }}>
          <Grid container spacing={2} alignItems="center">
            <Grid item xs={12} sm={5}>
              <TextField fullWidth size="small"
                placeholder="Search by name or username…"
                value={searchInput}
                onChange={e => setSearchInput(e.target.value)}
                InputProps={{ startAdornment: <InputAdornment position="start"><Search fontSize="small" /></InputAdornment> }}
              />
            </Grid>
            <Grid item xs={6} sm={3}>
              <FormControl fullWidth size="small">
                <InputLabel>Tag filter</InputLabel>
                <Select value={tagFilter} label="Tag filter" onChange={e => setTagFilter(e.target.value)}>
                  <MenuItem value="">All members</MenuItem>
                  {ALL_TAGS.map(t => <MenuItem key={t} value={t}>{t}</MenuItem>)}
                </Select>
              </FormControl>
            </Grid>
            <Grid item xs={6} sm={2}>
              <FormControl fullWidth size="small">
                <InputLabel>Sort by</InputLabel>
                <Select value={sort} label="Sort by" onChange={e => setSort(e.target.value)}>
                  <MenuItem value="score">Engagement score</MenuItem>
                  <MenuItem value="messages">Most messages</MenuItem>
                  <MenuItem value="xp">Highest XP</MenuItem>
                  <MenuItem value="joined">Newest members</MenuItem>
                  <MenuItem value="warnings">Most warnings</MenuItem>
                </Select>
              </FormControl>
            </Grid>
            <Grid item xs={12} sm={2} sx={{ display: 'flex', justifyContent: { xs: 'flex-start', sm: 'flex-end' } }}>
              <Button size="small" variant="outlined" startIcon={<FileDownload />} onClick={exportCRMCsv}>
                Export CSV
              </Button>
            </Grid>
          </Grid>

          {/* Filter chips */}
          <Stack direction="row" spacing={0.75} mt={1.5} flexWrap="wrap" useFlexGap>
            <Chip
              label="All"
              size="small"
              color={!verifiedFilter && !warningsFilter ? 'primary' : 'default'}
              onClick={() => { setVerifiedFilter(''); setWarningsFilter(''); }}
            />
            <Chip
              label="Verified"
              size="small"
              color={verifiedFilter === 'yes' ? 'success' : 'default'}
              onClick={() => setVerifiedFilter(verifiedFilter === 'yes' ? '' : 'yes')}
            />
            <Chip
              label="Unverified"
              size="small"
              color={verifiedFilter === 'no' ? 'warning' : 'default'}
              onClick={() => setVerifiedFilter(verifiedFilter === 'no' ? '' : 'no')}
            />
            <Chip
              label="Has warnings"
              size="small"
              color={warningsFilter === 'yes' ? 'error' : 'default'}
              onClick={() => setWarningsFilter(warningsFilter === 'yes' ? '' : 'yes')}
            />
          </Stack>

          {/* Time range chips */}
          <Stack direction="row" spacing={0.75} mt={1} flexWrap="wrap" useFlexGap>
            {[['all', 'All Time'], ['1d', 'Today'], ['7d', '7 Days'], ['30d', '30 Days']].map(([val, label]) => (
              <Chip
                key={val}
                label={label}
                size="small"
                color={timeRange === val ? 'primary' : 'default'}
                onClick={() => setTimeRange(val)}
              />
            ))}
          </Stack>
        </CardContent>
      </Card>

      {/* Member table */}
      <Card>
        <CardContent sx={{ p: 0 }}>
          <Box sx={{ p: 2, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <Typography variant="subtitle2" fontWeight={600}>
              <People sx={{ fontSize: 16, mr: 0.5, verticalAlign: 'middle' }} />
              Members
            </Typography>
            <Typography variant="caption" color="text.secondary">{total} total</Typography>
          </Box>

          {loading ? (
            <Box sx={{ py: 6, textAlign: 'center' }}><CircularProgress /></Box>
          ) : members.length === 0 ? (
            <Box sx={{ py: 6, textAlign: 'center' }}>
              <Typography variant="body2" color="text.disabled">
                No members found. Make sure the bot is active in this group.
              </Typography>
            </Box>
          ) : (
            <TableContainer component={Paper} elevation={0} sx={{ bgcolor: 'transparent', overflowX: 'auto' }}>
              <Table size="small" sx={{ minWidth: isXs ? 0 : 560 }}>
                <TableHead>
                  <TableRow>
                    <TableCell sx={{ fontWeight: 600, fontSize: '0.72rem', color: 'text.secondary' }}>Member</TableCell>
                    <TableCell sx={{ fontWeight: 600, fontSize: '0.72rem', color: 'text.secondary' }}>Score</TableCell>
                    {!isXs && <TableCell align="right" sx={{ fontWeight: 600, fontSize: '0.72rem', color: 'text.secondary' }}>Msgs</TableCell>}
                    {!isXs && <TableCell align="right" sx={{ fontWeight: 600, fontSize: '0.72rem', color: 'text.secondary' }}>XP</TableCell>}
                    <TableCell align="right" sx={{ fontWeight: 600, fontSize: '0.72rem', color: 'text.secondary' }}>Warns</TableCell>
                    {!isXs && <TableCell sx={{ fontWeight: 600, fontSize: '0.72rem', color: 'text.secondary' }}>Tags</TableCell>}
                    {!isXs && <TableCell sx={{ fontWeight: 600, fontSize: '0.72rem', color: 'text.secondary' }}>Joined</TableCell>}
                  </TableRow>
                </TableHead>
                <TableBody>
                  {members.map(m => {
                    const name = m.first_name || m.username || `User ${m.telegram_user_id}`;
                    return (
                      <TableRow key={m.telegram_user_id} hover
                        sx={{ cursor: 'pointer' }}
                        onClick={() => handleMemberClick(m)}>
                        <TableCell>
                          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                            <MemberAvatar member={m} />
                            <Box>
                              <Typography variant="body2" fontWeight={600} noWrap sx={{ maxWidth: 140 }}>{name}</Typography>
                              {m.username && (
                                <Typography variant="caption" color="text.disabled">@{m.username}</Typography>
                              )}
                            </Box>
                            {m.is_admin && <Chip label="Admin" size="small" color="warning" sx={{ height: 16, fontSize: '0.6875rem' }} />}
                            {m.is_verified && <VerifiedUser sx={{ fontSize: 13, color: 'primary.main' }} />}
                          </Box>
                        </TableCell>
                        <TableCell sx={{ minWidth: isXs ? 90 : 130 }}>
                          <ScoreBar score={m.engagement_score} />
                        </TableCell>
                        {!isXs && (
                          <TableCell align="right">
                            <Typography variant="caption">{(m.message_count || 0).toLocaleString()}</Typography>
                          </TableCell>
                        )}
                        {!isXs && (
                          <TableCell align="right">
                            <Typography variant="caption">{m.xp || 0}</Typography>
                          </TableCell>
                        )}
                        <TableCell align="right">
                          {m.warnings > 0 && (
                            <Chip label={m.warnings} size="small" color="error" sx={{ height: 16, fontSize: '0.6875rem', fontWeight: 600 }} />
                          )}
                        </TableCell>
                        {!isXs && (
                          <TableCell>
                            <Stack direction="row" spacing={0.5} flexWrap="wrap">
                              {(m.crm_tags || []).map(t => (
                                <Chip key={t} label={t} size="small"
                                  color={TAG_COLORS[t] || 'default'}
                                  sx={{ height: 16, fontSize: '0.6875rem' }} />
                              ))}
                            </Stack>
                          </TableCell>
                        )}
                        {!isXs && (
                          <TableCell>
                            <Typography variant="caption" color="text.disabled">
                              {m.joined_at ? new Date(m.joined_at).toLocaleDateString() : '—'}
                            </Typography>
                          </TableCell>
                        )}
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </TableContainer>
          )}

          {pages > 1 && (
            <Box sx={{ display: 'flex', justifyContent: 'center', gap: 1, p: 2 }}>
              <Button size="small" disabled={page <= 1} onClick={() => fetchMembers(page - 1)}>Prev</Button>
              <Typography variant="caption" color="text.secondary" sx={{ alignSelf: 'center' }}>
                Page {page} of {pages}
              </Typography>
              <Button size="small" disabled={page >= pages} onClick={() => fetchMembers(page + 1)}>Next</Button>
            </Box>
          )}
        </CardContent>
      </Card>

      {/* Member drawer */}
      <MemberDrawer
        member={selectedMember}
        groupId={groupId}
        botId={botId}
        open={drawerOpen}
        onClose={closeDrawer}
        onUpdated={handleMemberUpdated}
      />
    </Box>
  );
}
