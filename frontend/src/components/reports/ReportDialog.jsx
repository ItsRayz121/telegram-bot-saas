import React, { useEffect, useState } from 'react';
import {
  Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, Link, Skeleton, Stack, Typography, useMediaQuery,
} from '@mui/material';
import { Close, OpenInNew } from '@mui/icons-material';
import { FactRow } from '../KeyValueTable';
import StatusChip from '../StatusChip';
import { STATE, xpText } from './reportState';

/**
 * One report: who, why, what the reported person wrote lately, and the verdict.
 * load(id) -> { report, reward_xp, penalty_xp, xp_on }, decide(good) saves the verdict.
 */
export default function ReportDialog({ id, load, decide, onClose, fmt }) {
  const phone = useMediaQuery('(max-width:599.95px)');
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    setData(null); setError('');
    if (id) load(id).then((d) => live && setData(d)).catch(() => live && setError('Could not load this report.'));
    return () => { live = false; };
    // load is recreated on every render of the page; the id is what matters.
    /* eslint-disable-next-line */
  }, [id]);

  const press = async (good) => {
    setBusy(true); setError('');
    try {
      const report = await decide(id, good);
      setData((d) => ({ ...d, report: { ...d.report, ...report } }));
    } catch (err) {
      setError(err?.response?.status === 409 ? 'Someone already reviewed this report.' : 'Could not save. Try again.');
    } finally { setBusy(false); }
  };

  const r = data?.report;
  const st = r && STATE[r.state];
  const messages = r?.details?.messages || [];
  const xpNote = data && (data.xp_on
    ? `Good report: ${xpText(data.reward_xp, 'the reporter', data.penalty_xp, r.target)}. False report: no XP changes.`
    : 'Levels are off here, so a verdict changes no XP.');

  return (
    <Dialog open={!!id} onClose={onClose} fullScreen={phone} fullWidth maxWidth="sm" aria-labelledby="report-title">
      <DialogTitle id="report-title" sx={{ display: 'flex', alignItems: 'center', gap: 1, pr: 1 }}>
        <Box component="span" sx={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
          {r ? `Report about ${r.target}` : 'Report'}
        </Box>
        {st && <StatusChip status={r.state === 'open' || r.state === 'good' ? st.label : null} />}
        <IconButton onClick={onClose} aria-label="Close"><Close /></IconButton>
      </DialogTitle>
      <DialogContent dividers>
        {error && <Alert severity="error" sx={{ mb: 1.5 }}>{error}</Alert>}
        {!r && !error && <Stack spacing={1}><Skeleton variant="rounded" height={52} /><Skeleton variant="rounded" height={140} /></Stack>}
        {r && (
          <>
            <FactRow cells={[['Reported by', r.reporter], ['Date', fmt(r.at)], ['Times reported', r.times_reported ?? 1]]} />
            <Typography variant="subtitle2" sx={{ mt: 2 }}>Why</Typography>
            <Typography variant="body2" sx={{ overflowWrap: 'anywhere' }}>{r.reason || 'No reason given'}</Typography>
            <Box sx={{ display: 'flex', alignItems: 'center', mt: 2, mb: 0.5 }}>
              <Typography variant="subtitle2" sx={{ flex: 1 }}>Latest messages</Typography>
              {r.details?.link && (
                <Link href={r.details.link} target="_blank" rel="noreferrer" variant="body2"
                  sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.5 }}>
                  Open in chat <OpenInNew sx={{ fontSize: 14 }} />
                </Link>
              )}
            </Box>
            {messages.length === 0 ? (
              <Typography variant="body2" color="text.secondary">
                No messages were saved with this report. New reports keep the last 4 for 30 days.
              </Typography>
            ) : (
              <Box sx={{ border: 1, borderColor: 'divider', borderRadius: 1.5, overflow: 'hidden' }}>
                {messages.map((m, i) => (
                  <Box key={m.id} sx={{ px: 1.25, py: 1, borderTop: i ? '1px solid' : 0, borderColor: 'divider', bgcolor: m.reported ? 'action.selected' : undefined }}>
                    <Typography variant="body2" sx={{ overflowWrap: 'anywhere', whiteSpace: 'pre-wrap' }}>{m.text}</Typography>
                    <Typography variant="caption" color="text.secondary">
                      {fmt(m.at)}{m.reported && <Box component="span" sx={{ color: 'warning.main', fontWeight: 600 }}> · reported message</Box>}
                    </Typography>
                  </Box>
                ))}
              </Box>
            )}
            <Typography variant="caption" color="text.secondary" component="p" sx={{ mt: 2, mb: 0 }}>
              {r.state === 'open' ? xpNote : `${st.done}${r.reward || r.penalty ? ` ${xpText(r.reward, r.reporter, r.penalty, r.target)}.` : ''}`}
            </Typography>
          </>
        )}
      </DialogContent>
      {r?.state === 'open' && (
        <DialogActions sx={{ px: 3, py: 1.5, gap: 1, '& > *': { flex: 1, m: '0 !important' } }}>
          <Button variant="outlined" disabled={busy} onClick={() => press(false)}>False report</Button>
          <Button variant="contained" disabled={busy} onClick={() => press(true)}>Good report</Button>
        </DialogActions>
      )}
    </Dialog>
  );
}
