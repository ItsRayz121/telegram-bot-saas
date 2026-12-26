import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { Link as RouterLink } from 'react-router-dom';
import { Box, Button, Chip, LinearProgress, Paper, Typography } from '@mui/material';
import { FactRow } from '../../components/KeyValueTable';

// ── labels (never show raw enum values) ───────────────────────────────────────
export const STATUS_LABEL = { draft: 'Draft', active: 'Active', paused: 'Paused', closed: 'Closed', archived: 'Archived' };
export const STATUS_COLOR = { draft: 'default', active: 'success', paused: 'warning', closed: 'default', archived: 'default' };
export const SUB_LABEL = { pending: 'Pending review', verified: 'Approved', rejected: 'Rejected' };
export const SUB_COLOR = { pending: 'warning', verified: 'success', rejected: 'error' };
export const TYPE_LABEL = {
  social_task: 'Social task', proof_collection: 'Proof collection', content_submission: 'Content submission',
  giveaway: 'Giveaway', raid: 'Twitter raid',
};
export const SOURCE_LABEL = {
  admin: 'Approved by an administrator', api: 'Verified automatically via API', self_reported: 'Self-reported (honor-based)',
  telegram_auto: 'Verified automatically (Telegram)', link_check: 'Link check', automatic: 'Automatic',
};
export const POST_LABEL = { posted: 'Posted to group', failed: 'Post failed', posting: 'Posting…', none: 'Not posted' };
export const GOAL_LABEL = { likes: 'Likes', retweets: 'Reposts', comments: 'Comments', quotes: 'Quotes', follows: 'Follows' };

// ── time (server timestamps are UTC without a zone suffix) ────────────────────
export function fmtTime(ts, tz, opts) {
  if (!ts) return '—';
  const d = new Date(/(Z|[+-]\d\d:?\d\d)$/.test(ts) ? ts : `${ts}Z`);
  try {
    return d.toLocaleString([], { month: 'short', day: 'numeric', year: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: tz || undefined, ...opts });
  } catch {
    return d.toLocaleString();
  }
}

export function timeLeft(ts) {
  if (!ts) return null;
  const ms = new Date(/(Z|[+-]\d\d:?\d\d)$/.test(ts) ? ts : `${ts}Z`).getTime() - Date.now();
  if (ms <= 0) return 'ended';
  const h = ms / 3600000;
  if (h >= 48) return `${Math.floor(h / 24)} days left`;
  if (h >= 1) return `${Math.floor(h)}h left`;
  return `${Math.max(1, Math.floor(ms / 60000))}m left`;
}

// ── workspace context: the current group is the boundary ──────────────────────
// The pages in this folder are shared by Telegizer (groups) and Guildizer (servers). Everything
// platform-specific reaches them through this context: `api` (data calls), `ui` (the create /
// manage / edit forms), `paths` and a few labels. Telegizer's provider is below; Guildizer's is
// pages/guildizer/campaigns/GuildizerWorkspace.js.
export const WorkspaceContext = createContext(null);
const Ctx = WorkspaceContext;
export const useWorkspace = () => useContext(Ctx);


/**
 * Loads data and refreshes it modestly (default every 60s, only while the tab is
 * visible). Exposes when it was last fetched and whether the last refresh failed,
 * so the UI can say so honestly instead of implying anything is "live".
 */
export function usePolled(fetcher, deps, { intervalMs = 60000, enabled = true } = {}) {
  const [state, setState] = useState({ data: null, loading: enabled, error: null, at: null, stale: false });
  const seq = useRef(0);
  const fetchRef = useRef(fetcher);
  fetchRef.current = fetcher;
  const load = useCallback((quiet) => {
    if (!enabled) return Promise.resolve();
    const my = ++seq.current;
    if (!quiet) setState((s) => ({ ...s, loading: true, error: null }));
    return fetchRef.current()
      .then((r) => { if (my === seq.current) setState({ data: r.data, loading: false, error: null, at: new Date(), stale: false }); })
      .catch((e) => {
        if (my === seq.current) {
          setState((s) => ({ ...s, loading: false, error: e?.response?.data?.error || 'Could not load this view', stale: !!s.data }));
        }
      });
  }, [enabled]);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { load(false); }, [...deps, enabled]);
  useEffect(() => {
    if (!enabled || !intervalMs) return undefined;
    const t = setInterval(() => { if (document.visibilityState === 'visible') load(true); }, intervalMs);
    return () => clearInterval(t);
  }, [enabled, intervalMs, load]);
  return { ...state, reload: () => load(false) };
}

/** Silent while the numbers are current (the header has Refresh); speaks up only when a refresh failed. */
export function Freshness({ at, stale, tz }) {
  if (!stale) return null;
  return (
    <Typography variant="caption" color="warning.main" role="status" sx={{ display: 'block', mb: 1 }}>
      Couldn't refresh. Showing data from {at ? fmtTime(at.toISOString(), tz, { year: undefined }) : 'earlier'}.
    </Typography>
  );
}

export function TypeChip({ type }) {
  return <Chip size="small" variant="outlined" label={TYPE_LABEL[type] || type} />;
}
export function StatusChip({ status }) {
  return <Chip size="small" color={STATUS_COLOR[status] || 'default'} variant={status === 'active' ? 'filled' : 'outlined'} label={STATUS_LABEL[status] || status} />;
}

/** A progress bar that always says what it measures. */
export function LabeledProgress({ label, done, target, unit }) {
  const pct = Math.min(100, Math.round((done / target) * 100));
  return (
    <Box sx={{ minWidth: 0 }}>
      <Box sx={{ display: 'flex', justifyContent: 'space-between', gap: 1 }}>
        <Typography variant="caption" color="text.secondary" noWrap>{label}</Typography>
        <Typography variant="caption" fontWeight={600}>{done.toLocaleString()} / {target.toLocaleString()}{unit ? ` ${unit}` : ''}</Typography>
      </Box>
      <LinearProgress variant="determinate" value={pct} aria-label={`${label}: ${done} of ${target}`} sx={{ height: 6, borderRadius: 3 }} />
    </Box>
  );
}

export function ProgressBlock({ progress }) {
  if (!progress) return null;
  const rows = [];
  if (progress.participants) {
    rows.push(<LabeledProgress key="p" label="Approved people vs participant limit" done={progress.participants.done} target={progress.participants.target} />);
  }
  (progress.actions || []).forEach((a) => {
    rows.push(<LabeledProgress key={a.goal} label={`${GOAL_LABEL[a.goal] || a.goal} (verified)`} done={a.done} target={a.target} />);
  });
  if (!rows.length) return null;
  return <Box sx={{ display: 'grid', gap: 0.75 }}>{rows}</Box>;
}

/** One campaign as a small table: title, type and status, deadline, then the counts. */
export function CampaignCard({ c, ws, from }) {
  const link = { component: RouterLink, to: ws.paths.detail(c.id), state: from ? { from } : undefined };
  return (
    <Paper variant="outlined" sx={{ p: 1.25, borderRadius: 2, minWidth: 0 }}>
      <Box sx={{ display: 'flex', alignItems: 'flex-start', gap: 1 }}>
        <Typography {...link} variant="body2" title={c.title}
          sx={{ flex: 1, minWidth: 0, color: 'text.primary', textDecoration: 'none', fontWeight: 600, overflowWrap: 'anywhere', display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden', '&:hover': { textDecoration: 'underline' } }}>
          {c.title}
        </Typography>
        <Button {...link} size="small" variant="outlined" aria-label={`Open ${c.title}`} sx={{ flexShrink: 0, py: 0.125, minWidth: 0 }}>Open</Button>
      </Box>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, my: 0.75, minWidth: 0 }}>
        <TypeChip type={c.type} /> <StatusChip status={c.status} />
        <Typography variant="caption" color="text.secondary" noWrap title={c.ends_at ? fmtTime(c.ends_at, ws.tz) : undefined} sx={{ ml: 'auto', minWidth: 0 }}>
          {c.ends_at ? (timeLeft(c.ends_at) === 'ended' ? `Ended ${fmtTime(c.ends_at, ws.tz, { year: undefined, hour: undefined, minute: undefined })}` : timeLeft(c.ends_at)) : 'No deadline'}
        </Typography>
      </Box>
      <FactRow cells={[['Submitted', c.submitted], ['Approved', c.approved], ['Pending', c.pending, c.pending ? 'warning.main' : undefined]]} />
      {c.post_status === 'failed' && <Typography variant="caption" color="error.main" sx={{ display: 'block', mt: 0.5 }}>{ws.noun === 'server' ? 'Server' : 'Group'} post failed</Typography>}
    </Paper>
  );
}
