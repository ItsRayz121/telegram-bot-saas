/**
 * Engagement area subtabs (Telegizer-parity IA): Raids · Invite Links ·
 * Tickets · Starboard · Boosts. (The Campaigns subtab reuses CampaignsTab directly.)
 */
import React, { useCallback, useEffect, useState } from 'react';
import {
  Box, Grid, Typography, TextField, MenuItem, Button, Chip,
  CircularProgress, Alert, List, ListItem, ListItemText, Stack,
  FormControlLabel, Switch, IconButton, Tooltip,
} from '@mui/material';
import { Link as RouterLink } from 'react-router-dom';
import { RocketLaunch, Send, DeleteOutline, Add } from '@mui/icons-material';
import guildizerApi from '../../../services/guildizerApi';
import ReferralDashboard from '../../../components/guildizer/ReferralDashboard';
import GuildizerCollapsibleCard from '../../../components/guildizer/GuildizerCollapsibleCard';

const TEXT_TYPES = new Set([0, 5]);
const STATUS_COLOR = { draft: 'default', active: 'success', paused: 'warning', closed: 'default' };

// ── Raids: raid-type campaigns with a focused quick-create form ───────────────
export function RaidsSubtab({ guildId, channels = [] }) {
  const textChannels = channels.filter((c) => TEXT_TYPES.has(c.type));
  const [raids, setRaids] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const [title, setTitle] = useState('');
  const [url, setUrl] = useState('');
  const [goals, setGoals] = useState('Repost, like and reply to the post.');
  const [hours, setHours] = useState(24);
  const [xp, setXp] = useState(50);
  const [channelId, setChannelId] = useState('');
  const [mode, setMode] = useState('now'); // now | draft

  const reload = useCallback(async () => {
    try {
      const { data } = await guildizerApi.get(`/api/guilds/${guildId}/campaigns`);
      setRaids((data.campaigns || []).filter((c) => c.type === 'raid'));
      setError(null);
    } catch { setError('Failed to load raids.'); setRaids([]); }
  }, [guildId]);

  useEffect(() => { reload(); }, [reload]);

  async function createRaid() {
    setBusy(true);
    try {
      const { data } = await guildizerApi.post(`/api/guilds/${guildId}/campaigns`, {
        type: 'raid',
        title,
        description: goals,
        task_url: url,
        verification_mode: 'honor',
        reward_xp: xp,
        channel_id: channelId || null,
      });
      if (mode === 'now') {
        // activate + announce right away — a raid is time-critical
        await guildizerApi.put(`/api/guilds/${guildId}/campaigns/${data.id}`, {
          status: 'active',
          ends_at: new Date(Date.now() + hours * 3600 * 1000).toISOString(),
        });
        if (channelId) {
          await guildizerApi.post(`/api/guilds/${guildId}/campaigns/${data.id}/post`).catch(() => {});
        }
      }
      // mode === 'draft': leave it as a draft to launch later from the list below.
      setTitle(''); setUrl('');
      await reload();
    } catch { setError('Could not create the raid.'); }
    setBusy(false);
  }

  async function launchDraft(id) {
    try {
      await guildizerApi.put(`/api/guilds/${guildId}/campaigns/${id}`, {
        status: 'active', ends_at: new Date(Date.now() + hours * 3600 * 1000).toISOString(),
      });
      await guildizerApi.post(`/api/guilds/${guildId}/campaigns/${id}/post`).catch(() => {});
      await reload();
    } catch { setError('Could not launch the raid.'); }
  }

  async function endRaid(id) {
    try {
      await guildizerApi.put(`/api/guilds/${guildId}/campaigns/${id}`, { status: 'closed' });
      await reload();
    } catch { setError('Could not close the raid.'); }
  }

  if (raids === null) return <Box sx={{ display: 'grid', placeItems: 'center', py: 4 }}><CircularProgress /></Box>;

  return (
    <Grid container spacing={2}>
      {error && <Grid item xs={12}><Alert severity="warning" onClose={() => setError(null)}>{error}</Alert></Grid>}

      <Grid item xs={12}>
        <GuildizerCollapsibleCard id="gz.engagement.launch_a_raid" title="Launch a raid">
          <Typography variant="caption" color="text.secondary" display="block" mb={1}>
            Rally the server on a post — members who take part earn XP. Announced in the chosen channel.
          </Typography>
          <TextField fullWidth size="small" margin="dense" label="Raid title"
            value={title} inputProps={{ maxLength: 200 }} onChange={(e) => setTitle(e.target.value)} />
          <TextField fullWidth size="small" margin="dense" label="Target post URL"
            placeholder="https://x.com/…" value={url} onChange={(e) => setUrl(e.target.value)} />
          <TextField fullWidth multiline minRows={2} size="small" margin="dense"
            label="Goals (what members should do)"
            value={goals} inputProps={{ maxLength: 2000 }} onChange={(e) => setGoals(e.target.value)} />
          <Stack direction="row" spacing={1}>
            <TextField type="number" size="small" margin="dense" label="Duration (hours)"
              value={hours} inputProps={{ min: 1, max: 168 }} onChange={(e) => setHours(Number(e.target.value))} sx={{ flex: 1 }} />
            <TextField type="number" size="small" margin="dense" label="XP reward"
              value={xp} inputProps={{ min: 0, max: 100000 }} onChange={(e) => setXp(Number(e.target.value))} sx={{ flex: 1 }} />
          </Stack>
          <Stack direction="row" spacing={1}>
            <TextField select fullWidth size="small" margin="dense" label="Announce in channel"
              value={channelId} onChange={(e) => setChannelId(e.target.value)}>
              <MenuItem value="">— don't announce —</MenuItem>
              {textChannels.map((c) => <MenuItem key={c.id} value={c.id}># {c.name}</MenuItem>)}
            </TextField>
            <TextField select size="small" margin="dense" label="When" value={mode}
              onChange={(e) => setMode(e.target.value)} sx={{ minWidth: 150 }}>
              <MenuItem value="now">Launch now</MenuItem>
              <MenuItem value="draft">Save as draft</MenuItem>
            </TextField>
          </Stack>
          <Button startIcon={<RocketLaunch />} variant="contained" size="small" sx={{ mt: 1 }}
            disabled={busy || !title.trim() || !/^https?:\/\//.test(url)} onClick={createRaid}>
            {mode === 'draft' ? 'Save draft' : 'Launch raid'}
          </Button>
        </GuildizerCollapsibleCard>
      </Grid>

      <Grid item xs={12}>
        <GuildizerCollapsibleCard id="gz.engagement.raids_list" title="Raids">
          <Typography variant="body2" color="text.secondary" mb={1}>Active and past raids, with participant counts and end times.</Typography>
          <Alert severity="info" sx={{ mb: 2 }}
            action={<Button color="inherit" size="small" component={RouterLink} to={`/guildizer/servers/${guildId}/campaigns/all?type=raid`}>All raids</Button>}>
            Raids are a campaign type. Review submissions, see results and edit them in the Campaigns workspace.
          </Alert>
          {raids.length === 0 && <Typography variant="body2" color="text.secondary">No raids yet.</Typography>}
          <List dense>
            {raids.map((r) => (
              <ListItem key={r.id} disableGutters
                secondaryAction={(
                  r.status === 'active'
                    ? <Button size="small" color="inherit" onClick={() => endRaid(r.id)}>End</Button>
                    : r.status === 'draft'
                      ? <Button size="small" startIcon={<RocketLaunch />} onClick={() => launchDraft(r.id)}>Launch</Button>
                      : null
                )}>
                <Chip size="small" variant="outlined" label={r.status} color={STATUS_COLOR[r.status] || 'default'} sx={{ mr: 1 }} />
                <ListItemText
                  primary={<RouterLink to={`/guildizer/servers/${guildId}/campaigns/${r.id}`} style={{ color: 'inherit' }}>{r.title}</RouterLink>}
                  secondary={`${r.reward_xp} XP · ${r.counts?.total ?? 0} participants${r.ends_at ? ` · ends ${new Date(r.ends_at).toLocaleString()}` : ''}`}
                  primaryTypographyProps={{ variant: 'body2', noWrap: true }} />
              </ListItem>
            ))}
          </List>
        </GuildizerCollapsibleCard>
      </Grid>
    </Grid>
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
      <Typography variant="subtitle2">Ticket types</Typography>
      <Typography variant="caption" color="text.secondary" display="block">
        {topics.length ? 'Each type is its own button on the panel.' : 'Optional: add types to show one button per topic, e.g. Billing, Report a member.'}
      </Typography>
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

  return (
    <Grid container spacing={2}>
      {error && <Grid item xs={12}><Alert severity="warning" onClose={() => setError(null)}>{error}</Alert></Grid>}

      <Grid item xs={12}>
        <GuildizerCollapsibleCard
          id="gz.engagement.ticket_system" status={!!cfg.enabled}
          title="Ticket system"
          help="Members click a button on the panel to open a private support thread. Closing it saves a transcript."
          action={(
            <FormControlLabel sx={{ mr: 0 }} label="Enabled"
              control={<Switch checked={!!cfg.enabled} onChange={(e) => set({ enabled: e.target.checked })} />} />
          )}
        >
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
          <TextField select fullWidth size="small" margin="dense" label="Support role (pinged into each ticket)"
            value={cfg.support_role_id || ''} onChange={(e) => set({ support_role_id: e.target.value || null })}>
            <MenuItem value="">— none —</MenuItem>
            {assignableRoles.map((r) => <MenuItem key={r.id} value={r.id}>{r.name}</MenuItem>)}
          </TextField>
          <TextField select fullWidth size="small" margin="dense"
            label="Staff alert channel (new-ticket notification)"
            value={cfg.alert_channel_id || ''} onChange={(e) => set({ alert_channel_id: e.target.value || null })}
            helperText="Posts a “New ticket #N opened by …” alert with a jump link, so staff see it even when not watching the thread.">
            <MenuItem value="">— no separate alert —</MenuItem>
            {textChannels.map((c) => <MenuItem key={c.id} value={c.id}># {c.name}</MenuItem>)}
          </TextField>
          <TextField select fullWidth size="small" margin="dense" label="Transcript channel"
            value={cfg.transcript_channel_id || ''} onChange={(e) => set({ transcript_channel_id: e.target.value || null })}>
            <MenuItem value="">— don't keep transcripts —</MenuItem>
            {textChannels.map((c) => <MenuItem key={c.id} value={c.id}># {c.name}</MenuItem>)}
          </TextField>
          <TextField fullWidth multiline minRows={2} size="small" margin="dense"
            label="First message inside a new ticket (optional)"
            value={cfg.welcome_message} inputProps={{ maxLength: 1500 }} onChange={(e) => set({ welcome_message: e.target.value })} />
          <Stack direction={{ xs: 'column', sm: 'row' }} spacing={{ xs: 0, sm: 1 }}>
            <TextField type="number" size="small" margin="dense" label="Max open tickets per member"
              value={cfg.max_open_per_member} inputProps={{ min: 1, max: 10 }}
              onChange={(e) => set({ max_open_per_member: Number(e.target.value) })} sx={{ flex: 1 }} />
            <TextField select size="small" margin="dense" label="Auto-close when quiet"
              value={AUTO_CLOSE_CHOICES.some((c) => c.v === cfg.auto_close_hours) ? cfg.auto_close_hours : 0}
              onChange={(e) => set({ auto_close_hours: Number(e.target.value) })} sx={{ flex: 1 }}>
              {AUTO_CLOSE_CHOICES.map((c) => <MenuItem key={c.v} value={c.v}>{c.label}</MenuItem>)}
            </TextField>
          </Stack>
          <FormControlLabel sx={{ display: 'flex' }} label={<Typography variant="body2">Send the member a copy of the transcript</Typography>}
            control={<Switch size="small" checked={cfg.dm_transcript !== false} onChange={(e) => set({ dm_transcript: e.target.checked })} />} />
          <FormControlLabel sx={{ display: 'flex' }} label={<Typography variant="body2">Delete the thread when closed (instead of archiving)</Typography>}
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
            <Typography variant="body2" color="text.secondary">No open tickets. {cfg.counter > 0 ? `${cfg.counter} handled so far.` : ''}</Typography>}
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
    <Grid container spacing={2}>
      {error && <Grid item xs={12}><Alert severity="warning" onClose={() => setError(null)}>{error}</Alert></Grid>}

      {cfg && (
        <Grid item xs={12}>
          <GuildizerCollapsibleCard
            id="gz.engagement.starboard" status={!!cfg.enabled}
            title="Starboard"
            action={(
              <FormControlLabel sx={{ mr: 0 }} label="Enabled"
                control={<Switch checked={!!cfg.enabled} onChange={(e) => set({ enabled: e.target.checked })} />} />
            )}
          >
            <Typography variant="caption" color="text.secondary" display="block" mb={1}>
              When a message collects enough reactions, the bot reposts it to your
              best-of channel and keeps the count updated.
            </Typography>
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
    <Grid container spacing={2}>
      {error && <Grid item xs={12}><Alert severity="warning" onClose={() => setError(null)}>{error}</Alert></Grid>}

      <Grid item xs={12}>
        <GuildizerCollapsibleCard id="gz.engagement.new_server_event" title="New server event">
          <Typography variant="caption" color="text.secondary" display="block" mb={1}>
            Creates a native Discord scheduled event members can mark interest in.
            The bot needs the Manage Events permission.
          </Typography>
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
        <GuildizerCollapsibleCard id="gz.engagement.events_list" title="Upcoming & recent">
          <Typography variant="body2" color="text.secondary" mb={2}>Scheduled events with their status — cancel or remove them here.</Typography>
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
    <Grid container spacing={2}>
      {error && <Grid item xs={12}><Alert severity="warning" onClose={() => setError(null)}>{error}</Alert></Grid>}

      {cfg && (
        <Grid item xs={12}>
          <GuildizerCollapsibleCard
            id="gz.engagement.boost_tracking" status={!!cfg.enabled}
            title="Boost tracking"
            action={(
              <FormControlLabel sx={{ mr: 0 }} label="Enabled"
                control={<Switch checked={!!cfg.enabled} onChange={(e) => set({ enabled: e.target.checked })} />} />
            )}
          >
            <Typography variant="caption" color="text.secondary" display="block" mb={1}>
              When someone boosts, the bot says thanks, can grant an extra reward role
              (on top of Discord's native booster role), and can award bonus XP. The
              reward role is removed when the boost ends.
            </Typography>
            <TextField fullWidth multiline minRows={2} size="small" margin="dense" label="Thank-you message"
              value={cfg.message || ''} inputProps={{ maxLength: 1500 }}
              onChange={(e) => set({ message: e.target.value })}
              helperText="Placeholders: {user} {server} {count}" />
            <TextField select fullWidth size="small" margin="dense" label="Post in channel"
              value={cfg.channel_id || ''} onChange={(e) => set({ channel_id: e.target.value || null })}>
              <MenuItem value="">— system channel —</MenuItem>
              {textChannels.map((c) => <MenuItem key={c.id} value={c.id}># {c.name}</MenuItem>)}
            </TextField>
            <TextField select fullWidth size="small" margin="dense" label="Extra reward role"
              value={cfg.role_id || ''} onChange={(e) => set({ role_id: e.target.value || null })}
              helperText="Roles with moderation/management permissions are never granted.">
              <MenuItem value="">— none —</MenuItem>
              {roles.map((r) => <MenuItem key={r.id} value={r.id}>@ {r.name}</MenuItem>)}
            </TextField>
            <TextField type="number" size="small" margin="dense" fullWidth label="XP bonus per boost (0 = off)"
              value={cfg.xp_bonus ?? 0} inputProps={{ min: 0, max: 10000 }}
              onChange={(e) => set({ xp_bonus: Number(e.target.value) })}
              helperText="Needs leveling enabled (Members → XP & Roles)." />
            <Button variant="contained" size="small" sx={{ mt: 1 }} disabled={busy} onClick={save}>
              {saved ? 'Saved ✓' : 'Save'}
            </Button>
          </GuildizerCollapsibleCard>
        </Grid>
      )}
    </Grid>
  );
}
