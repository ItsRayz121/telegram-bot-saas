import React, { useEffect, useState, useMemo } from 'react';
import {
  Box, Grid, Typography, Switch, FormControlLabel, TextField,
  MenuItem, Button, Chip, CircularProgress, Alert, Snackbar, List, ListItem,
  ListItemText, Stack, IconButton, Checkbox, Divider, FormControl, InputLabel,
  Select, Autocomplete,
} from '@mui/material';
import { Add, DeleteOutline } from '@mui/icons-material';
import { useSearchParams } from 'react-router-dom';
import FeatureAlerts from '../../../components/FeatureAlerts';
import HelpTip from '../../../components/HelpTip';
import { FlowSteps } from '../../../components/FlowEmptyState';
import guildizerApi from '../../../services/guildizerApi';
import SharedBans from '../../../components/SharedBans';
import BanAppeals from '../../../components/BanAppeals';
import GuildizerCollapsibleCard from '../../../components/guildizer/GuildizerCollapsibleCard';
import BlockedWordPresets from '../../../components/BlockedWordPresets';
import { DISCORD_PACKS } from '../../../data/blockedWordPacks';
import { useSaveBar } from './saveBar';
import NativeSlowmode from './NativeSlowmode';
import TrustedBots from './TrustedBots';
import LogChannelCheck from './LogChannelCheck';
import PrivateLogChannel from './PrivateLogChannel';
import useBotAccess, { missingIn } from '../useBotAccess';
import ApprovalQueue from './ApprovalQueue';
import GuildizerCommandCard, { GZ_MOD_COMMANDS } from '../../../components/guildizer/GuildizerCommandCard';
import StaffReport from './StaffReport';
import DurationPicker, { formatDuration } from '../../../components/DurationPicker';
import { describeAction } from '../../../components/guildizer/GuildizerPulse';
import { relativeTime } from '../../../utils/teamAccess';

const TEXT_TYPES = new Set([0, 5]);
const CF_ACTIONS = ['delete', 'warn', 'timeout', 'kick', 'ban'];
const RG_ACTIONS = ['timeout', 'kick'];
const TIMEOUT_PRESETS = [5, 10, 30, 60, 360, 1440, 10080, 40320];   // minutes; Discord caps a timeout at 28 days
const WINDOWS = [1, 6, 12, 24, 48, 72, 168, 720];                    // hours
const LADDER_LABEL = { timeout: 'Mute (timeout)', kick: 'Kick', ban: 'Ban' };
const DEFAULT_STEPS = [
  { at: 3, action: 'timeout', minutes: 60 },
  { at: 4, action: 'timeout', minutes: 1440 },
  { at: 5, action: 'kick' },
  { at: 6, action: 'ban' },
];
const withValue = (list, v) => [...new Set([...list, ...(Number(v) > 0 ? [Number(v)] : [])])].sort((x, y) => x - y);

// What the bot runs today, shown as ladder steps. The backend runs exactly one policy:
// the ladder when it is on with steps, otherwise the single "max warnings" threshold.
// An older server on the threshold sees it as one step; the first edit saves it as a ladder.
export function discordLadderView(warnings = {}, ladder = {}) {
  if (ladder.enabled && (ladder.steps || []).length) return { on: true, legacy: false, steps: ladder.steps };
  const action = warnings.action || 'timeout';
  if (action !== 'none') {
    return {
      on: true,
      legacy: true,
      steps: [{ at: warnings.max_warnings ?? 3, action, minutes: warnings.timeout_minutes ?? 30 }],
    };
  }
  return { on: false, legacy: false, steps: [] };
}

// Same card as Telegizer's Warning escalation: one switch, one "Counting" choice, one
// row per step (at warning # → action → for how long).
function WarningLadderCard({ guildId, cfg, setW, setWl }) {
  const [, setParams] = useSearchParams();
  const warnings = cfg.warnings || {};
  const view = discordLadderView(warnings, cfg.warn_ladder || {});
  const { steps } = view;
  const win = Number(warnings.window_hours || 0);
  const mixed = steps.some((st) => st.window_hours != null && Number(st.window_hours) !== win);

  // Every edit writes the ladder and switches the threshold off, so only one policy runs.
  const save = (next) => {
    setWl({ enabled: true, steps: next });
    if ((warnings.action || 'timeout') !== 'none') setW({ action: 'none' });
  };
  const toggle = (on) => {
    if (on) save(steps.length ? steps : DEFAULT_STEPS);
    else { setWl({ enabled: false }); setW({ action: 'none' }); }
  };
  const sorted = steps.map((st, i) => ({ st, i })).sort((x, y) => (x.st.at || 0) - (y.st.at || 0));

  return (
    <GuildizerCollapsibleCard
      id="gz.moderation.warning_escalation"
      title="Warning escalation"
      status={view.on}
      help="Every warning adds up, from /warn and from AutoMod rules set to warn. When a member reaches a step, the bot takes that action, once. Counting decides which warnings add up: all of them, or only recent ones. Staff and members above the bot are never punished."
    >
      <FormControlLabel
        sx={{ mb: view.on ? 1.5 : 0 }}
        control={<Switch checked={view.on} onChange={(e) => toggle(e.target.checked)} />}
        label={view.on ? 'Escalate automatically' : 'Off · warnings are recorded, no automatic action'}
      />
      {view.on && (
        <>
          <FormControl size="small" sx={{ mb: 1.5, minWidth: 220 }}>
            <InputLabel>Counting</InputLabel>
            <Select label="Counting" value={mixed ? 'mixed' : win}
              onChange={(e) => {
                setW({ window_hours: Number(e.target.value) });
                if (steps.some((st) => st.window_hours != null)) save(steps.map(({ window_hours: _w, ...rest }) => rest));
              }}>
              <MenuItem value={0}>All warnings</MenuItem>
              {withValue(WINDOWS, win).map((h) => <MenuItem key={h} value={h}>Last {formatDuration(h * 3600)}</MenuItem>)}
              {mixed && <MenuItem value="mixed" disabled>Different per step</MenuItem>}
            </Select>
          </FormControl>
          <Box sx={{ display: 'grid', gap: 1.25 }}>
            {sorted.map(({ st, i }) => {
              const upd = (patch) => save(steps.map((x, j) => (j === i ? { ...x, ...patch } : x)));
              const mins = Number(st.minutes) || 30;
              return (
                <Box key={i} sx={{
                  display: 'grid', alignItems: 'center', gap: 1,
                  gridTemplateColumns: { xs: '72px minmax(0,1fr) minmax(0,1fr) 36px', sm: '84px repeat(2, minmax(0,1fr)) 36px' },
                }}>
                  <TextField size="small" type="number" label="At #" value={st.at ?? ''}
                    inputProps={{ min: 1, max: 30, 'aria-label': 'At warning number' }}
                    onChange={(e) => upd({ at: e.target.value === '' ? '' : Math.max(1, parseInt(e.target.value, 10) || 1) })}
                    onBlur={() => { if (st.at === '' || st.at == null) upd({ at: 1 }); }} />
                  <FormControl size="small">
                    <InputLabel>Action</InputLabel>
                    <Select label="Action" value={st.action || 'timeout'} onChange={(e) => upd({ action: e.target.value })}>
                      {Object.entries(LADDER_LABEL).map(([k, v]) => <MenuItem key={k} value={k}>{v}</MenuItem>)}
                    </Select>
                  </FormControl>
                  {(st.action || 'timeout') === 'timeout' ? (
                    <FormControl size="small">
                      <InputLabel>For</InputLabel>
                      <Select label="For" value={mins} onChange={(e) => upd({ minutes: Number(e.target.value) })}>
                        {withValue(TIMEOUT_PRESETS, mins).map((v) => <MenuItem key={v} value={v}>{formatDuration(v * 60)}</MenuItem>)}
                      </Select>
                    </FormControl>
                  ) : (
                    <TextField size="small" label="For" value={st.action === 'ban' ? 'Permanent' : 'Can rejoin'} disabled />
                  )}
                  <IconButton aria-label={`Remove step at warning ${st.at}`} size="small"
                    onClick={() => save(steps.filter((_, j) => j !== i))}
                    sx={{ color: 'text.secondary', '&:hover': { color: 'error.main' } }}>
                    <DeleteOutline fontSize="small" />
                  </IconButton>
                </Box>
              );
            })}
          </Box>
          {steps.length === 0 && (
            <Typography variant="body2" color="text.secondary">No steps. Warnings are recorded but nothing happens.</Typography>
          )}
          <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 1, mt: 1.25 }}>
            <Button size="small" startIcon={<Add />} disabled={steps.length >= 5}
              onClick={() => save([...steps, { at: Math.max(0, ...steps.map((x) => Number(x.at) || 0)) + 1, action: 'timeout', minutes: 60 }])}>
              Add step
            </Button>
            <Button size="small" sx={{ ml: 'auto' }} onClick={() => setParams({ tab: 'Analytics', sub: 'Warnings' }, { replace: true })}>
              See warnings
            </Button>
          </Box>
          {view.legacy && (
            <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1 }}>
              Showing your earlier warning setting as a step. Any change saves it in this format.
            </Typography>
          )}
          <Divider sx={{ my: 1.5 }} />
          <ApprovalQueue guildId={guildId} kinds={['ban', 'kick', 'timeout']} />
        </>
      )}
    </GuildizerCollapsibleCard>
  );
}

const CAT_LABEL = {
  nsfw: 'NSFW', csam: 'CSAM', invite: 'Invite', link: 'Link', custom: 'Blocked word',
  spam: 'Spam', raid: 'Raid', lockdown_join: 'Lockdown join', join_gate: 'Join gate', manual_lockdown: 'Lockdown',
  external_link: 'External link', emoji_flood: 'Emoji flood', caps_lock: 'Caps lock', language: 'Language',
  attachment: 'Attachment', sticker: 'Sticker', voice_message: 'Voice message',
  warning: 'Warning', moderation: 'Moderation', report: 'Report',
  smart_mod: 'Smart mod', image_ai: 'Image AI', bot_policy: 'Bot policy',
  anti_nuke: 'Anti-nuke', shared_ban: 'Shared ban',
};
// Event categories shown as "Recent alerts" inside each feature's own card.
const FEATURE_CATS = {
  'gz.moderation.automod': ['nsfw', 'csam', 'invite', 'link', 'custom', 'external_link', 'emoji_flood', 'caps_lock'],
  'gz.moderation.anti_spam_flood': ['spam'],
  'gz.moderation.bot_protection': ['bot_policy'],
  'gz.moderation.raid_mode': ['raid', 'lockdown_join', 'join_gate', 'manual_lockdown'],
  'gz.moderation.anti_nuke_guard': ['anti_nuke'],
  'gz.moderation.shared_bans': ['shared_ban'],
  'gz.moderation.smart_moderation': ['smart_mod', 'image_ai'],
  'gz.moderation.extended_rules_media_content': ['attachment', 'sticker', 'voice_message'],
  'gz.moderation.language_filter': ['language'],
};

const SCRIPTS = [
  { value: 'cyrillic', label: 'Cyrillic (Russian, Ukrainian…)' },
  { value: 'chinese', label: 'Chinese' },
  { value: 'korean', label: 'Korean' },
  { value: 'arabic', label: 'Arabic' },
  { value: 'japanese', label: 'Japanese' },
];
// Limits added after launch. They start at 0 (off) on the server side, so a server that
// already runs the guard keeps its behaviour until its owner opts in. Only fills zeros.
const NEW_NUKE_LIMITS = { max_webhook_creates: 5, max_channel_creates: 15, max_role_creates: 15, max_admin_grants: 3 };
const recommendedNewLimits = (an) => (Object.keys(NEW_NUKE_LIMITS).some((k) => an?.[k]) ? {} : NEW_NUKE_LIMITS);
const CAT_COLOR = { nsfw: 'error', csam: 'error', raid: 'warning', manual_lockdown: 'warning', lockdown_join: 'warning', invite: 'info', link: 'info', anti_nuke: 'error' };
const ESCALATION_TYPES = [
  { key: 'ai_kb', label: '🤖 AI knowledge base — escalate when /ask confidence is low' },
  { key: 'ai_image', label: '🖼️ AI image review — escalate low-confidence image results' },
  { key: 'automation', label: '⚙️ Automation errors — escalate failed scheduled posts / workflows' },
  { key: 'command', label: '📌 Unknown commands — escalate unrecognised bot commands' },
];

// Pro gating chip — visual parity with Telegizer's ProBadge.
// One numbered panel per smart-moderation layer.
function LayerPanel({ n, title, help, children }) {
  return (
    <Box sx={{ mt: 2, border: '1px solid', borderColor: 'divider', borderRadius: 2, p: 1.5 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 0.5 }}>
        <Box sx={{ width: 22, height: 22, borderRadius: '50%', bgcolor: 'action.selected', display: 'grid', placeItems: 'center', fontSize: 12, fontWeight: 700 }}>{n}</Box>
        <Typography variant="subtitle2" fontWeight={600}>{title}</Typography>
        {help && <HelpTip title={title}>{help}</HelpTip>}
      </Box>
      {children}
    </Box>
  );
}

// A switch with its label and an optional (?) explanation on one line.
function ToggleRow({ checked, onChange, label, help }) {
  return (
    <Box sx={{ display: 'flex', alignItems: 'center' }}>
      <FormControlLabel sx={{ mr: 0 }} control={<Switch checked={checked} onChange={(e) => onChange(e.target.checked)} />} label={label} />
      {help && <HelpTip title={label}>{help}</HelpTip>}
    </Box>
  );
}

function ProBadge() {
  return <Chip label="Pro" color="primary" size="small" sx={{ ml: 1, height: 18, fontSize: '0.6875rem', fontWeight: 600 }} />;
}

// One shared component for every moderation-backed subtab. `section` selects
// which cards render: automod | behavior | reports | verification | escalation.
// All sections share the same GET/PUT /moderation config + save bar.
export default function ProtectionTab({
  guildId, channels = [], roles = [], section = 'automod', onChannelCreated, recentModeration = null, onSeeAuditLog = null,
}) {
  const [cfg, setCfg] = useState(null);
  const { access: botAccess, refresh: refreshAccess } = useBotAccess(guildId);
  const [staffSkipped, setStaffSkipped] = useState({});   // section -> staff role names to add by hand
  const [wordsText, setWordsText] = useState('');
  const [events, setEvents] = useState([]);
  const [wlText, setWlText] = useState('');
  const [reports, setReports] = useState([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState(null);
  const [orig, setOrig] = useState(null);
  const [eventsLoading, setEventsLoading] = useState(false);
  const [smAdvanced, setSmAdvanced] = useState(false);

  const textChannels = channels.filter((c) => TEXT_TYPES.has(c.type));

  const snapshot = (data, words, wl) => JSON.stringify([data, words, wl]);

  const loadEvents = () => {
    setEventsLoading(true);
    return guildizerApi.get(`/api/guilds/${guildId}/protection/events?limit=50`)
      .then(({ data }) => setEvents(data.events || [])).catch(() => {}).finally(() => setEventsLoading(false));
  };
  const alertsFor = (cardId) => events
    .filter((e) => (FEATURE_CATS[cardId] || []).includes(e.category))
    .map((e) => ({ id: e.id, title: `${e.action}${e.username ? ` · ${e.username}` : ''}`, detail: e.detail, ts: e.created_at }));
  const fmtEventTs = (ts) => new Date(ts).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  const seeActivity = () => document.getElementById('gz-protection-activity')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  const loadReports = () => guildizerApi.get(`/api/guilds/${guildId}/reports?status=open`)
    .then(({ data }) => setReports(data.reports)).catch(() => {});

  useEffect(() => {
    guildizerApi.get(`/api/guilds/${guildId}/moderation`)
      .then(({ data }) => {
        const words = (data.cf_custom_words || []).join(', ');
        const wl = ((data.automod?.external_links?.whitelist) || []).join(', ');
        setCfg(data);
        setWordsText(words);
        setWlText(wl);
        setOrig(snapshot(data, words, wl));
      })
      .catch(() => setError('Failed to load protection settings.'))
      .finally(() => setLoading(false));
    if (section === 'automod') loadEvents();
    if (section === 'reports') loadReports();
    /* eslint-disable-next-line */
  }, [guildId, section]);

  // Live reports: poll every 20s while the Reports section is open and visible,
  // and refresh as soon as the admin returns to the tab.
  useEffect(() => {
    if (section !== 'reports') return undefined;
    const tick = () => { if (document.visibilityState === 'visible') loadReports(); };
    const timer = setInterval(tick, 20000);
    document.addEventListener('visibilitychange', tick);
    return () => { clearInterval(timer); document.removeEventListener('visibilitychange', tick); };
    /* eslint-disable-next-line */
  }, [guildId, section]);

  const set = (patch) => setCfg((c) => ({ ...c, ...patch }));
  const setAm = (sect, patch) => setCfg((c) => ({
    ...c, automod: { ...c.automod, [sect]: { ...c.automod?.[sect], ...patch } },
  }));
  const setSection = (sect) => (patch) => setCfg((c) => ({ ...c, [sect]: { ...c[sect], ...patch } }));
  const setW = setSection('warnings');
  const setAc = setSection('auto_clean');
  const setV = setSection('verification');
  const setEsc = setSection('escalation');
  const setBp = setSection('bot_policy');
  const setEr = setSection('emoji_reactions');
  const setAn = setSection('anti_nuke');
  const setCp = setSection('command_permissions');
  const setWl = setSection('warn_ladder');
  const setRp = setSection('reports');
  const setMl = setSection('mod_log');
  const setMsl = setSection('message_log');
  const setAp = setSection('appeals');
  const setAa = setSection('admin_alerts');
  const setSr = setSection('social_replies');

  const sharedBansApi = useMemo(() => {
    const url = `/api/guilds/${guildId}/shared-bans`;
    return {
      list: (params) => guildizerApi.get(url, { params }), add: (body) => guildizerApi.post(url, body),
      remove: (id) => guildizerApi.delete(`${url}/${id}`),
    };
  }, [guildId]);
  const savedOn = (sect) => {
    try { return !!JSON.parse(orig)[0][sect]?.enabled; } catch { return false; }
  };
  const sharedBansSaved = savedOn('shared_bans');
  const appealsSaved = savedOn('appeals');
  const appealsApi = useMemo(() => {
    const url = `/api/guilds/${guildId}/appeals`;
    return { list: () => guildizerApi.get(url), decide: (id, body) => guildizerApi.post(`${url}/${id}`, body) };
  }, [guildId]);

  // Trusted-bot add/remove is saved by its own endpoint; keep page state AND the
  // unsaved-changes baseline in step so the Save bar neither flags nor reverts it.
  function syncTrustedBots(ids) {
    setCfg((c) => ({ ...c, bot_policy: { ...c.bot_policy, trusted_bot_ids: ids } }));
    setOrig((o) => {
      try {
        const arr = JSON.parse(o);
        arr[0].bot_policy = { ...arr[0].bot_policy, trusted_bot_ids: ids };
        return JSON.stringify(arr);
      } catch { return o; }
    });
  }

  // A section the API just saved itself (private log channel): update the page AND the
  // unsaved-changes baseline, so the Save bar neither flags nor reverts it.
  function syncSavedSection(sect, patch) {
    setCfg((c) => ({ ...c, [sect]: { ...c[sect], ...patch } }));
    setOrig((o) => {
      try {
        const arr = JSON.parse(o);
        arr[0][sect] = { ...arr[0][sect], ...patch };
        return JSON.stringify(arr);
      } catch { return o; }
    });
  }
  const privateChannelCreated = (sect) => (ch, _created, skipped = []) => {
    setStaffSkipped((m) => ({ ...m, [sect]: skipped.length ? { channel: ch.name, roles: skipped } : null }));
    syncSavedSection(sect, { enabled: true, channel_id: ch.id });
    onChannelCreated?.(ch);
    refreshAccess();
  };
  // Discord refused the staff-role entries, so those roles can't see the new channel yet.
  const staffNote = (sect) => staffSkipped[sect] && (
    <Alert severity="info" sx={{ mt: 1 }} onClose={() => setStaffSkipped((m) => ({ ...m, [sect]: null }))}>
      #{staffSkipped[sect].channel} is ready, but Discord didn’t let Guildizer add {staffSkipped[sect].roles.join(', ')} to it.
      Add {staffSkipped[sect].roles.length === 1 ? 'that role' : 'those roles'} in Discord: right-click the channel → Edit Channel → Permissions.
    </Alert>
  );
  // Offer the button when no channel is picked yet, or Guildizer can't post in the picked one.
  const offerPrivate = (channelId) => !!botAccess?.private_log_channel
    && (!channelId || missingIn(botAccess, channelId).length > 0);

  async function reviewReport(id, status) {
    try {
      await guildizerApi.post(`/api/guilds/${guildId}/reports/${id}/review`, { status });
      loadReports();
    } catch { setError('Could not update the report.'); }
  }

  async function save() {
    setSaving(true); setError(null);
    try {
      const payload = {
        ...cfg,
        cf_custom_words: wordsText.split(',').map((w) => w.trim()).filter(Boolean),
        automod: {
          ...cfg.automod,
          external_links: {
            ...cfg.automod?.external_links,
            whitelist: wlText.split(',').map((w) => w.trim()).filter(Boolean),
          },
        },
      };
      const { data } = await guildizerApi.put(`/api/guilds/${guildId}/moderation`, payload);
      const words = (data.cf_custom_words || []).join(', ');
      const wl = ((data.automod?.external_links?.whitelist) || []).join(', ');
      setCfg(data);
      setWordsText(words);
      setWlText(wl);
      setOrig(snapshot(data, words, wl));
      setSaved(true);
    } catch { setError('Save failed.'); } finally { setSaving(false); }
  }

  async function lockdown(minutes) {
    const { data } = await guildizerApi.post(`/api/guilds/${guildId}/moderation/lockdown`, { minutes });
    setCfg(data); loadEvents();
  }

  const dirty = useMemo(
    () => cfg != null && orig != null && snapshot(cfg, wordsText, wlText) !== orig,
    [cfg, wordsText, wlText, orig],
  );

  // Register with the shell's single sticky Save button. Standalone → render own.
  const sb = useSaveBar({ save, dirty, saving });

  if (loading) return <Box sx={{ display: 'grid', placeItems: 'center', py: 4 }}><CircularProgress /></Box>;
  if (!cfg) return <Alert severity="warning">{error || 'No settings.'}</Alert>;

  const num = (label, key, min, max) => (
    <TextField type="number" size="small" margin="dense" fullWidth label={label}
      value={cfg[key]} inputProps={{ min, max }} onChange={(e) => set({ [key]: Number(e.target.value) })} />
  );
  const channelSelect = (label, value, onChange, emptyLabel = '— system channel —') => (
    <TextField select size="small" margin="dense" fullWidth label={label}
      value={value || ''} onChange={(e) => onChange(e.target.value || null)}>
      <MenuItem value="">{emptyLabel}</MenuItem>
      {textChannels.map((c) => {
        const blocked = missingIn(botAccess, c.id).length > 0;
        return (
          <MenuItem key={c.id} value={c.id}>
            # {c.name}
            {blocked && <Box component="span" sx={{ ml: 1, fontSize: 12, color: 'warning.main' }}>Guildizer can’t post here</Box>}
          </MenuItem>
        );
      })}
    </TextField>
  );

  const am = cfg.automod || {};

  // Core Rules grid — Guildizer's real boolean filters, laid out like Telegizer.
  const coreRules = [
    ['NSFW / Adult Filter', !!cfg.cf_nsfw, (v) => set({ cf_nsfw: v })],
    ['Remove Foreign Invites', !!cfg.cf_invites, (v) => set({ cf_invites: v })],
    ['Suspicious / Shortened Links', !!cfg.cf_links, (v) => set({ cf_links: v })],
    ['Block External Links', !!am.external_links?.enabled, (v) => setAm('external_links', { enabled: v })],
    ['Excessive Emojis', !!am.excessive_emojis?.enabled, (v) => setAm('excessive_emojis', { enabled: v })],
    ['Caps-Lock Shouting', !!am.caps_lock?.enabled, (v) => setAm('caps_lock', { enabled: v })],
  ];

  return (
    <Box>
      {/* ════════════════════════════ AUTOMOD ════════════════════════════ */}
      {section === 'automod' && (
        <>
          {/* 1 ── AutoMod / Core Rules ─────────────────────────────────────── */}
          <GuildizerCollapsibleCard id="gz.moderation.automod" title="AutoMod" sx={{ mb: 2 }}>
              <FormControlLabel
                control={<Switch checked={!!cfg.cf_enabled} onChange={(e) => set({ cf_enabled: e.target.checked })} />}
                label="Enable content filtering globally"
              />

              <Divider sx={{ my: 2 }} />
              <Typography variant="subtitle2" fontWeight={600} mb={1}>Core rules</Typography>
              <Grid container spacing={1}>
                {coreRules.map(([label, checked, onChange]) => (
                  <Grid item xs={12} sm={6} key={label}>
                    <FormControlLabel
                      control={<Switch checked={checked} onChange={(e) => onChange(e.target.checked)} />}
                      label={label}
                    />
                  </Grid>
                ))}
              </Grid>

              {am.caps_lock?.enabled && (
                <Grid container spacing={2} sx={{ mt: 0.5 }}>
                  <Grid item xs={6}>
                    <TextField type="number" size="small" fullWidth label="Caps threshold (% of letters)"
                      value={am.caps_lock?.threshold_percent ?? 80} inputProps={{ min: 10, max: 100 }}
                      helperText="Act when at least this share of the letters are capitals."
                      onChange={(e) => setAm('caps_lock', { threshold_percent: Math.max(10, Math.min(100, Number(e.target.value))) })} />
                  </Grid>
                  <Grid item xs={6}>
                    <TextField type="number" size="small" fullWidth label="Only messages longer than"
                      value={am.caps_lock?.min_length ?? 15} inputProps={{ min: 1, max: 1000 }}
                      helperText="Short messages like “OK!” are ignored."
                      onChange={(e) => setAm('caps_lock', { min_length: Math.max(1, Number(e.target.value)) })} />
                  </Grid>
                </Grid>
              )}

              <Grid container spacing={2} sx={{ mt: 0.5 }}>
                <Grid item xs={12} sm={6}>
                  <TextField select size="small" fullWidth label="Action on violation"
                    value={cfg.cf_action} onChange={(e) => set({ cf_action: e.target.value })}
                    helperText="CSAM always bans regardless of this setting.">
                    {CF_ACTIONS.map((a) => <MenuItem key={a} value={a}>{a}</MenuItem>)}
                  </TextField>
                </Grid>
                <Grid item xs={12} sm={6}>
                  <TextField type="number" size="small" fullWidth label="Max emojis per message"
                    value={am.excessive_emojis?.max_emojis ?? 15} inputProps={{ min: 1, max: 100 }}
                    onChange={(e) => setAm('excessive_emojis', { max_emojis: Number(e.target.value) })} />
                </Grid>
              </Grid>
              <TextField fullWidth multiline rows={2} label="Custom Blocked Words (comma separated)" sx={{ mt: 2 }}
                placeholder="word1, word2, …" helperText="Leet/spacing aware."
                value={wordsText} onChange={(e) => setWordsText(e.target.value)} />
              <BlockedWordPresets packs={DISCORD_PACKS} onAdd={(words) => {
                const cur = wordsText.split(',').map((w) => w.trim()).filter(Boolean);
                setWordsText(Array.from(new Set([...cur, ...words])).join(', '));
              }} />
              <TextField fullWidth multiline rows={2} label="Whitelisted Domains (for external-link blocking)" sx={{ mt: 2 }}
                placeholder="youtube.com, x.com" helperText="Comma-separated. Subdomains are allowed automatically."
                value={wlText} onChange={(e) => setWlText(e.target.value)} />

              <Divider sx={{ my: 2 }} />
              <Typography variant="subtitle2" fontWeight={600} mb={1}>⚡ Native AutoMod sync</Typography>
              <Typography variant="body2" color="text.secondary" mb={1}>
                Discord has its own built-in <strong>AutoMod</strong> that blocks messages at the
                platform level — before anyone sees them, and <strong>even when Guildizer is offline
                or rate-limited</strong>. This mirrors your custom blocked-words list (and optionally
                discord.gg invite links) into that native filter, so your rules keep working as a
                safety net. Guildizer still does the smarter AI moderation on top; this is belt-and-braces.
                Needs the <strong>Manage server</strong> permission; syncs within a minute of saving.
              </Typography>
              <FormControlLabel control={<Switch checked={!!am.native_sync?.enabled} onChange={(e) => setAm('native_sync', { enabled: e.target.checked })} />} label="Mirror the custom blocked words into Discord AutoMod" />
              <FormControlLabel control={<Switch checked={!!am.native_sync?.block_invites} onChange={(e) => setAm('native_sync', { block_invites: e.target.checked })} />} label="Also block discord.gg invite links natively" />
              {channelSelect('Alert channel for blocked messages', am.native_sync?.alert_channel_id, (v) => setAm('native_sync', { alert_channel_id: v }), '— no alerts —')}
              {am.native_sync?.last_error ? (
                <Alert severity="warning" sx={{ mt: 1 }}>{am.native_sync.last_error}</Alert>
              ) : (
                <Typography variant="caption" color="text.disabled" display="block" mt={1}>
                  {am.native_sync?.dirty
                    ? 'Sync queued…'
                    : am.native_sync?.last_synced_at
                      ? `Last synced ${new Date(am.native_sync.last_synced_at).toLocaleString()}`
                      : 'Not synced yet.'}
                </Typography>
              )}
            <FeatureAlerts items={alertsFor('gz.moderation.automod')} fmt={fmtEventTs} onSeeAll={seeActivity} />
          </GuildizerCollapsibleCard>

          {/* 1b ── Anti-Spam / Flood ───────────────────────────────────────── */}
          <GuildizerCollapsibleCard id="gz.moderation.anti_spam_flood" status={!!am.flood?.enabled} title="Anti-spam and flood" sx={{ mb: 2 }}>
              <Typography variant="body2" color="text.secondary" mb={2}>
                Catches a single member firing off messages too fast. (Coordinated multi-user
                raids are handled separately under <b>Behavior → Raid Protection</b>.)
              </Typography>

              <Alert severity="info" icon={false} sx={{ mb: 2 }}>
                <Typography variant="caption" color="text.secondary">
                  Flood control catches a single member firing <b>bursts</b>. For a steady
                  per-message cooldown (Discord's native Slowmode, or smart per-level pacing
                  across the server), see the <b>Message rate limits</b> card below — they don't conflict.
                </Typography>
              </Alert>

              <FormControlLabel
                control={<Switch checked={!!am.flood?.enabled} onChange={(e) => setAm('flood', { enabled: e.target.checked })} />}
                label="Enable per-member flood control"
              />
              {am.flood?.enabled && (
                <Grid container spacing={2} sx={{ mt: 0.5 }}>
                  <Grid item xs={6} sm={3}>
                    <TextField type="number" size="small" fullWidth label="Max messages"
                      value={am.flood?.max_messages ?? 5} inputProps={{ min: 2, max: 50 }}
                      onChange={(e) => setAm('flood', { max_messages: Number(e.target.value) })} />
                  </Grid>
                  <Grid item xs={6} sm={3}>
                    <TextField type="number" size="small" fullWidth label="Within seconds"
                      value={am.flood?.window_seconds ?? 10} inputProps={{ min: 2, max: 120 }}
                      onChange={(e) => setAm('flood', { window_seconds: Number(e.target.value) })} />
                  </Grid>
                  <Grid item xs={6} sm={3}>
                    <FormControl size="small" fullWidth>
                      <InputLabel>Action</InputLabel>
                      <Select label="Action" value={am.flood?.action || 'timeout'}
                        onChange={(e) => setAm('flood', { action: e.target.value })}>
                        {CF_ACTIONS.map((a) => <MenuItem key={a} value={a}>{a}</MenuItem>)}
                      </Select>
                    </FormControl>
                  </Grid>
                  {(am.flood?.action || 'timeout') === 'timeout' && (
                    <Grid item xs={6} sm={3}>
                      <TextField type="number" size="small" fullWidth label="Timeout (minutes)"
                        value={am.flood?.timeout_minutes ?? 10} inputProps={{ min: 1, max: 1000 }}
                        onChange={(e) => setAm('flood', { timeout_minutes: Number(e.target.value) })} />
                    </Grid>
                  )}
                </Grid>
              )}
            <FeatureAlerts items={alertsFor('gz.moderation.anti_spam_flood')} fmt={fmtEventTs} onSeeAll={seeActivity} />
          </GuildizerCollapsibleCard>

          {/* 1c ── Message Rate Limits (native per-channel + bot-managed server-wide) ── */}
          <GuildizerCollapsibleCard id="gz.moderation.slow_mode" status={!!am.slow_mode?.enabled} title="Message rate limits" sx={{ mb: 2 }}>
              <NativeSlowmode guildId={guildId}
                botPaced={am.slow_mode?.enabled ? { excluded: (am.slow_mode?.exclude_channel_ids || []).map(String) } : null} />

              <Divider sx={{ my: 2 }} />

              {/* Server-wide Protection — Guildizer bot-managed (reactive). */}
              <Stack direction="row" alignItems="center" justifyContent="space-between">
                <Typography variant="subtitle2" fontWeight={600}>Server-wide Protection · bot-managed</Typography>
                <FormControlLabel sx={{ mr: 0 }}
                  control={<Switch checked={!!am.slow_mode?.enabled} onChange={(e) => setAm('slow_mode', { enabled: e.target.checked })} />}
                  label={am.slow_mode?.enabled ? 'On' : 'Off'}
                />
              </Stack>
              <Typography variant="body2" color="text.secondary" mb={1}>
                Guildizer removes a member's message that arrives too soon after their last one —
                <b> after it was posted</b>, unlike Discord's native block. It covers <b>every channel the
                bot can read</b>, needs the bot online, and admins are always exempt.
              </Typography>
              {am.slow_mode?.enabled && (
                <>
                  {(am.slow_mode?.seconds_between_messages ?? 60) > 0 && (
                    <TextField type="number" size="small" fullWidth label="Seconds between messages"
                      value={am.slow_mode?.seconds_between_messages ?? 60} inputProps={{ min: 5, max: 3600 }}
                      helperText="Minimum wait after a member's previous message, across the whole server."
                      onChange={(e) => setAm('slow_mode', { seconds_between_messages: Math.max(5, Number(e.target.value)) })} />
                  )}
                  <Alert severity="info" icon={false} sx={{ mt: 1.5 }}>
                    <Typography variant="caption">
                      This applies to the <b>whole server</b>, not just the channels above. A message can
                      be blocked by Discord's channel cooldown <i>and</i> removed here if it is also too
                      soon after the member's previous one in any channel.
                    </Typography>
                  </Alert>
                  <Button size="small" sx={{ mt: 1 }} onClick={() => setSmAdvanced((v) => !v)}>
                    {smAdvanced ? 'Hide advanced' : 'Advanced'}
                  </Button>
                  {smAdvanced && (
                    <Box sx={{ mt: 1 }}>
                      <Autocomplete multiple size="small" disableCloseOnSelect options={textChannels}
                        getOptionLabel={(c) => `# ${c.name}`} isOptionEqualToValue={(a, b) => a.id === b.id}
                        value={textChannels.filter((c) => (am.slow_mode?.exclude_channel_ids || []).includes(String(c.id)))}
                        onChange={(_, v) => setAm('slow_mode', { exclude_channel_ids: v.map((c) => String(c.id)) })}
                        renderInput={(p) => <TextField {...p} label="Excluded channels" placeholder="Not paced in…" />} />
                      <Autocomplete multiple size="small" disableCloseOnSelect sx={{ mt: 2 }}
                        options={roles.filter((r) => r.name !== '@everyone')}
                        getOptionLabel={(r) => r.name} isOptionEqualToValue={(a, b) => a.id === b.id}
                        value={roles.filter((r) => (am.slow_mode?.exclude_role_ids || []).includes(String(r.id)))}
                        onChange={(_, v) => setAm('slow_mode', { exclude_role_ids: v.map((r) => String(r.id)) })}
                        renderInput={(p) => <TextField {...p} label="Excluded roles" placeholder="Never paced" />} />
                      <FormControlLabel sx={{ mt: 1 }}
                        control={<Switch checked={am.slow_mode?.exclude_log_channels !== false} onChange={(e) => setAm('slow_mode', { exclude_log_channels: e.target.checked })} />}
                        label="Skip the private mod-log / alerts channels" />
                      <TextField type="number" size="small" fullWidth sx={{ mt: 1 }} label="Exempt members at level ≥"
                        value={am.slow_mode?.exempt_min_level ?? 0} inputProps={{ min: 0, max: 1000 }}
                        helperText="0 = no level exemption. Admins always bypass."
                        onChange={(e) => setAm('slow_mode', { exempt_min_level: Math.max(0, Number(e.target.value)) })} />
                      <FormControl fullWidth size="small" sx={{ mt: 2 }}>
                        <InputLabel>Action on a too-fast message</InputLabel>
                        <Select label="Action on a too-fast message"
                          value={am.slow_mode?.action || 'delete'} onChange={(e) => setAm('slow_mode', { action: e.target.value })}>
                          <MenuItem value="delete">Delete silently (recommended)</MenuItem>
                          <MenuItem value="warn">Delete + warn (notice throttled to once per gap)</MenuItem>
                          <MenuItem value="timeout">Delete + time the member out</MenuItem>
                        </Select>
                      </FormControl>
                      {(am.slow_mode?.action || 'delete') === 'warn' && (
                        <FormControlLabel sx={{ mt: 1 }}
                          control={<Switch checked={am.slow_mode?.notify !== false} onChange={(e) => setAm('slow_mode', { notify: e.target.checked })} />}
                          label="Post the warning notice (off = silent delete)"
                        />
                      )}
                      {(am.slow_mode?.action || 'delete') === 'timeout' && (
                        <TextField type="number" size="small" fullWidth sx={{ mt: 2 }} label="Timeout (minutes)"
                          value={am.slow_mode?.timeout_minutes ?? 5} inputProps={{ min: 1, max: 1440 }}
                          onChange={(e) => setAm('slow_mode', { timeout_minutes: Math.max(1, Number(e.target.value)) })} />
                      )}
                    </Box>
                  )}
                </>
              )}
          </GuildizerCollapsibleCard>

          {/* 2 ── Bot Protection ───────────────────────────────────────────── */}
          <GuildizerCollapsibleCard id="gz.moderation.bot_protection" status={!!cfg.bot_policy?.enabled} title="Bot protection" sx={{ mb: 2 }}
            help="Guards against unknown bots being added to your server. New bots can be kicked on join or flagged to admins; the alert has a one-click Trust button.">
              <FormControlLabel
                control={<Switch checked={!!cfg.bot_policy?.enabled} onChange={(e) => setBp({ enabled: e.target.checked })} />}
                label="Enable bot protection"
              />
              <FormControl fullWidth size="small" sx={{ mt: 2 }}>
                <InputLabel>When an untrusted bot joins</InputLabel>
                <Select label="When an untrusted bot joins"
                  value={cfg.bot_policy?.policy || 'kick_untrusted'} onChange={(e) => setBp({ policy: e.target.value })}>
                  <MenuItem value="kick_untrusted">Kick it and alert admins</MenuItem>
                  <MenuItem value="alert_only">Alert admins only</MenuItem>
                </Select>
              </FormControl>
              {channelSelect('Alert channel', cfg.bot_policy?.alert_channel_id, (v) => setBp({ alert_channel_id: v }))}

              <Divider sx={{ my: 2 }} />
              <TrustedBots guildId={guildId} onListChange={syncTrustedBots} />
            <FeatureAlerts items={alertsFor('gz.moderation.bot_protection')} fmt={fmtEventTs} onSeeAll={seeActivity} />
          </GuildizerCollapsibleCard>

          <GuildizerCollapsibleCard id="gz.moderation.shared_bans" status={!!cfg.shared_bans?.enabled} title="Shared ban list" sx={{ mb: 2 }}
            help="Someone banned for good in one of your servers is banned in all your servers that share the list, and can't join them later. Temporary bans and kicks stay in their own server. Staff of a server are never banned from it this way.">
              <SharedBans api={sharedBansApi} place="server" enabled={!!cfg.shared_bans?.enabled} saved={sharedBansSaved}
                onToggle={(on) => setSection('shared_bans')({ enabled: on })}
                idHelp="Discord user ID. Turn on Developer Mode, right-click the person, Copy User ID." />
            <FeatureAlerts items={alertsFor('gz.moderation.shared_bans')} fmt={fmtEventTs} onSeeAll={seeActivity} />
          </GuildizerCollapsibleCard>

          {/* 3 ── Raid Mode + Emergency lockdown ───────────────────────────── */}
          <GuildizerCollapsibleCard id="gz.moderation.raid_mode" status={!!cfg.rg_enabled} title="Raid mode" sx={{ mb: 2 }}>
              <Typography variant="body2" color="text.secondary" mb={2}>
                Detects <b>coordinated</b> spam — many distinct accounts tripping the filters or
                posting identical text in a short burst. It does <b>not</b> lock on raw join rate.
                Members who join during a raid are auto-restricted until it settles.
              </Typography>
              <FormControlLabel
                control={<Switch checked={!!cfg.rg_enabled} onChange={(e) => set({ rg_enabled: e.target.checked })} />}
                label="Enable raid mode"
              />
              <Grid container spacing={2} sx={{ mt: 0.5 }}>
                <Grid item xs={12} sm={6}>{num('Violators to trigger', 'rg_trigger_violators', 2, 50)}</Grid>
                <Grid item xs={12} sm={6}>{num('Duplicate-flood threshold', 'rg_duplicate_threshold', 2, 50)}</Grid>
                <Grid item xs={12} sm={6}>{num('Detection window (seconds)', 'rg_window_seconds', 10, 600)}</Grid>
                <Grid item xs={12} sm={6}>{num('Lockdown duration (minutes)', 'rg_lockdown_minutes', 1, 1440)}</Grid>
              </Grid>
              <FormControl fullWidth size="small" sx={{ mt: 2 }}>
                <InputLabel>Lockdown action for joiners</InputLabel>
                <Select label="Lockdown action for joiners"
                  value={cfg.rg_lockdown_action} onChange={(e) => set({ rg_lockdown_action: e.target.value })}>
                  {RG_ACTIONS.map((a) => <MenuItem key={a} value={a}>{a}</MenuItem>)}
                </Select>
              </FormControl>
              <FormControlLabel sx={{ mt: 1 }}
                control={<Switch checked={!!cfg.rg_notify} onChange={(e) => set({ rg_notify: e.target.checked })} />}
                label="Announce when raid mode activates"
              />
              {channelSelect('Announce in channel', cfg.rg_notify_channel_id, (v) => set({ rg_notify_channel_id: v }))}

              <Divider sx={{ my: 2 }} />
              <Typography variant="subtitle2" fontWeight={600} mb={1}>Emergency lockdown</Typography>
              {cfg.manual_lockdown_active ? (
                <Alert severity="warning" sx={{ alignItems: 'center' }}
                  action={<Button color="inherit" size="small" onClick={() => lockdown(0)}>Lift now</Button>}>
                  🔒 Locked down until <b>{new Date(cfg.manual_lockdown_until).toLocaleString()}</b> —
                  every new member is being auto-restricted on join.
                </Alert>
              ) : (
                <Box>
                  <Typography variant="body2" color="text.secondary" mb={1}>
                    Instantly restrict every new joiner for a set time — use during an active attack.
                    Works even if raid detection above is off.
                  </Typography>
                  <Stack direction="row" spacing={1}>
                    <Button variant="contained" color="error" onClick={() => lockdown(30)}>Lock 30 min</Button>
                    <Button variant="outlined" color="error" onClick={() => lockdown(120)}>Lock 2 h</Button>
                  </Stack>
                </Box>
              )}
            <FeatureAlerts items={alertsFor('gz.moderation.raid_mode')} fmt={fmtEventTs} onSeeAll={seeActivity} />
          </GuildizerCollapsibleCard>

          {/* 4 ── Anti-nuke guard (Discord-native extra) ───────────────────── */}
          <GuildizerCollapsibleCard id="gz.moderation.anti_nuke_guard" status={!!cfg.anti_nuke?.enabled} title="Anti-nuke guard" sx={{ mb: 2 }}>
              <Typography variant="body2" color="text.secondary" mb={2}>
                Contains a compromised admin account. Counts risky actions per admin from the
                audit log; reaching a limit inside the window triggers the response below. Set a
                limit to 0 to ignore that action.
              </Typography>
              {(botAccess?.missing_guild || []).some((m) => m.name === 'View Audit Log') && (
                <Alert severity="warning" sx={{ mb: 2 }} action={<Button size="small" color="inherit" onClick={refreshAccess}>Check again</Button>}>
                  The guard can’t see anything yet: the bot is missing <b>View Audit Log</b>. In Discord, open
                  Server Settings → Roles → your bot’s role and switch it on.
                </Alert>
              )}
              <FormControlLabel
                control={<Switch checked={!!cfg.anti_nuke?.enabled} onChange={(e) => setAn(e.target.checked
                  ? { enabled: true, ...recommendedNewLimits(cfg.anti_nuke) } : { enabled: false })} />}
                label="Contain a compromised admin account"
              />
              <TextField type="number" size="small" margin="dense" fullWidth label="Window (seconds)"
                value={cfg.anti_nuke?.window_seconds ?? 300} inputProps={{ min: 30, max: 3600 }}
                onChange={(e) => setAn({ window_seconds: Number(e.target.value) })} />
              <Grid container spacing={1}>
                {[['max_bans', 'Max bans'], ['max_kicks', 'Max kicks'],
                  ['max_channel_deletes', 'Max channel deletes'], ['max_role_deletes', 'Max role deletes'],
                  ['max_webhook_creates', 'Max webhooks created'], ['max_channel_creates', 'Max channels created'],
                  ['max_role_creates', 'Max roles created'], ['max_admin_grants', 'Max admin permissions given']]
                  .map(([key, label]) => (
                    <Grid item xs={6} key={key}>
                      <TextField type="number" size="small" margin="dense" fullWidth label={label}
                        value={cfg.anti_nuke?.[key] ?? 0} inputProps={{ min: 0, max: 100 }}
                        onChange={(e) => setAn({ [key]: Number(e.target.value) })} />
                    </Grid>
                  ))}
              </Grid>
              {cfg.anti_nuke?.enabled && Object.keys(recommendedNewLimits(cfg.anti_nuke)).length > 0 && (
                <Button size="small" sx={{ mt: 1 }} onClick={() => setAn(recommendedNewLimits(cfg.anti_nuke))}>
                  Use recommended limits for webhooks, channels, roles and admin permissions
                </Button>
              )}
              <FormControl fullWidth size="small" sx={{ mt: 2 }}>
                <InputLabel>Response when triggered</InputLabel>
                <Select label="Response when triggered"
                  value={cfg.anti_nuke?.action || 'strip_roles'} onChange={(e) => setAn({ action: e.target.value })}>
                  <MenuItem value="strip_roles">Strip their elevated roles</MenuItem>
                  <MenuItem value="ban">Ban them</MenuItem>
                  <MenuItem value="alert_only">Alert admins only</MenuItem>
                </Select>
              </FormControl>
              {channelSelect('Alert channel', cfg.anti_nuke?.alert_channel_id, (v) => setAn({ alert_channel_id: v }))}
              <TextField size="small" margin="dense" fullWidth label="Whitelisted admin IDs"
                placeholder="123456789, 987654321"
                value={(cfg.anti_nuke?.whitelist_user_ids || []).join(', ')}
                onChange={(e) => setAn({ whitelist_user_ids: e.target.value.split(',').map((s) => s.trim()).filter(Boolean) })}
                helperText="Comma-separated user IDs the guard never acts on. The server owner and the bot are always exempt." />
            <FeatureAlerts items={alertsFor('gz.moderation.anti_nuke_guard')} fmt={fmtEventTs} onSeeAll={seeActivity} />
          </GuildizerCollapsibleCard>

          {/* 6 ── Smart Moderation — 3-layer system (Pro) ─────────────────── */}
          <GuildizerCollapsibleCard id="gz.moderation.smart_moderation" status={!!am.smart_mod?.enabled} title="Smart moderation" sx={{ mt: 2, mb: 2 }}
            help="Each message is checked in order: fast rules, then hidden or disguised links, then an optional AI relevance check. The first two layers cost nothing; the AI layer runs only when it is on and an AI key is configured."
            badge={<>
              <Chip
                label={am.smart_mod?.ai_enabled ? 'AI active' : 'Rule-based · AI optional'}
                size="small"
                color={am.smart_mod?.ai_enabled ? 'primary' : 'default'}
                variant="outlined"
              />
              <ProBadge />
            </>}>
              <FlowSteps steps={['Rules', 'Hidden links', 'AI check (optional)']} sx={{ mb: 2 }} />
              <Box sx={{ display: 'grid', gap: 2, alignItems: 'center', gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' } }}>
                <FormControlLabel sx={{ m: 0 }}
                  control={<Switch checked={!!am.smart_mod?.enabled} onChange={(e) => setAm('smart_mod', { enabled: e.target.checked })} />}
                  label="Enable smart moderation"
                />
                <FormControl fullWidth size="small">
                  <InputLabel>Action on a flagged message</InputLabel>
                  <Select label="Action on a flagged message"
                    value={am.smart_mod?.action || 'delete'} onChange={(e) => setAm('smart_mod', { action: e.target.value })}>
                    {CF_ACTIONS.map((a) => <MenuItem key={a} value={a}>{a}</MenuItem>)}
                  </Select>
                </FormControl>
              </Box>
              <TextField fullWidth size="small" label="Community topic" sx={{ mt: 2 }}
                placeholder="e.g. CreatorX — creator economy tools"
                value={am.smart_mod?.group_topic || ''} onChange={(e) => setAm('smart_mod', { group_topic: e.target.value })}
                InputProps={{ endAdornment: <HelpTip title="Community topic">What this server is about. The AI layer uses it to judge whether a message is on topic.</HelpTip> }} />

              <LayerPanel n={2} title="Pattern detection" help="Runs on every message at no AI cost.">
                <ToggleRow checked={!!am.smart_mod?.promotional_detection} onChange={(v) => setAm('smart_mod', { promotional_detection: v })}
                  label="Detect promotional content" help="DM-me spam, referral or promo codes, fake earnings, crypto shilling." />
                <ToggleRow checked={!!am.smart_mod?.hidden_url_detection} onChange={(v) => setAm('smart_mod', { hidden_url_detection: v })}
                  label="Detect hidden links" help={'Disguised URLs such as "site dot com", hxxps://, example_com or t . me / x.'} />
                <ToggleRow checked={!!am.smart_mod?.allow_referral_codes} onChange={(v) => setAm('smart_mod', { allow_referral_codes: v })}
                  label="Allow referral codes" help="Bare referral mentions are not treated as promotion." />
              </LayerPanel>

              <LayerPanel n={3} title="AI relevance check" help="Uses your backend AI key. Runs only after layers 1 and 2 pass and skips very short messages. Unsure or failed AI answers never remove a message.">
                <ToggleRow checked={am.smart_mod?.ai_enabled !== false} onChange={(v) => setAm('smart_mod', { ai_enabled: v })}
                  label="Flag off-topic or unsolicited promotion" />
                <ToggleRow checked={!!am.image_ai?.enabled} onChange={(v) => setAm('image_ai', { enabled: v })}
                  label="Remove NSFW images (Image AI)" />
                <FormControl fullWidth size="small" sx={{ mt: 1 }}>
                  <InputLabel>AI verdict handling</InputLabel>
                  <Select label="AI verdict handling"
                    value={am.smart_mod?.ai_mode || 'enforce'} onChange={(e) => setAm('smart_mod', { ai_mode: e.target.value })}>
                    <MenuItem value="enforce">Act on confident verdicts</MenuItem>
                    <MenuItem value="observe">Review only (log, never act)</MenuItem>
                  </Select>
                </FormControl>
              </LayerPanel>

              <TextField size="small" fullWidth sx={{ mt: 2 }} label="Trusted user IDs"
                placeholder="123456789, 987654321"
                value={(am.smart_mod?.trusted_user_ids || []).join(', ')}
                onChange={(e) => setAm('smart_mod', { trusted_user_ids: e.target.value.split(',').map((x) => x.trim()).filter(Boolean) })}
                InputProps={{ endAdornment: <HelpTip title="Trusted user IDs">Comma-separated Discord user IDs whose messages skip every smart-moderation check.</HelpTip> }} />
            <FeatureAlerts items={alertsFor('gz.moderation.smart_moderation')} fmt={fmtEventTs} onSeeAll={seeActivity} />
          </GuildizerCollapsibleCard>

          {/* 7 ── Extended Rules accordion (Media & Content) ───────────────── */}
          <GuildizerCollapsibleCard id="gz.moderation.extended_rules_media_content" title="Extended Rules — Media &amp; Content" badge={<ProBadge />}>
              {/* Media types — share one action; toggled individually */}
              <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1, mb: 1 }}>
                <Typography variant="subtitle2" fontWeight={600}>Media types</Typography>
                <FormControl size="small" sx={{ minWidth: 150 }}>
                  <InputLabel>Action for media</InputLabel>
                  <Select label="Action for media"
                    value={am.media?.action || 'delete'} onChange={(e) => setAm('media', { action: e.target.value })}>
                    {CF_ACTIONS.map((a) => <MenuItem key={a} value={a}>{a}</MenuItem>)}
                  </Select>
                </FormControl>
              </Box>
              <Grid container spacing={1}>
                {[
                  ['Block File / Image Attachments', 'block_attachments'],
                  ['Block Photos', 'block_photos'],
                  ['Block Videos', 'block_videos'],
                  ['Block GIFs / Animations', 'block_gifs'],
                  ['Block Stickers', 'block_stickers'],
                  ['Block Voice Messages', 'block_voice'],
                ].map(([label, key]) => (
                  <Grid item xs={12} sm={6} key={key}>
                    <FormControlLabel
                      control={<Switch checked={!!am.media?.[key]} onChange={(e) => setAm('media', { [key]: e.target.checked })} />}
                      label={label}
                    />
                  </Grid>
                ))}
              </Grid>

              <Divider sx={{ my: 2 }} />
              <Typography variant="subtitle2" fontWeight={600} mb={1}>Content rules</Typography>
              <Typography variant="body2" color="text.secondary" mb={1}>
                Each rule has its own action. Enable a rule to choose what happens.
              </Typography>
              <Grid container spacing={1}>
                {[
                  ['Block Email Addresses', 'email_detection'],
                  ['Block Phone Numbers', 'contact_sharing'],
                  ['Block Spoiler Content', 'spoiler_content'],
                  ['Block Bot Mentions', 'bot_mentions'],
                  ['Block Look-alike / Mixed-script Spoofing', 'homoglyphs'],
                ].map(([label, key]) => {
                  const rule = am[key] || {};
                  return (
                    <Grid item xs={12} key={key}>
                      <Box sx={{ display: 'flex', alignItems: 'center', gap: 2, flexWrap: 'wrap', py: 0.5 }}>
                        <FormControlLabel
                          sx={{ minWidth: 240 }}
                          control={<Switch checked={!!rule.enabled} onChange={(e) => setAm(key, { enabled: e.target.checked })} />}
                          label={label}
                        />
                        {rule.enabled && (
                          <FormControl size="small" sx={{ minWidth: 120 }}>
                            <InputLabel>Action</InputLabel>
                            <Select label="Action" value={rule.action || 'delete'}
                              onChange={(e) => setAm(key, { action: e.target.value })}>
                              {CF_ACTIONS.map((a) => <MenuItem key={a} value={a}>{a}</MenuItem>)}
                            </Select>
                          </FormControl>
                        )}
                      </Box>
                    </Grid>
                  );
                })}
              </Grid>
            <FeatureAlerts items={alertsFor('gz.moderation.extended_rules_media_content')} fmt={fmtEventTs} onSeeAll={seeActivity} />
          </GuildizerCollapsibleCard>

          {/* 8 ── Language Filter accordion ────────────────────────────────── */}
          <GuildizerCollapsibleCard id="gz.moderation.language_filter" status={!!am.language_filter?.enabled} title="Language filter" badge={<ProBadge />} sx={{ mt: 1 }}>
              <FormControlLabel
                control={<Switch checked={!!am.language_filter?.enabled} onChange={(e) => setAm('language_filter', { enabled: e.target.checked })} />}
                label="Enable language filter"
              />
              <Typography variant="body2" color="text.secondary" mt={1} mb={1}>Block messages containing these scripts:</Typography>
              <Grid container spacing={1}>
                {SCRIPTS.map(({ value, label }) => {
                  const scripts = am.language_filter?.scripts || [];
                  const checked = scripts.includes(value);
                  return (
                    <Grid item xs={12} sm={6} key={value}>
                      <FormControlLabel
                        control={<Switch checked={checked} onChange={(e) => {
                          const next = e.target.checked ? [...scripts, value] : scripts.filter((s) => s !== value);
                          setAm('language_filter', { scripts: next });
                        }} />}
                        label={label}
                      />
                    </Grid>
                  );
                })}
              </Grid>
            <FeatureAlerts items={alertsFor('gz.moderation.language_filter')} fmt={fmtEventTs} onSeeAll={seeActivity} />
          </GuildizerCollapsibleCard>

          {/* 9 ── Emoji Reactions ──────────────────────────────────────────── */}
          <GuildizerCollapsibleCard id="gz.moderation.emoji_reactions" status={!!cfg.emoji_reactions?.enabled} title="Emoji reactions" sx={{ mt: 2, mb: 2 }}
            help="The bot reacts to messages by tone. Admin messages get 👍; member messages get ❤️ 🔥 😂 👍 🎉, with the cooldown below.">
              <FormControlLabel
                control={<Switch checked={!!cfg.emoji_reactions?.enabled} onChange={(e) => setEr({ enabled: e.target.checked })} />}
                label="Enable emoji reactions"
              />
              <Box sx={{ mt: 1, display: 'flex', flexDirection: 'column', gap: 0.5 }}>
                <FormControlLabel
                  control={<Switch checked={!!cfg.emoji_reactions?.admin_thumbs_up} onChange={(e) => setEr({ admin_thumbs_up: e.target.checked })} />}
                  label="👍 Thumbs-up on every admin message"
                />
                <FormControlLabel
                  control={<Switch checked={!!cfg.emoji_reactions?.sentiment_reactions} onChange={(e) => setEr({ sentiment_reactions: e.target.checked })} />}
                  label="React to member messages by sentiment (❤️ 🔥 😂 👍 🎉)"
                />
              </Box>
              <TextField type="number" size="small" margin="dense" fullWidth label="Cooldown per member (minutes)" sx={{ mt: 1 }}
                value={cfg.emoji_reactions?.cooldown_minutes ?? 10} inputProps={{ min: 1, max: 1440 }}
                onChange={(e) => setEr({ cooldown_minutes: Number(e.target.value) })} />
          </GuildizerCollapsibleCard>

          {/* 9b ── Social Replies ──────────────────────────────────────────── */}
          <GuildizerCollapsibleCard id="gz.moderation.social_replies" status={!!cfg.social_replies?.enabled} title="Social replies" sx={{ mt: 2, mb: 2 }}>
              <Typography variant="body2" color="text.secondary" mb={2}>
                The bot replies warmly when a member says thanks ("that helped!", "you rock").
                No AI cost — friendly canned responses, with a per-member cooldown.
              </Typography>
              <FormControlLabel
                control={<Switch checked={!!cfg.social_replies?.enabled} onChange={(e) => setSr({ enabled: e.target.checked })} />}
                label="Enable social replies"
              />
              {cfg.social_replies?.enabled && (
                <>
                  <Box sx={{ mt: 1, display: 'flex', flexDirection: 'column' }}>
                    <FormControlLabel
                      control={<Switch checked={cfg.social_replies?.reply_to_appreciation !== false} onChange={(e) => setSr({ reply_to_appreciation: e.target.checked })} />}
                      label="Reply with a friendly message"
                    />
                    <FormControlLabel
                      control={<Switch checked={cfg.social_replies?.react_to_appreciation !== false} onChange={(e) => setSr({ react_to_appreciation: e.target.checked })} />}
                      label="Add a 🙏 reaction"
                    />
                  </Box>
                  <Grid container spacing={2} sx={{ mt: 0.5 }}>
                    <Grid item xs={12} sm={6}>
                      <FormControl fullWidth size="small">
                        <InputLabel>Personality</InputLabel>
                        <Select label="Personality" value={cfg.social_replies?.mode || 'friendly'}
                          onChange={(e) => setSr({ mode: e.target.value })}>
                          <MenuItem value="minimal">Minimal</MenuItem>
                          <MenuItem value="professional">Professional</MenuItem>
                          <MenuItem value="friendly">Friendly</MenuItem>
                          <MenuItem value="community_manager">Community manager</MenuItem>
                        </Select>
                      </FormControl>
                    </Grid>
                    <Grid item xs={12} sm={6}>
                      <TextField type="number" size="small" fullWidth label="Cooldown per member (minutes)"
                        value={cfg.social_replies?.cooldown_minutes ?? 5} inputProps={{ min: 1, max: 1440 }}
                        onChange={(e) => setSr({ cooldown_minutes: Number(e.target.value) })} />
                    </Grid>
                  </Grid>
                </>
              )}
          </GuildizerCollapsibleCard>

          {/* Command management is the last settings card (Telegizer order). Who may run
              the moderation commands sits inside it instead of a card of its own. */}
          <GuildizerCommandCard id="gz.moderation.command_management" guildId={guildId} only={GZ_MOD_COMMANDS}
            extra={(
              <Box sx={{ mb: 2 }}>
                <Box sx={{ display: 'flex', alignItems: 'center' }}>
                  <FormControlLabel sx={{ mr: 0 }}
                    control={<Switch checked={!!cfg.command_permissions?.delete_unauthorized} onChange={(e) => setCp({ delete_unauthorized: e.target.checked })} />}
                    label="Delete commands from members who can't use them" />
                  <HelpTip title="Delete commands from members who can't use them">
                    When a member runs a moderation command they aren&apos;t allowed to use, the bot deletes their
                    message instead of replying in the channel. The attempt is still in the activity log.
                  </HelpTip>
                </Box>
                <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1, mt: 1, alignItems: 'center' }}>
                  <Typography variant="body2" color="text.secondary" sx={{ mr: 0.5 }}>Who can run</Typography>
                  {['/warn', '/mute', '/kick', '/ban'].map((cmd) => {
                    const k = cmd.slice(1);
                    const val = (cfg.command_permissions?.per_command || {})[k] || 'admins_only';
                    return (
                      <TextField key={cmd} select size="small" label={cmd} value={val} sx={{ width: 140 }}
                        onChange={(e) => setCp({ per_command: { ...(cfg.command_permissions?.per_command || {}), [k]: e.target.value } })}>
                        <MenuItem value="admins_only">Admins only</MenuItem>
                        {(k === 'warn' || k === 'mute') && <MenuItem value="everyone">Everyone</MenuItem>}
                      </TextField>
                    );
                  })}
                  <HelpTip title="Who can run">
                    Admins only (default) keeps the command for staff with the matching permission. Everyone lets any
                    member run it. For destructive commands prefer Discord&apos;s own per-role permissions
                    (Server Settings → Integrations → Guildizer), which also hide the command from members.
                  </HelpTip>
                </Box>
              </Box>
            )} />

          {/* Protection Activity feed — kept LAST on the AutoMod page (it's a
              read-only log, not a setting) so the configurable rules come first. */}
          <Box id="gz-protection-activity" sx={{ scrollMarginTop: 80 }} />
          <GuildizerCollapsibleCard
            id="gz.moderation.protection_activity"
            title="Protection activity"
            action={(
              <Button size="small" onClick={loadEvents} disabled={eventsLoading}>
                {eventsLoading ? 'Refreshing…' : 'Refresh'}
              </Button>
            )}
          >
              <Typography variant="body2" color="text.secondary" mb={2}>
                What the bot did at <b>join time</b> and during raids — restricting/banning bots,
                locking down raids and containing nukes. These never appear in the normal moderation log.
              </Typography>
              {events.length === 0 ? (
                <Typography variant="body2" color="text.disabled">
                  {eventsLoading ? 'Loading…' : 'No protection events yet.'}
                </Typography>
              ) : (
                <Box sx={{ display: 'flex', flexDirection: 'column' }}>
                  {events.map((e) => (
                    <Box key={e.id} sx={{ display: 'flex', alignItems: 'flex-start', gap: 1, py: 0.75, borderBottom: '1px solid', borderColor: 'divider' }}>
                      <Chip size="small" label={CAT_LABEL[e.category] || e.category} color={CAT_COLOR[e.category] || 'default'} variant="outlined" sx={{ mt: 0.25 }} />
                      <Box sx={{ flexGrow: 1, minWidth: 0 }}>
                        <Typography variant="body2" fontWeight={600} noWrap>
                          {e.action}{e.username ? ` — ${e.username}` : ''}
                        </Typography>
                        {e.detail && (
                          <Typography variant="caption" color="text.secondary" sx={{ display: 'block', wordBreak: 'break-word' }}>
                            {e.detail}
                          </Typography>
                        )}
                      </Box>
                      <Typography variant="caption" color="text.disabled" sx={{ whiteSpace: 'nowrap' }}>
                        {new Date(e.created_at).toLocaleString()}
                      </Typography>
                    </Box>
                  ))}
                </Box>
              )}
              {/* Moderation the bot did lately (warnings, timeouts, deletes), in the same
                  card instead of a separate one. Full history: Analytics › Audit Log. */}
              {recentModeration?.length > 0 && (
                <Box sx={{ mt: 2 }}>
                  <Box sx={{ display: 'flex', alignItems: 'center', mb: 0.5 }}>
                    <Typography variant="subtitle2" sx={{ flex: 1 }}>Latest moderation</Typography>
                    {onSeeAuditLog && <Button size="small" onClick={onSeeAuditLog}>Audit log</Button>}
                  </Box>
                  {recentModeration.map((ev) => (
                    <Box key={ev.id} sx={{ display: 'flex', gap: 0.75, minWidth: 0, py: 0.5, borderBottom: '1px solid', borderColor: 'divider', '&:last-of-type': { borderBottom: 0 } }}>
                      <Typography variant="body2" noWrap title={ev.detail || describeAction(ev)} sx={{ minWidth: 0, flex: 1 }}>{describeAction(ev)}</Typography>
                      <Typography variant="caption" color="text.secondary" sx={{ flexShrink: 0 }}>{relativeTime(ev.created_at)}</Typography>
                    </Box>
                  ))}
                </Box>
              )}
          </GuildizerCollapsibleCard>

        </>
      )}

      {/* ════════════════════════════ BEHAVIOR ════════════════════════════ */}
      {section === 'behavior' && (
        <Grid container spacing={1.5}>
          {/* One escalation card, same as Telegizer's Behavior tab (the separate
              "Warning thresholds" card is folded into it as a step). */}
          <Grid item xs={12}>
            <WarningLadderCard guildId={guildId} cfg={cfg} setW={setW} setWl={setWl} />
          </Grid>

          <Grid item xs={12}>
            <GuildizerCollapsibleCard id="gz.moderation.auto_clean" title="Auto clean system messages"
              status={['join_messages', 'boost_messages', 'pin_notifications'].filter((k) => cfg.auto_clean?.[k]).length}>
              <FormControlLabel sx={{ display: 'flex' }} control={<Switch checked={!!cfg.auto_clean?.join_messages} onChange={(e) => setAc({ join_messages: e.target.checked })} />} label={'Delete "X joined the server" messages'} />
              <FormControlLabel sx={{ display: 'flex' }} control={<Switch checked={!!cfg.auto_clean?.boost_messages} onChange={(e) => setAc({ boost_messages: e.target.checked })} />} label="Delete server-boost messages" />
              <FormControlLabel sx={{ display: 'flex' }} control={<Switch checked={!!cfg.auto_clean?.pin_notifications} onChange={(e) => setAc({ pin_notifications: e.target.checked })} />} label={'Delete "X pinned a message" notices'} />
            </GuildizerCollapsibleCard>
          </Grid>

          <Grid item xs={12}>
            <GuildizerCollapsibleCard id="gz.moderation.auto_delete_notifications" title="Auto-delete notices"
              status={(cfg.auto_clean?.warn_messages_seconds || 0) > 0 || (cfg.auto_clean?.action_messages_seconds || 0) > 0}
              help="How long the bot's warning and mute/kick/ban notices stay in the channel. Every action stays in the audit log.">
              <Grid container spacing={2}>
                <Grid item xs={12} sm={6}>
                  <DurationPicker label="Warning notices" zeroLabel="Never" fullWidth max={86400}
                    value={cfg.auto_clean?.warn_messages_seconds ?? 0}
                    onChange={(v) => setAc({ warn_messages_seconds: v })} />
                </Grid>
                <Grid item xs={12} sm={6}>
                  <DurationPicker label="Mute, kick and ban notices" zeroLabel="Never" fullWidth max={86400}
                    value={cfg.auto_clean?.action_messages_seconds ?? 0}
                    onChange={(v) => setAc({ action_messages_seconds: v })} />
                </Grid>
              </Grid>
            </GuildizerCollapsibleCard>
          </Grid>

          <Grid item xs={12}>
            <GuildizerCollapsibleCard id="gz.moderation.mod_action_log" status={!!cfg.mod_log?.enabled} title="Mod-action log">
              <Typography variant="caption" color="text.secondary" display="block" mb={1}>
                Mirror every moderation action — automod removals plus /warn, /mute, /kick, /ban,
                /tempban, /unban and /purge — into a private channel as an embed.
              </Typography>
              <FormControlLabel
                control={<Switch checked={!!cfg.mod_log?.enabled} onChange={(e) => setMl({ enabled: e.target.checked })} />}
                label="Enable the mod-action log channel"
              />
              {cfg.mod_log?.enabled && channelSelect('Log channel', cfg.mod_log?.channel_id,
                (v) => setMl({ channel_id: v }), '— pick a channel —')}
              {offerPrivate(cfg.mod_log?.enabled && cfg.mod_log?.channel_id) && (
                <PrivateLogChannel guildId={guildId} section="mod_log" onCreated={privateChannelCreated('mod_log')} />
              )}
              {staffNote('mod_log')}
              {cfg.mod_log?.enabled && <LogChannelCheck guildId={guildId} channelId={cfg.mod_log?.channel_id} onRecheck={refreshAccess} />}
              <StaffReport guildId={guildId} logChannelSet={!!(cfg.mod_log?.enabled && cfg.mod_log?.channel_id)} />
            </GuildizerCollapsibleCard>
          </Grid>

          <Grid item xs={12}>
            <GuildizerCollapsibleCard id="gz.moderation.message_log" status={!!cfg.message_log?.enabled} title="Message log"
              help="Posts members' deleted and edited messages to a staff channel. Text is read from the bot's memory, so messages posted before its last restart, or long ago, show without it. We don't store the text.">
              <FormControlLabel
                control={<Switch checked={!!cfg.message_log?.enabled} onChange={(e) => setMsl({ enabled: e.target.checked })} />}
                label="Log deleted and edited messages"
              />
              {offerPrivate(cfg.message_log?.enabled && cfg.message_log?.channel_id) && (
                <PrivateLogChannel guildId={guildId} section="message_log" onCreated={privateChannelCreated('message_log')} />
              )}
              {staffNote('message_log')}
              {cfg.message_log?.enabled && (
                <>
                  {channelSelect('Post to', cfg.message_log?.channel_id, (v) => setMsl({ channel_id: v }), 'Pick a channel')}
                  <Stack direction={{ xs: 'column', sm: 'row' }} spacing={{ xs: 0, sm: 2 }} mt={1} useFlexGap>
                    <FormControlLabel label="Deleted messages"
                      control={<Switch checked={cfg.message_log?.log_deletes !== false} onChange={(e) => setMsl({ log_deletes: e.target.checked })} />} />
                    <FormControlLabel label="Edited messages"
                      control={<Switch checked={cfg.message_log?.log_edits !== false} onChange={(e) => setMsl({ log_edits: e.target.checked })} />} />
                  </Stack>
                  <Autocomplete multiple size="small" disableCloseOnSelect options={textChannels} sx={{ my: 2 }}
                    getOptionLabel={(c) => `# ${c.name}`} isOptionEqualToValue={(a, b) => a.id === b.id}
                    value={textChannels.filter((c) => (cfg.message_log?.ignore_channel_ids || []).includes(String(c.id)))}
                    onChange={(_, v) => setMsl({ ignore_channel_ids: v.map((c) => String(c.id)) })}
                    renderInput={(p) => <TextField {...p} label="Channels to leave out" helperText="Leave out private channels that people in the log channel shouldn't read." />} />
                  <LogChannelCheck guildId={guildId} channelId={cfg.message_log?.channel_id} onRecheck={refreshAccess} />
                </>
              )}
            </GuildizerCollapsibleCard>
          </Grid>

          <Grid item xs={12}>
            <GuildizerCollapsibleCard id="gz.moderation.critical_alerts" status={!!cfg.admin_alerts?.enabled} title="Critical alerts">
              <Typography variant="caption" color="text.secondary" display="block" mb={1}>
                One channel for the high-signal safety events, so you don't have to watch the full
                mod-log. Pick which events should ping here.
              </Typography>
              <FormControlLabel
                control={<Switch checked={!!cfg.admin_alerts?.enabled} onChange={(e) => setAa({ enabled: e.target.checked })} />}
                label="Enable a consolidated critical-alerts channel"
              />
              {!cfg.admin_alerts?.enabled && offerPrivate(null) && (
                <PrivateLogChannel guildId={guildId} section="admin_alerts" onCreated={privateChannelCreated('admin_alerts')} />
              )}
              {cfg.admin_alerts?.enabled && (
                <>
                  {channelSelect('Alert channel', cfg.admin_alerts?.channel_id,
                    (v) => setAa({ channel_id: v }), '— pick a channel —')}
                  {offerPrivate(cfg.admin_alerts?.channel_id) && (
                    <PrivateLogChannel guildId={guildId} section="admin_alerts" onCreated={privateChannelCreated('admin_alerts')} />
                  )}
                  {staffNote('admin_alerts')}
                  <LogChannelCheck guildId={guildId} channelId={cfg.admin_alerts?.channel_id} onRecheck={refreshAccess} />
                  <Box sx={{ mt: 1, display: 'flex', flexDirection: 'column' }}>
                    {[
                      ['on_ban', 'Bans (automod + manual)'],
                      ['on_raid', 'Raid mode activated'],
                      ['on_nuke', 'Anti-nuke triggered'],
                      ['on_report', 'New member reports'],
                      ['on_appeal', 'New ban appeals'],
                    ].map(([key, label]) => (
                      <FormControlLabel key={key}
                        control={<Switch checked={!!cfg.admin_alerts?.[key]} onChange={(e) => setAa({ [key]: e.target.checked })} />}
                        label={label} />
                    ))}
                  </Box>
                </>
              )}
            </GuildizerCollapsibleCard>
          </Grid>

        </Grid>
      )}

      {/* ════════════════════════════ REPORTS ════════════════════════════ */}
      {section === 'reports' && (
        <Grid container spacing={1.5}>
          <Grid item xs={12}>
            <GuildizerCollapsibleCard id="gz.moderation.reports_settings" status={cfg.reports?.enabled !== false} title="Reports settings">
              <Typography variant="caption" color="text.secondary" display="block" mb={1}>
                Members use /report to flag messages or members. Reports land here and (optionally) in a channel.
              </Typography>
              <FormControlLabel
                control={<Switch checked={cfg.reports?.enabled !== false}
                  onChange={(e) => setRp({ enabled: e.target.checked })} />}
                label="Enable the /report command and Report Message action"
              />
              {cfg.reports?.enabled !== false &&
                channelSelect('Alert channel for new reports', cfg.reports?.alert_channel_id,
                  (v) => setRp({ alert_channel_id: v }), '— dashboard only —')}
            </GuildizerCollapsibleCard>
          </Grid>

          <Grid item xs={12}>
            <GuildizerCollapsibleCard id="gz.moderation.ban_appeals" status={!!cfg.appeals?.enabled} title="Ban appeals">
              <BanAppeals api={appealsApi} place="server" value={cfg.appeals || {}} onChange={setAp} saved={appealsSaved} questionMax={45}
                dmHelp="The bot sends the appeal button just before a ban it makes: AutoMod, /ban and dashboard bans. Bans from Discord’s own menu need the link."
                linkHelp="Share it where banned people can still see it, such as your website or X profile." />
            </GuildizerCollapsibleCard>
          </Grid>

          <Grid item xs={12}>
            <GuildizerCollapsibleCard id="gz.moderation.open_reports" title={`Open reports (${reports.length})`}>
              {reports.length === 0 && <Typography variant="body2" color="text.secondary">No open reports. 🎉</Typography>}
              <List dense>
                {reports.map((r) => (
                  <ListItem key={r.id} disableGutters
                    secondaryAction={(
                      <Stack direction="row" spacing={1}>
                        <Button size="small" onClick={() => reviewReport(r.id, 'actioned')}>Actioned</Button>
                        <Button size="small" color="inherit" onClick={() => reviewReport(r.id, 'dismissed')}>Dismiss</Button>
                      </Stack>
                    )}>
                    <ListItemText
                      primary={`${r.target_name || r.target_id || 'unknown'} — ${r.reason || 'no reason'}`}
                      secondary={`by ${r.reporter_name} · ${new Date(r.created_at).toLocaleString()}${r.message_excerpt ? ` · "${r.message_excerpt.slice(0, 80)}"` : ''}`}
                      primaryTypographyProps={{ variant: 'body2', noWrap: true }} />
                  </ListItem>
                ))}
              </List>
            </GuildizerCollapsibleCard>
          </Grid>
        </Grid>
      )}

      {/* ════════════════════ VERIFICATION (Members tab) ════════════════════ */}
      {section === 'verification' && (
        <Grid container spacing={1.5}>
          <Grid item xs={12}>
            <GuildizerCollapsibleCard id="gz.members.join_verification_captcha" status={!!cfg.verification?.enabled} title="Join verification (captcha)">
              <FormControlLabel control={<Switch checked={!!cfg.verification?.enabled} onChange={(e) => setV({ enabled: e.target.checked })} />} label="Require new members to verify before they can see the server" />
              <Typography variant="caption" color="text.secondary" display="block" mb={1}>
                On first use the bot creates an Unverified role and a #verify channel, and hides
                other channels from unverified members. Needs Manage Roles + Manage Channels.
              </Typography>
              <TextField select size="small" margin="dense" fullWidth label="Challenge type"
                value={cfg.verification?.method || 'button'} onChange={(e) => setV({ method: e.target.value })}>
                <MenuItem value="button">Button click</MenuItem>
                <MenuItem value="math">Math question</MenuItem>
                <MenuItem value="word">Type a word</MenuItem>
              </TextField>
              <TextField select size="small" margin="dense" fullWidth label="When to verify"
                value={cfg.verification?.verify_on || 'join'} onChange={(e) => setV({ verify_on: e.target.value })}
                helperText="On join gates everyone immediately. On first message lets people lurk, and only challenges them when they first speak.">
                <MenuItem value="join">On join</MenuItem>
                <MenuItem value="first_message">On first message</MenuItem>
              </TextField>
              <TextField type="number" size="small" margin="dense" fullWidth label="Timeout (seconds)"
                value={cfg.verification?.timeout_seconds ?? 300} inputProps={{ min: 60, max: 3600 }}
                onChange={(e) => setV({ timeout_seconds: Number(e.target.value) })} />
              <TextField type="number" size="small" margin="dense" fullWidth label="Max attempts"
                value={cfg.verification?.max_attempts ?? 3} inputProps={{ min: 1, max: 10 }}
                onChange={(e) => setV({ max_attempts: Number(e.target.value) })} />
              <TextField select size="small" margin="dense" fullWidth label="On timeout"
                value={cfg.verification?.on_timeout || 'kick'} onChange={(e) => setV({ on_timeout: e.target.value })}>
                <MenuItem value="kick">Kick the member</MenuItem>
                <MenuItem value="keep">Keep them unverified</MenuItem>
              </TextField>
              <FormControlLabel sx={{ mt: 0.5 }}
                control={<Switch checked={cfg.verification?.auto_delete_on_timeout !== false}
                  onChange={(e) => setV({ auto_delete_on_timeout: e.target.checked })} />}
                label="Auto-delete the challenge message on timeout" />
            </GuildizerCollapsibleCard>
          </Grid>

          <Grid item xs={12}>
            <GuildizerCollapsibleCard id="gz.members.join_gate" title="Join gate">
              {num('Minimum account age (days, 0 = off)', 'jg_min_account_age_days', 0, 365)}
              <Typography variant="caption" color="text.disabled">Newer accounts are kicked on join. Useful during raids.</Typography>
            </GuildizerCollapsibleCard>
          </Grid>
        </Grid>
      )}

      {/* ════════════════ ESCALATION (AI & Integrations tab) ════════════════ */}
      {section === 'escalation' && (
        <Grid container spacing={1.5}>
          <Grid item xs={12}>
            <GuildizerCollapsibleCard id="gz.moderation.escalation_alerts" title="Escalation alerts">
              <Typography variant="caption" color="text.secondary" display="block" mb={1}>
                Escalation pings your staff when the bot can't handle something on its own — a
                low-confidence /ask answer, an unclear image, a failed automation, or an unknown
                command. Pick where the alerts go, then choose which situations escalate.
              </Typography>
              <TextField select size="small" margin="dense" fullWidth label="Alert channel"
                value={cfg.escalation?.alert_channel_id || ''} onChange={(e) => setEsc({ alert_channel_id: e.target.value || null })}>
                <MenuItem value="">- none -</MenuItem>
                {textChannels.map((c) => <MenuItem key={c.id} value={c.id}># {c.name}</MenuItem>)}
              </TextField>

              <Typography variant="subtitle2" fontWeight={600} mt={2}>Escalate when the bot can't handle it</Typography>
              {ESCALATION_TYPES.map(({ key, label }) => (
                <FormControlLabel key={key} sx={{ display: 'flex' }} control={(
                  <Checkbox size="small" checked={(cfg.escalation?.types || []).includes(key)}
                    onChange={(e) => setEsc({
                      types: e.target.checked
                        ? [...(cfg.escalation?.types || []), key]
                        : (cfg.escalation?.types || []).filter((t) => t !== key),
                    })} />
                )} label={<Typography variant="body2">{label}</Typography>} />
              ))}

              <Typography variant="subtitle2" fontWeight={600} mt={2}>Learn from staff answers</Typography>
              <FormControlLabel control={<Switch checked={!!cfg.escalation?.learn_from_replies} onChange={(e) => setEsc({ learn_from_replies: e.target.checked })} />}
                label="When staff reply to an alert here, save the question and answer to the knowledge base" />
              <Typography variant="caption" color="text.secondary" display="block" mb={0.5}>
                Only replies made in the alert channel above by someone with Manage Messages count. Duplicates and
                very short or link-only answers are skipped, and your plan&apos;s document limit still applies.
              </Typography>

              <Typography variant="subtitle2" fontWeight={600} mt={2}>Optional — frustration detection</Typography>
              <Typography variant="caption" color="text.secondary" display="block" mb={0.5}>
                Separately, ping staff when a member's message contains certain words (e.g. they
                sound upset). Leave off if you only want the bot-can't-handle-it alerts above.
              </Typography>
              <FormControlLabel control={<Switch checked={!!cfg.escalation?.enabled} onChange={(e) => setEsc({ enabled: e.target.checked })} />} label="Alert admins when members sound frustrated" />
              {cfg.escalation?.enabled && (
                <TextField size="small" margin="dense" fullWidth label="Trigger keywords"
                  placeholder="refund, scam, not working"
                  value={(cfg.escalation?.keywords || []).join(', ')}
                  onChange={(e) => setEsc({ keywords: e.target.value.split(',').map((k) => k.trim()).filter(Boolean) })}
                  helperText="Comma-separated. One alert per member per 10 minutes." />
              )}
            </GuildizerCollapsibleCard>
          </Grid>
        </Grid>
      )}

      {/* Inline save bar — only when used standalone (no shell sticky Save). */}
      {!sb && (
        <Box sx={{ display: 'flex', justifyContent: 'flex-end', gap: 2, alignItems: 'center', mt: 2 }}>
          {error && <Alert severity="error" sx={{ py: 0 }}>{error}</Alert>}
          <Button variant="contained" onClick={save} disabled={saving || !dirty}>
            {saving ? 'Saving…' : dirty ? 'Save changes' : 'Saved'}
          </Button>
        </Box>
      )}
      {sb && error && <Alert severity="error" sx={{ mt: 2 }}>{error}</Alert>}

      <Snackbar open={saved} autoHideDuration={2500} onClose={() => setSaved(false)} message="Saved"
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }} />
    </Box>
  );
}
