import React, { useEffect, useState } from 'react';
import {
  Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, Radio, Stack, TextField, Tooltip,
} from '@mui/material';
import { Add, Close } from '@mui/icons-material';

const LETTERS = 'ABCD';
const BLANK = { question: '', options: ['', ''], correct: 0, explanation: '' };
const norm = (s) => s.trim().toLowerCase().replace(/[\W_]+/g, ' ').trim();

/** Why a question can't be saved yet, or ''. Same rules as the servers. */
export function questionProblem(q) {
  const filled = q.options.map((o) => o.trim());
  if (!q.question.trim()) return 'Write the question.';
  if (filled.some((o) => !o)) return 'Fill in every answer, or remove the empty one.';
  if (new Set(filled.map(norm)).size !== filled.length) return 'Two answers are the same.';
  return '';
}

/** Write or edit a question: 2 to 4 answers, the radio marks the correct one. */
export default function QuestionDialog({ open, initial, onClose, onSave }) {
  const [q, setQ] = useState(BLANK);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (open) {
      setQ(initial ? { ...initial, options: [...initial.options], explanation: initial.explanation || '' } : BLANK);
      setError('');
    }
  }, [open, initial]);

  const set = (patch) => setQ((x) => ({ ...x, ...patch }));
  const setOption = (i, value) => set({ options: q.options.map((o, j) => (j === i ? value : o)) });
  const remove = (i) => set({
    options: q.options.filter((_, j) => j !== i),
    correct: q.correct === i ? 0 : q.correct > i ? q.correct - 1 : q.correct,
  });
  const problem = questionProblem(q);

  const save = async () => {
    setBusy(true);
    setError('');
    try {
      await onSave({ question: q.question.trim(), options: q.options.map((o) => o.trim()), correct: q.correct, explanation: q.explanation.trim() });
    } catch (e) {
      setError(e?.response?.data?.message || e?.response?.data?.error || "Couldn't save the question.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onClose={() => !busy && onClose()} fullWidth maxWidth="sm">
      <DialogTitle>{initial ? 'Edit question' : 'New question'}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <TextField label="Question" value={q.question} multiline minRows={2} inputProps={{ maxLength: 300 }} autoFocus
            onChange={(e) => set({ question: e.target.value })} />
          <Box role="radiogroup" aria-label="Correct answer">
            {q.options.map((o, i) => (
              <Box key={i} sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mb: 1 }}>
                <Tooltip title="Correct answer">
                  <Radio checked={q.correct === i} onChange={() => set({ correct: i })}
                    inputProps={{ 'aria-label': `Answer ${LETTERS[i]} is correct` }} />
                </Tooltip>
                <TextField fullWidth size="small" multiline maxRows={3} label={`Answer ${LETTERS[i]}`} value={o} inputProps={{ maxLength: 100 }}
                  onChange={(e) => setOption(i, e.target.value)} />
                {q.options.length > 2 && (
                  <IconButton aria-label={`Remove answer ${LETTERS[i]}`} onClick={() => remove(i)}><Close fontSize="small" /></IconButton>
                )}
              </Box>
            ))}
            {q.options.length < 4 && (
              <Button size="small" startIcon={<Add />} onClick={() => set({ options: [...q.options, ''] })}>Add answer</Button>
            )}
          </Box>
          <TextField label="Why it's right (optional)" value={q.explanation} inputProps={{ maxLength: 300 }}
            helperText="Shown when the quiz closes." onChange={(e) => set({ explanation: e.target.value })} />
          {error && <Alert severity="error">{error}</Alert>}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={busy}>Cancel</Button>
        <Tooltip title={problem}>
          <span><Button variant="contained" onClick={save} disabled={!!problem || busy}>{busy ? 'Saving…' : 'Save'}</Button></span>
        </Tooltip>
      </DialogActions>
    </Dialog>
  );
}
