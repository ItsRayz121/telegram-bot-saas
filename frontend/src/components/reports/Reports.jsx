import React, { useCallback, useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  Alert, Box, Button, Container, Dialog, IconButton, Skeleton, Tab, Tabs, Toolbar, Typography,
} from '@mui/material';
import { ArrowBack, ChevronRight, Refresh } from '@mui/icons-material';
import ReportDialog from './ReportDialog';
import { STATE } from './reportState';

const PREVIEW = 6;
const PAGE = 25;

function ReportRow({ r, onOpen, fmt, first }) {
  const st = STATE[r.state];
  return (
    <Box
      component="button" type="button" onClick={() => onOpen(r.id)}
      sx={{
        all: 'unset', boxSizing: 'border-box', cursor: 'pointer', width: '100%', display: 'flex', alignItems: 'center', gap: 1.25,
        px: 1.25, py: 1, minWidth: 0, borderTop: first ? 0 : '1px solid', borderColor: 'divider',
        '&:hover': { bgcolor: 'action.hover' },
        '&:focus-visible': { outline: 2, outlineStyle: 'solid', outlineColor: 'primary.main', outlineOffset: -2 },
      }}
    >
      <Box aria-hidden sx={{ width: 8, height: 8, borderRadius: '50%', flexShrink: 0, bgcolor: st.color }} />
      <Box sx={{ flex: 1, minWidth: 0 }}>
        <Box sx={{ display: 'flex', gap: 1, alignItems: 'baseline', minWidth: 0 }}>
          <Typography variant="body2" fontWeight={600} noWrap sx={{ flex: 1, minWidth: 0 }}>{r.target}</Typography>
          <Typography variant="caption" color="text.secondary" sx={{ whiteSpace: 'nowrap' }}>{fmt(r.at)}</Typography>
        </Box>
        <Typography variant="caption" color="text.secondary" noWrap component="div">
          {st.label} · by {r.reporter}{r.reason ? ` · ${r.reason}` : ''}
        </Typography>
      </Box>
      <ChevronRight sx={{ fontSize: 18, color: 'text.disabled', flexShrink: 0 }} />
    </Box>
  );
}

function ReportList({ rows, onOpen, fmt }) {
  return (
    <Box sx={{ border: 1, borderColor: 'divider', borderRadius: 1.5, overflow: 'hidden' }}>
      {rows.map((r, i) => <ReportRow key={r.id} r={r} onOpen={onOpen} fmt={fmt} first={i === 0} />)}
    </Box>
  );
}

function AllReports({ api, onOpen, onClose, fmt, version }) {
  const [status, setStatus] = useState('open');
  const [state, setState] = useState({ rows: null, total: 0, error: false });
  const [count, setCount] = useState(PAGE);

  useEffect(() => {
    let live = true;
    api.list({ status, limit: Math.min(count, 100) })
      .then((d) => live && setState({ rows: d.reports, total: d.total, error: false }))
      .catch(() => live && setState((s) => ({ ...s, rows: s.rows || [], error: true })));
    return () => { live = false; };
    /* eslint-disable-next-line */
  }, [status, count, version]);

  return (
    <Dialog open fullScreen onClose={onClose} aria-labelledby="all-reports-title">
      <Toolbar sx={{ borderBottom: 1, borderColor: 'divider', gap: 1 }}>
        <IconButton edge="start" onClick={onClose} aria-label="Back"><ArrowBack /></IconButton>
        <Typography id="all-reports-title" variant="h6" component="h1">Reports</Typography>
      </Toolbar>
      <Container maxWidth="md" sx={{ py: 2 }}>
        <Tabs value={status} onChange={(_, v) => { setState({ rows: null, total: 0, error: false }); setCount(PAGE); setStatus(v); }} sx={{ mb: 1.5 }}>
          <Tab value="open" label="Open" />
          <Tab value="all" label="All" />
        </Tabs>
        {state.error && <Alert severity="error" sx={{ mb: 1.5 }}>Could not load the reports. Try again.</Alert>}
        {!state.rows ? <Skeleton variant="rounded" height={240} /> : (
          <>
            {state.rows.length > 0
              ? <ReportList rows={state.rows} onOpen={onOpen} fmt={fmt} />
              : !state.error && <Typography color="text.secondary">{status === 'open' ? 'No open reports.' : 'No reports yet.'}</Typography>}
            {state.rows.length < state.total && (count < 100
              ? <Button fullWidth sx={{ mt: 1 }} onClick={() => setCount((c) => c + PAGE)}>Load more ({state.total - state.rows.length} left)</Button>
              : <Typography variant="caption" color="text.secondary" component="p" sx={{ mt: 1 }}>Showing the newest 100 of {state.total}.</Typography>)}
          </>
        )}
      </Container>
    </Dialog>
  );
}

/**
 * The reports card on both products: the latest 6, one report on tap, all of them as a page.
 *
 * api: { list({ status, limit }) -> { reports, total, open }, get(id), review(id, good) }, already
 *      in the shape of reportState.js. Card: the product's collapsible card. fmt(ts) formats a time.
 */
export default function Reports({ api, Card, cardId, fmt }) {
  const [params, setParams] = useSearchParams();
  const [data, setData] = useState(null);
  const [error, setError] = useState(false);
  const [openId, setOpenId] = useState(null);
  const [version, setVersion] = useState(0);
  const showAll = params.get('reports') === 'all';

  const load = useCallback(() => api.list({ status: 'all', limit: PREVIEW })
    .then((d) => { setData(d); setError(false); }).catch(() => setError(true)), [api]);

  useEffect(() => { load(); }, [load]);
  // New reports show up on their own while the page is in view.
  useEffect(() => {
    const tick = () => { if (document.visibilityState === 'visible') load(); };
    const timer = setInterval(tick, 30000);
    document.addEventListener('visibilitychange', tick);
    return () => { clearInterval(timer); document.removeEventListener('visibilitychange', tick); };
  }, [load]);

  const setAll = (on) => setParams((p) => {
    const next = new URLSearchParams(p);
    if (on) next.set('reports', 'all'); else next.delete('reports');
    return next;
  }, { replace: !on });

  const decide = async (id, good) => {
    const report = await api.review(id, good);
    load();
    setVersion((v) => v + 1);
    return report;
  };

  return (
    <>
      <Card
        id={cardId} title="Reported messages" defaultOpen
        status={data?.open ? `${data.open} open` : null}
        help="Open a report to see why it was made and what the person wrote lately. Mark it good or false: a good report can give the reporter XP and take XP from the reported person. The amounts are in Reports settings."
        action={<IconButton size="small" onClick={load} aria-label="Refresh reports"><Refresh fontSize="small" /></IconButton>}
      >
        {error && !data && <Alert severity="error">Could not load the reports. Try again.</Alert>}
        {!data && !error && <Skeleton variant="rounded" height={160} />}
        {data && data.reports.length === 0 && <Typography variant="body2" color="text.secondary">No reports yet.</Typography>}
        {data && data.reports.length > 0 && <ReportList rows={data.reports} onOpen={setOpenId} fmt={fmt} />}
        {data && data.total > data.reports.length && (
          <Button fullWidth size="small" sx={{ mt: 1 }} onClick={() => setAll(true)}>See more ({data.total})</Button>
        )}
      </Card>
      {showAll && <AllReports api={api} onOpen={setOpenId} onClose={() => setAll(false)} fmt={fmt} version={version} />}
      <ReportDialog id={openId} load={api.get} decide={decide} onClose={() => setOpenId(null)} fmt={fmt} />
    </>
  );
}
