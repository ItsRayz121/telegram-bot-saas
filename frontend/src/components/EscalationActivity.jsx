import React, { useCallback, useEffect, useState } from 'react';
import { Box, Button, Chip, CircularProgress, Collapse, Typography } from '@mui/material';
import { Refresh } from '@mui/icons-material';
import { settings } from '../services/api';

const TYPE_LABEL = {
  ai_kb: 'Knowledge Base', ai_image: 'Image AI', automation: 'Automation', command: 'Command', moderation: 'Moderation',
};
const STATUS = {
  pending: { label: 'Waiting', color: 'warning' },
  resolved: { label: 'Answered', color: 'success' },
  ignored: { label: 'Ignored', color: 'default' },
};

export function useEscalations(botId, groupId) {
  const [state, setState] = useState({ items: [], loading: true, error: null });
  const load = useCallback(async () => {
    setState((s) => ({ ...s, loading: true, error: null }));
    try {
      const r = await settings.listEscalations(botId, groupId);
      setState({ items: r.data?.escalations || [], loading: false, error: null });
    } catch (e) {
      setState({ items: [], loading: false, error: e?.response?.data?.error || 'Could not load escalations' });
    }
  }, [botId, groupId]);
  useEffect(() => { load(); }, [load]);
  return { ...state, reload: load };
}

function Row({ ev, fmt }) {
  const [open, setOpen] = useState(false);
  const st = STATUS[ev.status] || STATUS.pending;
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
        <Chip size="small" color={st.color} variant="outlined" label={st.label} sx={{ height: 22 }} />
      </Box>
      <Collapse in={open} unmountOnExit>
        <Box sx={{ mt: 1, pl: 1.5, borderLeft: 2, borderColor: 'divider' }}>
          <Typography variant="caption" color="text.secondary">Question</Typography>
          <Typography variant="body2" sx={{ whiteSpace: 'pre-wrap', mb: 1 }}>{ev.original_content}</Typography>
          <Typography variant="caption" color="text.secondary">Admin answer</Typography>
          <Typography variant="body2" sx={{ whiteSpace: 'pre-wrap' }} color={ev.admin_answer ? 'text.primary' : 'text.disabled'}>
            {ev.admin_answer || 'No reply yet'}
          </Typography>
        </Box>
      </Collapse>
    </Box>
  );
}

/**
 * Recent escalations for this group, newest first. `learnedOnly` shows just the
 * answers auto-learn saved (what the bot now knows from admin replies).
 */
export default function EscalationActivity({
  data, fmt, learnedOnly = false, emptyText, limit = 10,
}) {
  const { items, loading, error, reload } = data;
  const [all, setAll] = useState(false);
  const list = learnedOnly ? items.filter((e) => e.learned) : items;
  const shown = all ? list : list.slice(0, limit);
  if (loading) return <Box sx={{ py: 2, textAlign: 'center' }}><CircularProgress size={20} /></Box>;
  if (error) {
    return (
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
        <Typography variant="body2" color="error">{error}</Typography>
        <Button size="small" startIcon={<Refresh />} onClick={reload}>Retry</Button>
      </Box>
    );
  }
  if (!list.length) return <Typography variant="body2" color="text.secondary">{emptyText}</Typography>;
  return (
    <>
      <Box component="ul" sx={{ listStyle: 'none', m: 0, p: 0 }}>
        {shown.map((ev) => <Row key={ev.id} ev={ev} fmt={fmt} />)}
      </Box>
      {list.length > limit && (
        <Button size="small" onClick={() => setAll((v) => !v)} sx={{ mt: 0.5 }}>
          {all ? 'Show less' : `Show all ${list.length}`}
        </Button>
      )}
    </>
  );
}

/**
 * The two read-only escalation cards: what was escalated, and what auto-learn
 * saved. One request feeds both. `kbReady` explains the empty state: in groups
 * without a Knowledge Base nothing can escalate, because /ask has nothing to try.
 */
export function EscalationCards({ botId, groupId, fmt, kbReady, onOpenKb, CardComponent, autoLearnOn }) {
  const data = useEscalations(botId, groupId);
  const pending = data.items.filter((e) => e.status === 'pending').length;
  const learned = data.items.filter((e) => e.learned).length;
  const Card = CardComponent;
  return (
    <>
      <Card
        id="tg.ai.escalation_log"
        title="Escalation log"
        badge={pending ? <Chip size="small" color="warning" variant="outlined" label={`${pending} waiting`} /> : null}
        help="Every question or problem the bot passed to a human, newest first. Tap one to see the admin's answer."
        sx={{ mb: 2 }}
      >
        <EscalationActivity
          data={data} fmt={fmt}
          emptyText={kbReady
            ? 'Nothing has been escalated yet. When /ask cannot answer from the Knowledge Base, the question shows up here.'
            : 'Nothing can escalate yet: questions are escalated when /ask cannot answer from the Knowledge Base, and this group has none set up.'}
        />
        {!kbReady && onOpenKb && (
          <Button size="small" sx={{ mt: 1, px: 0 }} onClick={onOpenKb}>Set up the Knowledge Base</Button>
        )}
      </Card>
      <Card
        id="tg.ai.escalation_learned"
        title="Learned from admins"
        badge={learned ? <Chip size="small" variant="outlined" label={learned} /> : null}
        help="When an admin replies to an escalation DM, the question and answer are saved as a Knowledge Base auto-reply, so the bot answers the same question itself next time."
        sx={{ mb: 2 }}
      >
        <EscalationActivity
          data={data} fmt={fmt} learnedOnly
          emptyText={autoLearnOn
            ? 'Nothing learned yet. Answers appear here after an admin replies to an escalation DM.'
            : 'Auto-learn is off, so admin replies are not saved.'}
        />
      </Card>
    </>
  );
}
