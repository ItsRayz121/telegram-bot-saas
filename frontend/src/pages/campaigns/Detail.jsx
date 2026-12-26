import React, { useCallback, useEffect, useState } from 'react';
import { Link as RouterLink, useLocation, useParams, useSearchParams } from 'react-router-dom';
import {
  Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, Menu, MenuItem, Paper, Stack, Tab, Tabs, Typography,
} from '@mui/material';
import { ArrowDropDown, OpenInNew } from '@mui/icons-material';
import { toast } from 'react-toastify';
import { EmptyNote, InsightError, Loading, Panel, StatGrid, StatTile, TrendChart } from '../../components/analytics/shared';
import KeyValueTable, { FactRow } from '../../components/KeyValueTable';
import { ClampedText } from '../../components/SimpleMarkdown';
import {
  GOAL_LABEL, ProgressBlock, SOURCE_LABEL, STATUS_LABEL, TypeChip, fmtTime, timeLeft, useWorkspace, usePolled,
} from './common';

const TABS = [['overview', 'Summary'], ['submissions', 'Submissions'], ['results', 'Results & rewards'], ['activity', 'Activity'], ['settings', 'Settings']];

const VERIFY_LABEL = { manual: 'Manual review', honor: 'Self-reported (one tap)', screenshot: 'Screenshot proof', link: 'Link check', x_api: 'Automatic on X', auto: 'Automatic (Telegram join)' };

const LIFECYCLE = (status) => [
  status !== 'active' && { action: 'publish', label: 'Publish / activate', note: 'Activates the campaign and posts it to the group.' },
  status === 'active' && { action: 'pause', label: 'Pause', note: 'Members can no longer submit until you reopen it.' },
  (status === 'paused' || status === 'closed') && { action: 'reopen', label: 'Reopen', note: 'Members can submit again.' },
  status !== 'closed' && status !== 'archived' && { action: 'close', label: 'Close', note: 'Stops new submissions. Existing submissions stay reviewable.' },
  status !== 'archived' && { action: 'archive', label: 'Archive', note: 'Hides it from the active list. Submissions and rewards are kept.' },
].filter(Boolean);

function OverviewTab({ campaign, sumState }) {
  const { data: s, loading, error, reload } = sumState;
  if (error && !s) return <InsightError message={error} onRetry={reload} />;
  const c = s?.counts;
  return (
    <Box>
      <StatGrid columns={{ xs: 'repeat(2, minmax(0, 1fr))', md: 'repeat(4, minmax(0, 1fr))' }} gap={1}>
        <StatTile label="Submitted" value={c?.submitted} loading={loading && !s} />
        <StatTile label="Pending review" value={c?.pending} loading={loading && !s} tone={c?.pending ? 'warning.main' : undefined} />
        <StatTile label="Approved" value={c?.approved} loading={loading && !s} />
        <StatTile label="Rejected" value={c?.rejected} loading={loading && !s} />
      </StatGrid>
      {s?.counts.flagged > 0 && <Alert severity="warning" sx={{ mb: 2 }}>{s.counts.flagged} possible duplicate{s.counts.flagged === 1 ? '' : 's'}.</Alert>}
      <Panel collapseId="campaign.details" defaultOpen title="Details">
        <KeyValueTable rows={[
          ['Description', campaign.description ? <ClampedText text={campaign.description} markdown /> : '—'],
          ['Task link', campaign.task_url ? <Box component="a" href={campaign.task_url} target="_blank" rel="noopener noreferrer" sx={{ color: 'primary.main', display: 'block', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{campaign.task_url}</Box> : '—'],
          ['Platform', campaign.platform || '—'],
          ['Verification', campaign.type === 'raid' ? (campaign.settings?.auto_verify_x ? 'Automatic on X' : 'Manual review') : (VERIFY_LABEL[campaign.verification_mode] || campaign.verification_mode)],
          ['Limit', campaign.max_participants ? `${campaign.max_participants} people` : 'No limit'],
          ['Per person', campaign.one_per_user ? 'One submission' : 'Several submissions'],
          ['Tasks', campaign.tasks?.length ? campaign.tasks.map((t, n) => <Box key={t.id || n}>{n + 1}. {t.title}</Box>) : 'Single task'],
        ]} />
      </Panel>
      <Panel collapseId="campaign.rewards" defaultOpen title="Rewards"
        subtitle={s?.rewards.note || 'XP is granted once per approved submission. Reward descriptions are free text; no payments are recorded.'}>
        <KeyValueTable rows={[
          ['XP per approval', (s?.rewards?.xp_per_approval ?? campaign.reward_xp) || 0],
          ['Reward', campaign.reward_label || '—'],
          ['Credited', s ? `${s.rewards.submissions_rewarded} submission${s.rewards.submissions_rewarded === 1 ? '' : 's'}` : '…'],
        ]} />
      </Panel>
      <Panel collapseId="campaign.activity" title="Activity, last 30 days">
        <TrendChart series={s?.series || []} height={170}
          keys={[{ key: 'submitted', label: 'New submissions', color: '#4a9ff5' }, { key: 'decisions', label: 'Review decisions', color: '#4cc38a' }]}
          emptyText={loading && !s ? 'Loading…' : 'No activity in the last 30 days.'} />
      </Panel>
      <Panel collapseId="campaign.progress" title="Progress"
        subtitle={`Action goals count verified actions (${Object.values(GOAL_LABEL).join(', ')}). The participant limit counts approved people.`}>
        {s && (s.progress.participants || s.progress.actions)
          ? <ProgressBlock progress={s.progress} />
          : <Typography variant="body2" color="text.secondary">No limit or goals set.</Typography>}
      </Panel>
      <Panel collapseId="campaign.approvals" title="How submissions were approved">
        <KeyValueTable labelWidth="70%" rows={[
          ...Object.entries(s?.verification_sources || {}).map(([k, v]) => [SOURCE_LABEL[k] || k, v]),
          ['People who submitted', s?.people.submitted_unique ?? '…'],
          ['People approved', s?.people.approved_unique ?? '…'],
          s?.oldest_pending_hours != null && ['Oldest waiting', `${s.oldest_pending_hours}h`],
        ]} />
      </Panel>
    </Box>
  );
}

function ActivityTab({ ws, campaignId }) {
  const { data, loading, error, reload } = usePolled(() => ws.api.activity(campaignId), [ws.api, campaignId, ws.tick], { intervalMs: 0 });
  if (error && !data) return <InsightError message={error} onRetry={reload} />;
  if (loading && !data) return <Loading />;
  const label = { submitted: 'Submitted', approved: 'Approved', rejected: 'Rejected', posted: `Posted to the ${ws.noun}` };
  return (
    <Panel collapseId="campaign.history" defaultOpen title="History" subtitle="When submissions arrived and when they were decided. Edits to the campaign itself aren't logged.">
      {data.events.length === 0 ? <EmptyNote>Nothing has happened yet.</EmptyNote> : (
        <Stack component="ol" spacing={0} sx={{ listStyle: 'none', m: 0, p: 0 }}>
          {data.events.map((e, i) => (
            <Box component="li" key={`${e.kind}-${e.submission_id || 'p'}-${i}`} sx={{ display: 'flex', gap: 1.5, py: 1, borderTop: i ? '1px solid' : 'none', borderColor: 'divider', flexWrap: 'wrap' }}>
              <Typography variant="caption" color="text.secondary" sx={{ width: { sm: 190 }, flexShrink: 0 }}>{fmtTime(e.at, ws.tz)}</Typography>
              <Box sx={{ minWidth: 0 }}>
                <Typography variant="body2">
                  <strong>{label[e.kind] || e.kind}</strong>{e.who ? ` · ${e.who}` : ''}{e.by ? ` · by ${e.by}` : ''}
                </Typography>
                {e.reason && <Typography variant="caption" color="text.secondary" sx={{ wordBreak: 'break-word' }}>Reason: {e.reason}</Typography>}
              </Box>
            </Box>
          ))}
        </Stack>
      )}
    </Panel>
  );
}

export default function Detail() {
  const ws = useWorkspace();
  const { campaignId: raw } = useParams();
  const campaignId = parseInt(raw, 10);
  const location = useLocation();
  const [sp, setSp] = useSearchParams();
  const tab = TABS.some(([k]) => k === sp.get('tab')) ? sp.get('tab') : 'overview';
  const [state, setState] = useState({ loading: true, campaign: null, error: null });
  const [menu, setMenu] = useState(null);
  const [confirm, setConfirm] = useState(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    setState((s) => ({ ...s, loading: true, error: null }));
    return ws.api.get(campaignId)
      .then((r) => setState({ loading: false, campaign: r.data.campaign, error: null }))
      .catch((e) => setState({ loading: false, campaign: null, error: e.response?.status === 404 ? `This campaign does not exist in this ${ws.noun}.` : 'Could not load this campaign.' }));
  }, [ws.api, ws.noun, campaignId]);
  useEffect(() => { if (ws.ready) load(); }, [load, ws.ready, ws.tick]);

  const sumState = usePolled(() => ws.api.summary(campaignId), [ws.api, campaignId, ws.tick], { enabled: ws.ready && tab === 'overview', intervalMs: 60000 });

  const { campaign: c } = state;
  const setTab = (t) => { const n = new URLSearchParams(sp); n.set('tab', t); setSp(n, { replace: true, state: location.state }); };

  const runLifecycle = async (l) => {
    setBusy(true);
    try {
      await ws.api.update(campaignId, { action: l.action });
      toast.success(`Campaign ${l.action === 'publish' ? 'published' : `${l.action}${l.action.endsWith('e') ? 'd' : 'ed'}`}`);
      setConfirm(null);
      ws.bump();
    } catch (e) {
      toast.error(e.response?.data?.error || `Could not ${l.action} - nothing was changed`);
    } finally {
      setBusy(false);
    }
  };

  if (state.error) {
    return <Alert severity="error" action={<Button color="inherit" size="small" component={RouterLink} to={ws.paths.list}>All campaigns</Button>}>{state.error}</Alert>;
  }
  if (!c) return <Loading label="Loading campaign…" />;
  const postUrl = ws.postUrl(c);
  const lifecycle = LIFECYCLE(c.status);
  const day = (ts) => fmtTime(ts, ws.tz, { hour: undefined, minute: undefined });

  return (
    <Box>
      <Paper variant="outlined" sx={{ p: { xs: 1.25, sm: 2 }, mb: 1.5, borderRadius: 2 }}>
        <ClampedText key={c.id} text={c.title} lines={2} component="h2" variant="h6" more="Full title" less="Shorter" sx={{ fontWeight: 600, lineHeight: 1.3, fontSize: { xs: '1rem', sm: '1.25rem' } }} />
        <FactRow sx={{ mt: 1 }} cells={[
          ['Status', STATUS_LABEL[c.status] || c.status, c.status === 'active' ? 'success.main' : undefined],
          ['Created', day(c.created_at)],
          [timeLeft(c.ends_at) === 'ended' ? 'Ended' : 'Ends', c.ends_at ? day(c.ends_at) : 'No deadline'],
        ]} />
        <Box sx={{ display: 'flex', gap: 0.75, alignItems: 'center', mt: 1, minWidth: 0 }}>
          <ws.ui.PostStatus c={c} onChanged={() => ws.bump()} />
          <Box sx={{ display: { xs: 'none', sm: 'flex' }, gap: 0.75 }}>
            <TypeChip type={c.type} />
            {c.is_multitask && <Chip size="small" variant="outlined" label={`${c.tasks.length} task${c.tasks.length === 1 ? '' : 's'}`} />}
          </Box>
          <Box sx={{ flex: 1 }} />
          {postUrl && <Button size="small" href={postUrl} target="_blank" rel="noopener noreferrer" aria-label={`View post on ${ws.postName}`} endIcon={<OpenInNew fontSize="small" />} sx={{ whiteSpace: 'nowrap' }}>View post</Button>}
          {!ws.isViewer && lifecycle.length > 0 && (
            <>
              <Button size="small" variant="outlined" aria-label="Campaign actions" endIcon={<ArrowDropDown />} onClick={(e) => setMenu(e.currentTarget)} disabled={busy}>Actions</Button>
              <Menu anchorEl={menu} open={!!menu} onClose={() => setMenu(null)}>
                {lifecycle.map((l) => <MenuItem key={l.action} onClick={() => { setMenu(null); setConfirm(l); }}>{l.label}</MenuItem>)}
              </Menu>
            </>
          )}
        </Box>
        {c.post_status === 'failed' && <Alert severity="error" sx={{ mt: 1.5 }}>{ws.noun === 'server' ? 'Server' : 'Group'} post failed: {c.post_error || 'unknown error'}. Use the retry button next to the post status.</Alert>}
        {c.status === 'active' && c.post_status === 'none' && <Alert severity="warning" sx={{ mt: 1.5 }}>This campaign is active but hasn't been posted to the {ws.noun} yet. Use the post button next to the status.</Alert>}
      </Paper>

      <Tabs value={tab} onChange={(_, v) => setTab(v)} variant="scrollable" scrollButtons="auto" aria-label="Campaign sections"
        sx={{ borderBottom: 1, borderColor: 'divider', mb: 1.5, minHeight: 40, '& .MuiTab-root': { minHeight: 40, py: 0.5 } }}>
        {TABS.map(([k, l]) => <Tab key={k} value={k} label={l} sx={{ textTransform: 'none', fontWeight: 600 }} />)}
      </Tabs>

      {tab === 'overview' && <OverviewTab campaign={c} sumState={sumState} />}
      {tab === 'submissions' && <ws.ui.Manage page view="submissions" campaignId={campaignId} onChanged={ws.bump} />}
      {tab === 'results' && <ws.ui.Manage page view="results" campaignId={campaignId} onChanged={ws.bump} />}
      {tab === 'activity' && <ActivityTab ws={ws} campaignId={campaignId} />}
      {tab === 'settings' && (
        ws.isViewer ? <Alert severity="info">View-only access: campaign settings can't be changed.</Alert> : (
          <ws.ui.Edit page campaign={c} isPaid={ws.isPaid}
            hasSubmissions={(c.submissions_total ?? 1) > 0}
            onClose={() => setTab('overview')}
            onSaved={() => { setTab('overview'); ws.bump(); }} />
        )
      )}

      <Dialog open={!!confirm} onClose={() => !busy && setConfirm(null)} maxWidth="xs" fullWidth aria-labelledby="lc-title">
        <DialogTitle id="lc-title">{confirm?.label}?</DialogTitle>
        <DialogContent><Typography variant="body2" color="text.secondary">{confirm?.note}</Typography></DialogContent>
        <DialogActions>
          <Button onClick={() => setConfirm(null)} disabled={busy}>Cancel</Button>
          <Button variant="contained" color={confirm?.action === 'archive' || confirm?.action === 'close' ? 'warning' : 'primary'} onClick={() => runLifecycle(confirm)} disabled={busy}>{confirm?.label}</Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}
