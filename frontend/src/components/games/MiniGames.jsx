import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, CircularProgress, FormControlLabel, MenuItem, Stack, Switch, TextField, ToggleButton,
  ToggleButtonGroup, Typography,
} from '@mui/material';
import { SportsEsports } from '@mui/icons-material';
import { toast } from 'react-toastify';
import EmptyState from '../EmptyState';

export const GAMES_HELP = {
  games: 'Skill games only: the first member to unscramble the word, or the closest guess of a number from 1 to 100, wins XP. No bets, no luck, nothing to lose. One game at a time.',
  words: 'Words the bot can use in Unscramble, besides its own list. 3 to 20 letters, a to z.',
};
const KIND_LABEL = { unscramble: 'Unscramble', number: 'Guess the number' };
const errText = (e, fallback) => e?.response?.data?.message || e?.response?.data?.error || fallback;
const when = (iso) => {
  const d = new Date(iso || '');
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
};

/**
 * Skill mini-games for a Telegram group or a Discord server.
 *   api     { get(), start(body), stop(id), saveWords(body) }
 *   Card    CollapsibleCard or GuildizerCollapsibleCard
 *   target  fields(form, set): where the game is posted (topic or channel); ready(form)
 *   idPrefix  card id prefix
 */
export default function MiniGames({ api, Card, target, idPrefix = 'games' }) {
  const [data, setData] = useState(null);
  const [failed, setFailed] = useState(false);
  const [form, setForm] = useState({ kind: 'unscramble', minutes: 5, xp: 30 });
  const [words, setWords] = useState(null);
  const [busy, setBusy] = useState('');

  const load = useCallback(() => api.get()
    .then(({ data: d }) => {
      if (!Array.isArray(d?.games) || !d?.settings) { setFailed(true); return; }
      setData(d); setFailed(false);
      setWords((w) => w ?? { text: (d.settings.words || []).join(', '), only_mine: !!d.settings.only_mine });
    })
    .catch(() => setFailed(true)), [api]);
  useEffect(() => { load(); }, [load]);

  const run = async (key, fn, ok) => {
    setBusy(key);
    try {
      await fn();
      toast.success(ok);
      await load();
    } catch (e) {
      toast.error(errText(e, 'That didn’t work.'));
    } finally {
      setBusy('');
    }
  };

  if (failed && !data) {
    return <Alert severity="error" action={<Button color="inherit" size="small" onClick={load}>Retry</Button>}>Mini-games didn’t load.</Alert>;
  }
  if (!data) return <Box sx={{ display: 'flex', justifyContent: 'center', py: 3 }}><CircularProgress size={24} aria-label="Loading mini-games" /></Box>;

  const live = data.games.find((g) => g.status === 'live');
  const past = data.games.filter((g) => g.status !== 'live').slice(0, 10);
  const set = (patch) => setForm((f) => ({ ...f, ...patch }));
  const xpOk = Number.isInteger(form.xp) && form.xp >= 0 && form.xp <= 500;
  const ready = !target.ready || target.ready(form);

  return (
    <>
      <Card id={`${idPrefix}.play`} title="Mini-games" help={GAMES_HELP.games} status={live ? 'Live' : undefined} defaultOpen>
        <Stack spacing={2}>
          {data.kill_switch && <Alert severity="warning">Mini-games are paused for maintenance.</Alert>}
          {live ? (
            <Alert severity="info" action={(
              <Button color="inherit" size="small" disabled={busy === 'stop'}
                onClick={() => run('stop', () => api.stop(live.id), 'Game stopped')}>Stop</Button>
            )}>
              {KIND_LABEL[live.kind]} is running until {when(live.ends_at)}.
            </Alert>
          ) : (
            <>
              <ToggleButtonGroup exclusive size="small" value={form.kind} aria-label="Game"
                onChange={(_, v) => v && set({ kind: v })} sx={{ flexWrap: 'wrap' }}>
                {data.kinds.map((k) => <ToggleButton key={k} value={k}>{KIND_LABEL[k] || k}</ToggleButton>)}
              </ToggleButtonGroup>
              <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
                <TextField select size="small" label="Open for" value={form.minutes} sx={{ minWidth: 140 }}
                  onChange={(e) => set({ minutes: Number(e.target.value) })}>
                  {data.open_minutes.map((m) => <MenuItem key={m} value={m}>{m < 60 ? `${m} min` : '1 hour'}</MenuItem>)}
                </TextField>
                <TextField size="small" type="number" label="XP for the winner" value={form.xp} sx={{ minWidth: 140 }}
                  inputProps={{ min: 0, max: 500, inputMode: 'numeric' }} error={!xpOk} helperText={xpOk ? undefined : '0 to 500'}
                  onChange={(e) => set({ xp: e.target.value === '' ? '' : Number(e.target.value) })} />
              </Stack>
              {target.fields(form, set)}
              <Box>
                <Button variant="contained" startIcon={<SportsEsports />} disabled={!xpOk || !ready || data.kill_switch || busy === 'start'}
                  onClick={() => run('start', () => api.start(form), 'Game posted')}>
                  Start game
                </Button>
              </Box>
            </>
          )}
          <Typography variant="subtitle2" fontWeight={600}>Recent games</Typography>
          {!past.length && <EmptyState icon={<SportsEsports />} text="No games yet." />}
          {past.map((g) => (
            <Box key={g.id} sx={{ display: 'flex', gap: 1, justifyContent: 'space-between', alignItems: 'baseline', minWidth: 0 }}>
              <Typography variant="body2" sx={{ minWidth: 0, overflowWrap: 'anywhere' }}>
                {KIND_LABEL[g.kind] || g.kind}
                {g.answer ? ` · ${g.kind === 'unscramble' ? g.answer.toUpperCase() : g.answer}` : ''}
                {' · '}
                {g.status === 'cancelled' ? 'stopped' : (g.winner_name || 'no winner')}
              </Typography>
              <Typography variant="caption" color="text.secondary" sx={{ flexShrink: 0 }}>{when(g.created_at)}</Typography>
            </Box>
          ))}
        </Stack>
      </Card>

      <Card id={`${idPrefix}.words`} title="Your words" help={GAMES_HELP.words}>
        <Stack spacing={2}>
          <TextField size="small" multiline minRows={3} label="Words" value={words.text} placeholder="moon, comet, wallet"
            helperText={`Separated by commas or spaces. The bot also has ${data.builtin_words} of its own.`}
            onChange={(e) => setWords((w) => ({ ...w, text: e.target.value }))} />
          <Box>
            <FormControlLabel control={<Switch checked={words.only_mine} onChange={(e) => setWords((w) => ({ ...w, only_mine: e.target.checked }))} />}
              label="Use only my words" />
          </Box>
          <Box>
            <Button variant="outlined" disabled={busy === 'words'}
              onClick={() => run('words', () => api.saveWords({ words: words.text, only_mine: words.only_mine }), 'Words saved')}>
              Save words
            </Button>
          </Box>
        </Stack>
      </Card>
    </>
  );
}
