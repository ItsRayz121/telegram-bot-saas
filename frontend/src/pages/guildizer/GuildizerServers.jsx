import React, { useEffect, useState, useMemo } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
  Box, Container, Typography, Button, Card, CardContent, CardActions, Grid, Avatar,
  CircularProgress, Alert, Chip, Stack, IconButton,
  ListItemText, Dialog, DialogTitle, DialogContent, DialogActions, TextField,
  Divider, Tooltip, Collapse, Paper, List, ListItem, ListItemIcon, LinearProgress,
  InputAdornment,
} from '@mui/material';
import {
  Forum, Add, AdminPanelSettings, SmartToy, Redeem, CardGiftcard,
  CheckCircle, Settings, Refresh, BarChart, LinkOff, Security, HelpOutline,
  ExpandMore, ExpandLess, Groups, ArrowBack, Shield, Lock, Search, Close,
  Delete, Code,
} from '@mui/icons-material';
import guildizerApi, {
  guildizerLoginUrl, guildizerNotifications, guildListCache, linkAfterConnect, guildizerUnlinkAccount,
} from '../../services/guildizerApi';
import { ConnectWizard } from './GuildizerBots';
import AddGuildizerButton from './AddGuildizerButton';
import DiscordAccount from './DiscordAccount';
import NotificationBell from '../../components/NotificationBell';
import AnnouncementBanner from '../../components/AnnouncementBanner';
import PushNudge from '../../components/PushNudge';

// Mirrors the backend MAX_BOTS_PER_USER (custom_bots_api.py).
const MAX_CUSTOM_BOTS = 5;

// Per request, the Servers view hides the "Invite Friends" button, the
// notification bell, and the web-push nudge banner — these already live
// elsewhere (Referrals page, global TopNav bell, Notifications). Hidden, not
// removed: flip to true to restore them here.
const SHOW_SERVER_EXTRAS = false;

const BOT_STATUS_CHIP = {
  active: { color: 'success', label: 'Active' },
  error: { color: 'error', label: 'Needs attention' },
  disabled: { color: 'default', label: 'Disabled' },
};

const OAUTH_ERRORS = {
  invalid_state: 'Login session expired — please try connecting again.',
  oauth_failed: 'Could not reach Discord. Please try again.',
  access_denied: 'You cancelled the Discord authorization.',
};

// The permission set Guildizer's bot is invited with (mirrors backend _INVITE_BITS),
// surfaced in the per-server permissions modal — the Discord analogue of Telegizer's
// "bot permissions" feature.
const DISCORD_PERMISSIONS = [
  { label: 'Kick Members',        feature: 'Remove disruptive members' },
  { label: 'Ban Members',         feature: 'Bans & raid defense' },
  { label: 'Manage Channels',     feature: 'Lockdown & channel automation' },
  { label: 'Manage Server',       feature: 'Server settings & invites' },
  { label: 'Add Reactions',       feature: 'Emoji reactions & starboard' },
  { label: 'View Channels',       feature: 'Read server channels' },
  { label: 'Send Messages',       feature: 'Replies & announcements' },
  { label: 'Manage Messages',     feature: 'AutoMod deletion & pins' },
  { label: 'Embed Links',         feature: 'Rich embeds' },
  { label: 'Attach Files',        feature: 'Transcripts & exports' },
  { label: 'Read Message History',feature: 'Context for moderation' },
  { label: 'Manage Nicknames',    feature: 'Nickname enforcement' },
  { label: 'Manage Roles',        feature: 'Self-roles & level roles' },
  { label: 'Manage Webhooks',     feature: 'Forwarding & integrations' },
  { label: 'Moderate Members',    feature: 'Timeout / mute' },
];

export default function GuildizerServers() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [state, setState] = useState({ loading: true, connected: false, guilds: [], inviteUrl: null });
  const [bots, setBots] = useState([]);
  const [botsLoading, setBotsLoading] = useState(true);
  const [botsEntitled, setBotsEntitled] = useState(false);
  const [error, setError] = useState(OAUTH_ERRORS[params.get('error')] || null);
  const [isAdmin, setIsAdmin] = useState(false);
  const [me, setMe] = useState(null);
  const [redeemOpen, setRedeemOpen] = useState(false);
  const [addBotOpen, setAddBotOpen] = useState(false);
  const [disconnectOpen, setDisconnectOpen] = useState(false);
  const [botSearch, setBotSearch] = useState('');

  // Custom (white-label) bots are best-effort: a failure here must never block the
  // servers page, so it has its own try/catch and never sets the page error.
  const loadBots = async () => {
    try {
      const { data } = await guildizerApi.get('/api/custom-bots');
      setBots(data.bots || []);
      setBotsEntitled(!!data.entitled);
    } catch { /* leave bots as-is; the official bot card still renders */ }
    finally { setBotsLoading(false); }
  };

  // Old in-page "Manage Servers" used ?filter=installed; that now lives on its own
  // route (/guildizer/servers). Redirect saved links/bookmarks so they keep working.
  useEffect(() => {
    if (params.get('filter') === 'installed') navigate('/guildizer/servers', { replace: true });
  }, [params, navigate]);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        // Bots load alongside the servers so the list is not empty while it arrives.
        const botsDone = loadBots();
        // Back from "Connect Discord": link it to this Telegizer account so it never
        // needs connecting again. Best-effort; the page works either way.
        if (params.get('connected') === '1') {
          await linkAfterConnect(params);
          navigate('/guildizer', { replace: true });
        }
        const { data: me } = await guildizerApi.get('/auth/me');
        const { data } = await guildizerApi.get('/api/guilds');
        if (alive) {
          const guilds = Array.isArray(data?.guilds) ? data.guilds : [];
          guildListCache.save(guilds);
          setState({ loading: false, connected: true, guilds, inviteUrl: data?.invite_url || null, fullAccess: data?.full_access_invite !== false });
          setIsAdmin(!!me.is_admin);
          setMe(me);
        }
        await botsDone;
      } catch (e) {
        if (!alive) return;
        if (e?.response?.status === 401) {
          guildListCache.clear();
          setState({ loading: false, connected: false, guilds: [], inviteUrl: null });
          return;
        }
        // Couldn't refresh (API restarting, network): keep showing the last list we had.
        const cached = guildListCache.load();
        if (cached) {
          setError(`Couldn't refresh your servers just now. Showing the list from ${new Date(cached.savedAt).toLocaleString()}. Reload the page to try again.`);
          setState({ loading: false, connected: true, guilds: cached.guilds, inviteUrl: null });
        } else {
          setError('Failed to load your Discord servers. Reload the page to try again.');
          setState((s) => ({ ...s, loading: false }));
        }
      }
    })();
    return () => { alive = false; };
  }, []);

  // Coming back from Discord (e.g. after "Add to server" in another tab): refresh the
  // list quietly so a newly added server shows up without pressing anything.
  useEffect(() => {
    let last = 0;
    const onFocus = async () => {
      if (Date.now() - last < 5000) return;
      last = Date.now();
      try {
        const { data } = await guildizerApi.get('/api/guilds');
        const guilds = Array.isArray(data?.guilds) ? data.guilds : [];
        guildListCache.save(guilds);
        setState((s) => (s.connected ? { ...s, guilds, inviteUrl: data?.invite_url || s.inviteUrl, fullAccess: data?.full_access_invite !== false } : s));
      } catch { /* keep what is shown */ }
    };
    window.addEventListener('focus', onFocus);
    return () => window.removeEventListener('focus', onFocus);
  }, []);

  const installedCount = useMemo(
    () => state.guilds.filter((g) => g.bot_present).length,
    [state.guilds],
  );
  const removedCount = useMemo(
    () => state.guilds.filter((g) => !g.bot_present && g.bot_removed_at).length,
    [state.guilds],
  );

  // Custom bots are a Pro feature (custom_bots_api.py): gate "Add Bot" on owning
  // at least one Pro server, mirroring the backend's pro_required guard.
  // (or a paid Telegizer plan, which the backend reports as `entitled`).
  const hasPro = useMemo(() => botsEntitled || state.guilds.some((g) => g.is_pro), [botsEntitled, state.guilds]);

  const filteredBots = useMemo(() => {
    const q = botSearch.trim().toLowerCase();
    if (!q) return bots;
    return bots.filter((b) => (b.bot_username || '').toLowerCase().includes(q));
  }, [bots, botSearch]);

  // Full-page redirect into Discord OAuth. Pre-auth, every action on the preview
  // cards routes here — nothing in the dashboard works until the account is linked.
  const connect = () => { window.location.href = guildizerLoginUrl(); };

  if (state.loading) {
    return <Box sx={{ display: 'grid', placeItems: 'center', minHeight: 320 }}><CircularProgress /></Box>;
  }

  return (
    <Container maxWidth="xl" sx={{ py: 2.5 }}>
      {/* Platform announcement banner (show once, dismissible) */}
      <Box sx={{ mx: -3, mt: -2.5, mb: 2 }}>
        <AnnouncementBanner api={guildizerNotifications} />
      </Box>
      {/* Page header */}
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mb: 0.5 }}>
        <Forum color="primary" />
        <Typography variant="h5" fontWeight={600}>Discord</Typography>
      </Box>
      <Typography variant="body2" color="text.secondary" mb={3}>
        Manage your Discord servers with Guildizer — moderation, leveling, campaigns and more.
      </Typography>

      {error && <Alert severity="warning" sx={{ mb: 2 }} onClose={() => setError(null)}>{error}</Alert>}

      {/* One-time "Connect your Discord" banner — pinned at the top while signed
          out, auto-hides the moment the account is linked. The full layout
          (official bot + community bots) renders below it either way. */}
      {!state.connected && <ConnectBanner onConnect={connect} />}

      {state.connected && removedCount > 0 && (
        <Alert severity="error" sx={{ mb: 2 }}
          action={<Button color="inherit" size="small" onClick={() => navigate('/guildizer/servers')}>Review</Button>}>
          Guildizer was removed from {removedCount} server{removedCount !== 1 ? 's' : ''}. Re-add it from Manage servers.
        </Alert>
      )}

      {/* ── Official Guildizer Bot hero card (always visible) ── */}
      <OfficialBotCard
        connected={state.connected}
        installedCount={installedCount}
        inviteUrl={state.inviteUrl}
        fullAccess={state.fullAccess}
        onManage={() => navigate('/guildizer/servers')}
        onConnect={connect}
      />

      {/* Secondary controls row — only meaningful once connected (all auth-gated). */}
      {state.connected && (
        <Box sx={{ display: 'flex', justifyContent: 'flex-end', alignItems: 'center', gap: 1, mb: 2, flexWrap: 'wrap' }}>
          <Box sx={{ mr: 'auto', minWidth: 0 }}><DiscordAccount me={me} /></Box>
          {isAdmin && (
            <Button size="small" variant="outlined" startIcon={<AdminPanelSettings />} onClick={() => navigate('/guildizer/admin')}>
              Admin
            </Button>
          )}
          {SHOW_SERVER_EXTRAS && (
            <Button size="small" variant="outlined" startIcon={<CardGiftcard />} onClick={() => navigate('/guildizer/referrals')}>
              Invite friends
            </Button>
          )}
          <Button size="small" variant="outlined" startIcon={<Redeem />} onClick={() => setRedeemOpen(true)}>
            Redeem code
          </Button>
          <Button size="small" variant="text" color="inherit" onClick={() => setDisconnectOpen(true)}
            sx={{ color: 'text.secondary' }}>
            Disconnect Discord
          </Button>
          {SHOW_SERVER_EXTRAS && <NotificationsBell />}
        </Box>
      )}

      {/* Soft, frequency-capped prompt to enable web push for Guildizer. */}
      {SHOW_SERVER_EXTRAS && state.connected && (
        <PushNudge
          api={guildizerNotifications}
          ns="gz"
          label="Turn on notifications so you never miss raids, anti-nuke alerts and reports on your servers."
        />
      )}

      {/* ── Community (custom) bots, mirroring the Telegizer dashboard's
            Community Bots section. The linked servers live on their own page
            (/guildizer/servers) via the hero card's button. ── */}
      <CommunityBotsSection
        connected={state.connected}
        bots={bots}
        botsLoading={botsLoading}
        filteredBots={filteredBots}
        hasPro={hasPro}
        search={botSearch}
        onSearch={setBotSearch}
        onAdd={() => setAddBotOpen(true)}
        onConnect={connect}
        onChanged={loadBots}
        navigate={navigate}
      />

      <ConnectWizard
        open={addBotOpen}
        onClose={() => setAddBotOpen(false)}
        onConnected={() => { setAddBotOpen(false); loadBots(); }}
      />
      <RedeemDialog open={redeemOpen} onClose={() => setRedeemOpen(false)} />
      <Dialog open={disconnectOpen} onClose={() => setDisconnectOpen(false)} maxWidth="xs" fullWidth>
        <DialogTitle>Disconnect Discord?</DialogTitle>
        <DialogContent>
          <Typography variant="body2" color="text.secondary">
            Your servers and their settings stay as they are, and the bot keeps running.
            You'll just need to press Connect Discord to manage them again.
          </Typography>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setDisconnectOpen(false)}>Cancel</Button>
          <Button color="error" onClick={async () => {
            try { await guildizerUnlinkAccount(); } catch { /* still show signed-out state */ }
            setDisconnectOpen(false);
            setState({ loading: false, connected: false, guilds: [], inviteUrl: null });
          }}>
            Disconnect
          </Button>
        </DialogActions>
      </Dialog>
    </Container>
  );
}

// ── One-time "Connect your Discord" banner (signed-out only) ──────────────────
function ConnectBanner({ onConnect }) {
  return (
    <Card
      sx={{
        mb: 2,
        border: '1px solid',
        borderColor: 'rgba(88,101,242,0.35)',
        background: '#18191c',
        boxShadow: '0 4px 24px rgba(0,0,0,0.4)',
      }}
    >
      <CardContent sx={{ display: 'flex', alignItems: 'center', gap: 2, flexWrap: 'wrap', py: 2 }}>
        <Avatar
          sx={{
            width: 42, height: 42, flexShrink: 0,
            background: '#5865f2',
            boxShadow: 'none',
          }}
        >
          <Forum fontSize="small" />
        </Avatar>
        <Box sx={{ flexGrow: 1, minWidth: 200 }}>
          <Typography variant="subtitle1" fontWeight={600} letterSpacing="-0.01em">Connect your Discord</Typography>
          <Typography variant="body2" color="text.secondary">
            Authorize Discord to see and manage the servers you run. We request <b>identify</b> and <b>guilds</b> only.
          </Typography>
        </Box>
        <Button variant="contained" startIcon={<Forum />} onClick={onConnect} sx={{ flexShrink: 0 }}>
          Continue with Discord
        </Button>
      </CardContent>
    </Card>
  );
}

// ── Official Guildizer Bot hero card (mirrors Telegizer's OfficialBotSection) ──
// Always rendered. Pre-auth it shows a generic "preview" (no live counts) and its
// action buttons funnel into the Discord connect flow.
function OfficialBotCard({ connected, installedCount, inviteUrl, fullAccess, onManage, onConnect }) {
  return (
    <Card
      sx={{
        mb: 2,
        border: '1px solid',
        borderColor: 'rgba(88,101,242,0.3)',
        background: '#18191c',
        boxShadow: '0 4px 24px rgba(0,0,0,0.4)',
        transition: 'box-shadow 0.2s ease',
        '&:hover': { boxShadow: 'none' },
      }}
    >
      <CardContent sx={{ pb: 0 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', mb: 1 }}>
          <Avatar
            sx={{
              mr: 1.5, width: 40, height: 40,
              background: '#5865f2',
              boxShadow: 'none',
            }}
          >
            <SmartToy fontSize="small" />
          </Avatar>
          <Box sx={{ flexGrow: 1, minWidth: 0 }}>
            <Typography variant="subtitle1" fontWeight={600} letterSpacing="-0.01em">Official Guildizer bot</Typography>
            <Typography variant="body2" color="text.secondary" noWrap>@Guildizer · Shared · Always Active</Typography>
          </Box>
          <Chip label="Active" color="success" size="small" sx={{ boxShadow: 'none' }} />
        </Box>
        <Typography variant="caption" color="text.disabled">
          {connected
            ? `${installedCount} server${installedCount !== 1 ? 's' : ''} linked · Free for all verified users`
            : 'Free for all verified users · Connect Discord to link your servers'}
        </Typography>
      </CardContent>
      <CardActions sx={{ px: 2, pb: 2, pt: 1, gap: 1 }}>
        {connected && inviteUrl ? (
          <AddGuildizerButton size="small" variant="contained" href={inviteUrl} fullAccess={fullAccess} startIcon={<Add />}>
            Add to server
          </AddGuildizerButton>
        ) : (
          <Button size="small" variant="contained" startIcon={<Add />} onClick={onConnect}>
            Add to server
          </Button>
        )}
        <Button size="small" startIcon={<Groups />} onClick={connected ? onManage : onConnect}>
          Manage servers{connected ? ` (${installedCount})` : ''}
        </Button>
      </CardActions>
    </Card>
  );
}

// ── "Manage Servers" view — the linked-server cards, shown only after the user
//    clicks "Manage Servers" on the hero card (mirrors Telegizer's Manage Groups) ──
export function ManageServersView({
  visibleGuilds, inviteUrl, fullAccess = true, refreshing, guideOpen,
  onToggleGuide, onRefresh, onBack, navigate, onViewPerms, onUnlink,
}) {
  return (
    <>
      {/* Scope banner */}
      <Alert
        severity="info"
        icon={<Groups fontSize="small" />}
        sx={{ mb: 2, borderRadius: 2, alignItems: 'center' }}
        action={
          <Button size="small" startIcon={<ArrowBack />} onClick={onBack}>
            Back
          </Button>
        }
      >
        Showing the servers where <strong>Guildizer is installed</strong>.
      </Alert>

      {/* Compact toolbar row: refresh + collapsible guide + Add to a server */}
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 2 }}>
        <IconButton aria-label="Refresh" size="small" onClick={onRefresh} disabled={refreshing}>
          {refreshing ? <CircularProgress size={16} /> : <Refresh fontSize="small" />}
        </IconButton>
        <Button
          size="small"
          variant="text"
          startIcon={<HelpOutline fontSize="small" />}
          endIcon={guideOpen ? <ExpandLess fontSize="small" /> : <ExpandMore fontSize="small" />}
          onClick={onToggleGuide}
          sx={{ color: 'text.secondary', textTransform: 'none', fontSize: '0.8rem' }}
        >
          How to link a server?
        </Button>
        {inviteUrl && (
          <AddGuildizerButton
            size="small"
            variant="outlined"
            startIcon={<Add fontSize="small" />}
            href={inviteUrl}
            fullAccess={fullAccess}
            sx={{ ml: 'auto' }}
          >
            Add to a server
          </AddGuildizerButton>
        )}
      </Box>

      {/* Collapsible guide */}
      <Collapse in={guideOpen || visibleGuilds.length === 0}>
        <Paper sx={{ px: 2, py: 1.5, mb: 2, background: '#18191c', border: '1px solid rgba(88,101,242,0.2)', borderRadius: 2 }}>
          <Typography variant="body2" color="text.secondary">
            1. Click <strong>Add to a server</strong> &nbsp;·&nbsp;
            2. Pick the server &amp; approve Guildizer's permissions &nbsp;·&nbsp;
            3. It appears here — open <strong>Settings</strong> to configure it
          </Typography>
          <Typography variant="caption" color="text.disabled" display="block" mt={0.5}>
            You need the <b>Manage server</b> permission, or to own the server.
          </Typography>
        </Paper>
      </Collapse>

      {visibleGuilds.length === 0 ? (
        <Card variant="outlined"><CardContent sx={{ textAlign: 'center', py: 5 }}>
          <Groups sx={{ fontSize: 40, color: 'text.disabled', mb: 1 }} />
          <Typography color="text.secondary" gutterBottom>
            Guildizer is not installed on any server yet.
          </Typography>
          <Typography variant="caption" color="text.disabled" display="block">
            You need the <b>Manage server</b> permission, or to own the server.
          </Typography>
          {inviteUrl && (
            <AddGuildizerButton sx={{ mt: 2 }} variant="contained" startIcon={<Add />} href={inviteUrl} fullAccess={fullAccess}>
              Add Guildizer to a server
            </AddGuildizerButton>
          )}
        </CardContent></Card>
      ) : (
        <Grid container spacing={2}>
          {visibleGuilds.map((g) => (
            <ServerCard
              key={g.id}
              guild={g}
              count={visibleGuilds.length}
              navigate={navigate}
              onViewPerms={() => onViewPerms(g)}
              onUnlink={() => onUnlink(g)}
              fullAccess={fullAccess}
            />
          ))}
        </Grid>
      )}
    </>
  );
}

// ── Community Bots section — the default Servers view. White-label custom bots,
//    laid out to match the Telegizer dashboard's Community Bots section 1:1. ──
function CommunityBotsSection({ connected, bots, botsLoading, filteredBots, hasPro, search, onSearch, onAdd, onConnect, onChanged, navigate }) {
  const count = bots.length;
  const atLimit = count >= MAX_CUSTOM_BOTS;
  const slotsFree = MAX_CUSTOM_BOTS - count;
  const nearLimit = slotsFree <= 1 && !atLimit;

  return (
    <>
      {/* Header bar */}
      <Box sx={{ display: 'flex', alignItems: 'center', mb: 1.5, flexWrap: 'wrap', gap: 1 }}>
        <Avatar
          sx={{
            width: 36, height: 36, flexShrink: 0,
            background: '#27282d',
            boxShadow: 'none',
          }}
        >
          <SmartToy sx={{ fontSize: 18 }} />
        </Avatar>
        <Box sx={{ flexGrow: 1, minWidth: 0 }}>
          <Typography variant="subtitle1" fontWeight={600} lineHeight={1.2} letterSpacing="-0.01em">Custom bots</Typography>
          <Typography variant="caption" color="text.secondary">
            {count} / {MAX_CUSTOM_BOTS} used · {hasPro ? 'Pro' : 'Free'} plan
          </Typography>
        </Box>
        <Chip
          label={atLimit ? 'Limit reached' : `${slotsFree} slot${slotsFree !== 1 ? 's' : ''} free`}
          color={atLimit ? 'error' : nearLimit ? 'warning' : 'success'}
          size="small"
        />
        <LinearProgress
          variant="determinate"
          value={(count / MAX_CUSTOM_BOTS) * 100}
          color={atLimit ? 'error' : nearLimit ? 'warning' : 'primary'}
          sx={{ width: '100%', height: 3, borderRadius: 3, mt: 0.25 }}
        />
      </Box>

      {/* CTA row */}
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 2, flexWrap: 'wrap' }}>
        <Tooltip describeChild title={!connected ? 'Connect your Discord first' : atLimit ? 'Custom-bot limit reached' : !hasPro ? 'Custom bots need at least one Pro server' : ''}>
          <span>
            <Button variant="contained" size="small" startIcon={<Add />} onClick={connected ? onAdd : onConnect} disabled={connected && atLimit}>
              Add bot
            </Button>
          </span>
        </Tooltip>
        <Button
          variant="text" size="small" component="a"
          href="https://discord.com/developers/applications" target="_blank" rel="noopener noreferrer"
          startIcon={<Code />} sx={{ color: 'text.secondary' }}
        >
          Developer portal
        </Button>
        {count === 0 && (
          <Typography variant="caption" color="text.disabled" sx={{ ml: 0.5 }}>
            Create an app in the Developer Portal → enable intents → copy token → Add Bot
          </Typography>
        )}
        {count > 0 && (
          <Tooltip title="Create app → enable both privileged intents → Reset Token → Add Bot">
            <Typography variant="caption" color="text.disabled" sx={{ cursor: 'default', ml: 0.5, '&:hover': { color: 'text.secondary' } }}>
              How to add a bot?
            </Typography>
          </Tooltip>
        )}
        {count > 1 && (
          <TextField
            size="small"
            placeholder="Search bots…"
            value={search}
            onChange={(e) => onSearch(e.target.value)}
            InputProps={{
              startAdornment: <InputAdornment position="start"><Search fontSize="small" /></InputAdornment>,
              endAdornment: search ? (
                <InputAdornment position="end">
                  <IconButton aria-label="Close" size="small" onClick={() => onSearch('')}><Close fontSize="small" /></IconButton>
                </InputAdornment>
              ) : null,
            }}
            sx={{ width: { xs: '100%', sm: 180 }, ml: { sm: 'auto' } }}
          />
        )}
      </Box>

      {/* Bot grid */}
      {botsLoading && connected && count === 0 ? (
        <Box sx={{ display: 'grid', placeItems: 'center', py: 5 }}><CircularProgress size={28} /></Box>
      ) : count === 0 ? (
        <Card variant="outlined"><CardContent sx={{ textAlign: 'center', py: 5 }}>
          <SmartToy sx={{ fontSize: 44, color: 'text.disabled', mb: 1 }} />
          <Typography color="text.secondary" gutterBottom>No custom bots yet.</Typography>
          <Typography variant="caption" color="text.disabled" display="block">
            Run Guildizer under your own brand — connect a Discord bot you created and it
            inherits every Guildizer feature.
          </Typography>
          <Button
            sx={{ mt: 2 }} variant="contained" startIcon={<Add />}
            onClick={connected ? onAdd : onConnect}
          >
            Connect a bot
          </Button>
        </CardContent></Card>
      ) : filteredBots.length === 0 ? (
        <Box sx={{ textAlign: 'center', py: 4 }}>
          <Typography color="text.secondary">No bots match &quot;{search}&quot;</Typography>
        </Box>
      ) : (
        <Grid container spacing={2}>
          {filteredBots.map((bot) => {
            const colMd = filteredBots.length === 1 ? 12 : filteredBots.length === 2 ? 6 : 4;
            const colSm = filteredBots.length === 1 ? 12 : 6;
            return (
              <Grid item xs={12} sm={colSm} md={colMd} key={bot.id} sx={{ display: 'flex' }}>
                <CommunityBotCard bot={bot} navigate={navigate} onChanged={onChanged} />
              </Grid>
            );
          })}
        </Grid>
      )}
    </>
  );
}

// ── Compact custom-bot card (matches the Telegizer dashboard bot card) ──
function CommunityBotCard({ bot, navigate, onChanged }) {
  const [busy, setBusy] = useState(false);
  const status = BOT_STATUS_CHIP[bot.status] || BOT_STATUS_CHIP.disabled;
  const serverCount = bot.linked_guilds?.length ?? 0;

  const disconnect = async () => {
    if (!window.confirm(`Disconnect @${bot.bot_username}? It will leave the servers linked to it. Re-adding it later means re-inviting it.`)) return;
    setBusy(true);
    try { await guildizerApi.delete(`/api/custom-bots/${bot.id}`, { params: { leave: 1 } }); await onChanged(); }
    catch { /* surfaced on next reload */ }
    setBusy(false);
  };

  return (
    <Card
      sx={{
        flex: 1, display: 'flex', flexDirection: 'column',
        transition: 'transform 0.2s cubic-bezier(0.22,1,0.36,1), box-shadow 0.2s ease, border-color 0.2s',
        '&:hover': {
          transform: 'none',
          boxShadow: 'none',
          borderColor: '#3a3b41',
        },
      }}
    >
      <CardContent sx={{ flex: 1, pb: 1 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', mb: 1 }}>
          <Avatar
            src={bot.avatar_url || undefined}
            sx={{
              mr: 1.5, width: 38, height: 38, flexShrink: 0,
              background: '#5865f2',
              boxShadow: 'none',
            }}
          >
            <SmartToy sx={{ fontSize: 18 }} />
          </Avatar>
          <Box sx={{ flexGrow: 1, minWidth: 0 }}>
            <Typography variant="subtitle2" fontWeight={600} noWrap>@{bot.bot_username}</Typography>
            <Typography variant="caption" color="text.secondary" noWrap>
              {bot.last_online_at ? `last online ${_relativeTime(bot.last_online_at)}` : 'not seen online yet'}
            </Typography>
          </Box>
          <Chip label={status.label} color={status.color} size="small" variant="outlined" />
        </Box>
        <Typography variant="caption" color="text.disabled">
          {serverCount} server{serverCount !== 1 ? 's' : ''}
        </Typography>
        {!bot.intents_ok && (
          <Typography variant="caption" color="warning.main" display="block" mt={0.5}>
            Enable both privileged intents — open Manage to fix.
          </Typography>
        )}
      </CardContent>
      <CardActions sx={{ px: 1.5, pb: 1.5, pt: 0, gap: 0.5, flexWrap: 'wrap' }}>
        <Button size="small" startIcon={<Settings />} onClick={() => navigate(`/guildizer/bots/${bot.id}`)}>Manage</Button>
        <Button size="small" startIcon={<BarChart />} onClick={() => navigate(`/guildizer/bots/${bot.id}`)}>Servers</Button>
        <Box sx={{ flexGrow: 1 }} />
        <Tooltip describeChild title="Disconnect bot">
          <span>
            <IconButton aria-label="Disconnect bot" size="small" onClick={disconnect} disabled={busy}>
              <Delete fontSize="small" color="error" />
            </IconButton>
          </span>
        </Tooltip>
      </CardActions>
    </Card>
  );
}

// Lightweight relative-time helper (mirrors the Telegizer dashboard's _relativeTime).
function _relativeTime(iso) {
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return '';
  const s = Math.floor((Date.now() - then) / 1000);
  if (s < 60) return 'just now';
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ago`;
  const d = Math.floor(h / 24);
  return `${d}d ago`;
}

// Guildizer reuses the shared Telegizer bell (live polling, sound, mute, "view
// all") pointed at the Guildizer backend + notifications page.
function NotificationsBell() {
  return <NotificationBell api={guildizerNotifications} viewAllPath="/guildizer/notifications" />;
}

function RedeemDialog({ open, onClose }) {
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState(null);

  async function redeem() {
    setBusy(true); setMsg(null);
    try {
      const { data } = await guildizerApi.post('/api/team/redeem', { code: code.trim() });
      setMsg({ ok: true, text: `You now have dashboard access to ${data.guild.name}. Reload to see it.` });
      setCode('');
    } catch (e) {
      setMsg({ ok: false, text: e?.response?.status === 404 ? 'That code is invalid, used, or expired.' : 'Something went wrong.' });
    }
    setBusy(false);
  }

  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="xs">
      <DialogTitle>Redeem a team invite</DialogTitle>
      <DialogContent>
        {msg && <Alert severity={msg.ok ? 'success' : 'error'} sx={{ mb: 1.5 }}>{msg.text}</Alert>}
        <TextField autoFocus fullWidth size="small" label="Invite code" value={code}
          onChange={(e) => setCode(e.target.value)} />
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Close</Button>
        <Button variant="contained" disabled={busy || !code.trim()} onClick={redeem}>Redeem</Button>
      </DialogActions>
    </Dialog>
  );
}

// ── Telegizer-parity server card ──────────────────────────────────────────────
export function ServerCard({ guild, count, navigate, onViewPerms, onUnlink, unlinkTitle = 'How to remove Guildizer', botName, statusChip, fullAccess = true }) {
  const initials = (guild.name || '?').slice(0, 2).toUpperCase();
  const installed = guild.bot_present;
  const removedAt = !installed && guild.bot_removed_at ? new Date(guild.bot_removed_at) : null;
  const missing = installed ? (guild.missing_permissions || []) : [];
  const isCustomBot = !!guild.custom_bot_id;

  return (
    <Grid item xs={12} sm={6} lg={count > 2 ? 4 : 6}>
      <Card
        sx={{
          height: '100%',
          transition: 'transform 0.2s cubic-bezier(0.22,1,0.36,1), box-shadow 0.2s, border-color 0.2s',
          '&:hover': {
            transform: 'none',
            boxShadow: 'none',
            borderColor: 'rgba(88,101,242,0.28)',
          },
        }}
      >
        <CardContent>
          {/* Title + status */}
          <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', mb: 1 }}>
            <Stack direction="row" spacing={1.5} alignItems="center" sx={{ flex: 1, minWidth: 0 }}>
              <Avatar src={guild.icon_url || undefined} variant="rounded" sx={{ width: 40, height: 40, fontWeight: 600 }}>
                {initials}
              </Avatar>
              <Box sx={{ minWidth: 0 }}>
                <Typography variant="h6" noWrap fontWeight={600}>{guild.name}</Typography>
                <Typography variant="caption" color="text.secondary" sx={{ fontFamily: 'monospace' }}>
                  ID: {guild.id}
                </Typography>
              </Box>
            </Stack>
            {installed
              ? <Chip label={statusChip?.label || 'Active'} color={statusChip?.color || 'success'} size="small" />
              : removedAt
                ? <Chip label="Bot removed" color="error" size="small" />
                : <Chip label="Not installed" size="small" />}
          </Box>

          {removedAt && (
            <Alert severity="error" variant="outlined" sx={{ py: 0, mb: 1 }}>
              Guildizer was removed from this server on {removedAt.toLocaleDateString()}.
              Re-add it to switch everything back on. Your settings are kept.
            </Alert>
          )}

          <Divider sx={{ my: 1.5 }} />

          {/* Bot type + permissions row */}
          <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-end', mb: 1.5, flexWrap: 'wrap', gap: 1 }}>
            <Box>
              <Typography variant="caption" color="text.secondary">Bot type</Typography>
              <Typography variant="body2" fontWeight={500}>
                {isCustomBot ? (botName ? `🔵 @${botName}` : '🔵 Custom Bot') : '🟢 Official Guildizer'}
              </Typography>
            </Box>
            <Box sx={{ textAlign: 'right' }}>
              <Typography variant="caption" color="text.secondary" display="block">
                Permissions
              </Typography>
              <Box sx={{ display: 'flex', gap: 0.5, alignItems: 'center', justifyContent: 'flex-end', mt: 0.25 }}>
                {installed && missing.length > 0 ? (
                  <Tooltip title={`Missing: ${missing.join(', ')}. Give them back in Server Settings > Roles > Guildizer.`}>
                    <Chip label={`${missing.length} missing`} color="warning" size="small" />
                  </Tooltip>
                ) : installed
                  ? <Chip label="Full access" color="success" size="small" icon={<CheckCircle sx={{ fontSize: '14px !important' }} />} />
                  : <Chip label="Not installed" size="small" />}
                <Tooltip title="View Guildizer's permissions">
                  <IconButton size="small" onClick={onViewPerms} sx={{ p: 0.25 }}>
                    <Security fontSize="small" />
                  </IconButton>
                </Tooltip>
              </Box>
            </Box>
          </Box>

          <Typography variant="caption" color="text.secondary" display="block" mb={1.5}>
            {guild.member_count?.toLocaleString?.() || guild.member_count || 0} members
            {guild.is_owner && ' · Owner'}
            {guild.is_pro && ' · Pro'}
          </Typography>

          {/* Actions — three equal-width buttons in a single row */}
          {installed ? (
            <Box sx={{ display: 'flex', gap: 1, mt: 0.5 }}>
              <Button
                size="small"
                variant="contained"
                startIcon={<Settings sx={{ fontSize: '0.95rem !important' }} />}
                onClick={() => navigate(`/guildizer/servers/${guild.id}`)}
                sx={cardBtn(true)}
              >
                Settings
              </Button>
              <Button
                size="small"
                variant="outlined"
                startIcon={<BarChart sx={{ fontSize: '0.95rem !important' }} />}
                onClick={() => navigate(`/guildizer/servers/${guild.id}?tab=Analytics&sub=Overview`)}
                sx={cardBtn(false)}
              >
                Analytics
              </Button>
              <Tooltip describeChild title={unlinkTitle}>
                <span style={{ flex: 1, display: 'flex' }}>
                  <Button
                    size="small"
                    variant="outlined"
                    color="error"
                    startIcon={<LinkOff sx={{ fontSize: '0.95rem !important' }} />}
                    onClick={onUnlink}
                    sx={{
                      ...cardBtn(false),
                      borderColor: 'error.main',
                      color: 'error.main',
                      '&:hover': { bgcolor: 'error.main', color: '#fff', borderColor: 'error.main', transform: 'none' },
                    }}
                  >
                    Unlink
                  </Button>
                </span>
              </Tooltip>
            </Box>
          ) : (
            <AddGuildizerButton fullWidth variant="contained" color={removedAt ? 'error' : 'primary'} href={guild.invite_url} fullAccess={fullAccess}>
              {removedAt ? 'Re-add Guildizer' : 'Add Guildizer'}
            </AddGuildizerButton>
          )}
        </CardContent>
      </Card>
    </Grid>
  );
}

const cardBtn = (primary) => ({
  flex: 1,
  fontSize: '0.72rem',
  fontWeight: 600,
  letterSpacing: 0.2,
  textTransform: 'none',
  py: 0.75,
  borderRadius: 1.5,
  ...(primary && { boxShadow: 'none' }),
  '&:hover': primary
    ? { boxShadow: 'none', transform: 'none' }
    : { bgcolor: 'primary.dark', color: '#fff', borderColor: 'primary.dark', transform: 'none' },
  transition: 'transform 0.15s, box-shadow 0.15s, background-color 0.15s, color 0.15s',
});

// ── Permissions detail modal (mirrors Telegizer's bot-permissions modal) ──────
export function PermissionsDialog({ guild, onClose }) {
  return (
    <Dialog open={!!guild} onClose={onClose} maxWidth="sm" fullWidth>
      <DialogTitle sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
        <Lock fontSize="small" />
        Bot Permissions — {guild?.name}
      </DialogTitle>
      <DialogContent>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mb: 2 }}>
          <Typography variant="body2" color="text.secondary">Status:</Typography>
          {guild?.bot_present
            ? <Chip label="Full access" color="success" size="small" icon={<CheckCircle sx={{ fontSize: '14px !important' }} />} />
            : <Chip label="Not installed" size="small" />}
        </Box>
        <Typography variant="caption" color="text.secondary" display="block" mb={1.5}>
          Guildizer is invited with the permissions below. They unlock the matching features —
          remove any in Discord → Server Settings → Roles → Guildizer to restrict it.
        </Typography>
        <List dense disablePadding>
          {DISCORD_PERMISSIONS.map((p) => (
            <ListItem key={p.label} disablePadding sx={{ py: 0.4 }}>
              <ListItemIcon sx={{ minWidth: 32 }}>
                <CheckCircle color={guild?.bot_present ? 'success' : 'disabled'} fontSize="small" />
              </ListItemIcon>
              <ListItemText
                primary={p.label}
                secondary={p.feature}
                primaryTypographyProps={{ variant: 'body2' }}
                secondaryTypographyProps={{ variant: 'caption' }}
              />
            </ListItem>
          ))}
        </List>
      </DialogContent>
      <DialogActions>
        <Button variant="contained" onClick={onClose}>Close</Button>
      </DialogActions>
    </Dialog>
  );
}

// ── Unlink helper (Discord has no dashboard unlink — explain the real flow) ────
export function UnlinkDialog({ guild, onClose }) {
  return (
    <Dialog open={!!guild} onClose={onClose} fullWidth maxWidth="xs">
      <DialogTitle sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
        <Shield fontSize="small" /> Remove Guildizer?
      </DialogTitle>
      <DialogContent>
        <Typography variant="body2" sx={{ mb: 1.5 }}>
          To stop managing <strong>{guild?.name}</strong>, remove the Guildizer bot from your
          Discord server:
        </Typography>
        <Typography variant="body2" color="text.secondary">
          Open <strong>{guild?.name}</strong> in Discord → <strong>Server settings</strong> →
          <strong> Members</strong> (or <strong>Integrations</strong>) → find <strong>Guildizer</strong> →
          <strong> Kick</strong>. It will disappear from this dashboard on its next sync.
        </Typography>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Close</Button>
      </DialogActions>
    </Dialog>
  );
}
