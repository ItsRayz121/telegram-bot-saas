import React, { useCallback, useEffect, useState } from 'react';
import {
  Box, Button, Checkbox, Chip, CircularProgress, Collapse, FormControlLabel, TextField, Typography,
} from '@mui/material';
import { Refresh } from '@mui/icons-material';
import { toast } from 'react-toastify';
import { settings } from '../services/api';

const TYPE_LABEL = {
  ai_kb: 'Knowledge Base', ai_image: 'Image AI', automation: 'Automation', command: 'Command', moderation: 'Moderation',
};
const STATUS = {
  pending: { label: 'Waiting', color: 'warning' },
  resolved: { label: 'Answered', color: 'success' },
  ignored: { label: 'Ignored', color: 'default' },
};
const VIA = { dashboard: 'from the dashboard', group_reply: 'by replying in the group', telegram_dm: 'by DM' };

// The list shows one slice at a time instead of everything.
export const ESCALATION_TABS = [
  { key: 'pending', label: 'Waiting' },
  { key: 'resolved', label: 'Answered' },
  { key: 'learned', label: 'Learned' },
  { key: 'all', label: 'All' },
];

export function useEscalations(botId, groupId, status) {
  const [state, setState] = useState({ items: [], counts: null, loading: true, error: null });
  const load = useCallback(async () => {
    setState((s) => ({ ...s, loading: true, error: null }));
    try {
      const r = await settings.listEscalations(botId, groupId, status && status !== 'all' ? { status } : undefined);
      setState({ items: r.data?.escalations || [], counts: r.data?.counts || null, loading: false, error: null });
    } catch (e) {
      setState((s) => ({ ...s, items: [], loading: false, error: e?.response?.data?.error || 'Could not load escalations' }));
    }
  }, [botId, groupId, status]);
  useEffect(() => { load(); }, [load]);
  return { ...state, reload: load };
}

function AnswerBox({ ev, botId, groupId, autoLearnOn, onDone, canAnswer }) {
  const [text, setText] = useState('');
  const [learn, setLearn] = useState(autoLearnOn);
  const [post, setPost] = useState(true);
  const [busy, setBusy] = useState('');
  if (!canAnswer) return null;

  const send = async () => {
    setBusy('answer');
    try {
      const r = await settings.patchEscalation(botId, groupId, ev.id, { answer: text.trim(), learn, post_to_group: post });
      const d = r.data || {};
      toast.success([
        'Answered',
        d.learned_now ? 'the bot learned it' : null,
        post ? (d.posted ? 'posted in the group' : "couldn't post in the group") : null,
      ].filter(Boolean).join(' · '));
      onDone();
    } catch (e) {
      // Keep the typed answer so nothing is lost.
      toast.error(e?.response?.data?.error || 'Could not save the answer - try again');
    } finally {
      setBusy('');
    }
  };
  const ignore = async () => {
    setBusy('ignore');
    try {
      await settings.patchEscalation(botId, groupId, ev.id, { status: 'ignored' });
      onDone();
    } catch {
      toast.error('Could not update it - try again');
    } finally {
      setBusy('');
    }
  };

  return (
    <Box sx={{ mt: 1.5 }}>
      <TextField
        fullWidth multiline minRows={2} size="small" label="Your answer" value={text}
        onChange={(e) => setText(e.target.value)} inputProps={{ maxLength: 3500 }}
      />
      <Box sx={{ display: 'flex', flexWrap: 'wrap', columnGap: 2, mt: 0.5 }}>
        <FormControlLabel
          control={<Checkbox size="small" checked={learn} onChange={(e) => setLearn(e.target.checked)} />}
          label={<Typography variant="body2">Teach the bot</Typography>}
        />
        <FormControlLabel
          control={<Checkbox size="small" checked={post} onChange={(e) => setPost(e.target.checked)} />}
          label={<Typography variant="body2">Post in the group</Typography>}
        />
      </Box>
      <Box sx={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 1, mt: 0.5, maxWidth: 360 }}>
        <Button size="small" variant="contained" onClick={send} disabled={!text.trim() || !!busy}>
          {busy === 'answer' ? <CircularProgress size={16} color="inherit" /> : 'Send answer'}
        </Button>
        <Button size="small" variant="outlined" color="inherit" onClick={ignore} disabled={!!busy}>
          {busy === 'ignore' ? <CircularProgress size={16} color="inherit" /> : 'Ignore'}
        </Button>
      </Box>
    </Box>
  );
}

function Row({ ev, fmt, answerProps }) {
  const [open, setOpen] = useState(false);
  const st = STATUS[ev.status] || STATUS.pending;
  const via = VIA[ev.context_data?.answered_via];
  return (
    <Box component="li" sx={{ py: 1, borderBottom: 1, borderColor: 'divider', '&:last-of-type': { borderBottom: 0 } }}>
      <Box
        component="button" type="button" onClick={() => setOpen((v) => !v)} aria-expanded={open}
        sx={{ all: 'unset', cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 1, width: '100%',
          '&:focus-visible': { outline: 2, outlineColor: 'primary.main', borderRadius: 1 } }}
      >
        <Box sx={{ flex: 1, minWidth: 0 }}>
          <Typography variant="body2" noWrap>{ev.original_content || '(no text)'}</Typography>
          <Typography variant="caption" color="text.secondary">
            {[TYPE_LABEL[ev.issue_type] || ev.issue_type, ev.user_username ? `@${ev.user_username}` : null, fmt(ev.created_at)]
              .filter(Boolean).join(' · ')}
          </Typography>
        </Box>
        {ev.learned && <Chip size="small" color="info" variant="outlined" label="Learned" sx={{ height: 22 }} />}
        <Chip size="small" color={st.color} variant="outlined" label={st.label} sx={{ height: 22, minWidth: 72 }} />
      </Box>
      <Collapse in={open} unmountOnExit>
        <Box sx={{ mt: 1, pl: 1.5, borderLeft: 2, borderColor: 'divider' }}>
          <Typography variant="caption" color="text.secondary">Question</Typography>
          <Typography variant="body2" sx={{ whiteSpace: 'pre-wrap', mb: 1 }}>{ev.original_content}</Typography>
          {ev.status !== 'pending' && (
            <>
              <Typography variant="caption" color="text.secondary">
                Admin answer{via ? ` · ${via}` : ''}{ev.resolved_at ? ` · ${fmt(ev.resolved_at)}` : ''}
              </Typography>
              <Typography variant="body2" sx={{ whiteSpace: 'pre-wrap' }} color={ev.admin_answer ? 'text.primary' : 'text.disabled'}>
                {ev.admin_answer || (ev.status === 'ignored' ? 'Ignored - no answer sent' : 'No reply recorded')}
              </Typography>
            </>
          )}
          {ev.status === 'pending' && <AnswerBox ev={ev} {...answerProps} />}
        </Box>
      </Collapse>
    </Box>
  );
}

const EMPTY = {
  pending: 'Nothing is waiting for an answer.',
  resolved: 'No answered escalations yet.',
  learned: 'Nothing learned yet. Answers are learned when an admin replies with auto-learn on.',
};

/**
 * Escalation log: one tab at a time (Waiting first), newest first. Waiting
 * questions can be answered right here; the answer resolves the escalation,
 * can teach the bot, and can be posted in the group as a reply to the asker.
 */
export function EscalationCards({
  botId, groupId, fmt, kbReady, onOpenKb, CardComponent, autoLearnOn, canAnswer = true,
}) {
  const [tab, setTab] = useState('pending');
  const data = useEscalations(botId, groupId, tab);
  const [all, setAll] = useState(false);
  const Card = CardComponent;
  const counts = data.counts || {};
  const limit = 10;
  const shown = all ? data.items : data.items.slice(0, limit);
  const nothingEver = data.counts && !counts.pending && !counts.resolved && !counts.ignored;
  const answerProps = { botId, groupId, autoLearnOn, canAnswer, onDone: data.reload };

  return (
    <Card
      id="tg.ai.escalation_log"
      title="Escalation log"
      badge={counts.pending ? <Chip size="small" color="warning" variant="outlined" label={`${counts.pending} waiting`} sx={{ height: 22 }} /> : null}
      help="Questions the bot couldn't answer and passed to a human. Answer one here, reply to it in the group, or reply to the escalation DM: it's marked answered and, with auto-learn on, the bot answers it itself next time."
      sx={{ mb: 2 }}
    >
      <Box role="group" aria-label="Escalations to show"
        sx={{ display: 'grid', gridTemplateColumns: { xs: 'repeat(2, minmax(0, 1fr))', sm: 'repeat(4, minmax(0, 1fr))' }, gap: 0.75, mb: 1.5, maxWidth: 480 }}
      >
        {ESCALATION_TABS.map((t) => {
          const n = t.key === 'all' ? null : counts[t.key];
          const on = tab === t.key;
          return (
            <Chip
              key={t.key} clickable size="small" aria-pressed={on}
              color={on ? 'primary' : 'default'} variant={on ? 'filled' : 'outlined'}
              label={n ? `${t.label} ${n}` : t.label}
              onClick={() => { setTab(t.key); setAll(false); }}
              sx={{ width: '100%' }}
            />
          );
        })}
      </Box>
      {data.loading && !data.items.length ? (
        <Box sx={{ py: 2, textAlign: 'center' }}><CircularProgress size={20} /></Box>
      ) : data.error ? (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
          <Typography variant="body2" color="error">{data.error}</Typography>
          <Button size="small" startIcon={<Refresh />} onClick={data.reload}>Retry</Button>
        </Box>
      ) : !data.items.length ? (
        <Typography variant="body2" color="text.secondary">
          {nothingEver
            ? (kbReady
              ? 'Nothing has been escalated yet. When the bot cannot answer from the Knowledge Base, the question shows up here.'
              : 'Nothing can escalate yet: questions escalate when the bot cannot answer from the Knowledge Base, and this group has none set up.')
            : (EMPTY[tab] || 'Nothing here.')}
        </Typography>
      ) : (
        <>
          <Box component="ul" sx={{ listStyle: 'none', m: 0, p: 0 }} aria-busy={data.loading}>
            {shown.map((ev) => <Row key={ev.id} ev={ev} fmt={fmt} answerProps={answerProps} />)}
          </Box>
          {data.items.length > limit && (
            <Button size="small" onClick={() => setAll((v) => !v)} sx={{ mt: 0.5 }}>
              {all ? 'Show less' : `Show all ${data.items.length}`}
            </Button>
          )}
        </>
      )}
      {nothingEver && !kbReady && onOpenKb && (
        <Button size="small" sx={{ mt: 1, px: 0 }} onClick={onOpenKb}>Set up the Knowledge Base</Button>
      )}
    </Card>
  );
}

export default EscalationCards;
