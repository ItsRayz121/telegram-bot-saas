import React, { useState } from 'react';
import {
  Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, Typography, useMediaQuery,
} from '@mui/material';
import { Close } from '@mui/icons-material';
import KeyValueTable, { FactRow } from './KeyValueTable';

const accounts = (n) => `${n} account${n === 1 ? '' : 's'}`;

/** One line in the raid settings once false alarms made the bot more patient. */
export function RaidLearned({ extra }) {
  if (!extra) return null;
  return (
    <Typography variant="body2" color="text.secondary" sx={{ mt: 2 }}>
      Learned from false alarms: raid mode now waits for {extra} more account{extra === 1 ? '' : 's'} than set above.
    </Typography>
  );
}

/**
 * Why raid mode switched on, and whether that was right.
 * event: { id, at, message, metadata }, review(id, verdict) -> { verdict, extra, max, metadata }.
 */
export default function RaidReview({ event, review, onClose, fmt }) {
  const phone = useMediaQuery('(max-width:599.95px)');
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  if (!event) return null;
  const meta = result?.metadata || event.metadata || {};
  const raid = meta.raid || null;
  const verdict = result ? result.verdict : meta.verdict;

  const send = async (v) => {
    setBusy(true); setError('');
    try { setResult(await review(event.id, v)); } catch { setError('Could not save. Try again.'); } finally { setBusy(false); }
  };

  return (
    <Dialog open onClose={onClose} fullScreen={phone} fullWidth maxWidth="sm" aria-labelledby="raid-title">
      <DialogTitle id="raid-title" sx={{ display: 'flex', alignItems: 'center', pr: 1 }}>
        <Box component="span" sx={{ flex: 1 }}>Raid mode activated</Box>
        <IconButton onClick={onClose} aria-label="Close"><Close /></IconButton>
      </DialogTitle>
      <DialogContent dividers>
        {error && <Alert severity="error" sx={{ mb: 1.5 }}>{error}</Alert>}
        {!raid ? (
          <Typography variant="body2" color="text.secondary">
            {fmt(event.at)}. The details behind this alarm weren&apos;t saved. New alarms show the accounts and the message.
          </Typography>
        ) : (
          <>
            <Typography variant="body2" sx={{ mb: 1.5 }}>
              {accounts(raid.count)} {raid.kind === 'same_text' ? 'posted the same message' : 'broke the spam rules'} within {raid.window} seconds.
            </Typography>
            <FactRow cells={[['Accounts', raid.count], ['Alarm at', raid.needed], ['Lockdown', `${raid.minutes} min`]]} />
            <KeyValueTable sx={{ mt: 1.5 }} labelWidth={{ xs: 96, sm: 130 }} rows={[
              ['When', fmt(event.at)],
              raid.rules?.length > 0 && ['Rules', raid.rules.join(', ')],
              raid.sample && [raid.kind === 'same_text' ? 'Message' : 'Example', raid.sample],
              raid.accounts?.length > 0 && ['Who', raid.accounts.map((a) => a.name || `ID ${a.id}`).join(', ')],
            ]} />
          </>
        )}
        {verdict === 'false' && (
          <Alert severity="info" sx={{ mt: 2 }}
            action={<Button color="inherit" size="small" disabled={busy} onClick={() => send(null)}>Undo</Button>}>
            Marked as a false alarm. The lockdown is over
            {meta.raised ? ' and the next alarm needs 1 more account.' : '. The bot already waits for as many extra accounts as it may.'}
            {' '}People it muted get their voice back when their timer ends.
          </Alert>
        )}
        {verdict === 'real' && (
          <Alert severity="success" sx={{ mt: 2 }}
            action={<Button color="inherit" size="small" disabled={busy} onClick={() => send(null)}>Undo</Button>}>
            Marked as a real raid. Nothing changes.
          </Alert>
        )}
      </DialogContent>
      {!verdict && (
        <DialogActions sx={{ px: 3, py: 1.5, gap: 1, '& > *': { flex: 1, m: '0 !important' } }}>
          <Button variant="outlined" disabled={busy} onClick={() => send('false')}>False alarm</Button>
          <Button variant="contained" disabled={busy} onClick={() => send('real')}>Real raid</Button>
        </DialogActions>
      )}
    </Dialog>
  );
}
