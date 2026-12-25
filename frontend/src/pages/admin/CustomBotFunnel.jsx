import React, { useEffect, useState } from 'react';
import {
  Box, Button, Card, CardContent, LinearProgress, Stack, ToggleButton, ToggleButtonGroup, Typography,
} from '@mui/material';
import { admin } from '../../services/api';

const PERIODS = [[30, '30 days'], [90, '90 days'], [0, 'All time']];
const share = (n, of) => (of > 0 ? `${Math.round((n / of) * 100)}%` : '–');

function Row({ label, value, of, ofLabel, max, indent }) {
  return (
    <Box sx={{ pl: indent ? 2 : 0 }}>
      <Stack direction="row" justifyContent="space-between" alignItems="baseline" spacing={1}>
        <Typography variant="body2">{label}</Typography>
        <Typography variant="body2" sx={{ fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }}>
          <strong>{value.toLocaleString()}</strong>
          {ofLabel && <Typography component="span" variant="caption" color="text.secondary"> · {share(value, of)} {ofLabel}</Typography>}
        </Typography>
      </Stack>
      <LinearProgress variant="determinate" value={max > 0 ? Math.min(100, (value / max) * 100) : 0}
        aria-label={label} sx={{ mt: 0.5, height: 6, borderRadius: 1 }} />
    </Box>
  );
}

/** Trial -> own bot connected -> reminder sent -> paid or moved. Counts accounts, not bots. */
export default function CustomBotFunnel() {
  const [days, setDays] = useState(0);
  const [data, setData] = useState(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let stale = false;
    setFailed(false);
    admin.getCustomBotFunnel(days)
      .then((r) => { if (!stale) setData(r.data); })
      .catch(() => { if (!stale) { setData(null); setFailed(true); } });
    return () => { stale = true; };
  }, [days, attempt]);

  return (
    <Card variant="outlined" sx={{ mb: 3 }}>
      <CardContent>
        <Stack direction="row" justifyContent="space-between" alignItems="center" flexWrap="wrap" useFlexGap spacing={1} mb={2}>
          <Box>
            <Typography variant="subtitle1" component="h2" fontWeight={600}>Do the trial reminders work?</Typography>
            <Typography variant="caption" color="text.secondary">Accounts, by signup date</Typography>
          </Box>
          <ToggleButtonGroup size="small" exclusive value={days} aria-label="Signup period" onChange={(_, v) => v !== null && setDays(v)}>
            {PERIODS.map(([v, label]) => <ToggleButton key={v} value={v}>{label}</ToggleButton>)}
          </ToggleButtonGroup>
        </Stack>
        {failed ? (
          <Stack direction="row" spacing={1} alignItems="center">
            <Typography variant="body2" color="error">Could not load the funnel.</Typography>
            <Button size="small" onClick={() => setAttempt((n) => n + 1)}>Try again</Button>
          </Stack>
        ) : !data ? <LinearProgress aria-label="Loading the funnel" /> : (
          <Stack spacing={1.5}>
            <Row label="Started a trial" value={data.trial} max={data.trial} />
            <Row label="Connected their own bot" value={data.connected} of={data.trial} ofLabel="of trials" max={data.trial} />
            <Row label="Got a reminder" value={data.reminded} of={data.connected} ofLabel="of connected" max={data.trial} />
            <Row indent label="Then paid" value={data.paid} of={data.reminded} ofLabel="of reminded" max={data.trial} />
            <Row indent label="Then moved groups to the official bot" value={data.moved} of={data.reminded} ofLabel="of reminded" max={data.trial} />
            <Row indent label="Did neither yet" value={data.no_action} of={data.reminded} ofLabel="of reminded" max={data.trial} />
            <Typography variant="caption" color="text.secondary">
              {data.reminded === 0
                ? 'Reminders are counted from 26 Dec 2026, so this part fills up as trials end. '
                : ''}
              {data.paid_without_reminder > 0
                ? `${data.paid_without_reminder.toLocaleString()} more connected a bot and paid without any reminder.` : ''}
            </Typography>
          </Stack>
        )}
      </CardContent>
    </Card>
  );
}
