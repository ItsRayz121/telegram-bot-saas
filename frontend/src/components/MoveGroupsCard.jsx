import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, Box, Button, Card, CardContent, Link, Stack, Typography } from '@mui/material';
import { CheckCircleOutline, RadioButtonUnchecked, SwapHoriz } from '@mui/icons-material';
import { Link as RouterLink } from 'react-router-dom';
import { customBots } from '../services/api';

export const MOVE_STATE = {
  moved: 'Moved',
  add_bot: 'Waiting for you to add the bot',
  needs_admin: 'Bot added. Now make it an admin in the group',
  needs_telegram: 'Connect your Telegram account so we can see you manage this group',
  other_account: 'This group is linked to another Telegizer account',
};

/**
 * Hands a custom bot's groups to the official bot. The button is a real link, so one tap both
 * records the request and opens Telegram (a window opened after a request would be blocked).
 * When the owner comes back to this page, it checks again by itself.
 */
export default function MoveGroupsCard({ botId, botUsername, move, onMoved }) {
  const [state, setState] = useState(move);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const started = useRef(false);
  const inFlight = useRef(false);

  const check = useCallback(async () => {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setError('');
    try {
      const { data } = await customBots.moveToOfficial(botId);
      setState(data);
      if (data.all_moved) {
        started.current = false;
        if (onMoved) onMoved();
      }
    } catch (err) {
      setError(err.response?.data?.error || 'Could not check your groups. Try again.');
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }, [botId, onMoved]);

  useEffect(() => {
    const onBack = () => { if (started.current && document.visibilityState === 'visible') check(); };
    document.addEventListener('visibilitychange', onBack);
    window.addEventListener('focus', onBack);
    return () => {
      document.removeEventListener('visibilitychange', onBack);
      window.removeEventListener('focus', onBack);
    };
  }, [check]);

  if (!state?.enabled || !state.groups?.length) return null;

  const official = `@${state.official_username}`;
  const left = state.groups.filter((g) => g.state !== 'moved' && g.state !== 'other_account');
  const needsTelegram = state.groups.some((g) => g.state === 'needs_telegram');

  const start = () => { started.current = true; check(); };

  return (
    <Card variant="outlined" sx={{ mb: 1.5 }}>
      <CardContent sx={{ display: 'flex', gap: 1.5, alignItems: 'flex-start' }}>
        <SwapHoriz color="primary" />
        <Box sx={{ flex: 1, minWidth: 0 }}>
          <Typography variant="body2" fontWeight={600}>
            {left.length ? `Move your groups to ${official} (free)` : `Your groups run on ${official}`}
          </Typography>
          <Typography variant="caption" color="text.secondary" display="block" mb={1}>
            {left.length
              ? `Settings, XP, auto-replies, knowledge files and planned posts come along. Pro features stay saved but off on the Free plan. Tap the button, pick the group in Telegram and confirm${left.length > 1 ? '; repeat for each group' : ''}.`
              : `@${botUsername} is quiet in these groups. You can remove it from them, or renew Pro and reactivate it to take them back.`}
          </Typography>

          <Stack component="ul" spacing={0.5} sx={{ listStyle: 'none', p: 0, m: 0, mb: 1.5 }} aria-label="Groups">
            {state.groups.map((g) => (
              <Box component="li" key={g.telegram_group_id} sx={{ display: 'flex', gap: 1, alignItems: 'flex-start' }}>
                {g.state === 'moved'
                  ? <CheckCircleOutline color="success" sx={{ fontSize: 18, mt: '1px' }} />
                  : <RadioButtonUnchecked sx={{ fontSize: 18, mt: '1px', color: 'text.disabled' }} />}
                <Box sx={{ minWidth: 0 }}>
                  <Typography variant="body2" sx={{ overflowWrap: 'anywhere' }}>{g.title}</Typography>
                  <Typography variant="caption" color="text.secondary">{MOVE_STATE[g.state] || ''}</Typography>
                </Box>
              </Box>
            ))}
          </Stack>

          {needsTelegram && (
            <Alert severity="info" sx={{ mb: 1.5 }}>
              <Link component={RouterLink} to="/settings">Connect Telegram in Settings</Link>, then check again.
            </Alert>
          )}
          {error && <Alert severity="error" sx={{ mb: 1.5 }}>{error}</Alert>}

          {left.length > 0 && (
            <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
              <Button size="small" variant="contained" href={state.add_url} target="_blank" rel="noopener noreferrer" onClick={start}>
                Move to {official}
              </Button>
              <Button size="small" variant="outlined" disabled={busy} onClick={start}>
                {busy ? 'Checking…' : 'Check again'}
              </Button>
            </Stack>
          )}
        </Box>
      </CardContent>
    </Card>
  );
}
