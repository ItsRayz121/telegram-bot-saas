import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Alert, Box, Button, Checkbox, Chip, CircularProgress, Dialog, DialogActions, DialogContent, DialogContentText,
  DialogTitle, Divider, FormControlLabel, IconButton, MenuItem, Stack, Switch, TextField, ToggleButton,
  ToggleButtonGroup, Tooltip, Typography,
} from '@mui/material';
import {
  Add, AutoAwesome, CheckCircle, DeleteOutline, EditOutlined, EmojiEvents, HelpOutline, PlayArrow,
} from '@mui/icons-material';
import { toast } from 'react-toastify';
import EmptyState from '../EmptyState';
import QuestionDialog from './QuestionDialog';

const LETTERS = 'ABCD';
const EVERY = [[1, 'Every hour'], [3, 'Every 3 hours'], [6, 'Every 6 hours'], [12, 'Every 12 hours'], [24, 'Every day'],
  [48, 'Every 2 days'], [72, 'Every 3 days'], [168, 'Every week']];
const OPEN = [[5, '5 minutes'], [10, '10 minutes'], [15, '15 minutes'], [30, '30 minutes'], [60, '1 hour'],
  [180, '3 hours'], [720, '12 hours'], [1440, '1 day']];
const CONFIG_KEYS = ['auto', 'every_hours', 'open_minutes', 'xp_first', 'xp_correct', 'ai_fill', 'review',
  'use_files', 'use_sources', 'use_replies'];

export const QUIZ_HELP = {
  bank: 'Questions the bot can ask. Write your own, or let AI write them from your knowledge base, sources and auto replies. AI questions wait here for your approval unless you turn that off.',
  auto: 'The bot posts a question from the bank on a schedule and closes it after the time you set. If the bank runs low, AI can top it up.',
  rounds: 'Members tap a letter to answer, once each. When the quiz closes the bot shows the answer and gives XP.',
  leaders: 'Most correct answers in the last 30 days.',
};

const errText = (e, fallback) => e?.response?.data?.message || e?.response?.data?.error || fallback;
const when = (iso) => {
  const d = new Date(iso || '');
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleString([], { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
};
const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
const pick = (cfg) => Object.fromEntries(CONFIG_KEYS.map((k) => [k, cfg[k]]));

/** The answers of a question, the correct one marked. */
function Options({ q }) {
  return (
    <Box component="ol" sx={{ listStyle: 'none', p: 0, m: 0, mt: 0.5 }}>
      {q.options.map((o, i) => {
        const right = i === q.correct;
        return (
          <Box component="li" key={i} sx={{ display: 'flex', alignItems: 'flex-start', gap: 0.75, py: 0.25 }}>
            <Typography variant="body2" sx={{ width: 18, flexShrink: 0, color: right ? 'success.main' : 'text.secondary', fontWeight: 600 }}>
              {LETTERS[i]}
            </Typography>
            <Typography variant="body2" sx={{ flex: 1, minWidth: 0, overflowWrap: 'anywhere', color: right ? 'text.primary' : 'text.secondary', fontWeight: right ? 600 : 400 }}>
              {o}
            </Typography>
            {right && <CheckCircle color="success" sx={{ fontSize: 16, mt: 0.25 }} titleAccess="Correct answer" />}
          </Box>
        );
      })}
    </Box>
  );
}

/**
 * Quizzes for a Telegram group or a Discord server.
 *   api     { get, saveConfig, addQuestion, editQuestion, deleteQuestion, approveAll, generate, startRound, act }
 *   place   'group' | 'server'
 *   Card    the page's collapsible card (CollapsibleCard or GuildizerCollapsibleCard)
 *   target  where quizzes are posted:
 *             fromConfig(config) → its form fields; ready(form, forSettings); fields(form, set); text(round)
 *   onOpenKnowledge  opens the knowledge base, where AI finds its material
 *   billingUrl       the upgrade page
 */
export default function Quizzes({ api, place, Card, target, onOpenKnowledge, billingUrl }) {
  const [data, setData] = useState(null);
  const [failed, setFailed] = useState(false);
  const [view, setView] = useState('ready');
  const [editing, setEditing] = useState(null);       // null | 'new' | question
  const [asking, setAsking] = useState(null);         // question to post
  const [confirm, setConfirm] = useState(null);       // { action, item }
  const [draft, setDraft] = useState(null);
  const [busy, setBusy] = useState('');

  const load = useCallback(() => api.get()
    .then(({ data: d }) => { setData(d); setFailed(false); return d; })
    .catch(() => setFailed(true)), [api]);
  useEffect(() => {
    load().then((d) => {
      if (!d) return;
      setDraft({ ...pick(d.config), ...target.fromConfig(d.config) });
      if (d.questions.some((q) => q.status === 'pending')) setView('pending');
    });
  }, [load]); // eslint-disable-line react-hooks/exhaustive-deps

  const saved = useMemo(() => (data ? { ...pick(data.config), ...target.fromConfig(data.config) } : null), [data, target]);
  if (failed && !data) {
    return <Alert severity="error" action={<Button color="inherit" size="small" onClick={load}>Retry</Button>}>Quizzes didn’t load.</Alert>;
  }
  if (!data || !draft) return <Box sx={{ display: 'flex', justifyContent: 'center', py: 4 }}><CircularProgress size={28} aria-label="Loading quizzes" /></Box>;

  const pending = data.questions.filter((q) => q.status === 'pending');
  const ready = data.questions.filter((q) => q.status === 'ready');
  const shown = view === 'pending' ? pending : ready;
  const upcoming = data.rounds.filter((r) => r.status === 'scheduled' || r.status === 'live');
  const past = data.rounds.filter((r) => r.status === 'ended' || r.status === 'cancelled');
  const { ai, limits, material } = data;
  const haveMaterial = material.file + material.source + material.reply > 0;
  const bankFull = data.questions.length >= limits.bank;
  const dirty = JSON.stringify(draft) !== JSON.stringify(saved);
  const set = (patch) => setDraft((d) => ({ ...d, ...patch }));

  const run = async (key, fn, ok) => {
    setBusy(key);
    try {
      const res = await fn();
      if (ok) toast.success(typeof ok === 'function' ? ok(res) : ok);
      await load();
      return res;
    } catch (e) {
      toast.error(errText(e, "That didn't work. Try again."));
      if (e?.response?.status === 404 || e?.response?.status === 409) load();
      return null;
    } finally {
      setBusy('');
    }
  };

  const writeWithAi = () => run('ai', () => api.generate({ count: 5 }), ({ data: d }) => {
    const n = d.questions.length;
    const waiting = d.questions.some((q) => q.status === 'pending');
    if (waiting) setView('pending');
    return waiting ? `${plural(n, 'question')} waiting for your review` : `${plural(n, 'question')} added`;
  });
  const saveConfig = async () => {
    const res = await run('config', () => api.saveConfig(draft), 'Quiz settings saved');
    if (res) setDraft({ ...pick(res.data.config), ...target.fromConfig(res.data.config) });
  };
  const saveQuestion = async (body) => {
    if (editing === 'new') await api.addQuestion(body);
    else await api.editQuestion(editing.id, body);
    toast.success(editing === 'new' ? 'Question added' : 'Question saved');
    setEditing(null);
    if (editing === 'new') setView('ready');
    load();
  };
  const doConfirm = async () => {
    const { action, item } = confirm;
    const done = await run('confirm', () => (action === 'delete' ? api.deleteQuestion(item.id) : api.act(item.id, action)),
      { delete: 'Question deleted', end: 'Quiz closed', cancel: 'Quiz cancelled' }[action]);
    if (done) setConfirm(null);
  };

  const aiBlocked = !ai.available ? (ai.reason === 'plan' ? 'AI questions use the platform AI on Pro, or your own AI key on any plan.' : 'AI is paused for maintenance.')
    : !haveMaterial ? 'Add knowledge first: files, sources or auto replies.'
      : ai.left <= 0 ? 'No AI batches left today.' : bankFull ? 'The question bank is full.' : '';

  return (
    <>
      {data.kill_switch && <Alert severity="warning" sx={{ mt: 2 }}>Quizzes are paused for maintenance.</Alert>}

      {/* ── Question bank ─────────────────────────────────────────── */}
      <Card id="quiz.bank" title="Question bank" help={QUIZ_HELP.bank} defaultOpen
        badge={pending.length ? <Chip size="small" color="warning" label={`${pending.length} to review`} /> : `${ready.length} ready`}>
        <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', alignItems: 'center', mb: 1.5, '& .MuiButton-root': { whiteSpace: 'nowrap' } }}>
          <Button variant="contained" startIcon={<Add />} disabled={bankFull} onClick={() => setEditing('new')}>Write question</Button>
          <Tooltip title={aiBlocked || `Writes 5 questions from your knowledge. ${ai.left} AI batch${ai.left === 1 ? '' : 'es'} left today.`}>
            <span>
              <Button variant="outlined" startIcon={busy === 'ai' ? <CircularProgress size={16} /> : <AutoAwesome />}
                disabled={!!aiBlocked || busy === 'ai'} onClick={writeWithAi}>
                {busy === 'ai' ? 'Writing…' : 'Write with AI'}
              </Button>
            </span>
          </Tooltip>
          {!haveMaterial && onOpenKnowledge && <Button size="small" onClick={onOpenKnowledge}>Add knowledge</Button>}
          {ai.reason === 'plan' && billingUrl && <Button size="small" href={billingUrl}>Upgrade</Button>}
        </Box>

        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', mb: 1 }}>
          <ToggleButtonGroup size="small" exclusive value={view} onChange={(_, v) => v && setView(v)} aria-label="Which questions">
            <ToggleButton value="ready">Ready · {ready.length}</ToggleButton>
            <ToggleButton value="pending">To review · {pending.length}</ToggleButton>
          </ToggleButtonGroup>
          <Chip size="small" variant="outlined" sx={{ ml: 'auto' }} label={`${data.questions.length} / ${limits.bank}`}
            aria-label={`${data.questions.length} of ${limits.bank} questions used`} title="Questions used" />
          {view === 'pending' && pending.length > 1 && (
            <Button size="small" disabled={busy === 'all'} onClick={() => run('all', () => api.approveAll(), ({ data: d }) => `${plural(d.approved, 'question')} approved`)}>
              Approve all
            </Button>
          )}
        </Box>

        {!shown.length && (
          <EmptyState icon={<HelpOutline />} text={view === 'pending' ? 'Nothing to review.' : 'No questions yet.'} />
        )}
        {shown.map((q, i) => (
          <Box key={q.id} sx={{ py: 1.5, borderTop: i ? '1px solid' : 0, borderColor: 'divider' }}>
            <Typography variant="body1" fontWeight={600} sx={{ overflowWrap: 'anywhere' }}>{q.question}</Typography>
            <Options q={q} />
            <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 0.5, overflowWrap: 'anywhere' }}>
              {[q.origin === 'ai' ? `AI${q.source ? ` · ${q.source}` : ''}` : 'Written by you', q.times_asked ? `Asked ${q.times_asked}×` : ''].filter(Boolean).join(' · ')}
            </Typography>
            <Stack direction="row" spacing={0.5} sx={{ mt: 1, alignItems: 'center' }}>
              {q.status === 'pending' ? (
                <Button size="small" variant="outlined" disabled={busy === `q${q.id}`}
                  onClick={() => run(`q${q.id}`, () => api.editQuestion(q.id, { status: 'ready' }), 'Approved')}>Approve</Button>
              ) : (
                <Button size="small" variant="outlined" startIcon={<PlayArrow />} disabled={data.kill_switch} onClick={() => setAsking(q)}>Ask</Button>
              )}
              <IconButton size="small" aria-label="Edit question" onClick={() => setEditing(q)}><EditOutlined fontSize="small" /></IconButton>
              <IconButton size="small" aria-label="Delete question" onClick={() => setConfirm({ action: 'delete', item: q })}><DeleteOutline fontSize="small" /></IconButton>
            </Stack>
          </Box>
        ))}
      </Card>

      {/* ── Automatic quizzes ─────────────────────────────────────── */}
      <Card id="quiz.auto" title="Automatic quizzes" help={QUIZ_HELP.auto}
        status={!!saved.auto}>
        <Stack spacing={2}>
          <FormControlLabel control={<Switch checked={!!draft.auto} onChange={(e) => set({ auto: e.target.checked })} />}
            label="Post quizzes on a schedule" />
          <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
            <TextField fullWidth select label="How often" value={draft.every_hours} onChange={(e) => set({ every_hours: e.target.value })}>
              {EVERY.map(([v, l]) => <MenuItem key={v} value={v}>{l}</MenuItem>)}
            </TextField>
            <TextField fullWidth select label="Open for" value={draft.open_minutes} onChange={(e) => set({ open_minutes: e.target.value })}>
              {OPEN.map(([v, l]) => <MenuItem key={v} value={v}>{l}</MenuItem>)}
            </TextField>
          </Stack>
          {target.fields(draft, set)}
          <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
            <TextField fullWidth type="number" label="XP for each correct answer" value={draft.xp_correct}
              inputProps={{ min: 0, max: 100, inputMode: 'numeric' }} error={!(draft.xp_correct >= 0 && draft.xp_correct <= 100)}
              helperText="0 to 100" onChange={(e) => set({ xp_correct: e.target.value === '' ? '' : Number(e.target.value) })} />
            <TextField fullWidth type="number" label="Extra XP for the first" value={draft.xp_first}
              inputProps={{ min: 0, max: 500, inputMode: 'numeric' }} error={!(draft.xp_first >= 0 && draft.xp_first <= 500)}
              helperText="0 to 500" onChange={(e) => set({ xp_first: e.target.value === '' ? '' : Number(e.target.value) })} />
          </Stack>

          <Divider />
          <Box>
            <FormControlLabel control={<Switch checked={!!draft.ai_fill} onChange={(e) => set({ ai_fill: e.target.checked })} />}
              label="AI keeps the bank filled" />
            <FormControlLabel control={<Switch checked={!!draft.review} onChange={(e) => set({ review: e.target.checked })} />}
              label="I approve AI questions first" />
          </Box>
          <Box>
            <Typography variant="subtitle2" fontWeight={600}>AI writes from</Typography>
            <Box sx={{ display: 'flex', flexWrap: 'wrap', columnGap: 2 }}>
              {[['use_files', 'Knowledge files', material.file], ['use_sources', 'Websites & social', material.source],
                ['use_replies', place === 'server' ? 'Auto-responses' : 'Auto replies', material.reply]].map(([key, label, n]) => (
                <FormControlLabel key={key} label={`${label} (${n})`}
                  control={<Checkbox checked={!!draft[key]} onChange={(e) => set({ [key]: e.target.checked })} />} />
              ))}
            </Box>
            {onOpenKnowledge && <Button size="small" sx={{ px: 0 }} onClick={onOpenKnowledge}>Manage knowledge</Button>}
          </Box>

          {saved.auto && data.config.next_at && !dirty && (
            <Typography variant="body2" color="text.secondary">Next quiz {when(data.config.next_at)}</Typography>
          )}
          {data.config.last_error && <Alert severity="warning">{data.config.last_error}</Alert>}
          <Box>
            <Button variant="contained" disabled={!dirty || busy === 'config' || !target.ready(draft, true) || !(draft.xp_correct >= 0 && draft.xp_correct <= 100) || !(draft.xp_first >= 0 && draft.xp_first <= 500)} onClick={saveConfig}>
              {busy === 'config' ? 'Saving…' : 'Save'}
            </Button>
          </Box>
        </Stack>
      </Card>

      {/* ── Quizzes posted ────────────────────────────────────────── */}
      <Card id="quiz.rounds" title="Quizzes" help={QUIZ_HELP.rounds}
        badge={upcoming.length ? `${upcoming.length} running or planned` : null}>
        {!upcoming.length && !past.length && (
          <EmptyState icon={<PlayArrow />} text={`No quiz yet. Press Ask on a question to post it in the ${place}.`} />
        )}
        {upcoming.map((r, i) => (
          <Box key={r.id} sx={{ py: 1.5, borderTop: i ? '1px solid' : 0, borderColor: 'divider' }}>
            <Typography variant="body2" fontWeight={600} sx={{ overflowWrap: 'anywhere' }}>{r.question}</Typography>
            <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>
              {[r.status === 'live' ? `Open · ${plural(r.answer_count, 'answer')} · closes ${when(r.ends_at)}` : `Planned for ${when(r.post_at)}`,
                r.automatic && 'Automatic', target.text(r)].filter(Boolean).join(' · ')}
            </Typography>
            <Stack direction="row" spacing={1} sx={{ mt: 1 }}>
              {r.status === 'live' && <Button size="small" variant="outlined" onClick={() => setConfirm({ action: 'end', item: r })}>Close now</Button>}
              <Button size="small" onClick={() => setConfirm({ action: 'cancel', item: r })}>Cancel</Button>
            </Stack>
          </Box>
        ))}
        {past.length > 0 && (
          <Box sx={{ mt: upcoming.length ? 3 : 0 }}>
            <Typography variant="subtitle2" component="h3" fontWeight={600}>Finished</Typography>
            {past.map((r, i) => (
              <Box key={r.id} sx={{ py: 1.25, borderTop: i ? '1px solid' : 0, borderColor: 'divider' }}>
                <Typography variant="body2" sx={{ overflowWrap: 'anywhere' }}>{r.question}</Typography>
                <Typography variant="caption" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>
                  {r.status === 'cancelled' ? 'Cancelled'
                    : [`${r.correct_count} of ${r.answer_count} right`, r.first && `First: ${r.first.name}`, when(r.ends_at)].filter(Boolean).join(' · ')}
                </Typography>
              </Box>
            ))}
          </Box>
        )}
      </Card>

      {/* ── Top players ───────────────────────────────────────────── */}
      <Card id="quiz.leaders" title="Top players" help={QUIZ_HELP.leaders}>
        {!data.leaders.length && <EmptyState icon={<EmojiEvents />} text="Nobody has answered correctly yet." />}
        {data.leaders.map((p, i) => (
          <Box key={p.id} sx={{ display: 'flex', alignItems: 'center', gap: 1.5, py: 0.75, borderTop: i ? '1px solid' : 0, borderColor: 'divider' }}>
            <Typography variant="body2" color="text.secondary" sx={{ width: 20, textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>{i + 1}</Typography>
            <Typography variant="body2" noWrap title={p.name} sx={{ flex: 1, minWidth: 0 }}>{p.name}</Typography>
            <Typography variant="body2" color="text.secondary" sx={{ flexShrink: 0, fontVariantNumeric: 'tabular-nums' }}>{p.correct} correct</Typography>
          </Box>
        ))}
      </Card>

      <QuestionDialog open={!!editing} initial={editing === 'new' ? null : editing} onClose={() => setEditing(null)} onSave={saveQuestion} />
      <AskDialog question={asking} config={data.config} target={target} place={place} onClose={() => setAsking(null)}
        onAsk={async (body) => {
          const res = await api.startRound(body);
          toast.success(body.post_at ? 'Quiz planned' : 'Quiz posted');
          setAsking(null);
          load();
          return res;
        }} />

      <Dialog open={!!confirm} onClose={() => busy !== 'confirm' && setConfirm(null)} fullWidth maxWidth="xs">
        <DialogTitle>{confirm && { delete: 'Delete this question?', end: 'Close this quiz now?', cancel: 'Cancel this quiz?' }[confirm.action]}</DialogTitle>
        <DialogContent>
          <DialogContentText sx={{ overflowWrap: 'anywhere' }}>
            {confirm && {
              delete: 'It leaves the bank. Quizzes already posted keep their copy.',
              end: 'The bot shows the answer now and gives the XP.',
              cancel: 'Nobody gets XP for it, and the message says it was cancelled.',
            }[confirm.action]}
          </DialogContentText>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setConfirm(null)} disabled={busy === 'confirm'}>Keep it</Button>
          <Button variant="contained" color={confirm?.action === 'end' ? 'primary' : 'error'} onClick={doConfirm} disabled={busy === 'confirm'}>
            {confirm && { delete: 'Delete', end: 'Close and reveal', cancel: 'Cancel quiz' }[confirm.action]}
          </Button>
        </DialogActions>
      </Dialog>
    </>
  );
}

/** Post one question now, or plan it for later. */
function AskDialog({ question, config, target, place, onClose, onAsk }) {
  const [form, setForm] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (question) {
      setForm({ when: 'now', at: '', open_minutes: config.open_minutes, ...target.fromConfig(config) });
      setError('');
    }
  }, [question]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!question || !form) return null;
  const set = (patch) => setForm((f) => ({ ...f, ...patch }));
  const at = form.when === 'later' ? new Date(form.at) : null;
  const atOk = !at || (!Number.isNaN(at.getTime()) && at.getTime() > Date.now() && at.getTime() < Date.now() + 60 * 86400000);
  const ok = target.ready(form) && (form.when === 'now' || (form.at && atOk));

  const ask = async () => {
    setBusy(true);
    setError('');
    const { when: w, at: _at, ...rest } = form;
    try {
      await onAsk({ ...rest, question_id: question.id, ...(w === 'later' ? { post_at: at.toISOString() } : {}) });
    } catch (e) {
      setError(errText(e, "Couldn't post the quiz."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open onClose={() => !busy && onClose()} fullWidth maxWidth="sm">
      <DialogTitle>Ask this question</DialogTitle>
      <DialogContent>
        <Typography variant="body2" fontWeight={600} sx={{ overflowWrap: 'anywhere' }}>{question.question}</Typography>
        <Options q={question} />
        <Stack spacing={2} sx={{ pt: 2 }}>
          <ToggleButtonGroup size="small" exclusive value={form.when} onChange={(_, v) => v && set({ when: v })} aria-label="When">
            <ToggleButton value="now">Now</ToggleButton>
            <ToggleButton value="later">Later</ToggleButton>
          </ToggleButtonGroup>
          {form.when === 'later' && (
            <TextField type="datetime-local" label="Post at (your time)" value={form.at} InputLabelProps={{ shrink: true }}
              error={!!form.at && !atOk} helperText={form.at && !atOk ? 'Pick a time within the next 60 days.' : ''}
              onChange={(e) => set({ at: e.target.value })} />
          )}
          <TextField select label="Open for" value={form.open_minutes} onChange={(e) => set({ open_minutes: e.target.value })}>
            {OPEN.map(([v, l]) => <MenuItem key={v} value={v}>{l}</MenuItem>)}
          </TextField>
          {target.fields(form, set)}
          {error && <Alert severity="error">{error}</Alert>}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={busy}>Cancel</Button>
        <Button variant="contained" onClick={ask} disabled={!ok || busy}>
          {busy ? 'Posting…' : form.when === 'now' ? `Post in the ${place}` : 'Plan quiz'}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
