import React, { useEffect, useState, useMemo, useCallback, useRef } from 'react';
import { useParams, useNavigate, useSearchParams } from 'react-router-dom';
import {
  Box, Typography, Tabs, Tab, Grid, Avatar, Stack,
  List, ListItem, ListItemText, Chip, CircularProgress, Alert, Button,
  IconButton, Tooltip,
} from '@mui/material';
import {
  ArrowBack, Save, Schedule, Shield, People, Forum as ForumIcon,
  SmartToy, Bolt, Assessment, Settings as SettingsIcon, Refresh,
} from '@mui/icons-material';
import guildizerApi, { linkAfterConnect } from '../../services/guildizerApi';
import { isDiscordActivity } from '../../utils/discordActivity';
import { GuildizerUiPrefsProvider } from '../../context/GuildizerUiPrefsContext';
import GuildizerCollapsibleCard from '../../components/guildizer/GuildizerCollapsibleCard';
import { useGuildPulse, BotStatusDot } from '../../components/guildizer/GuildizerPulse';
import { SaveBarContext } from './tabs/saveBar';
import SettingsTab from './tabs/SettingsTab';
import RoleHub from './tabs/RoleHub';
import CommandsTab from './tabs/CommandsTab';
import ProtectionTab from './tabs/ProtectionTab';
import BotAccessBanner from './BotAccessBanner';
import useKeyboardOpen from '../../hooks/useKeyboardOpen';
import SetupChecklist from './SetupChecklist';
import AddGuildizerButton from './AddGuildizerButton';
import LevelingTab from './tabs/LevelingTab';
import GuildizerCampaignsEntry from './campaigns/GuildizerCampaignsEntry';
import BillingTab from './tabs/BillingTab';
import MembersTab from './tabs/MembersTab';
import AnalyticsTab from './tabs/AnalyticsTab';
import TeamTab from './tabs/TeamTab';
import SettingsTransfer from '../../components/SettingsTransfer';
import {
  SchedulerSubtab, AutoReplySubtab, PollsSubtab, ForwardingSubtab,
  WorkflowsSubtab, WebhooksSubtab, ThreadsSubtab, SocialAlertsSubtab,
} from './tabs/AutomationSubtabs';
import {
  InviteLinksSubtab, GiveawaysSubtab, SuggestionsSubtab, BirthdaysSubtab, RewardsSubtab, TicketsSubtab, StarboardSubtab, BoostsSubtab,
  EventsSubtab,
} from './tabs/EngagementSubtabs';
import { KnowledgeBaseSubtab, QuizzesSubtab } from './tabs/AiSubtabs';
import LiveCounters, { LIVE_COUNTERS_HELP } from '../../components/guildizer/LiveCounters';
import SelfRolesSubtab from './tabs/SelfRolesSubtab';
import {
  LeaderboardSubtab, AuditLogSubtab, WarningsSubtab, DigestSubtab, AIActivitySubtab,
} from './tabs/AnalyticsSubtabs';
import { DiscordBotIdentity } from '../../components/botIdentity';

const IN_ACTIVITY = isDiscordActivity();

// Discord channel type enum → label (common ones).
const CHANNEL_TYPES = { 0: 'Text', 2: 'Voice', 4: 'Category', 5: 'Announcement', 13: 'Stage', 15: 'Forum' };

// Telegizer-parity IA: 6 grouped management tabs (Moderation … Analytics) in the
// exact order + subtab structure of the Telegram group dashboard, followed by a
// trailing "Settings" pill that gathers the Guildizer-only server-admin extras
// (Overview / Commands / Team / Billing) as sub-tabs. Settings sits last because
// it is configure-once setup, not day-to-day operation; the 6 shared category
// pills lead and match the Telegizer category pills 1:1.
const AREAS = [
  { label: 'Moderation', icon: Shield, subs: ['AutoMod', 'Behavior', 'Reports'] },
  { label: 'Members', icon: People, subs: ['Verification', 'Welcome', 'XP & Roles', 'Self-roles', 'Roles'] },
  // Raids are a campaign type and live in Campaigns (as on Telegizer), not in their own subtab.
  { label: 'Engagement', icon: ForumIcon, subs: ['Invite Links', 'Campaigns', 'Giveaways', 'Suggestions', 'Birthdays', 'Rewards', 'Tickets', 'Starboard', 'Boosts', 'Events', 'Counters'] },
  { label: 'AI & Integrations', icon: SmartToy, subs: ['Knowledge Base', 'Quizzes', 'Escalation'] },
  // Telegizer Automation order is Scheduler · Auto Reply · Polls · Forwarding · Workflows · Webhooks · Social Alerts;
  // the Discord-only "Threads" subtab trails so the shared subtabs keep Telegizer's order/positions.
  { label: 'Automation', icon: Bolt, subs: ['Scheduler', 'Auto Reply', 'Polls', 'Forwarding', 'Workflows', 'Webhooks', 'Social Alerts', 'Threads'] },
  // Telegizer Analytics lands on "Members" first; the Guildizer-only "Overview" trails so the
  // default landing subtab and the shared subtab order both match Telegizer 1:1.
  { label: 'Analytics', icon: Assessment, subs: ['Members', 'Leaderboard', 'Audit Log', 'Warnings', 'Digest', 'AI Activity', 'Overview'] },
  // "Import & Export" moves bot configuration between servers. Named to avoid any
  // confusion with Settings › Overview's "Server backups", which snapshots Discord
  // roles/channels instead.
  { label: 'Settings', icon: SettingsIcon, subs: ['Overview', 'Commands', 'Team', 'Billing', 'Import & Export'] },
];

// Old flat-tab deep links → new area/subtab so saved URLs keep working. The
// former top-level Overview / Commands / Team / Billing tabs now live as sub-tabs
// under Settings; older flat tabs map onto their category/subtab homes.
const LEGACY_TABS = {
  Overview: ['Settings', 'Overview'],
  Commands: ['Settings', 'Commands'],
  Team: ['Settings', 'Team'],
  Billing: ['Settings', 'Billing'],
  Content: ['Automation', 'Scheduler'],
  Protection: ['Moderation', 'AutoMod'],
  Leveling: ['Members', 'XP & Roles'],
  Campaigns: ['Engagement', 'Campaigns'],
  Knowledge: ['AI & Integrations', 'Knowledge Base'],
  Quizzes: ['AI & Integrations', 'Quizzes'],
};

export default function GuildizerServerDetail() {
  return (
    <GuildizerUiPrefsProvider>
      <GuildizerServerDetailInner />
    </GuildizerUiPrefsProvider>
  );
}

function GuildizerServerDetailInner() {
  const { guildId } = useParams();
  const navigate = useNavigate();
  // Deep-linkable: /guildizer/servers/<id>?tab=Moderation&sub=Behavior
  const [searchParams, setSearchParams] = useSearchParams();

  let tabName = searchParams.get('tab') || 'Moderation';
  let subName = searchParams.get('sub') || '';
  if (LEGACY_TABS[tabName]) [tabName, subName] = LEGACY_TABS[tabName];
  if (tabName === 'Engagement' && subName === 'Raids') subName = 'Campaigns';

  const areaIdx = Math.max(0, AREAS.findIndex((a) => a.label === tabName));
  const area = AREAS[areaIdx];
  const subs = area.subs || null;
  const subIdx = subs ? Math.max(0, subs.indexOf(subName)) : 0;
  const sub = subs ? subs[subIdx] : null;

  // Moderation (the first pill) is the default landing area, so its bare pill
  // keeps a clean URL; every area carries subs, so a pill click jumps to that
  // area's first sub-tab.
  const setTab = (label) => {
    if (label === AREAS[0].label) { setSearchParams({}, { replace: true }); return; }
    const a = AREAS.find((x) => x.label === label);
    setSearchParams(a?.subs ? { tab: label, sub: a.subs[0] } : { tab: label }, { replace: true });
  };
  const setSub = (v) => setSearchParams({ tab: area.label, sub: subs[v] }, { replace: true });

  const [state, setState] = useState({ loading: true, guild: null, error: null });

  // ── Single sticky Save bar wiring (Telegizer parity) ────────────────────────
  const saveRef = useRef(null);
  const [bar, setBar] = useState({ present: false, dirty: false, saving: false });
  const saveBar = useMemo(() => ({
    register: (fn) => { saveRef.current = fn; setBar((b) => ({ ...b, present: true })); },
    unregister: () => { saveRef.current = null; setBar({ present: false, dirty: false, saving: false }); },
    report: ({ dirty, saving }) => setBar((b) => ({ ...b, present: true, dirty, saving })),
  }), []);
  const triggerSave = useCallback(() => { if (saveRef.current) saveRef.current(); }, []);

  // The active tab drives the bar: each editable tab register()s on mount and
  // unregister()s on unmount, so switching tabs flips the button automatically.
  // (No eager reset here — a parent effect would run AFTER the new child's
  // register() and wrongly wipe it.)
  const key = sub ? `${area.label}/${sub}` : area.label;

  // Just added from "Add Guildizer" (?added=1). The bot joins a few seconds after
  // Discord sends the user back, so watch for it instead of showing a half-ready page.
  const [joining, setJoining] = useState(searchParams.get('added') === '1' ? 'waiting' : null);
  useEffect(() => {
    const connected = searchParams.get('connected') === '1';
    if (!connected && searchParams.get('added') !== '1') return;
    linkAfterConnect(searchParams);
    const next = new URLSearchParams(searchParams);
    next.delete('connected');
    next.delete('added');
    setSearchParams(next, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    if (joining !== 'waiting' || !state.guild) return undefined;
    if (state.guild.bot_present) { setJoining('joined'); return undefined; }
    let tries = 0;
    const t = setInterval(async () => {
      tries += 1;
      try {
        const { data } = await guildizerApi.get(`/api/guilds/${guildId}`);
        if (data?.bot_present) {
          clearInterval(t);
          setState({ loading: false, guild: data, error: null });
          setJoining('joined');
          return;
        }
      } catch { /* keep waiting */ }
      if (tries >= 20) { clearInterval(t); setJoining('slow'); }   // ~40 s
    }, 2000);
    return () => clearInterval(t);
  }, [joining, state.guild, guildId]);

  useEffect(() => {
    let alive = true;
    guildizerApi.get(`/api/guilds/${guildId}`)
      .then(({ data }) => { if (alive) setState({ loading: false, guild: data, error: null }); })
      .catch((e) => {
        if (!alive) return;
        const msg = e?.response?.status === 403
          ? (IN_ACTIVITY
            ? 'You need the Manage Server permission in this server to manage Guildizer. Ask a server admin to give you access from Settings › Team.'
            : "You can't manage this server.")
          : e?.response?.status === 401 ? 'Connect your Discord account first.'
          : 'Failed to load this server.';
        setState({ loading: false, guild: null, error: msg });
      });
    return () => { alive = false; };
  }, [guildId]);

  const guild = state.guild;
  const pulse = useGuildPulse(guildId, !!guild?.bot_present);
  const keyboardOpen = useKeyboardOpen();
  // Role order / missing permissions are flagged where they are fixed (Members › Roles and
  // XP & Roles), not in the header.
  const channels = guild?.channels || [];
  const roles = guild?.roles || [];

  const [resyncing, setResyncing] = useState(false);
  const [copied, setCopied] = useState(false);
  const applySync = useCallback((data) => {
    if (!data) return;
    setState((s) => (s.guild ? {
      ...s,
      guild: {
        ...s.guild,
        ...(data.channels ? { channels: data.channels } : {}),
        ...(data.roles ? { roles: data.roles } : {}),
        ...(data.member_count !== undefined ? { member_count: data.member_count } : {}),
        ...(data.sync ? { sync: data.sync } : {}),
      },
    } : s));
  }, []);
  // A channel the dashboard just created (private log channel) shows in every picker
  // straight away, without waiting for a resync.
  const addChannel = useCallback((ch) => {
    if (!ch?.id) return;
    setState((s) => (s.guild ? {
      ...s,
      guild: { ...s.guild, channels: [...(s.guild.channels || []).filter((c) => c.id !== ch.id), ch] },
    } : s));
  }, []);
  const resync = useCallback(async () => {
    setResyncing(true);
    try {
      const { data } = await guildizerApi.post(`/api/guilds/${guildId}/resync`);
      applySync(data);
    } catch (e) {
      // 502 still carries the failure code + whatever could be saved.
      applySync(e?.response?.data);
    }
    setResyncing(false);
  }, [guildId, applySync]);

  // One automatic repair attempt when a served server has nothing synced or the last
  // sync did not finish cleanly, so first-time setup does not need a manual click.
  const autoTried = useRef(false);
  useEffect(() => {
    if (!guild || autoTried.current || !guild.bot_present) return;
    const st = guild.sync?.status;
    if (channels.length === 0 || st === 'partial' || st === 'failed') {
      autoTried.current = true;
      resync();
    }
  }, [guild, channels.length, resync]);

  const sync = guild?.sync;
  const syncProblem = !!guild && guild.bot_present && !resyncing
    && (sync?.status === 'partial' || sync?.status === 'failed' || channels.length === 0);
  const copyReport = () => {
    const text = [
      'Guildizer sync report',
      `Code: ${sync?.code || 'none (nothing synced yet)'}`,
      `Status: ${sync?.status || 'unknown'}`,
      `Server ID: ${guildId}`,
      `Last sync: ${sync?.at || 'never'}`,
      `Detail: ${sync?.detail || '-'}`,
      `Reported: ${new Date().toISOString()}`,
    ].join('\n');
    try { navigator.clipboard.writeText(text); setCopied(true); setTimeout(() => setCopied(false), 2500); } catch { /* ignore */ }
  };

  return (
    <DiscordBotIdentity bot={state.guild?.bot}>
    <Box sx={{ maxWidth: 1000, mx: 'auto', px: { xs: 2, md: 3 }, py: 0 }}>
      {state.loading && <Box sx={{ display: 'grid', placeItems: 'center', minHeight: 240 }}><CircularProgress /></Box>}
      {state.error && <Alert severity="warning" sx={{ mt: 3 }}>{state.error}</Alert>}
      {joining === 'waiting' && (
        <Alert severity="info" icon={<CircularProgress size={18} />} sx={{ mt: 2 }}>
          Guildizer is joining {state.guild?.name || 'your server'}. This takes a few seconds.
        </Alert>
      )}
      {joining === 'joined' && (
        <Alert severity="success" sx={{ mt: 2 }} onClose={() => setJoining(null)}>
          Guildizer joined {state.guild?.name || 'your server'}. A good first step: Moderation › AutoMod.
        </Alert>
      )}
      {joining === 'slow' && (
        <Alert severity="warning" sx={{ mt: 2 }} onClose={() => setJoining(null)}
          action={<Button color="inherit" size="small" onClick={() => setJoining('waiting')}>Check again</Button>}>
          Guildizer hasn't shown up in {state.guild?.name || 'this server'} yet. If you closed Discord's screen early, use Add to server again.
        </Alert>
      )}

      {/* Bot not in this server (removed, or an old link): offer Add with the server preselected. */}
      {guild && !guild.bot_present && !joining && guild.invite_url && !IN_ACTIVITY && (
        <Alert severity={guild.bot_removed_at ? 'error' : 'info'} sx={{ mt: 2 }}
          action={(
            <AddGuildizerButton size="small" color="inherit" href={guild.invite_url} fullAccess={guild.full_access_invite !== false}>
              {guild.bot_removed_at ? 'Re-add Guildizer' : 'Add Guildizer'}
            </AddGuildizerButton>
          )}>
          {guild.bot_removed_at
            ? `Guildizer was removed from ${guild.name}. Re-add it to switch everything back on. Your settings are kept.`
            : `Guildizer isn't in ${guild.name} yet. Add it to start using these settings.`}
        </Alert>
      )}

      {syncProblem && (
        <Alert
          severity={sync?.status === 'failed' || channels.length === 0 ? 'warning' : 'info'}
          sx={{ mt: 2 }}
          action={(
            <Box sx={{ display: 'flex', gap: 0.5 }}>
              <Button color="inherit" size="small" onClick={resync}>Retry</Button>
              <Button color="inherit" size="small" onClick={copyReport}>{copied ? 'Copied' : 'Copy report'}</Button>
            </Box>
          )}
        >
          <strong>{sync?.title || 'Nothing synced from Discord yet'}</strong>
          {sync?.code ? ` (${sync.code})` : ''}
          {' — '}
          {sync?.message || 'Channels and roles have not been loaded for this server yet.'}
          {sync?.fix ? ` ${sync.fix}` : ' Press Retry; this usually takes a few seconds.'}
        </Alert>
      )}

      {guild?.bot_present && (
        <SetupChecklist guildId={guildId} onOpen={(tab, sub) => setSearchParams({ tab, sub }, { replace: true })} />
      )}

      {guild && (
        <SaveBarContext.Provider value={saveBar}>
          {/* ── Sticky settings header: breadcrumb · title · UTC chip · Save ── */}
          <Box
            sx={{
              // Phone keyboard up: the header stops sticking so the field typed in stays in view.
              position: keyboardOpen ? 'static' : 'sticky', top: 0, zIndex: 5,
              bgcolor: 'background.default',
              mx: { xs: -2, md: -3 }, px: { xs: 2, md: 3 }, pt: 2,
              borderBottom: '1px solid', borderColor: 'divider',
            }}
          >
            {/* Breadcrumb + identity + actions */}
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 1.25 }}>
              <IconButton aria-label="Back" edge="start" size="small" onClick={() => navigate('/guildizer')} sx={{ display: { md: 'none' } }}>
                <ArrowBack fontSize="small" />
              </IconButton>
              <Box sx={{ display: { xs: 'none', md: 'flex' }, alignItems: 'center', gap: 0.5, mr: 0.5 }}>
                {!IN_ACTIVITY && (
                  <>
                    <Button size="small" variant="text" onClick={() => navigate('/dashboard')}
                      sx={{ fontSize: '0.75rem', px: 1, py: 0.25, minWidth: 0, color: 'text.secondary' }}>
                      Dashboard
                    </Button>
                    <Box component="span" sx={{ color: 'text.disabled', fontSize: '0.75rem' }}>/</Box>
                  </>
                )}
                <Button size="small" variant="text" onClick={() => navigate('/guildizer')}
                  sx={{ fontSize: '0.75rem', px: 1, py: 0.25, minWidth: 0, color: 'text.secondary' }}>
                  My servers
                </Button>
                <Box component="span" sx={{ color: 'text.disabled', fontSize: '0.75rem' }}>/</Box>
              </Box>

              <Avatar src={guild.icon_url || undefined} variant="rounded" sx={{ width: 32, height: 32, fontWeight: 600, fontSize: 14 }}>
                {(guild.name || '?').slice(0, 2).toUpperCase()}
              </Avatar>
              <Typography variant="h6" fontWeight={600} noWrap sx={{ minWidth: 0, fontSize: { xs: '1.05rem', sm: '1.25rem' } }}>{guild.name}</Typography>
              <Box sx={{ flexGrow: 1, display: 'flex', alignItems: 'center', minWidth: 0 }}>
                {pulse?.bot_online != null && (
                  <Typography component="span" variant="caption" color="text.secondary" noWrap sx={{ ml: 1 }}>
                    <BotStatusDot online={pulse.bot_online} compact />
                  </Typography>
                )}
              </Box>

              <Tooltip describeChild title="Refresh channels & roles from Discord (picks up ones you just created).">
                <span>
                  <IconButton aria-label="Refresh channels and roles" size="small" onClick={resync} disabled={resyncing} sx={{ mr: 0.25 }}>
                    {resyncing ? <CircularProgress size={16} /> : <Refresh fontSize="small" />}
                  </IconButton>
                </span>
              </Tooltip>

              <Tooltip title="Discord schedules and timestamps everywhere in UTC.">
                <Chip icon={<Schedule sx={{ fontSize: 14 }} />} label="UTC" size="small" variant="outlined"
                  sx={{ mr: 0.5, fontSize: 11, cursor: 'default', display: { xs: 'none', sm: 'inline-flex' } }} />
              </Tooltip>

              {bar.present && (
                <Button
                  variant="contained"
                  size="small"
                  startIcon={bar.saving ? <CircularProgress size={16} color="inherit" /> : <Save />}
                  onClick={triggerSave}
                  disabled={bar.saving || !bar.dirty || guild.your_role === 'viewer'}
                >
                  {guild.your_role === 'viewer' ? 'View only' : bar.saving ? 'Saving…' : bar.dirty ? 'Save' : 'Saved'}
                </Button>
              )}
            </Box>

            {guild.your_role === 'viewer' && (
              <Alert severity="info" sx={{ mb: 1 }}>You have view-only access to this server. You can look around, but changes are not saved.</Alert>
            )}


            {/* Category pill nav (hand-rolled pills, Telegizer parity) */}
            <Box sx={{ position: 'relative' }}>
              <Box sx={{
                position: 'absolute', right: 0, top: 0, bottom: 0, width: 32, zIndex: 1, pointerEvents: 'none',
                background: 'linear-gradient(to right, transparent, rgba(19,20,22,0.95))',
                display: { xs: 'block', md: 'none' },
              }} />
              <Box data-hscroll sx={{
                display: 'flex', gap: 0.75, py: 1, overflowX: 'auto',
                '::-webkit-scrollbar': { display: 'none' }, scrollBehavior: 'smooth', WebkitOverflowScrolling: 'touch',
              }}>
                {AREAS.map(({ label, icon: Icon }) => {
                  const active = label === area.label;
                  return (
                    <Box
                      key={label}
                      onClick={() => setTab(label)}
                      sx={{
                        display: 'flex', alignItems: 'center', gap: 0.75,
                        px: 1.5, py: 0.6, borderRadius: 2, cursor: 'pointer',
                        whiteSpace: 'nowrap', userSelect: 'none',
                        bgcolor: active ? 'primary.main' : 'rgba(255,255,255,0.05)',
                        color: active ? 'white' : 'text.secondary',
                        border: '1px solid',
                        borderColor: active ? 'primary.main' : 'rgba(255,255,255,0.12)',
                        transition: 'all 0.15s ease',
                        '&:hover': { bgcolor: active ? 'primary.dark' : 'rgba(255,255,255,0.09)' },
                      }}
                    >
                      <Icon sx={{ fontSize: 15 }} />
                      <Typography variant="body2" fontWeight={active ? 600 : 500} fontSize="0.78rem">{label}</Typography>
                    </Box>
                  );
                })}
              </Box>
            </Box>

            {/* Sub-tab row */}
            {subs && (
              <Tabs value={subIdx} onChange={(_, v) => setSub(v)} variant="scrollable" scrollButtons="auto" allowScrollButtonsMobile
                sx={{ minHeight: 38, '& .MuiTab-root': { minHeight: 38, fontSize: '0.8rem', py: 0, textTransform: 'none' } }}>
                {subs.map((s) => <Tab key={s} label={s} />)}
              </Tabs>
            )}
          </Box>

          {/* ── Tab content ── */}
          <Box sx={{ pt: 3, pb: 4 }}>
            {/* SETTINGS (server-level) */}
            {key === 'Settings/Overview' && <Overview guild={guild} />}
            {(key === 'Members/Roles' || key === 'Members/XP & Roles') && guild.bot_present && <BotAccessBanner guildId={guildId} show="permissions" />}
            {key === 'Members/Roles' && <RoleHub guildId={guildId} onNavigate={(sb) => setSearchParams({ tab: 'Members', sub: sb })} />}
            {key === 'Settings/Commands' && <CommandsTab guildId={guildId} />}
            {key === 'Settings/Team' && <TeamTab guildId={guildId} />}
            {key === 'Settings/Billing' && <BillingTab guildId={guildId} />}
            {key === 'Settings/Import & Export' && (
              <SettingsTransfer
                scopeLabel="server"
                fileStem={`guildizer-${(guild?.name || 'server').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'server'}`}
                isPaid={!!guild?.is_pro}
                gatesOnFree={false}
                onExport={() => guildizerApi.get(`/api/guilds/${guildId}/settings/export`)}
                onImport={(file, dryRun) =>
                  guildizerApi.post(`/api/guilds/${guildId}/settings/import`, { file, dry_run: dryRun })}
              />
            )}

            {/* MODERATION */}
            {key === 'Moderation/AutoMod' && (
              <ProtectionTab guildId={guildId} channels={channels} roles={roles} section="automod"
                recentModeration={pulse?.recent}
                onSeeAuditLog={() => setSearchParams({ tab: 'Analytics', sub: 'Audit Log' })} />
            )}
            {key === 'Moderation/Behavior' && <ProtectionTab guildId={guildId} channels={channels} section="behavior" onChannelCreated={addChannel} />}
            {key === 'Moderation/Reports' && <ProtectionTab guildId={guildId} channels={channels} section="reports" />}

            {/* MEMBERS */}
            {key === 'Members/Verification' && <ProtectionTab guildId={guildId} channels={channels} section="verification" />}
            {key === 'Members/Welcome' && <SettingsTab guildId={guildId} channels={channels} roles={roles} />}
            {key === 'Members/XP & Roles' && (
              <LevelingTab guildId={guildId} channels={channels} roles={roles}
                onOpenDigest={() => setSearchParams({ tab: 'Analytics', sub: 'Digest' })} />
            )}
            {key === 'Members/Self-roles' && <SelfRolesSubtab guildId={guildId} channels={channels} roles={roles} />}

            {/* ENGAGEMENT */}
            {key === 'Engagement/Invite Links' && <InviteLinksSubtab guildId={guildId} />}
            {key === 'Engagement/Campaigns' && <GuildizerCampaignsEntry guildId={guildId} />}
            {key === 'Engagement/Giveaways' && <GiveawaysSubtab guildId={guildId} channels={channels} roles={roles} />}
            {key === 'Engagement/Suggestions' && <SuggestionsSubtab guildId={guildId} channels={channels} />}
            {key === 'Engagement/Birthdays' && <BirthdaysSubtab guildId={guildId} channels={channels} roles={roles} />}
            {key === 'Engagement/Rewards' && (
              <RewardsSubtab guildId={guildId} channels={channels} roles={roles}
                onOpenGiveaways={() => setSearchParams({ tab: 'Engagement', sub: 'Giveaways' })}
                onOpenXp={() => setSearchParams({ tab: 'Members', sub: 'XP & Roles' })} />
            )}
            {key === 'Engagement/Counters' && (
              <GuildizerCollapsibleCard id="gz.engagement.live_counters" title="Live counters" help={LIVE_COUNTERS_HELP} defaultOpen sx={{ mt: 0 }}>
                <LiveCounters guildId={guildId} roles={roles} />
              </GuildizerCollapsibleCard>
            )}
            {key === 'Engagement/Tickets' && <TicketsSubtab guildId={guildId} channels={channels} roles={roles} />}
            {key === 'Engagement/Starboard' && <StarboardSubtab guildId={guildId} channels={channels} />}
            {key === 'Engagement/Boosts' && <BoostsSubtab guildId={guildId} channels={channels} roles={roles} />}
            {key === 'Engagement/Events' && <EventsSubtab guildId={guildId} channels={channels} />}

            {/* AI & INTEGRATIONS */}
            {key === 'AI & Integrations/Knowledge Base' && <KnowledgeBaseSubtab guildId={guildId} />}
            {key === 'AI & Integrations/Quizzes' && (
              <QuizzesSubtab guildId={guildId} channels={channels}
                onOpenKnowledge={() => setSearchParams({ tab: 'AI & Integrations', sub: 'Knowledge Base' })} />
            )}
            {key === 'AI & Integrations/Escalation' && <ProtectionTab guildId={guildId} channels={channels} section="escalation" />}

            {/* AUTOMATION */}
            {key === 'Automation/Scheduler' && <SchedulerSubtab guildId={guildId} channels={channels} />}
            {key === 'Automation/Auto Reply' && <AutoReplySubtab guildId={guildId} />}
            {key === 'Automation/Polls' && <PollsSubtab guildId={guildId} channels={channels} />}
            {key === 'Automation/Forwarding' && <ForwardingSubtab guildId={guildId} channels={channels} />}
            {key === 'Automation/Social Alerts' && <SocialAlertsSubtab guildId={guildId} channels={channels} roles={roles} />}
            {key === 'Automation/Threads' && <ThreadsSubtab guildId={guildId} channels={channels} />}
            {key === 'Automation/Workflows' && <WorkflowsSubtab guildId={guildId} channels={channels} roles={roles} />}
            {key === 'Automation/Webhooks' && <WebhooksSubtab guildId={guildId} channels={channels} />}

            {/* ANALYTICS */}
            {key === 'Analytics/Overview' && (
              <AnalyticsTab guildId={guildId} server={{
                members: pulse?.member_count ?? guild.member_count ?? 0,
                online: pulse?.online_count ?? null,
                channels: (guild.channels || []).filter((c) => c.type !== 4).length,
                roles: (guild.roles || []).filter((r) => r.name !== '@everyone').length,
              }} />
            )}
            {key === 'Analytics/Members' && <MembersTab guildId={guildId} />}
            {key === 'Analytics/Leaderboard' && <LeaderboardSubtab guildId={guildId} />}
            {key === 'Analytics/Audit Log' && <AuditLogSubtab guildId={guildId} />}
            {key === 'Analytics/Warnings' && <WarningsSubtab guildId={guildId} />}
            {key === 'Analytics/Digest' && <DigestSubtab guildId={guildId} channels={channels} />}
            {key === 'Analytics/AI Activity' && <AIActivitySubtab guildId={guildId} />}
          </Box>
        </SaveBarContext.Provider>
      )}
    </Box>
    </DiscordBotIdentity>
  );
}

// ── Backups: snapshot + non-destructive restore of roles/channels ─────────────
const BACKUP_STATUS_COLOR = {
  pending: 'default', done: 'success', failed: 'error',
  restoring: 'warning', restored: 'info', restore_failed: 'error',
};

function BackupsCard({ guildId }) {
  const [backups, setBackups] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const reload = () => guildizerApi.get(`/api/guilds/${guildId}/backups`)
    .then(({ data }) => setBackups(data.backups))
    .catch(() => { setError('Failed to load backups.'); setBackups([]); });

  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { reload(); }, [guildId]);

  // Snapshots/restores finish within a loop tick — poll while one is in flight.
  const inFlight = (backups || []).some((b) => ['pending', 'restoring'].includes(b.status));
  useEffect(() => {
    if (!inFlight) return undefined;
    const t = setInterval(reload, 5000);
    return () => clearInterval(t);
    /* eslint-disable-next-line */
  }, [inFlight, guildId]);

  async function act(fn, failMsg) {
    setBusy(true); setError(null);
    try { await fn(); await reload(); } catch { setError(failMsg); }
    setBusy(false);
  }
  const create = () => act(
    () => guildizerApi.post(`/api/guilds/${guildId}/backups`, {}),
    'Could not start a backup (one may already be running).',
  );
  const restore = (b) => {
    // eslint-disable-next-line no-alert
    if (!window.confirm('Re-apply this snapshot? Drifted roles/channels are reset and '
      + 'deleted ones recreated. Nothing is deleted.')) return;
    act(() => guildizerApi.post(`/api/guilds/${guildId}/backups/${b.id}/restore`, {}),
      'Could not start the restore.');
  };
  const remove = (b) => act(
    () => guildizerApi.delete(`/api/guilds/${guildId}/backups/${b.id}`),
    'Could not delete the backup.',
  );

  return (
    <GuildizerCollapsibleCard
      id="settings.overview.server_backups"
      title="Server backups"
      help="Snapshots roles, channels and permission overwrites (up to 5 kept). Restore re-applies drifted settings and recreates deleted items; it never deletes anything. Useful after a nuke or a bad config change."
      action={(
        <Button size="small" variant="contained" disabled={busy || inFlight} onClick={create}>
          Back up now
        </Button>
      )}
    >
        {error && <Alert severity="warning" sx={{ mb: 1 }} onClose={() => setError(null)}>{error}</Alert>}
        {(backups || []).length === 0 && backups !== null
          && <Typography variant="body2" color="text.secondary">No backups yet.</Typography>}
        <List dense disablePadding>
          {(backups || []).map((b) => (
            <ListItem key={b.id} disableGutters
              secondaryAction={(
                <Stack direction="row" spacing={1}>
                  {['done', 'restored'].includes(b.status) && (
                    <Button size="small" disabled={busy || inFlight} onClick={() => restore(b)}>Restore</Button>
                  )}
                  <Button size="small" color="inherit" disabled={busy} onClick={() => remove(b)}>Delete</Button>
                </Stack>
              )}>
              <Chip size="small" label={b.status} color={BACKUP_STATUS_COLOR[b.status] || 'default'}
                variant="outlined" sx={{ mr: 1 }} />
              <ListItemText
                primary={b.label || new Date(b.created_at).toLocaleString()}
                secondary={`${b.roles_count} roles · ${b.channels_count} channels${b.error ? ` · ${b.error}` : ''}`}
                primaryTypographyProps={{ variant: 'body2', noWrap: true }} />
            </ListItem>
          ))}
        </List>
    </GuildizerCollapsibleCard>
  );
}

function Overview({ guild }) {
  const channels = (guild.channels || []).filter((c) => c.type !== 4);
  return (
    <Grid container spacing={1.5}>
      <Grid item xs={12}>
        <GuildizerCollapsibleCard id="settings.overview.channels" title="Channels"
          help="Private channel missing? Discord hides channels the bot can't view. Give the bot View Channel there, then press refresh at the top of this page.">
            {channels.length === 0 && <Typography variant="body2" color="text.secondary">No channels synced yet.</Typography>}
            <List dense disablePadding>
              {channels.map((c) => (
                <ListItem key={c.id} disableGutters secondaryAction={<Chip size="small" label={CHANNEL_TYPES[c.type] || 'Channel'} />}>
                  <ListItemText primary={`# ${c.name}`} primaryTypographyProps={{ noWrap: true }} />
                </ListItem>
              ))}
            </List>
        </GuildizerCollapsibleCard>
      </Grid>
      <Grid item xs={12}>
        <BackupsCard guildId={guild.id} />
      </Grid>
    </Grid>
  );
}
