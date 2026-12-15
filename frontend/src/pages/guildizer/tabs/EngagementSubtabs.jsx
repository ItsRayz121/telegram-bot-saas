/**
 * Engagement area subtabs (Telegizer-parity IA): Invite Links · Giveaways · Suggestions · Birthdays · Tickets ·
 * Starboard · Boosts · Events. Raids are a campaign type (Campaigns subtab). (The Campaigns subtab reuses CampaignsTab directly.)
 */
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Box, Grid, Typography, TextField, MenuItem, Button, Chip,
  CircularProgress, Alert, List, ListItem, ListItemText, Stack,
  FormControlLabel, Switch, IconButton, Tooltip,
} from '@mui/material';
import { RocketLaunch, Send, DeleteOutline, Add } from '@mui/icons-material';
import HelpTip from '../../../components/HelpTip';
import { MessagePreview, PreviewPanel } from '../../../components/preview/MessagePreview';
import guildizerApi from '../../../services/guildizerApi';
import ReferralDashboard from '../../../components/guildizer/ReferralDashboard';
import GuildizerCollapsibleCard from '../../../components/guildizer/GuildizerCollapsibleCard';
import Giveaways from '../../../components/Giveaways';
import Suggestions, { SUGGESTIONS_HELP } from '../../../components/Suggestions';
import Birthdays, { birthdaysHelp } from '../../../components/Birthdays';
import Rewards from '../../../components/rewards/Rewards';
import TimezoneSelect from '../../../components/TimezoneSelect';
import { FlowSteps } from '../../../components/FlowEmptyState';

const TEXT_TYPES = new Set([0, 5]);

/** The text channel a feature posts in, kept as form.channel_id. */
function PostIn({ channels, form, set }) {
  const list = channels.filter((c) => TEXT_TYPES.has(c.type));
  const known = list.some((c) => String(c.id) === String(form.channel_id));
  return (
    <TextField select label="Post in" value={known ? form.channel_id : ''} onChange={(e) => set({ channel_id: e.target.value })}
      error={!!form.channel_id && !known} helperText={form.channel_id && !known ? 'That channel doesn’t exist any more. Choose another.' : ''}>
      {list.map((c) => <MenuItem key={c.id} value={c.id}># {c.name}</MenuItem>)}
    </TextField>
  );
}

/** Rewards shop: members spend earned XP (shared with Telegizer). */
export function RewardsSubtab({ guildId, channels = [], roles = [], onOpenGiveaways, onOpenXp }) {
  const api = useMemo(() => {
    const url = `/api/guilds/${guildId}/rewards`;
    return {
      get: () => guildizerApi.get(url),
      create: (body) => guildizerApi.post(url, body),
      update: (id, body) => guildizerApi.put(`${url}/${id}`, body),
      remove: (id) => guildizerApi.delete(`${url}/${id}`),
      postShop: (body) => guildizerApi.post(`${url}/shop`, body),
      decide: (id, decision) => guildizerApi.post(`${url}/redemptions/${id}`, { decision }),
      exportCsv: () => guildizerApi.get(`${url}/redemptions.csv`, { responseType: 'blob' }),
    };
  }, [guildId]);
  const target = {
    fromShop: (s) => ({ channel_id: s.channel_id || '' }),
    ready: (form) => !!form.channel_id,
    fields: (form, set) => <PostIn channels={channels} form={form} set={set} />,
  };
  return (
    <Rewards api={api} place="server" Card={GuildizerCollapsibleCard} target={target} roles={roles}
      onOpenGiveaways={onOpenGiveaways} onOpenXp={onOpenXp} billingUrl={`/guildizer/servers/${guildId}?tab=Settings&sub=Billing`} />
  );
}

export function SuggestionsSubtab({ guildId, channels = [] }) {
  const api = useMemo(() => {
    const url = `/api/guilds/${guildId}/suggestions`;
    return { get: () => guildizerApi.get(url), save: (body) => guildizerApi.put(url, body), decide: (id, body) => guildizerApi.post(`${url}/${id}`, body) };
  }, [guildId]);
  return (
    <GuildizerCollapsibleCard id="gz.engagement.suggestions" title="Suggestions" help={SUGGESTIONS_HELP} defaultOpen>
      <Suggestions bare api={api} place="server" target={{
        ready: (form) => !!form.channel_id,
        fields: (form, set) => <PostIn channels={channels} form={form} set={set} />,
      }} />
    </GuildizerCollapsibleCard>
  );
}

export function BirthdaysSubtab({ guildId, channels = [], roles = [] }) {
  const api = useMemo(() => {
    const url = `/api/guilds/${guildId}/birthdays`;
    return { get: () => guildizerApi.get(url), save: (body) => guildizerApi.put(url, body) };
  }, [guildId]);
  return (
    <GuildizerCollapsibleCard id="gz.engagement.birthdays" title="Birthdays" defaultOpen
      help={birthdaysHelp('Members use /birthday and choose their day and month.')}>
      <Birthdays bare api={api} place="server" usage="Members use /birthday and choose their day and month." target={{
        ready: (form) => !!form.channel_id,
        fields: (form, set) => (
          <>
            <PostIn channels={channels} form={form} set={set} />
            <TextField select label="Role for the day" value={form.role_id} InputLabelProps={{ shrink: true }} SelectProps={{ displayEmpty: true }}
              helperText="Given for 24 hours. Anyone can set a birthday, so roles with staff permissions are refused."
              onChange={(e) => set({ role_id: e.target.value })}>
              <MenuItem value="">No role</MenuItem>
              {roles.filter((r) => r.name !== '@everyone').map((r) => <MenuItem key={r.id} value={r.id}>@{r.name}</MenuItem>)}
            </TextField>
            <TimezoneSelect value={form.timezone} size="medium" onChange={(timezone) => set({ timezone })} />
          </>
        ),
      }} />
    </GuildizerCollapsibleCard>
  );
}

/** Giveaways with an Enter button, in a text channel, for everyone or one role. */
export function GiveawaysSubtab({ guildId, channels = [], roles = [] }) {
  const api = useMemo(() => {
    const url = `/api/guilds/${guildId}/giveaways`;
    return {
      list: () => guildizerApi.get(url),
      create: (body) => guildizerApi.post(url, body),
      act: (id, action, body) => guildizerApi.post(`${url}/${id}/${action}`, body),
    };
  }, [guildId]);
  const nameOf = (list, id) => list.find((x) => String(x.id) === String(id))?.name;
  const target = {
    empty: { channel_id: '', role_id: '' },
    ready: (form) => !!form.channel_id,
    text: (g) => `#${nameOf(channels, g.channel_id) || 'deleted channel'}${g.role_id ? ` · @${nameOf(roles, g.role_id) || 'deleted role'} only` : ''}`,
    fields: (form, set) => (
      <>
        <PostIn channels={channels} form={form} set={set} />
        <TextField select label="Who can enter" value={form.role_id} InputLabelProps={{ shrink: true }} SelectProps={{ displayEmpty: true }}
          onChange={(e) => set({ role_id: e.target.value })}>
          <MenuItem value="">Everyone</MenuItem>
          {roles.filter((r) => r.name !== '@everyone').map((r) => <MenuItem key={r.id} value={r.id}>Only @{r.name}</MenuItem>)}
        </TextField>
      </>
    ),
  };
  return (
    <GuildizerCollapsibleCard id="gz.engagement.giveaways" title="Giveaways" defaultOpen
      help="Members press one button to enter. The bot picks the winners when the time is up.">
      <Giveaways bare api={api} place="server" target={target} billingUrl={`/guildizer/servers/${guildId}?tab=Settings&sub=Billing`} />
    </GuildizerCollapsibleCard>
  );
}

// ── Invite Links: referral tracking + reward settings ─────────────────────────
export function InviteLinksSubtab({ guildId }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [xp, setXp] = useState(0);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [xpError, setXpError] = useState(null);

  const reload = useCallback(async () => {
    try {
      const { data: res } = await guildizerApi.get(`/api/guilds/${guildId}/referrals`);
      setData(res); setXp(res.xp_per_referral || 0); setError(null);
    } catch { setError('Failed to load invite tracking.'); setData({ leaderboard: [], recent: [] }); }
  }, [guildId]);

  useEffect(() => { reload(); }, [reload]);

  async function saveXp() {
    setBusy(true); setSaved(false); setXpError(null);
    try {
      const { data: res } = await guildizerApi.put(`/api/guilds/${guildId}/referrals/settings`, { xp_per_referral: Number(xp) });
      setData((d) => ({ ...d, xp_per_referral: res.xp_per_referral })); setXp(res.xp_per_referral); setSaved(true);
    } catch { setXpError('Save failed. Please try again.'); }
    setBusy(false);
  }

  if (data === null) return <Box sx={{ display: 'grid', placeItems: 'center', py: 4 }}><CircularProgress /></Box>;

  return (
    <Box>
      {error && <Alert severity="warning" sx={{ mb: 2 }} onClose={() => setError(null)}>{error}</Alert>}
      <ReferralDashboard data={data} xp={xp} setXp={(v) => { setXp(v); setSaved(false); }}
        onSave={saveXp} saving={busy} saved={saved} xpError={xpError} />
    </Box>
  );
}

// Small heading that splits a long settings card into named groups.
function SectionLabel({ children, first = false }) {
  return (
    <Typography variant="overline" color="text.secondary"
      sx={{ display: 'block', lineHeight: 1.6, mt: first ? 0 : 2, mb: 0.25, letterSpacing: 0.6 }}>
      {children}
    </Typography>
  );
}

// ── Tickets: button → private support thread, transcript on close ─────────────
const AUTO_CLOSE_CHOICES = [
  { v: 0, label: 'Never' }, { v: 12, label: 'After 12 hours' }, { v: 24, label: 'After 1 day' },
  { v: 48, label: 'After 2 days' }, { v: 72, label: 'After 3 days' }, { v: 168, label: 'After 7 days' },
];
const MAX_TICKET_TYPES = 5;

// Intake questions: one per line, up to 5, 45 characters each (Discord form limit).
const NO_QUESTIONS = [];
function QuestionsField({ value = NO_QUESTIONS, onChange, label = 'Questions asked before the ticket opens (optional)' }) {
  const [text, setText] = useState((value || []).join('\n'));
  useEffect(() => { setText((value || []).join('\n')); }, [value]); // eslint-disable-line react-hooks/exhaustive-deps
  const lines = text.split('\n').map((l) => l.trim()).filter(Boolean);
  const tooLong = lines.some((l) => l.length > 45);
  return (
    <TextField fullWidth multiline minRows={2} size="small" margin="dense" label={label} value={text}
      placeholder={'What do you need help with?\nYour order or wallet ID'}
      error={lines.length > 5 || tooLong}
      helperText={lines.length > 5 ? 'Up to 5 questions.' : tooLong ? 'Keep each question to 45 characters.' : 'One per line, up to 5.'}
      onChange={(e) => setText(e.target.value)}
      onBlur={() => onChange(lines.slice(0, 5).map((l) => l.slice(0, 45)))} />
  );
}

// Ticket types: one button each on the panel, with their own questions and role.
function TicketTypesEditor({ topics, roles, onChange }) {
  const update = (i, patch) => onChange(topics.map((t, j) => (j === i ? { ...t, ...patch } : t)));
  return (
    <Box sx={{ mt: 1 }}>
      <Box sx={{ display: 'flex', alignItems: 'center' }}>
        <Typography variant="subtitle2">Ticket types</Typography>
        <HelpTip title="Ticket types">Optional. Each type is its own button on the panel (for example Billing or Report a member), with its own questions and role to ping.</HelpTip>
      </Box>
      {topics.map((t, i) => (
        <Box key={i} sx={{ pl: 1, my: 1, borderLeft: '3px solid', borderColor: 'divider' }}>
          <Stack direction={{ xs: 'column', sm: 'row' }} spacing={{ xs: 0, sm: 1 }} alignItems={{ sm: 'flex-start' }}>
            <TextField size="small" margin="dense" label={`Type ${i + 1} button`} value={t.label}
              inputProps={{ maxLength: 80 }} onChange={(e) => update(i, { label: e.target.value })} sx={{ flex: 1 }} />
            <Stack direction="row" spacing={1} alignItems="flex-start" sx={{ flex: 1 }}>
              <TextField select fullWidth size="small" margin="dense" label="Role to ping"
                SelectProps={{ displayEmpty: true }} InputLabelProps={{ shrink: true }}
                value={t.support_role_id || ''} onChange={(e) => update(i, { support_role_id: e.target.value || null })}>
                <MenuItem value="">Default support role</MenuItem>
                {roles.map((r) => <MenuItem key={r.id} value={r.id}>{r.name}</MenuItem>)}
              </TextField>
              <IconButton aria-label={`Remove type ${i + 1}`} size="small" sx={{ mt: 1.5 }}
                onClick={() => onChange(topics.filter((_, j) => j !== i))}>
                <DeleteOutline fontSize="small" />
              </IconButton>
            </Stack>
          </Stack>
          <QuestionsField value={t.questions} onChange={(questions) => update(i, { questions })} />
        </Box>
      ))}
      <Button size="small" startIcon={<Add />} disabled={topics.length >= MAX_TICKET_TYPES}
        onClick={() => onChange([...topics, { label: '', questions: [], support_role_id: null }])}>
        Add ticket type
      </Button>
    </Box>
  );
}

export function TicketsSubtab({ guildId, channels = [], roles = [] }) {
  const textChannels = channels.filter((c) => TEXT_TYPES.has(c.type));
  const assignableRoles = roles.filter((r) => !r.managed && r.name !== '@everyone');
  const [cfg, setCfg] = useState(null);
  const [error, setError] = useState(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);

  const reload = useCallback(async () => {
    try {
      const { data } = await guildizerApi.get(`/api/guilds/${guildId}/tickets`);
      setCfg(data); setError(null);
    } catch { setError('Failed to load ticket settings.'); }
  }, [guildId]);

  useEffect(() => { reload(); }, [reload]);

  const set = (patch) => { setSaved(false); setCfg((c) => ({ ...c, ...patch })); };

  async function save() {
    setBusy(true);
    try {
      const { data } = await guildizerApi.put(`/api/guilds/${guildId}/tickets`, cfg);
      setCfg(data); setSaved(true); setError(null);
    } catch { setError('Save failed.'); }
    setBusy(false);
  }

  async function postPanel() {
    setBusy(true);
    try {
      await guildizerApi.put(`/api/guilds/${guildId}/tickets`, cfg);
      await guildizerApi.post(`/api/guilds/${guildId}/tickets/panel`);
      await reload();
    } catch (e) { setError(e?.response?.data?.message || 'Could not queue the panel.'); }
    setBusy(false);
  }

  async function removePanel() {
    setBusy(true);
    try {
      await guildizerApi.delete(`/api/guilds/${guildId}/tickets/panel`);
      await reload();
    } catch { setError('Could not queue the removal.'); }
    setBusy(false);
  }

  if (cfg === null) return <Box sx={{ display: 'grid', placeItems: 'center', py: 4 }}><CircularProgress /></Box>;

  const panelStatus = cfg.needs_post ? { label: 'posting…', color: 'warning' }
    : cfg.needs_delete ? { label: 'removing…', color: 'warning' }
    : cfg.post_error ? { label: cfg.post_error, color: 'error' }
    : cfg.panel_message_id ? { label: 'panel posted', color: 'success' }
    : { label: 'not posted', color: 'default' };

  // Why the list below is empty, in one line: tickets only exist once the system is on
  // and the panel (the message with the "Open a ticket" button) is posted in Discord.
  const nextStep = !cfg.enabled ? 'Tickets are off. Switch on “Enabled”, pick a panel channel, save, then post the panel.'
    : !cfg.panel_channel_id ? 'Pick a panel channel, save, then post the panel.'
    : !cfg.panel_message_id && !cfg.needs_post ? 'Post the panel so members get the “Open a ticket” button.'
    : null;

  return (
    <Grid container spacing={1.5}>
      {error && <Grid item xs={12}><Alert severity="warning" onClose={() => setError(null)}>{error}</Alert></Grid>}

      <Grid item xs={12}>
        <FlowSteps sx={{ display: { xs: 'none', sm: 'flex' } }} steps={['Panel posted in a channel', 'Member clicks the button', 'Private thread with your staff', 'Closed → transcript saved']} />
      </Grid>

      <Grid item xs={12}>
        <GuildizerCollapsibleCard
          id="gz.engagement.ticket_system" status={!!cfg.enabled}
          title="Ticket system"
          help={`Members click a button on the panel to open a private support thread. Closing it saves a transcript.${nextStep ? ` Next: ${nextStep}` : ''}`}
          action={(
            <FormControlLabel sx={{ mr: 0 }} label="Enabled"
              control={<Switch checked={!!cfg.enabled} onChange={(e) => set({ enabled: e.target.checked })} />} />
          )}
        >
          <SectionLabel first>Panel</SectionLabel>
          <TextField select fullWidth size="small" margin="dense" label="Panel channel"
            value={cfg.panel_channel_id || ''} onChange={(e) => set({ panel_channel_id: e.target.value || null })}>
            <MenuItem value="">— pick a channel —</MenuItem>
            {textChannels.map((c) => <MenuItem key={c.id} value={c.id}># {c.name}</MenuItem>)}
          </TextField>
          <TextField fullWidth size="small" margin="dense" label="Panel title"
            value={cfg.panel_title} inputProps={{ maxLength: 256 }} onChange={(e) => set({ panel_title: e.target.value })} />
          <TextField fullWidth multiline minRows={2} size="small" margin="dense" label="Panel message"
            value={cfg.panel_message} inputProps={{ maxLength: 2000 }} onChange={(e) => set({ panel_message: e.target.value })} />
          {!(cfg.topics || []).length && (
            <>
              <TextField fullWidth size="small" margin="dense" label="Button label"
                value={cfg.button_label} inputProps={{ maxLength: 80 }} onChange={(e) => set({ button_label: e.target.value })} />
              <QuestionsField value={cfg.questions} onChange={(questions) => set({ questions })} />
            </>
          )}
          <TicketTypesEditor topics={cfg.topics || []} roles={assignableRoles}
            onChange={(topics) => set({ topics })} />
          <PreviewPanel label="Preview ticket panel">
            <MessagePreview platform="discord" syntax="single" kind="ticket panel" botName="Guildizer"
              text="" embed={{ title: cfg.panel_title || 'Need help?', description: cfg.panel_message || '', color: '#5865F2' }}
              buttons={[((cfg.topics || []).length ? cfg.topics.map((t) => ({ text: t.label || 'Ticket' })) : [{ text: cfg.button_label || 'Open a ticket' }])]}
              destination={cfg.panel_channel_id ? `#${(textChannels.find((c) => c.id === cfg.panel_channel_id) || {}).name || 'panel channel'}` : 'The panel channel you pick'} />
            {cfg.welcome_message && (
              <Box sx={{ mt: 1.5 }}>
                <Typography variant="caption" color="text.secondary">Inside a new ticket</Typography>
                <MessagePreview platform="discord" syntax="single" kind="ticket first message" botName="Guildizer"
                  text={cfg.welcome_message} destination="The member's private ticket thread" />
              </Box>
            )}
          </PreviewPanel>

          <SectionLabel>Routing</SectionLabel>
          <TextField select fullWidth size="small" margin="dense" label="Support role (pinged into each ticket)"
            value={cfg.support_role_id || ''} onChange={(e) => set({ support_role_id: e.target.value || null })}>
            <MenuItem value="">— none —</MenuItem>
            {assignableRoles.map((r) => <MenuItem key={r.id} value={r.id}>{r.name}</MenuItem>)}
          </TextField>
          <TextField select fullWidth size="small" margin="dense"
            label="Staff alert channel"
            value={cfg.alert_channel_id || ''} onChange={(e) => set({ alert_channel_id: e.target.value || null })}
            InputProps={{ endAdornment: <HelpTip title="Staff alert channel">Posts “New ticket #N opened by …” with a jump link, so staff see new tickets without watching every thread.</HelpTip> }}>
            <MenuItem value="">— no separate alert —</MenuItem>
            {textChannels.map((c) => <MenuItem key={c.id} value={c.id}># {c.name}</MenuItem>)}
          </TextField>
          <TextField select fullWidth size="small" margin="dense" label="Transcript channel"
            value={cfg.transcript_channel_id || ''} onChange={(e) => set({ transcript_channel_id: e.target.value || null })}>
            <MenuItem value="">— don't keep transcripts —</MenuItem>
            {textChannels.map((c) => <MenuItem key={c.id} value={c.id}># {c.name}</MenuItem>)}
          </TextField>
          <SectionLabel>Behaviour</SectionLabel>
          <TextField fullWidth multiline minRows={2} size="small" margin="dense"
            label="First message inside a new ticket (optional)"
            value={cfg.welcome_message} inputProps={{ maxLength: 1500 }} onChange={(e) => set({ welcome_message: e.target.value })} />
          <Stack direction="row" spacing={1}>
            <TextField type="number" size="small" margin="dense" label="Max open per member"
              value={cfg.max_open_per_member} inputProps={{ min: 1, max: 10 }}
              onChange={(e) => set({ max_open_per_member: Number(e.target.value) })} sx={{ flex: 1 }} />
            <TextField select size="small" margin="dense" label="Auto-close when quiet"
              value={AUTO_CLOSE_CHOICES.some((c) => c.v === cfg.auto_close_hours) ? cfg.auto_close_hours : 0}
              onChange={(e) => set({ auto_close_hours: Number(e.target.value) })} sx={{ flex: 1 }}>
              {AUTO_CLOSE_CHOICES.map((c) => <MenuItem key={c.v} value={c.v}>{c.label}</MenuItem>)}
            </TextField>
          </Stack>
          <FormControlLabel sx={{ display: 'flex' }} label={<Typography variant="body2">DM the member the transcript</Typography>}
            control={<Switch size="small" checked={cfg.dm_transcript !== false} onChange={(e) => set({ dm_transcript: e.target.checked })} />} />
          <FormControlLabel sx={{ display: 'flex' }} label={<Typography variant="body2">Delete thread on close (not archive)</Typography>}
            control={<Switch size="small" checked={!!cfg.delete_on_close} onChange={(e) => set({ delete_on_close: e.target.checked })} />} />
          <Stack direction="row" spacing={1} alignItems="center" mt={1} flexWrap="wrap" useFlexGap>
            <Button variant="contained" size="small" disabled={busy} onClick={save}>
              {saved ? 'Saved ✓' : 'Save'}
            </Button>
            <Button startIcon={<Send />} variant="outlined" size="small"
              disabled={busy || !cfg.panel_channel_id} onClick={postPanel}>
              {cfg.panel_message_id ? 'Re-post panel' : 'Post panel'}
            </Button>
            {cfg.panel_message_id && (
              <Button startIcon={<DeleteOutline />} color="inherit" size="small"
                disabled={busy} onClick={removePanel}>
                Remove panel
              </Button>
            )}
            <Chip size="small" variant="outlined" label={panelStatus.label} color={panelStatus.color} />
          </Stack>
        </GuildizerCollapsibleCard>
      </Grid>

      <Grid item xs={12}>
        <GuildizerCollapsibleCard
          id="gz.engagement.open_tickets"
          title={`Open tickets${cfg.open?.length ? ` (${cfg.open.length})` : ''}`}
          defaultOpen
        >
          {(!cfg.open || cfg.open.length === 0) &&
            <Typography variant="body2" color="text.secondary">No open tickets{cfg.counter > 0 ? ` · ${cfg.counter} handled` : ''}.</Typography>}
          <List dense>
            {(cfg.open || []).map((t) => (
              <ListItem key={t.thread_id} disableGutters
                secondaryAction={<Typography variant="caption" color="text.disabled">
                  {t.opened_at ? new Date(t.opened_at + 'Z').toLocaleString([], { dateStyle: 'short', timeStyle: 'short' }) : ''}
                </Typography>}>
                <Chip size="small" variant="outlined" label={`#${String(t.number).padStart(4, '0')}`} sx={{ mr: 1 }} />
                <ListItemText primary={t.username || t.user_id}
                  secondary={[t.topic, t.claimed_by_name && `claimed by ${t.claimed_by_name}`].filter(Boolean).join(' · ') || null}
                  primaryTypographyProps={{ variant: 'body2', noWrap: true }}
                  secondaryTypographyProps={{ variant: 'caption', noWrap: true }} sx={{ pr: 10 }} />
              </ListItem>
            ))}
          </List>
        </GuildizerCollapsibleCard>
      </Grid>

      {(cfg.recent_closed || []).length > 0 && (
        <Grid item xs={12}>
          <GuildizerCollapsibleCard id="gz.engagement.closed_tickets"
            title={`Recently closed (${cfg.recent_closed.length})`}
            help="The last 20 closed tickets. Full transcripts are in the transcript channel.">
            <List dense>
              {cfg.recent_closed.map((t) => (
                <ListItem key={`${t.number}-${t.closed_at}`} disableGutters
                  secondaryAction={<Typography variant="caption" color="text.disabled">
                    {t.closed_at ? new Date(t.closed_at + 'Z').toLocaleDateString() : ''}
                  </Typography>}>
                  <Chip size="small" variant="outlined" label={`#${String(t.number).padStart(4, '0')}`} sx={{ mr: 1 }} />
                  <ListItemText primary={t.username || '-'}
                    secondary={[t.topic, t.reason === 'inactive' ? 'auto-closed' : `closed by ${t.closed_by}`].filter(Boolean).join(' · ')}
                    primaryTypographyProps={{ variant: 'body2', noWrap: true }}
                    secondaryTypographyProps={{ variant: 'caption', noWrap: true }} sx={{ pr: 10 }} />
                </ListItem>
              ))}
            </List>
          </GuildizerCollapsibleCard>
        </Grid>
      )}
    </Grid>
  );
}

// ── Starboard: ⭐-threshold reposts to a best-of channel ───────────────────────
export function StarboardSubtab({ guildId, channels = [] }) {
  const textChannels = channels.filter((c) => TEXT_TYPES.has(c.type));
  const [cfg, setCfg] = useState(null);
  const [error, setError] = useState(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let alive = true;
    guildizerApi.get(`/api/guilds/${guildId}/starboard`)
      .then(({ data }) => { if (alive) setCfg(data); })
      .catch(() => { if (alive) setError('Failed to load starboard settings.'); });
    return () => { alive = false; };
  }, [guildId]);

  const set = (patch) => { setSaved(false); setCfg((c) => ({ ...c, ...patch })); };

  async function save() {
    setBusy(true);
    try {
      const { data } = await guildizerApi.put(`/api/guilds/${guildId}/starboard`, cfg);
      setCfg(data); setSaved(true); setError(null);
    } catch { setError('Save failed.'); }
    setBusy(false);
  }

  if (cfg === null && !error) return <Box sx={{ display: 'grid', placeItems: 'center', py: 4 }}><CircularProgress /></Box>;

  return (
    <Grid container spacing={1.5}>
      {error && <Grid item xs={12}><Alert severity="warning" onClose={() => setError(null)}>{error}</Alert></Grid>}

      {cfg && (
        <Grid item xs={12}>
          <GuildizerCollapsibleCard
            id="gz.engagement.starboard" status={!!cfg.enabled}
            title="Starboard"
            help="When a message collects enough reactions, the bot reposts it to your best-of channel and keeps the count updated."
            action={(
              <FormControlLabel sx={{ mr: 0 }} label="Enabled"
                control={<Switch checked={!!cfg.enabled} onChange={(e) => set({ enabled: e.target.checked })} />} />
            )}
          >
            <TextField select fullWidth size="small" margin="dense" label="Starboard channel"
              value={cfg.channel_id || ''} onChange={(e) => set({ channel_id: e.target.value || null })}>
              <MenuItem value="">— pick a channel —</MenuItem>
              {textChannels.map((c) => <MenuItem key={c.id} value={c.id}># {c.name}</MenuItem>)}
            </TextField>
            <Stack direction="row" spacing={1}>
              <TextField size="small" margin="dense" label="Emoji" value={cfg.emoji}
                inputProps={{ maxLength: 64 }} onChange={(e) => set({ emoji: e.target.value })} sx={{ flex: 1 }} />
              <TextField type="number" size="small" margin="dense" label="Stars needed"
                value={cfg.threshold} inputProps={{ min: 1, max: 100 }}
                onChange={(e) => set({ threshold: Number(e.target.value) })} sx={{ flex: 1 }} />
            </Stack>
            <FormControlLabel sx={{ display: 'block', mt: 0.5 }} label="Let authors star their own messages"
              control={<Switch checked={!!cfg.allow_self_star} onChange={(e) => set({ allow_self_star: e.target.checked })} />} />
            <Stack direction="row" spacing={1} alignItems="center" mt={1}>
              <Button variant="contained" size="small" disabled={busy} onClick={save}>
                {saved ? 'Saved ✓' : 'Save'}
              </Button>
              {cfg.posted_count > 0 && (
                <Typography variant="caption" color="text.secondary">
                  {cfg.posted_count} message{cfg.posted_count === 1 ? '' : 's'} on the board
                </Typography>
              )}
            </Stack>
          </GuildizerCollapsibleCard>
        </Grid>
      )}
    </Grid>
  );
}

// ── Events: native Discord scheduled events from the dashboard ────────────────
const VOICEISH_TYPES = { voice: 2, stage: 13 };
const EVENT_STATUS_COLOR = { draft: 'warning', pending: 'default', created: 'info', done: 'success', failed: 'error', cancelled: 'default' };

export function EventsSubtab({ guildId, channels = [] }) {
  const textChannels = channels.filter((c) => TEXT_TYPES.has(c.type));
  const [events, setEvents] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [entityType, setEntityType] = useState('external');
  const [channelId, setChannelId] = useState('');
  const [location, setLocation] = useState('');
  const [startAt, setStartAt] = useState('');
  const [endAt, setEndAt] = useState('');
  const [remind, setRemind] = useState(15);
  const [remindChannel, setRemindChannel] = useState('');
  const [mode, setMode] = useState('now'); // now | draft

  const voiceChannels = channels.filter((c) => c.type === VOICEISH_TYPES[entityType]);

  const reload = useCallback(() => guildizerApi.get(`/api/guilds/${guildId}/events`)
    .then(({ data }) => setEvents(data.events || []))
    .catch(() => { setError('Failed to load events.'); setEvents([]); }), [guildId]);
  useEffect(() => { reload(); }, [reload]);

  async function add() {
    setBusy(true); setError(null);
    try {
      await guildizerApi.post(`/api/guilds/${guildId}/events`, {
        name, description, entity_type: entityType,
        channel_id: entityType === 'external' ? null : channelId,
        location: entityType === 'external' ? location : '',
        start_at: new Date(startAt).toISOString(),
        end_at: endAt ? new Date(endAt).toISOString() : null,
        remind_minutes: remind,
        reminder_channel_id: remindChannel || null,
        draft: mode === 'draft',
      });
      setName(''); setDescription(''); setLocation(''); setStartAt(''); setEndAt('');
      await reload();
    } catch { setError('Could not create the event.'); }
    setBusy(false);
  }

  async function publish(id) {
    setError(null);
    try {
      await guildizerApi.post(`/api/guilds/${guildId}/events/${id}/publish`);
      await reload();
    } catch { setError('Could not publish the draft — make sure the start time is still in the future.'); }
  }

  if (events === null) return <Box sx={{ display: 'grid', placeItems: 'center', py: 4 }}><CircularProgress /></Box>;

  const formOk = name.trim() && startAt
    && (entityType === 'external' ? location.trim() : channelId);

  return (
    <Grid container spacing={1.5}>
      {error && <Grid item xs={12}><Alert severity="warning" onClose={() => setError(null)}>{error}</Alert></Grid>}

      <Grid item xs={12}>
        <GuildizerCollapsibleCard id="gz.engagement.new_server_event" title="New server event"
          help="Creates a Discord scheduled event members can mark interest in. The bot needs the Manage Events permission.">
          <TextField fullWidth size="small" margin="dense" label="Event name"
            value={name} inputProps={{ maxLength: 100 }} onChange={(e) => setName(e.target.value)} />
          <TextField fullWidth multiline minRows={2} size="small" margin="dense" label="Description"
            value={description} inputProps={{ maxLength: 1000 }} onChange={(e) => setDescription(e.target.value)} />
          <TextField select fullWidth size="small" margin="dense" label="Where"
            value={entityType} onChange={(e) => { setEntityType(e.target.value); setChannelId(''); }}>
            <MenuItem value="external">Somewhere else (external)</MenuItem>
            <MenuItem value="voice">Voice channel</MenuItem>
            <MenuItem value="stage">Stage channel</MenuItem>
          </TextField>
          {entityType === 'external' ? (
            <TextField fullWidth size="small" margin="dense" label="Location (link or place)"
              value={location} inputProps={{ maxLength: 200 }} onChange={(e) => setLocation(e.target.value)} />
          ) : (
            <TextField select fullWidth size="small" margin="dense" label="Channel"
              value={channelId} onChange={(e) => setChannelId(e.target.value)}>
              {voiceChannels.map((c) => <MenuItem key={c.id} value={c.id}>🔊 {c.name}</MenuItem>)}
            </TextField>
          )}
          <Stack direction="row" spacing={1}>
            <TextField type="datetime-local" size="small" margin="dense" label="Starts"
              InputLabelProps={{ shrink: true }} value={startAt} onChange={(e) => setStartAt(e.target.value)} sx={{ flex: 1 }} />
            <TextField type="datetime-local" size="small" margin="dense" label="Ends (optional)"
              InputLabelProps={{ shrink: true }} value={endAt} onChange={(e) => setEndAt(e.target.value)} sx={{ flex: 1 }} />
          </Stack>
          <Stack direction="row" spacing={1} sx={{ mt: 1 }}>
            <TextField type="number" size="small" margin="dense" label="Remind (min before, 0 = off)"
              value={remind} inputProps={{ min: 0, max: 1440 }}
              onChange={(e) => setRemind(Number(e.target.value))} sx={{ flex: 1 }} />
            <TextField select size="small" margin="dense" label="Reminder channel"
              value={remindChannel} onChange={(e) => setRemindChannel(e.target.value)} sx={{ flex: 1 }}>
              <MenuItem value="">— none —</MenuItem>
              {textChannels.map((c) => <MenuItem key={c.id} value={c.id}># {c.name}</MenuItem>)}
            </TextField>
          </Stack>
          <TextField select fullWidth size="small" margin="dense" label="When to create"
            value={mode} onChange={(e) => setMode(e.target.value)}>
            <MenuItem value="now">Create on Discord now</MenuItem>
            <MenuItem value="draft">Save as draft (publish later)</MenuItem>
          </TextField>
          <Button startIcon={<RocketLaunch />} variant="contained" size="small" sx={{ mt: 1 }}
            disabled={busy || !formOk} onClick={add}>
            {mode === 'draft' ? 'Save draft' : 'Create event'}
          </Button>
        </GuildizerCollapsibleCard>
      </Grid>

      <Grid item xs={12}>
        <GuildizerCollapsibleCard id="gz.engagement.events_list" title="Upcoming & recent"
          help="Scheduled events with their status. Cancel or remove them here.">
          {events.length === 0 && <Typography variant="body2" color="text.secondary">No events yet.</Typography>}
          <List dense>
            {events.map((ev) => (
              // Flex row (not absolute secondaryAction) so the title truncates and
              // the actions stay clear of it — icon delete keeps it compact.
              <ListItem key={ev.id} disableGutters sx={{ gap: 1, alignItems: 'flex-start' }}>
                <Chip size="small" label={ev.status} color={EVENT_STATUS_COLOR[ev.status] || 'default'}
                  variant="outlined" sx={{ flexShrink: 0, mt: 0.25 }} />
                <ListItemText
                  sx={{ my: 0, minWidth: 0 }}
                  primary={ev.name}
                  secondary={`${new Date(ev.start_at).toLocaleString()}${ev.error ? ` · ${ev.error}` : ''}`}
                  primaryTypographyProps={{ variant: 'body2', noWrap: true }}
                  secondaryTypographyProps={{ variant: 'caption', noWrap: true }} />
                <Box sx={{ flexShrink: 0, display: 'flex', alignItems: 'center', gap: 0.25 }}>
                  {ev.status === 'draft' && (
                    <Tooltip title="Publish now">
                      <IconButton size="small" color="primary" onClick={() => publish(ev.id)}>
                        <RocketLaunch fontSize="small" />
                      </IconButton>
                    </Tooltip>
                  )}
                  <Tooltip title={ev.status === 'created' ? 'Cancel event' : 'Remove'}>
                    <IconButton size="small" color="error"
                      onClick={() => guildizerApi.delete(`/api/guilds/${guildId}/events/${ev.id}`).then(reload)}>
                      <DeleteOutline fontSize="small" />
                    </IconButton>
                  </Tooltip>
                </Box>
              </ListItem>
            ))}
          </List>
        </GuildizerCollapsibleCard>
      </Grid>
    </Grid>
  );
}

// ── Boosts: thank-you post + reward role + XP on server boost ─────────────────
export function BoostsSubtab({ guildId, channels = [], roles = [] }) {
  const textChannels = channels.filter((c) => TEXT_TYPES.has(c.type));
  const [cfg, setCfg] = useState(null);
  const [error, setError] = useState(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let alive = true;
    guildizerApi.get(`/api/guilds/${guildId}/boosts`)
      .then(({ data }) => { if (alive) setCfg(data); })
      .catch(() => { if (alive) setError('Failed to load boost settings.'); });
    return () => { alive = false; };
  }, [guildId]);

  const set = (patch) => { setSaved(false); setCfg((c) => ({ ...c, ...patch })); };

  async function save() {
    setBusy(true);
    try {
      const { data } = await guildizerApi.put(`/api/guilds/${guildId}/boosts`, cfg);
      setCfg(data); setSaved(true); setError(null);
    } catch { setError('Save failed.'); }
    setBusy(false);
  }

  if (cfg === null && !error) return <Box sx={{ display: 'grid', placeItems: 'center', py: 4 }}><CircularProgress /></Box>;

  return (
    <Grid container spacing={1.5}>
      {error && <Grid item xs={12}><Alert severity="warning" onClose={() => setError(null)}>{error}</Alert></Grid>}

      {cfg && (
        <Grid item xs={12}>
          <GuildizerCollapsibleCard
            id="gz.engagement.boost_tracking" status={!!cfg.enabled}
            title="Boost tracking"
            help="When someone boosts, the bot says thanks, can give an extra reward role (on top of Discord's booster role) and can award bonus XP. The reward role is removed when the boost ends."
            action={(
              <FormControlLabel sx={{ mr: 0 }} label="Enabled"
                control={<Switch checked={!!cfg.enabled} onChange={(e) => set({ enabled: e.target.checked })} />} />
            )}
          >
            <TextField fullWidth multiline minRows={2} size="small" margin="dense" label="Thank-you message"
              value={cfg.message || ''} inputProps={{ maxLength: 1500 }}
              onChange={(e) => set({ message: e.target.value })} />
            {/* Tap a placeholder to add it to the message. */}
            <Stack direction="row" spacing={0.75} alignItems="center" useFlexGap flexWrap="wrap" sx={{ mb: 0.5 }}>
              {['{user}', '{server}', '{count}'].map((ph) => (
                <Chip key={ph} size="small" variant="outlined" label={ph} aria-label={`Add ${ph} to the message`}
                  onClick={() => set({ message: `${cfg.message || ''}${cfg.message && !/\s$/.test(cfg.message) ? ' ' : ''}${ph}` })}
                  sx={{ fontFamily: 'monospace', cursor: 'pointer' }} />
              ))}
              <HelpTip title="Placeholders">{'{user}'} is the booster, {'{server}'} your server name and {'{count}'} the server&apos;s boost count. Tap one to add it.</HelpTip>
            </Stack>
            <TextField select fullWidth size="small" margin="dense" label="Post in channel"
              value={cfg.channel_id || ''} onChange={(e) => set({ channel_id: e.target.value || null })}>
              <MenuItem value="">— system channel —</MenuItem>
              {textChannels.map((c) => <MenuItem key={c.id} value={c.id}># {c.name}</MenuItem>)}
            </TextField>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
              <TextField select fullWidth size="small" margin="dense" label="Extra reward role"
                value={cfg.role_id || ''} onChange={(e) => set({ role_id: e.target.value || null })}>
                <MenuItem value="">— none —</MenuItem>
                {roles.map((r) => <MenuItem key={r.id} value={r.id}>@ {r.name}</MenuItem>)}
              </TextField>
              <HelpTip title="Extra reward role">Given on top of Discord&apos;s booster role and removed when the boost ends. Roles with moderation or management permissions are never given.</HelpTip>
            </Box>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
              <TextField type="number" size="small" margin="dense" fullWidth label="XP bonus per boost (0 = off)"
                value={cfg.xp_bonus ?? 0} inputProps={{ min: 0, max: 10000 }}
                onChange={(e) => set({ xp_bonus: Number(e.target.value) })} />
              <HelpTip title="XP bonus">Needs leveling on (Members › XP &amp; Roles).</HelpTip>
            </Box>
            <Button variant="contained" size="small" sx={{ mt: 1 }} disabled={busy} onClick={save}>
              {saved ? 'Saved ✓' : 'Save'}
            </Button>
          </GuildizerCollapsibleCard>
        </Grid>
      )}
    </Grid>
  );
}
