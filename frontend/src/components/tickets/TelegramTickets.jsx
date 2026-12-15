import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Alert, Box, Button, Chip, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel,
  IconButton, InputAdornment, Stack, Switch, TextField, ToggleButton, ToggleButtonGroup, Tooltip, Typography,
} from '@mui/material';
import { ContentCopy, MarkEmailUnread, Send, SupportAgent } from '@mui/icons-material';
import { toast } from 'react-toastify';
import EmptyState from '../EmptyState';

export const TICKETS_HELP = {
  setup: 'Members write to the admins through the bot’s private chat, from the link or the button you post. Each member has one open ticket per group.',
  inbox: 'Your answer reaches the member privately, from the bot, with Reply and Close buttons.',
};

const errText = (e, fallback) => e?.response?.data?.message || e?.response?.data?.error || fallback;
const when = (iso) => {
  const d = new Date(iso || '');
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
};

/**
 * Support tickets for a Telegram group.
 *   api     { get, saveSettings, postButton, thread, reply, setStatus }
 *   Card    CollapsibleCard
 *   target  where the contact button goes: fields(form, set)
 */
export default function TelegramTickets({ api, Card, target }) {
  const [data, setData] = useState(null);
  const [form, setForm] = useState(null);
  const [failed, setFailed] = useState(false);
  const [view, setView] = useState('open');
  const [openId, setOpenId] = useState(null);
  const [busy, setBusy] = useState('');
  const [where, setWhere] = useState({ topic_id: null });

  const load = useCallback(() => api.get()
    .then(({ data: d }) => {
      if (!d?.settings || !Array.isArray(d.open) || !Array.isArray(d.closed)) { setFailed(true); return null; }
      setData(d); setFailed(false); return d;
    })
    .catch(() => setFailed(true)), [api]);
  useEffect(() => { load().then((d) => d && setForm(d.settings)); }, [load]);

  if (failed && !data) {
    return <Alert severity="error" action={<Button color="inherit" size="small" onClick={load}>Retry</Button>}>Tickets didn’t load.</Alert>;
  }
  if (!data || !form) return <Box sx={{ display: 'flex', justifyContent: 'center', py: 4 }}><CircularProgress size={28} aria-label="Loading tickets" /></Box>;

  const set = (patch) => setForm((f) => ({ ...f, ...patch }));
  const dirty = form.enabled !== data.settings.enabled || (form.intro || '') !== (data.settings.intro || '');
  const rows = view === 'open' ? data.open : data.closed;

  const run = async (key, fn, ok) => {
    setBusy(key);
    try {
      const res = await fn();
      if (ok) toast.success(ok);
      return res || true;
    } catch (e) {
      toast.error(errText(e, "That didn't work. Try again."));
      return null;
    } finally {
      setBusy('');
    }
  };
  const save = async () => {
    const res = await run('save', () => api.saveSettings(form), 'Ticket settings saved');
    if (res?.data?.settings) { setData((cur) => ({ ...cur, ...res.data })); setForm(res.data.settings); }
  };
  const copy = () => navigator.clipboard?.writeText(data.link).then(() => toast.success('Link copied'), () => {});

  return (
    <>
      {data.kill_switch && <Alert severity="warning" sx={{ mt: 2 }}>Tickets are paused for maintenance.</Alert>}

      <Card id="tickets.setup" title="Tickets" help={TICKETS_HELP.setup} status={!!data.settings.enabled} defaultOpen={!data.settings.enabled}>
        <Stack spacing={2}>
          <Box><FormControlLabel control={<Switch checked={!!form.enabled} onChange={(e) => set({ enabled: e.target.checked })} />}
            label="Members can write to the admins" /></Box>
          <TextField label="First message from the bot (optional)" value={form.intro || ''} multiline maxRows={4}
            placeholder="Write your message to the admins. They answer here." inputProps={{ maxLength: 300 }}
            onChange={(e) => set({ intro: e.target.value })} />
          <Box>
            <Button variant="contained" disabled={!dirty || busy === 'save'} onClick={save}>{busy === 'save' ? 'Saving…' : 'Save'}</Button>
          </Box>
          {data.link && (
            <TextField label="Ticket link" value={data.link} size="small" InputProps={{
              readOnly: true,
              endAdornment: (
                <InputAdornment position="end">
                  <Tooltip title="Copy"><IconButton size="small" aria-label="Copy the ticket link" onClick={copy}><ContentCopy fontSize="small" /></IconButton></Tooltip>
                </InputAdornment>
              ),
            }} />
          )}
          {target.fields(where, (patch) => setWhere((w) => ({ ...w, ...patch })))}
          <Box>
            <Button variant="outlined" startIcon={<SupportAgent />} disabled={!data.settings.enabled || busy === 'button'}
              onClick={() => run('button', () => api.postButton(where), 'Contact button posted')}>
              Post contact button
            </Button>
          </Box>
        </Stack>
      </Card>

      <Card id="tickets.inbox" title="Inbox" help={TICKETS_HELP.inbox} defaultOpen={!!data.settings.enabled}
        badge={data.unread ? <Chip size="small" color="warning" label={`${data.unread} new`} /> : `${data.open.length} open`}>
        <ToggleButtonGroup size="small" exclusive value={view} onChange={(_, v) => v && setView(v)} aria-label="Which tickets" sx={{ mb: 1 }}>
          <ToggleButton value="open">Open · {data.open.length}</ToggleButton>
          <ToggleButton value="closed">Closed</ToggleButton>
        </ToggleButtonGroup>
        {!rows.length && <EmptyState icon={<MarkEmailUnread />} text={view === 'open' ? 'No open tickets.' : 'No closed tickets yet.'} />}
        {rows.map((t, i) => (
          <Box key={t.id} component="button" type="button" onClick={() => setOpenId(t.id)}
            sx={{ all: 'unset', boxSizing: 'border-box', display: 'flex', width: '100%', gap: 1, alignItems: 'center', py: 1.25, cursor: 'pointer',
              borderTop: i ? '1px solid' : 0, borderColor: 'divider', '&:focus-visible': { outline: '2px solid', outlineColor: 'primary.main' } }}>
            <Box sx={{ flex: 1, minWidth: 0 }}>
              <Typography variant="body2" fontWeight={t.unread ? 700 : 500} noWrap title={t.name}>{t.name}</Typography>
              <Typography variant="body2" color="text.secondary" noWrap title={t.subject}>{t.subject}</Typography>
            </Box>
            <Box sx={{ flexShrink: 0, textAlign: 'right' }}>
              <Typography variant="caption" color="text.secondary" sx={{ display: 'block' }}>{when(t.last_at)}</Typography>
              {t.unread && <Chip size="small" color="warning" label="New" sx={{ mt: 0.25 }} />}
            </Box>
          </Box>
        ))}
      </Card>

      <ThreadDialog id={openId} api={api} onClose={() => { setOpenId(null); load(); }} />
    </>
  );
}

function ThreadDialog({ id, api, onClose }) {
  const [th, setTh] = useState(null);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const end = useRef(null);

  useEffect(() => {
    if (!id) { setTh(null); return; }
    setText('');
    setError('');
    api.thread(id).then(({ data }) => setTh(data)).catch((e) => setError(errText(e, 'This ticket didn’t load.')));
  }, [id, api]);
  useEffect(() => { end.current?.scrollIntoView?.({ block: 'end' }); }, [th]);
  if (!id) return null;

  const send = async () => {
    setBusy('send');
    setError('');
    try {
      const { data } = await api.reply(id, text.trim());
      setTh(data);
      setText('');
    } catch (e) {
      setError(errText(e, "Couldn't send the answer."));
    } finally {
      setBusy('');
    }
  };
  const status = async (s) => {
    setBusy('status');
    setError('');
    try {
      const { data } = await api.setStatus(id, s);
      setTh((cur) => ({ ...cur, ticket: data.ticket }));
      toast.success(s === 'closed' ? 'Ticket closed' : 'Ticket reopened');
    } catch (e) {
      setError(errText(e, "That didn't work."));
    } finally {
      setBusy('');
    }
  };
  const open = th?.ticket.status === 'open';

  return (
    <Dialog open onClose={() => !busy && onClose()} fullWidth maxWidth="sm">
      <DialogTitle sx={{ overflowWrap: 'anywhere' }}>{th ? th.ticket.name : 'Ticket'}</DialogTitle>
      <DialogContent dividers>
        {!th && !error && <Box sx={{ display: 'flex', justifyContent: 'center', py: 3 }}><CircularProgress size={24} aria-label="Loading the ticket" /></Box>}
        {th && (
          <Stack spacing={1}>
            {th.messages.map((m) => (
              <Box key={m.id} sx={{ alignSelf: m.from_staff ? 'flex-end' : 'flex-start', maxWidth: '85%', px: 1.5, py: 1, borderRadius: 2,
                bgcolor: m.from_staff ? 'primary.main' : 'action.hover', color: m.from_staff ? 'primary.contrastText' : 'text.primary' }}>
                <Typography variant="body2" sx={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{m.text}</Typography>
                <Typography variant="caption" sx={{ display: 'block', opacity: 0.75, mt: 0.25, overflowWrap: 'anywhere' }}>
                  {m.from_staff ? m.author : 'Member'} · {when(m.created_at)}
                </Typography>
              </Box>
            ))}
            <div ref={end} />
          </Stack>
        )}
        {th && open && (
          <TextField fullWidth multiline minRows={2} maxRows={6} sx={{ mt: 2 }} label="Your answer" value={text}
            inputProps={{ maxLength: 2000 }} onChange={(e) => setText(e.target.value)} />
        )}
        {error && <Alert severity="error" sx={{ mt: 2 }}>{error}</Alert>}
      </DialogContent>
      <DialogActions sx={{ flexWrap: 'wrap', gap: 1 }}>
        {th && (open
          ? <Button color="inherit" disabled={!!busy} onClick={() => status('closed')}>Close ticket</Button>
          : <Button disabled={!!busy} onClick={() => status('open')}>Reopen</Button>)}
        <Box sx={{ flex: 1 }} />
        <Button onClick={onClose} disabled={!!busy}>Done</Button>
        {th && open && (
          <Button variant="contained" startIcon={<Send />} disabled={!text.trim() || !!busy} onClick={send}>
            {busy === 'send' ? 'Sending…' : 'Send'}
          </Button>
        )}
      </DialogActions>
    </Dialog>
  );
}
