import React, { useCallback, useEffect, useMemo, useState } from 'react';
import AppPlatformSwitch from '../../components/AppPlatformSwitch';
import { useNavigate, useParams } from 'react-router-dom';
import {
  Box, Typography, Button, Card, CardContent, Grid, Avatar, Chip, Stack,
  Alert, Dialog, DialogTitle, DialogContent, DialogContentText, DialogActions,
  TextField, Stepper, Step, StepLabel, Link, IconButton, InputAdornment,
  Menu, MenuItem, ListItemIcon, Skeleton, Tooltip,
} from '@mui/material';
import {
  SmartToy, Add, OpenInNew, Refresh, Delete, ArrowBack, Key, Search,
  PowerSettingsNew, PlayArrow, MoreVert, CheckCircle, Cancel,
} from '@mui/icons-material';
import { toast } from 'react-toastify';
import BotCard from '../../components/BotCard';
import HelpTip from '../../components/HelpTip';
import AddGuildizerButton from './AddGuildizerButton';
import guildizerApi from '../../services/guildizerApi';
import { ServerCard, PermissionsDialog } from './GuildizerServers';

// Mirrors the backend MAX_BOTS_PER_USER (custom_bots_api.py).
const MAX_CUSTOM_BOTS = 5;

const STATUS_CHIP = {
  active: { color: 'success', label: 'Active' },
  error: { color: 'error', label: 'Needs attention' },
  disabled: { color: 'default', label: 'Stopped' },
  paused: { color: 'warning', label: 'Paused: Pro ended' },
};

const errMessage = (e, fallback) => e?.response?.data?.message || fallback;

const relativeTime = (iso) => {
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return '';
  const s = Math.floor((Date.now() - then) / 1000);
  if (s < 60) return 'just now';
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ago`;
  return `${Math.floor(h / 24)}d ago`;
};

// Opens the real Discord OAuth invite for this bot's own application. Nothing is
// marked linked here: the bot links the server itself once Discord adds it.
async function openBotInvite(bot) {
  try {
    const { data } = await guildizerApi.get(`/api/custom-bots/${bot.id}/invite`);
    window.open(data.invite_url, '_blank', 'noreferrer');
    toast.info('Invite opened in a new tab. The server appears here once you authorize the bot.');
  } catch (e) {
    toast.error(errMessage(e, 'Could not create the invite link. Try again.'));
  }
}

export default function GuildizerBots() {
  const navigate = useNavigate();
  const { botId } = useParams();
  const [loading, setLoading] = useState(true);
  const [bots, setBots] = useState([]);
  const [guilds, setGuilds] = useState([]);
  const [invite, setInvite] = useState({ url: null, fullAccess: true });
  const [entitled, setEntitled] = useState(true);
  const [error, setError] = useState(null);
  const [wizardOpen, setWizardOpen] = useState(false);

  const reload = useCallback(async ({ silent = false } = {}) => {
    try {
      const [{ data: botData }, { data: guildData }] = await Promise.all([
        guildizerApi.get('/api/custom-bots'),
        guildizerApi.get('/api/guilds'),
      ]);
      setBots(botData.bots);
      setEntitled(botData.entitled !== false);
      setGuilds(guildData.guilds);
      setInvite({ url: guildData.invite_url || null, fullAccess: guildData.full_access_invite !== false });
      setError(null);
    } catch (e) {
      if (e?.response?.status === 401) navigate('/guildizer');
      else if (!silent) setError('Failed to load your bots.');
    } finally {
      setLoading(false);
    }
  }, [navigate]);

  useEffect(() => { reload(); }, [reload]);

  // Coming back from the Discord invite tab: pick up the newly linked server.
  useEffect(() => {
    const onFocus = () => reload({ silent: true });
    window.addEventListener('focus', onFocus);
    return () => window.removeEventListener('focus', onFocus);
  }, [reload]);

  const bot = botId ? bots.find((b) => String(b.id) === String(botId)) : null;

  return (
    <Box sx={{ maxWidth: 1100, mx: 'auto', px: { xs: 2, md: 3 }, py: { xs: 1.5, md: 2.5 } }}>
      {!botId && <AppPlatformSwitch section="bots" active="discord" sx={{ mb: 1.5 }} />}
      {loading ? <BotsSkeleton /> : error && bots.length === 0 ? (
        <Alert severity="warning" action={<Button color="inherit" size="small" onClick={() => { setLoading(true); reload(); }}>Retry</Button>}>
          {error}
        </Alert>
      ) : botId ? (
        bot ? (
          <BotServers bot={bot} guilds={guilds} onChanged={reload} navigate={navigate} />
        ) : (
          <Alert severity="info" action={<Button color="inherit" size="small" onClick={() => navigate('/guildizer/bots')}>All bots</Button>}>
            This bot is not connected to your account.
          </Alert>
        )
      ) : (
        <BotsList
          bots={bots} guilds={guilds} invite={invite} entitled={entitled} onChanged={reload} navigate={navigate}
          onAdd={() => setWizardOpen(true)}
        />
      )}

      <ConnectWizard
        open={wizardOpen}
        onClose={() => setWizardOpen(false)}
        onConnected={() => { setWizardOpen(false); reload(); }}
      />
    </Box>
  );
}

function BotsSkeleton() {
  return (
    <Box aria-busy="true" aria-label="Loading bots">
      <Skeleton variant="text" width={180} height={40} sx={{ mb: 2 }} />
      <Grid container spacing={2}>
        {[0, 1].map((i) => (
          <Grid item xs={12} md={6} key={i}><Skeleton variant="rounded" height={190} /></Grid>
        ))}
      </Grid>
    </Box>
  );
}

// ── Accessible confirmation dialog (used for Delete and Unlink) ──────────────
function ConfirmDialog({ open, title, children, confirmLabel, busy, onConfirm, onClose }) {
  return (
    <Dialog open={open} onClose={busy ? undefined : onClose} fullWidth maxWidth="xs" aria-labelledby="confirm-title">
      <DialogTitle id="confirm-title">{title}</DialogTitle>
      <DialogContent>
        <DialogContentText component="div" variant="body2">{children}</DialogContentText>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={busy}>Cancel</Button>
        <Button color="error" variant="contained" onClick={onConfirm} disabled={busy} autoFocus>
          {busy ? 'Working…' : confirmLabel}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

// ── Bot list ─────────────────────────────────────────────────────────────────
function BotsList({ bots, guilds, invite, entitled, onChanged, navigate, onAdd }) {
  const [query, setQuery] = useState('');
  const atLimit = bots.length >= MAX_CUSTOM_BOTS;
  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return q ? bots.filter((b) => (b.bot_username || '').toLowerCase().includes(q)) : bots;
  }, [bots, query]);

  return (
    <>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mb: 1 }}>
        <Typography variant="h5" component="h1" fontWeight={600} noWrap>My bots</Typography>
        <IconButton size="small" aria-label="Refresh" onClick={() => onChanged()}><Refresh fontSize="small" /></IconButton>
        <Box sx={{ flex: 1 }} />
        <Tooltip describeChild title={atLimit ? `You can connect up to ${MAX_CUSTOM_BOTS} bots` : ''}>
          <span>
            <Button variant="contained" size="small" startIcon={<Add />} onClick={onAdd} disabled={atLimit} sx={{ flexShrink: 0 }}>
              Connect bot
            </Button>
          </span>
        </Tooltip>
      </Box>

      <OfficialGuildizerCard guilds={guilds} invite={invite} navigate={navigate} />

      <Typography variant="subtitle2" component="h2" color="text.secondary" sx={{ mb: 1 }}>
        Custom bots · {bots.length} of {MAX_CUSTOM_BOTS} used{!entitled && ' · needs a Pro server'}
      </Typography>

      {bots.length > 3 && (
        <TextField
          size="small" fullWidth placeholder="Search bots" value={query}
          onChange={(e) => setQuery(e.target.value)}
          inputProps={{ 'aria-label': 'Search bots' }}
          InputProps={{ startAdornment: <InputAdornment position="start"><Search fontSize="small" /></InputAdornment> }}
          sx={{ mb: 2, maxWidth: 420 }}
        />
      )}

      {bots.length === 0 ? (
        <Card variant="outlined"><CardContent sx={{ textAlign: 'center', py: 5 }}>
          <SmartToy sx={{ fontSize: 44, color: 'text.disabled', mb: 1 }} />
          <Typography color="text.secondary" gutterBottom>No custom bots yet.</Typography>
          <Button variant="contained" startIcon={<Add />} onClick={onAdd} sx={{ mt: 1 }}>Connect a bot</Button>
        </CardContent></Card>
      ) : shown.length === 0 ? (
        <Typography color="text.secondary">No bots match “{query}”.</Typography>
      ) : (
        <Grid container spacing={2}>
          {shown.map((bot) => (
            <CustomBotCard key={bot.id} bot={bot} navigate={navigate} onChanged={onChanged} />
          ))}
        </Grid>
      )}
    </>
  );
}

/** Our shared bot, with the same numbers the Telegram page shows for @telegizer_bot. */
export function OfficialGuildizerCard({ guilds, invite, navigate }) {
  const own = (guilds || []).filter((g) => g.bot_present && !g.custom_bot_id);
  const missing = own.filter((g) => (g.missing_permissions || []).length > 0).length;
  const removed = (guilds || []).filter((g) => !g.bot_present && g.bot_removed_at && !g.custom_bot_id).length;
  return (
    <BotCard
      name="@Guildizer" brand="guildizer" status={{ label: 'Always active', color: 'success' }}
      meta={['Official Guildizer bot', 'Shared']}
      help={(
        <HelpTip title="Official Guildizer bot">
          One shared bot for all the servers you add it to. “Limited” means it is missing a permission in that server.
        </HelpTip>
      )}
      stats={[
        ['Servers', own.length],
        ['Full access', own.length - missing],
        ['Limited', missing, missing ? 'warning.main' : undefined],
        ['Removed', removed, removed ? 'error.main' : undefined],
      ]}
      sx={{ height: 'auto', mb: 2.5 }}
      actions={(
        <>
          <Button variant="contained" size="small" onClick={() => navigate('/guildizer/servers')}>Servers</Button>
          {own.length === 1 && (
            <Button variant="outlined" size="small" onClick={() => navigate(`/guildizer/servers/${own[0].id}?tab=Analytics&sub=Overview`)}>Analytics</Button>
          )}
          <AddGuildizerButton variant="outlined" size="small" href={invite?.url} fullAccess={invite?.fullAccess}>Add server</AddGuildizerButton>
        </>
      )}
    />
  );
}

// Each Developer Portal switch that will stop the bot, with the exact fix and a
// re-check, so a setup problem is fixed inside the wizard instead of found later.
export function SetupIssues({ issues, checking, onCheck }) {
  if (!issues) return null;
  if (issues.length === 0) {
    return <Alert severity="success" sx={{ mb: 2 }}>Developer Portal settings look right.</Alert>;
  }
  return (
    <Alert severity="warning" sx={{ mb: 2 }}>
      <Typography variant="body2" fontWeight={600} mb={0.5}>
        Fix {issues.length === 1 ? 'this' : 'these'} in the Developer Portal, or the bot won't work:
      </Typography>
      <Box component="ol" sx={{ m: 0, pl: 2.5 }}>
        {issues.map((i) => (
          <li key={i.key}>
            <Typography variant="body2"><b>{i.title}.</b> {i.fix}{' '}
              <Link href={i.url} target="_blank" rel="noreferrer">Open the Bot page</Link>
            </Typography>
          </li>
        ))}
      </Box>
      <Button color="inherit" size="small" variant="outlined" onClick={onCheck} disabled={checking} sx={{ mt: 1 }}>
        {checking ? 'Checking…' : 'Check again'}
      </Button>
    </Alert>
  );
}

function IntentRow({ ok, label }) {
  return (
    <Stack direction="row" spacing={0.75} alignItems="center">
      {ok ? <CheckCircle color="success" sx={{ fontSize: 16 }} /> : <Cancel color="error" sx={{ fontSize: 16 }} />}
      <Typography variant="caption" color={ok ? 'text.secondary' : 'error.main'}>{label}</Typography>
    </Stack>
  );
}

function CustomBotCard({ bot, navigate, onChanged }) {
  const [busy, setBusy] = useState(false);
  const [menuAnchor, setMenuAnchor] = useState(null);
  const [tokenDialog, setTokenDialog] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const status = STATUS_CHIP[bot.status] || STATUS_CHIP.disabled;
  const servers = bot.linked_guilds || [];

  // One power control whose meaning follows the real status.
  const power = {
    active: { label: 'Stop', icon: <PowerSettingsNew />, path: 'stop', done: 'Bot stopped' },
    disabled: { label: 'Start', icon: <PlayArrow />, path: 'start', done: 'Bot started' },
    paused: { label: 'Reactivate', icon: <PlayArrow />, path: 'reactivate', done: 'Bot reactivated' },
    error: { label: 'Retry', icon: <Refresh />, path: 'recheck', done: 'Re-checked' },
  }[bot.status] || { label: 'Retry', icon: <Refresh />, path: 'recheck', done: 'Re-checked' };

  const run = async (fn, failMsg) => {
    setBusy(true);
    try { await fn(); await onChanged({ silent: true }); return true; }
    catch (e) { toast.error(errMessage(e, failMsg)); return false; }
    finally { setBusy(false); }
  };

  const togglePower = () => run(async () => {
    await guildizerApi.post(`/api/custom-bots/${bot.id}/${power.path}`);
    toast.success(power.done);
  }, `Could not ${power.label.toLowerCase()} the bot`);

  const doDelete = async () => {
    const ok = await run(() => guildizerApi.delete(`/api/custom-bots/${bot.id}`, { params: { leave: 1 } }), 'Could not delete the bot');
    if (ok) { toast.success('Bot deleted'); setConfirmDelete(false); }
  };

  const analyticsTarget = servers.length === 1
    ? `/guildizer/servers/${servers[0].id}?tab=Analytics&sub=Overview`
    : `/guildizer/bots/${bot.id}`;

  return (
    <Grid item xs={12} md={6}>
      <BotCard
        name={`@${bot.bot_username}`} avatar={bot.avatar_url} status={status}
        meta={[
          `${servers.length} server${servers.length !== 1 ? 's' : ''}`,
          bot.last_online_at ? `online ${relativeTime(bot.last_online_at)}` : 'not online yet',
        ]}
        actions={(
          <>
            <Button size="small" variant="contained" onClick={() => navigate(`/guildizer/bots/${bot.id}`)} disabled={busy}>Servers</Button>
            <Button size="small" variant="outlined" disabled={busy || servers.length === 0} onClick={() => navigate(analyticsTarget)}>Analytics</Button>
            <Button size="small" variant="outlined" onClick={() => openBotInvite(bot)} disabled={busy}>Add server</Button>
            <Tooltip title={power.label}>
              <span>
                <IconButton size="small" aria-label={`${power.label} @${bot.bot_username}`} color={bot.status === 'active' ? 'success' : 'default'} onClick={togglePower} disabled={busy}>
                  {React.cloneElement(power.icon, { fontSize: 'small' })}
                </IconButton>
              </span>
            </Tooltip>
            <IconButton size="small" aria-label="More bot actions" onClick={(e) => setMenuAnchor(e.currentTarget)} disabled={busy}>
              <MoreVert fontSize="small" />
            </IconButton>
          </>
        )}
      >
        {bot.status === 'paused' && (
          <Typography variant="caption" color="warning.main">Switched off because Pro ended. Renew Pro, then press Reactivate.</Typography>
        )}
        {bot.status === 'error' && bot.error_detail && (
          <Typography variant="caption" color="error.main">{bot.error_detail}</Typography>
        )}
        {bot.status !== 'error' && !bot.intents_ok && (
          <Typography variant="caption" color="warning.main">
            Enable both privileged intents in the{' '}
            <Link href={`https://discord.com/developers/applications/${bot.application_id}/bot`} target="_blank" rel="noreferrer">Developer portal</Link>.
          </Typography>
        )}
      </BotCard>

      <Menu anchorEl={menuAnchor} open={!!menuAnchor} onClose={() => setMenuAnchor(null)}>
        <MenuItem onClick={() => { setMenuAnchor(null); run(async () => { await guildizerApi.post(`/api/custom-bots/${bot.id}/recheck`); toast.success('Re-checked'); }, 'Re-check failed'); }}>
          <ListItemIcon><Refresh fontSize="small" /></ListItemIcon>Re-check
        </MenuItem>
        <MenuItem onClick={() => { setMenuAnchor(null); setTokenDialog(true); }}>
          <ListItemIcon><Key fontSize="small" /></ListItemIcon>Replace token
        </MenuItem>
        <MenuItem onClick={() => { setMenuAnchor(null); setConfirmDelete(true); }} sx={{ color: 'error.main' }}>
          <ListItemIcon><Delete fontSize="small" color="error" /></ListItemIcon>Delete bot
        </MenuItem>
      </Menu>

      <ConfirmDialog
        open={confirmDelete} busy={busy} confirmLabel="Delete bot"
        title={`Delete @${bot.bot_username}?`}
        onConfirm={doDelete} onClose={() => setConfirmDelete(false)}
      >
        The bot stops running, leaves the {servers.length} server{servers.length !== 1 ? 's' : ''} linked to it, and its
        stored token is erased. Your Discord servers are not deleted and their Guildizer settings stay saved.
        Connecting it again later means re-adding the token and re-inviting it.
      </ConfirmDialog>

      <TokenDialog
        open={tokenDialog}
        title={`Replace token for @${bot.bot_username}`}
        submit={async (token) => guildizerApi.post(`/api/custom-bots/${bot.id}/token`, { token })}
        onClose={() => setTokenDialog(false)}
        onDone={() => { setTokenDialog(false); onChanged({ silent: true }); }}
      />
    </Grid>
  );
}

// ── Inside one bot: only its linked servers ──────────────────────────────────
function BotServers({ bot, guilds, onChanged, navigate }) {
  const [permsGuild, setPermsGuild] = useState(null);
  const [unlinkTarget, setUnlinkTarget] = useState(null);
  const [busy, setBusy] = useState(false);

  // Full guild records (members, owner, …) for the shared server card; fall back
  // to the slim linked_guilds entry if the guild list hasn't returned it.
  const serverCards = (bot.linked_guilds || []).map((lg) => ({
    bot_present: true,
    ...lg,
    ...(guilds.find((g) => g.id === lg.id) || {}),
    custom_bot_id: bot.id,
  }));

  const unlink = async () => {
    setBusy(true);
    try {
      await guildizerApi.delete(`/api/custom-bots/${bot.id}/guilds/${unlinkTarget.id}`, { params: { leave: 1 } });
      toast.success(`${unlinkTarget.name} unlinked`);
      setUnlinkTarget(null);
      await onChanged({ silent: true });
    } catch (e) {
      toast.error(errMessage(e, 'Could not unlink the server'));
    }
    setBusy(false);
  };

  return (
    <>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mb: 3 }}>
        <IconButton aria-label="Back to all bots" size="small" onClick={() => navigate('/guildizer/bots')}><ArrowBack /></IconButton>
        <Avatar src={bot.avatar_url || undefined} variant="rounded" sx={{ width: 36, height: 36 }}><SmartToy /></Avatar>
        <Typography variant="h5" fontWeight={600} noWrap sx={{ flex: 1, minWidth: 0 }}>@{bot.bot_username}</Typography>
        <Button size="small" variant="contained" startIcon={<Add />} onClick={() => openBotInvite(bot)} sx={{ flexShrink: 0 }}>
          Add server
        </Button>
      </Box>

      {serverCards.length === 0 ? (
        <Typography variant="body2" color="text.disabled">No servers linked yet.</Typography>
      ) : (
        <Grid container spacing={2}>
          {serverCards.map((g) => (
            <ServerCard
              key={g.id}
              guild={g}
              botName={bot.bot_username}
              statusChip={bot.status === 'active' ? undefined : (STATUS_CHIP[bot.status] || STATUS_CHIP.disabled)}
              count={serverCards.length}
              navigate={navigate}
              onViewPerms={() => setPermsGuild(g)}
              unlinkTitle="Unlink (the bot leaves this server)"
              onUnlink={() => setUnlinkTarget(g)}
              fullAccess={false}
            />
          ))}
        </Grid>
      )}
      <PermissionsDialog guild={permsGuild} onClose={() => setPermsGuild(null)} />

      <ConfirmDialog
        open={!!unlinkTarget} busy={busy} confirmLabel="Unlink"
        title={`Unlink ${unlinkTarget?.name || 'this server'}?`}
        onConfirm={unlink} onClose={() => setUnlinkTarget(null)}
      >
        @{bot.bot_username} leaves this server and stops managing it. The Discord server itself is not touched and its
        settings stay saved. It only remains on your dashboard if the official Guildizer bot is also in it.
      </ConfirmDialog>
    </>
  );
}

const TOKEN_ERRORS = {
  invalid_token: 'Discord rejected that token. Copy it again from the Bot tab (Reset Token if needed).',
  token_belongs_to_different_bot: 'That token belongs to a different bot than this card.',
  bot_already_connected: 'That bot is already connected to another Guildizer account.',
  bot_limit_reached: 'You have reached the custom-bot limit for your account.',
  discord_unreachable: 'Could not reach Discord — try again in a moment.',
  pro_required: 'Custom bots need at least one Pro server.',
};

const tokenErrorMessage = (e) =>
  TOKEN_ERRORS[e?.response?.data?.error] || e?.response?.data?.message || 'Something went wrong — try again.';

function TokenDialog({ open, title, submit, onClose, onDone }) {
  const [token, setToken] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);

  const go = async () => {
    setBusy(true); setErr(null);
    try {
      await submit(token.trim());
      setToken('');
      onDone();
    } catch (e) {
      setErr(tokenErrorMessage(e));
    }
    setBusy(false);
  };

  return (
    <Dialog open={open} onClose={busy ? undefined : onClose} fullWidth maxWidth="sm">
      <DialogTitle>{title}</DialogTitle>
      <DialogContent>
        {err && <Alert severity="error" sx={{ mb: 2 }}>{err}</Alert>}
        <TextField
          autoFocus fullWidth label="Bot token" type="password" value={token}
          onChange={(e) => setToken(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && token.trim() && !busy) { e.preventDefault(); go(); } }}
          helperText="Stored encrypted. Never shown again after save."
        />
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={busy}>Cancel</Button>
        <Button variant="contained" disabled={!token.trim() || busy} onClick={go}>
          {busy ? 'Validating…' : 'Save'}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

export function ConnectWizard({ open, onClose, onConnected }) {
  const [step, setStep] = useState(0);
  const [token, setToken] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const [bot, setBot] = useState(null);
  const [issues, setIssues] = useState(null);
  const [checking, setChecking] = useState(false);

  const reset = () => { setStep(0); setToken(''); setErr(null); setBot(null); setIssues(null); };

  // Re-read the Developer Portal switches after the owner flips them.
  const checkAgain = async () => {
    setChecking(true); setErr(null);
    try {
      const { data } = await guildizerApi.post(`/api/custom-bots/${bot.id}/recheck`);
      setBot(data.bot);
      setIssues(data.setup_issues || null);
    } catch (e) {
      setErr(errMessage(e, "Couldn't reach Discord to check. Try again in a moment."));
    }
    setChecking(false);
  };

  const connect = async () => {
    setBusy(true); setErr(null);
    try {
      const { data } = await guildizerApi.post('/api/custom-bots', { token: token.trim() });
      setBot(data.bot);
      setIssues(data.setup_issues || null);
      setToken('');
      setStep(2);
    } catch (e) {
      setErr(tokenErrorMessage(e));
    }
    setBusy(false);
  };

  const openInvite = async () => {
    try {
      const { data } = await guildizerApi.get(`/api/custom-bots/${bot.id}/invite`);
      window.open(data.invite_url, '_blank', 'noreferrer');
    } catch (e) {
      setErr('Could not get the invite link. Try again in a moment.');
    }
  };

  return (
    <Dialog open={open} onClose={busy ? undefined : () => { reset(); onClose(); }} fullWidth maxWidth="sm">
      <DialogTitle>Connect your own bot</DialogTitle>
      <DialogContent>
        <Stepper activeStep={step} sx={{ mb: 3 }}>
          {['Create the bot', 'Paste its token', 'Invite it'].map((label) => (
            <Step key={label}><StepLabel>{label}</StepLabel></Step>
          ))}
        </Stepper>

        {step === 0 && (
          <Box>
            <Typography variant="body2" component="div" color="text.secondary">
              <ol style={{ margin: 0, paddingLeft: 18, lineHeight: 2 }}>
                <li>
                  Open the{' '}
                  <Link href="https://discord.com/developers/applications" target="_blank" rel="noreferrer">
                    Discord developer portal
                  </Link>{' '}
                  and click <b>New application</b>. The name becomes your bot's brand.
                </li>
                <li>Go to the <b>Bot</b> tab. Set the avatar and username you want.</li>
                <li>
                  On the same tab, turn ON both <b>Server members intent</b> and{' '}
                  <b>Message content intent</b> (under Privileged Gateway Intents).
                </li>
                <li>Press <b>Reset token</b> and copy the token — you'll paste it in the next step.</li>
              </ol>
            </Typography>
          </Box>
        )}

        {step === 1 && (
          <Box>
            {err && <Alert severity="error" sx={{ mb: 2 }}>{err}</Alert>}
            <TextField
              autoFocus fullWidth label="Bot token" type="password" value={token}
              onChange={(e) => setToken(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter' && token.trim() && !busy) { e.preventDefault(); connect(); } }}
              helperText="We validate it with Discord, then store it encrypted. It is never shown again."
            />
          </Box>
        )}

        {step === 2 && bot && (
          <Box>
            {err && <Alert severity="error" sx={{ mb: 2 }}>{err}</Alert>}
            <Alert severity="success" sx={{ mb: 2 }}>
              <b>@{bot.bot_username}</b> is connected and will come online within a minute.
            </Alert>
            <Stack direction="row" spacing={2} mb={1.5}>
              <IntentRow ok={bot.intents_members} label="Server Members intent" />
              <IntentRow ok={bot.intents_message_content} label="Message Content intent" />
            </Stack>
            <SetupIssues
              issues={issues || (bot.intents_ok ? [] : [{
                key: 'intents', title: 'A privileged intent is off',
                fix: 'On the Bot page, turn on Server Members Intent and Message Content Intent, then press Save Changes.',
                url: `https://discord.com/developers/applications/${bot.application_id}/bot`,
              }])}
              checking={checking}
              onCheck={checkAgain}
            />
            <Typography variant="body2" color="text.secondary">
              Last step: invite your bot to your server. The server then automatically switches
              from the official Guildizer bot to yours.
            </Typography>
          </Box>
        )}
      </DialogContent>
      <DialogActions>
        {step === 0 && (
          <>
            <Button onClick={() => { reset(); onClose(); }}>Cancel</Button>
            <Button variant="contained" onClick={() => setStep(1)}>I have my token</Button>
          </>
        )}
        {step === 1 && (
          <>
            <Button onClick={() => setStep(0)} disabled={busy}>Back</Button>
            <Button variant="contained" disabled={!token.trim() || busy} onClick={connect}>
              {busy ? 'Validating…' : 'Connect'}
            </Button>
          </>
        )}
        {step === 2 && (
          <>
            <Button onClick={onConnected}>Done</Button>
            <Button variant="contained" endIcon={<OpenInNew />} onClick={openInvite}>
              Invite to a server
            </Button>
          </>
        )}
      </DialogActions>
    </Dialog>
  );
}
