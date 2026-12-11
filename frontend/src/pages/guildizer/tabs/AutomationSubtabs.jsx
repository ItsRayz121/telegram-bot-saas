/**
 * Automation area subtabs (Telegizer-parity IA):
 * Scheduler · Auto Reply · Polls · Forwarding · Workflows · Webhooks · Social Alerts.
 * Each wraps an existing card with its own data loading so subtabs stay
 * independent and deep-linkable.
 */
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Box, CircularProgress, Alert, Typography, Switch,
  FormControlLabel, TextField, MenuItem, Button, Snackbar, Card, CardContent,
} from '@mui/material';
import guildizerApi from '../../../services/guildizerApi';
import GuildizerCollapsibleCard from '../../../components/guildizer/GuildizerCollapsibleCard';
import SocialAlerts from '../../../components/SocialAlerts';
import { SchedulerCard, PollsCard, AutoResponsesCard } from './ContentTab';
import { WorkflowsCard, MirrorsCard, WebhooksCard } from './AutomationTab';

const TEXT_TYPES = new Set([0, 5]);

/** Posts new videos, articles, X posts and streams in a channel. */
export function SocialAlertsSubtab({ guildId, channels = [], roles = [] }) {
  const api = useMemo(() => {
    const url = `/api/guilds/${guildId}/social-alerts`;
    return {
      list: () => guildizerApi.get(url),
      create: (body) => guildizerApi.post(url, body),
      update: (id, body) => guildizerApi.put(`${url}/${id}`, body),
      remove: (id) => guildizerApi.delete(`${url}/${id}`),
      test: (id) => guildizerApi.post(`${url}/${id}/test`),
    };
  }, [guildId]);
  const textChannels = channels.filter((c) => TEXT_TYPES.has(c.type));
  const pingable = roles.filter((r) => !r.managed && r.name !== '@everyone');
  const nameOf = (list, id) => list.find((x) => String(x.id) === String(id))?.name;
  const target = {
    empty: { channel_id: '', role_id: '' },
    ready: (form) => !!form.channel_id,
    text: (a) => `#${nameOf(channels, a.channel_id) || 'deleted channel'}${a.role_id ? `, mentions @${nameOf(roles, a.role_id) || 'deleted role'}` : ''}`,
    fields: (form, set) => (
      <>
        <TextField select label="Post in" value={nameOf(textChannels, form.channel_id) ? form.channel_id : ''}
          onChange={(e) => set({ channel_id: e.target.value })}>
          {textChannels.map((c) => <MenuItem key={c.id} value={c.id}># {c.name}</MenuItem>)}
        </TextField>
        <TextField select label="Mention a role (optional)" value={nameOf(pingable, form.role_id) ? form.role_id : ''} InputLabelProps={{ shrink: true }}
          SelectProps={{ displayEmpty: true }} onChange={(e) => set({ role_id: e.target.value })}
          helperText={form.role_id ? 'Let anyone mention this role in Discord, or give the bot the Mention Everyone permission.' : ''}>
          <MenuItem value="">Nobody</MenuItem>
          {pingable.map((r) => <MenuItem key={r.id} value={r.id}>@{r.name}</MenuItem>)}
        </TextField>
      </>
    ),
  };
  return (
    <Card><CardContent>
      <SocialAlerts api={api} place="server" target={target}
        campaignsUrl={`/guildizer/servers/${guildId}?tab=Engagement&sub=Campaigns`}
        billingUrl={`/guildizer/servers/${guildId}?tab=Settings&sub=Billing`} />
    </CardContent></Card>
  );
}

function useList(guildId, path, field) {
  const [items, setItems] = useState(null);
  const [error, setError] = useState(null);
  const reload = useCallback(async () => {
    try {
      const { data } = await guildizerApi.get(`/api/guilds/${guildId}/${path}`);
      setItems(data?.[field] || []); setError(null);
    } catch { setError('Failed to load.'); setItems([]); }
  }, [guildId, path, field]);
  useEffect(() => { reload(); }, [reload]);
  return [items, reload, error];
}

function Loading() {
  return <Box sx={{ display: 'grid', placeItems: 'center', py: 4 }}><CircularProgress /></Box>;
}

// Announcement (news) channels can crosspost to follower servers.
const ANNOUNCEMENT_TYPE = 5;

function AutoPublishCard({ guildId, channels = [] }) {
  const announcementChannels = channels.filter((c) => c.type === ANNOUNCEMENT_TYPE);
  const [cfg, setCfg] = useState(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    guildizerApi.get(`/api/guilds/${guildId}/auto-publish`)
      .then(({ data }) => setCfg(data))
      .catch(() => setError('Failed to load auto-publish settings.'));
  }, [guildId]);

  async function save() {
    setSaving(true); setError(null);
    try {
      const { data } = await guildizerApi.put(`/api/guilds/${guildId}/auto-publish`, cfg);
      setCfg(data); setSaved(true);
    } catch { setError('Save failed.'); } finally { setSaving(false); }
  }

  if (!cfg) return error ? <Alert severity="warning" sx={{ mt: 2 }}>{error}</Alert> : null;
  return (
    <GuildizerCollapsibleCard id="automation.auto_publish_announcements" status={!!cfg.enabled} title="Auto-publish announcements">
      <FormControlLabel control={<Switch checked={!!cfg.enabled} onChange={(e) => setCfg((c) => ({ ...c, enabled: e.target.checked }))} />}
        label="Publish posts in announcement channels to follower servers automatically" />
      <Typography variant="caption" color="text.secondary" display="block" mb={1}>
        Applies to Announcement-type channels only (Discord caps publishing at 10 posts per
        channel per hour). Scheduled messages the bot posts there are published too.
      </Typography>
      {announcementChannels.length === 0 ? (
        <Typography variant="body2" color="text.secondary">
          This server has no announcement channels yet — convert one in Discord via
          Edit Channel → Announcement Channel.
        </Typography>
      ) : (
        <TextField select fullWidth size="small" margin="dense" label="Channels (empty = all announcement channels)"
          SelectProps={{ multiple: true }} value={cfg.channel_ids || []}
          onChange={(e) => setCfg((c) => ({ ...c, channel_ids: e.target.value }))}>
          {announcementChannels.map((c) => <MenuItem key={c.id} value={c.id}># {c.name}</MenuItem>)}
        </TextField>
      )}
      <Box sx={{ display: 'flex', justifyContent: 'flex-end', mt: 1 }}>
        {error && <Alert severity="error" sx={{ py: 0, mr: 2 }}>{error}</Alert>}
        <Button variant="contained" size="small" onClick={save} disabled={saving}>
          {saving ? 'Saving…' : 'Save'}
        </Button>
      </Box>
      <Snackbar open={saved} autoHideDuration={2000} onClose={() => setSaved(false)} message="Saved"
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }} />
    </GuildizerCollapsibleCard>
  );
}

export function SchedulerSubtab({ guildId, channels = [] }) {
  const textChannels = channels.filter((c) => TEXT_TYPES.has(c.type));
  const [messages, reload, error] = useList(guildId, 'scheduled-messages', 'messages');
  if (messages === null) return <Loading />;
  return (
    <>
      {error && <Alert severity="warning" sx={{ mb: 2 }}>{error}</Alert>}
      <SchedulerCard guildId={guildId} messages={messages} channels={textChannels} onChanged={reload} />
      <AutoPublishCard guildId={guildId} channels={channels} />
    </>
  );
}

// ── Threads: auto-thread new posts in chosen channels ─────────────────────────
const ARCHIVE_OPTIONS = [
  { value: 60, label: '1 hour' },
  { value: 1440, label: '24 hours' },
  { value: 4320, label: '3 days' },
  { value: 10080, label: '1 week' },
];

export function ThreadsSubtab({ guildId, channels = [] }) {
  const textChannels = channels.filter((c) => TEXT_TYPES.has(c.type));
  const [cfg, setCfg] = useState(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    guildizerApi.get(`/api/guilds/${guildId}/auto-threads`)
      .then(({ data }) => setCfg(data))
      .catch(() => setError('Failed to load thread settings.'));
  }, [guildId]);

  async function save() {
    setSaving(true); setError(null);
    try {
      const { data } = await guildizerApi.put(`/api/guilds/${guildId}/auto-threads`, cfg);
      setCfg(data); setSaved(true);
    } catch { setError('Save failed.'); } finally { setSaving(false); }
  }

  if (!cfg) return error ? <Alert severity="warning">{error}</Alert> : <Loading />;
  return (
    <GuildizerCollapsibleCard id="automation.thread_auto_management" status={!!cfg.enabled} title="Thread auto-management">
      <FormControlLabel control={<Switch checked={!!cfg.enabled} onChange={(e) => setCfg((c) => ({ ...c, enabled: e.target.checked }))} />}
        label="Open a discussion thread on every new post in the channels below" />
      <Typography variant="caption" color="text.secondary" display="block" mb={1}>
        Threads are named after the author and the first line of the post. The bot
        needs the Create Public Threads permission.
      </Typography>
      <TextField select fullWidth size="small" margin="dense" label="Channels"
        SelectProps={{ multiple: true }} value={cfg.channel_ids || []}
        onChange={(e) => setCfg((c) => ({ ...c, channel_ids: e.target.value }))}>
        {textChannels.map((c) => <MenuItem key={c.id} value={c.id}># {c.name}</MenuItem>)}
      </TextField>
      <TextField select fullWidth size="small" margin="dense" label="Auto-archive after inactivity"
        value={cfg.archive_minutes || 1440}
        onChange={(e) => setCfg((c) => ({ ...c, archive_minutes: Number(e.target.value) }))}>
        {ARCHIVE_OPTIONS.map((o) => <MenuItem key={o.value} value={o.value}>{o.label}</MenuItem>)}
      </TextField>
      <FormControlLabel control={<Switch checked={!!cfg.include_bots} onChange={(e) => setCfg((c) => ({ ...c, include_bots: e.target.checked }))} />}
        label="Also thread bot & webhook posts (e.g. scheduled announcements)" />
      <Box sx={{ display: 'flex', justifyContent: 'flex-end', mt: 1 }}>
        {error && <Alert severity="error" sx={{ py: 0, mr: 2 }}>{error}</Alert>}
        <Button variant="contained" size="small" onClick={save} disabled={saving}>
          {saving ? 'Saving…' : 'Save'}
        </Button>
      </Box>
      <Snackbar open={saved} autoHideDuration={2000} onClose={() => setSaved(false)} message="Saved"
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }} />
    </GuildizerCollapsibleCard>
  );
}

export function AutoReplySubtab({ guildId }) {
  const [responses, reload, error] = useList(guildId, 'auto-responses', 'responses');
  if (responses === null) return <Loading />;
  return (
    <>
      {error && <Alert severity="warning" sx={{ mb: 2 }}>{error}</Alert>}
      <AutoResponsesCard guildId={guildId} responses={responses} onChanged={reload} />
    </>
  );
}

export function PollsSubtab({ guildId, channels = [] }) {
  const textChannels = channels.filter((c) => TEXT_TYPES.has(c.type));
  const [polls, reload, error] = useList(guildId, 'polls', 'polls');
  if (polls === null) return <Loading />;
  return (
    <>
      {error && <Alert severity="warning" sx={{ mb: 2 }}>{error}</Alert>}
      <PollsCard guildId={guildId} polls={polls} channels={textChannels} onChanged={reload} />
    </>
  );
}

export function ForwardingSubtab({ guildId, channels = [] }) {
  const textChannels = channels.filter((c) => TEXT_TYPES.has(c.type));
  const [mirrors, reload, error] = useList(guildId, 'mirrors', 'mirrors');
  if (mirrors === null) return <Loading />;
  return (
    <>
      {error && <Alert severity="warning" sx={{ mb: 2 }}>{error}</Alert>}
      <MirrorsCard guildId={guildId} mirrors={mirrors} channels={textChannels} onChanged={reload} />
    </>
  );
}

export function WorkflowsSubtab({ guildId, channels = [], roles = [] }) {
  const textChannels = channels.filter((c) => TEXT_TYPES.has(c.type));
  const assignableRoles = roles.filter((r) => !r.managed && r.name !== '@everyone');
  const [workflows, reload, error] = useList(guildId, 'workflows', 'workflows');
  if (workflows === null) return <Loading />;
  return (
    <>
      {error && <Alert severity="warning" sx={{ mb: 2 }}>{error}</Alert>}
      <WorkflowsCard guildId={guildId} workflows={workflows} channels={textChannels}
        roles={assignableRoles} onChanged={reload} />
    </>
  );
}

export function WebhooksSubtab({ guildId, channels = [] }) {
  const textChannels = channels.filter((c) => TEXT_TYPES.has(c.type));
  const [inbound, reloadIn, errIn] = useList(guildId, 'inbound-webhooks', 'webhooks');
  const [outbound, reloadOut, errOut] = useList(guildId, 'outbound-webhooks', 'webhooks');
  if (inbound === null || outbound === null) return <Loading />;
  const reload = () => Promise.all([reloadIn(), reloadOut()]);
  return (
    <>
      {(errIn || errOut) && <Alert severity="warning" sx={{ mb: 2 }}>{errIn || errOut}</Alert>}
      <WebhooksCard guildId={guildId} inbound={inbound} outbound={outbound}
        channels={textChannels} onChanged={reload} />
    </>
  );
}
