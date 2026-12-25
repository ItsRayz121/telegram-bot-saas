import React, { useState, useEffect, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Box, Container, Typography, Button, Card, CardContent,
  Chip, CircularProgress, Alert, Dialog, DialogTitle,
  DialogContent, DialogActions, TextField, IconButton,
  Tooltip, Grid, Divider, Stack, LinearProgress,
} from '@mui/material';
import {
  Add, SmartToy, Delete, Refresh, OpenInNew, Groups,
  BarChart, Psychology, Lock,
} from '@mui/icons-material';
import { track } from '../services/analytics';
import { toast } from 'react-toastify';
import { tokenFormatHint } from '../utils/botToken';
import { customBots, telegramGroups as telegramGroupsApi } from '../services/api';
import TopNav from '../components/TopNav';
import PlanGate, { userMeetsPlan } from '../components/PlanGate';
import AppPlatformSwitch from '../components/AppPlatformSwitch';
import HelpTip from '../components/HelpTip';
import UpsellModal from '../components/UpsellModal';
import BotRunPicker from '../components/BotRunPicker';
import CustomBotLifecycleBanner from '../components/CustomBotLifecycleBanner';

function _getUser() {
  try { return JSON.parse(localStorage.getItem('user') || '{}'); } catch { return {}; }
}

// Refusals that a paid plan solves (backend/custom_bot_access.py).
const UPGRADE_CODES = ['PLAN_LIMIT', 'TRIAL_BOT_USED', 'BOT_ALREADY_TRIED', 'CUSTOM_BOT_TRIAL_BLOCKED'];

const BOT_USERNAME = process.env.REACT_APP_BOT_USERNAME || 'telegizer_bot';

function _relativeTime(iso) {
  const diff = Math.floor((Date.now() - new Date(iso).getTime()) / 1000);
  if (diff < 60) return 'just now';
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  if (diff < 604800) return `${Math.floor(diff / 86400)}d ago`;
  return new Date(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

function StatusChip({ status }) {
  const map = {
    active:      { label: 'Active',      color: 'success' },
    idle:        { label: 'Idle',        color: 'default' },
    offline:     { label: 'Offline',     color: 'default' },
    unreachable: { label: 'Unreachable', color: 'error'   },
    // legacy — map gracefully so old API responses never break
    inactive:   { label: 'Offline',  color: 'default' },
    stopped:    { label: 'Offline',  color: 'default' },
    unknown:    { label: 'Active',   color: 'success' },
    recovering: { label: 'Active',   color: 'success' },
    starting:   { label: 'Active',   color: 'success' },
    warning:    { label: 'Active',   color: 'success' },
    error:      { label: 'Unreachable', color: 'error' },
    paused:     { label: 'Paused',      color: 'warning' },
  };
  const { label, color } = map[status] || { label: 'Active', color: 'success' };
  return <Chip label={label} color={color} size="small" />;
}

export default function MyBots() {
  const navigate = useNavigate();
  const [bots, setBots] = useState([]);
  const [officialGroups, setOfficialGroups] = useState([]);
  const [slots, setSlots] = useState(null);   // may this account connect another bot? (backend decides)
  const [loading, setLoading] = useState(true);
  const [addOpen, setAddOpen] = useState(false);
  const [form, setForm] = useState({ bot_token: '' });
  const [validating, setValidating] = useState(false);
  const [preview, setPreview] = useState(null); // bot info from Telegram after validate
  const [adding, setAdding] = useState(false);
  const [addError, setAddError] = useState('');
  const [deleteTarget, setDeleteTarget] = useState(null);
  const [upsellOpen, setUpsellOpen] = useState(false);
  const [upsellMessage, setUpsellMessage] = useState('');
  const [pinging, setPinging] = useState({});   // bot id -> bool

  // Deep-link: bot inbox "Connect Custom Bot" lands here as /my-bots?connect=1 —
  // auto-open the connect dialog, then strip the param so a refresh doesn't reopen it.
  useEffect(() => {
    try {
      const params = new URLSearchParams(window.location.search);
      if (params.get('connect') === '1') {
        setAddOpen(true);
        params.delete('connect');
        const qs = params.toString();
        window.history.replaceState({}, '', window.location.pathname + (qs ? `?${qs}` : ''));
      }
    } catch { /* no-op */ }
  }, []);

  const handlePing = async (bot) => {
    setPinging((m) => ({ ...m, [bot.id]: true }));
    try {
      const res = await customBots.ping(bot.id);
      if (res.data.ok) toast.success(`${res.data.message || `@${res.data.username} is reachable.`}`);
      else toast.error(`${res.data.error || 'Bot is unreachable.'}`);
    } catch (err) {
      toast.error(err?.response?.data?.error || 'Ping failed.');
    } finally {
      setPinging((m) => ({ ...m, [bot.id]: false }));
    }
  };

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [botsRes, groupsRes] = await Promise.all([
        customBots.list(),
        telegramGroupsApi.list(),
      ]);
      setBots(botsRes.data.bots || []);
      setSlots(botsRes.data.slots || null);
      setOfficialGroups((groupsRes.data.groups || []).filter(
        (g) => (g.linked_via_bot_type === 'official' || !g.linked_via_bot_type) && !g.linked_bot_id
      ));
    } catch {
      toast.error('Failed to load bots');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const handleValidate = async () => {
    if (!form.bot_token) return;
    setValidating(true);
    setAddError('');
    setPreview(null);
    try {
      const res = await customBots.validateToken(form.bot_token);
      setPreview(res.data);
    } catch (err) {
      // Never clear the token field on error — user should be able to correct it
      setAddError(err.response?.data?.error || 'Could not verify token. Check your connection and try again.');
    } finally {
      setValidating(false);
    }
  };

  const showUpsell = (message) => {
    setUpsellMessage(message);
    setUpsellOpen(true);
    setAddOpen(false);
  };

  const openConnect = () => {
    if (slots && !slots.ok) showUpsell(slots.message);
    else setAddOpen(true);
  };

  const handleAdd = async () => {
    if (!preview) return;
    setAdding(true);
    setAddError('');
    try {
      const res = await customBots.add({ bot_token: form.bot_token, bot_username: preview.bot_username });
      track('feature_used', { feature: 'custom_bot' });
      if (res.data.bot?.status === 'paused') toast.info(res.data.message);
      else toast.success(`@${preview.bot_username} connected`);
      setAddOpen(false);
      setForm({ bot_token: '' });
      setPreview(null);
      load();
    } catch (err) {
      const errMsg = err.response?.data?.error || 'Failed to connect bot';
      if (UPGRADE_CODES.includes(err.response?.data?.code)) {
        showUpsell(errMsg);
      } else {
        setAddError(errMsg);
      }
    } finally {
      setAdding(false);
    }
  };

  const handleCloseAddDialog = () => {
    if (validating || adding) return;   // a request is in flight: closing now would hide its result
    setAddOpen(false);
    setPreview(null);
    setAddError('');
    // Do NOT clear bot_token so user can re-open and try again
  };

  const handleDelete = async () => {
    if (!deleteTarget) return;
    try {
      await customBots.delete(deleteTarget.id);
      toast.success(`@${deleteTarget.bot_username} disconnected`);
      setDeleteTarget(null);
      load();
    } catch (err) {
      toast.error(err.response?.data?.error || 'Failed to disconnect bot');
    }
  };

  const user = _getUser();

  // Without Pro the gate replaces the page, so the platform switch sits above it. An owner whose
  // plan ended still has their bots: they need this page to move the groups or switch a bot back on.
  if (!userMeetsPlan(user.subscription_tier, 'pro') && bots.length === 0) {
    return (
      <>
        <Box sx={{ px: 2, pt: 2 }}><AppPlatformSwitch section="bots" active="telegram" /></Box>
        {loading
          ? <Box sx={{ px: 2, py: 4 }}><LinearProgress aria-label="Loading your bots" /></Box>
          : <PlanGate plan="pro" userTier={user.subscription_tier} feature="Custom Bots" />}
      </>
    );
  }
  const onTrial = slots?.reason === 'trial' || slots?.reason === 'granted_trial';
  return (
    <>
    <Box sx={{ minHeight: '100vh', bgcolor: 'background.default' }}>
      <TopNav hasSidebar
        breadcrumb={[
          { label: 'Dashboard', path: '/dashboard' },
          { label: 'My Bots' },
        ]}
        actions={
          <Button variant="contained" startIcon={<Add />} size="small" onClick={openConnect}>
            Connect bot
          </Button>
        }
      />

      <Container maxWidth="lg" sx={{ py: { xs: 2.5, md: 4 } }}>
        <AppPlatformSwitch section="bots" active="telegram" />
        {/* Page header */}
        <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 3 }}>
          <Typography variant="h4" fontWeight={600}>My bots</Typography>
          <IconButton aria-label="Refresh" onClick={load} disabled={loading}><Refresh /></IconButton>
        </Box>

        {/* ── Official Telegizer Bot ─────────────────────────────────────────── */}
        <Typography variant="overline" color="text.secondary" sx={{ mb: 1, display: 'block', letterSpacing: 1.5 }}>
          Official Telegizer bot
        </Typography>
        <Card sx={{ mb: 4, border: '1px solid', borderColor: 'success.dark', background: 'rgba(76,195,138,0.05)' }}>
          <CardContent>
            {/* Header row: icon sits beside the title only, so the description,
                stats, and buttons below all use the FULL card width (no indent). */}
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mb: 1 }}>
              <SmartToy sx={{ fontSize: 40, color: 'success.main', flexShrink: 0 }} />
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
                <Typography variant="h6" fontWeight={600}>@{BOT_USERNAME}</Typography>
                <Chip label="Always active" color="success" size="small" />
                <Chip label="Shared" variant="outlined" size="small" />
                <HelpTip title="Official Telegizer bot">
                  One shared bot serving all your linked groups. Automod, verification, custom commands — all managed from your dashboard.
                </HelpTip>
              </Box>
            </Box>

            <Box sx={{ minWidth: 0 }}>

                {/* Stats row */}
                <Grid container spacing={1.5} sx={{ mb: 2 }}>
                  <Grid item xs={6} sm={3}>
                    <Box sx={{ textAlign: 'center', p: 1.5, bgcolor: 'background.default', borderRadius: 2 }}>
                      <Typography variant="h5" fontWeight={600} color="success.main">
                        {loading ? '…' : officialGroups.length}
                      </Typography>
                      <Typography variant="caption" color="text.secondary">Groups linked</Typography>
                    </Box>
                  </Grid>
                  <Grid item xs={6} sm={3}>
                    <Box sx={{ textAlign: 'center', p: 1.5, bgcolor: 'background.default', borderRadius: 2 }}>
                      <Typography variant="h5" fontWeight={600} color="primary.main">
                        {loading ? '…' : officialGroups.filter((g) => g.bot_status === 'active').length}
                      </Typography>
                      <Typography variant="caption" color="text.secondary">Active groups</Typography>
                    </Box>
                  </Grid>
                  <Grid item xs={6} sm={3}>
                    <Box sx={{ textAlign: 'center', p: 1.5, bgcolor: 'background.default', borderRadius: 2 }}>
                      <Typography variant="h5" fontWeight={600} color="info.main">
                        {loading ? '…' : officialGroups.filter((g) => {
                          const p = g.bot_permissions || {};
                          return Object.keys(p).length > 0 && Object.values(p).every(Boolean);
                        }).length}
                      </Typography>
                      <Typography variant="caption" color="text.secondary">Full permissions</Typography>
                    </Box>
                  </Grid>
                  <Grid item xs={6} sm={3}>
                    <Box sx={{ textAlign: 'center', p: 1.5, bgcolor: 'background.default', borderRadius: 2 }}>
                      <Typography variant="h5" fontWeight={600} color="warning.main">
                        {loading ? '…' : officialGroups.filter((g) => {
                          const p = g.bot_permissions || {};
                          return Object.keys(p).length > 0 && !Object.values(p).every(Boolean);
                        }).length}
                      </Typography>
                      <Typography variant="caption" color="text.secondary">Need permissions</Typography>
                    </Box>
                  </Grid>
                </Grid>

                {/* Action buttons — full width on mobile so labels never crowd each other */}
                <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
                  <Button
                    variant="contained"
                    size="small"
                    startIcon={<Groups />}
                    onClick={() => navigate('/groups?bot_type=official')}
                    sx={{ flex: { xs: '1 1 100%', sm: 1 }, minWidth: 0 }}
                  >
                    Manage groups
                  </Button>
                  <Button
                    variant="outlined"
                    size="small"
                    startIcon={<BarChart />}
                    onClick={() => navigate('/official-analytics')}
                    sx={{ flex: 1, minWidth: 0 }}
                  >
                    Analytics
                  </Button>
                  <Button
                    variant="outlined"
                    size="small"
                    endIcon={<OpenInNew />}
                    href={`https://t.me/${BOT_USERNAME}`}
                    target="_blank"
                    rel="noopener noreferrer"
                    sx={{ flex: 1, minWidth: 0 }}
                  >
                    Open bot
                  </Button>
                </Stack>
              </Box>
          </CardContent>
        </Card>

        {/* ── Custom Bots ───────────────────────────────────────────────────── */}
        <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 2 }}>
          <Typography variant="overline" color="text.secondary" sx={{ letterSpacing: 1.5 }}>
            Custom bots{slots?.limit > 0 ? ` · ${slots.used} of ${slots.limit} used` : ''}
          </Typography>
          <Button variant="outlined" size="small" startIcon={<Add />} onClick={openConnect}>
            Connect bot
          </Button>
        </Box>

        {!loading && <BotRunPicker bots={bots} limit={slots?.limit || 0} onSaved={load} />}

        {loading ? (
          <Box sx={{ py: 4 }}><LinearProgress /></Box>
        ) : bots.length === 0 ? (
          <Card sx={{ textAlign: 'center', py: 6 }}>
            <SmartToy sx={{ fontSize: 64, color: 'text.secondary', mb: 2 }} />
            <Typography variant="h6" gutterBottom>No custom bots connected</Typography>
            <Typography variant="body2" color="text.secondary" mb={3}>
              Pro/Enterprise users can connect their own bot for white-label usage.
            </Typography>
            <Button variant="contained" startIcon={<Add />} onClick={openConnect}>
              Connect bot token
            </Button>
          </Card>
        ) : (
          <Grid container spacing={2}>
            {bots.map((bot) => {
              const lastActiveLabel = bot.last_active ? _relativeTime(bot.last_active) : 'Never';
              const healthStatus = bot.health_status || bot.status || 'active';

              return (
                <Grid item xs={12} md={6} key={bot.id}>
                  <Card>
                    <CardContent>
                      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', mb: 1 }}>
                        <Box>
                          <Typography variant="h6" fontWeight={600}>
                            {bot.bot_name || `@${bot.bot_username}`}
                          </Typography>
                          <Typography variant="body2" color="text.secondary">
                            @{bot.bot_username}
                          </Typography>
                          {bot.hub_bot_id && (
                            <Chip
                              icon={<Psychology sx={{ fontSize: '13px !important' }} />}
                              label="Also in Echo"
                              size="small"
                              color="secondary"
                              variant="outlined"
                              sx={{ mt: 0.5, fontSize: '0.7rem' }}
                            />
                          )}
                        </Box>
                        <StatusChip status={healthStatus} />
                      </Box>

                      <Divider sx={{ my: 1.5 }} />

                      {/* Stats */}
                      <Grid container spacing={1} sx={{ mb: 1.5 }}>
                        <Grid item xs={6}>
                          <Typography variant="caption" color="text.secondary">Groups linked</Typography>
                          <Typography variant="body2" fontWeight={600}>
                            {bot.linked_groups_count ?? 0}
                          </Typography>
                        </Grid>
                        <Grid item xs={6}>
                          <Typography variant="caption" color="text.secondary">Last active</Typography>
                          <Typography variant="body2" fontWeight={600}>
                            {lastActiveLabel}
                          </Typography>
                        </Grid>
                        <Grid item xs={6}>
                          <Typography variant="caption" color="text.secondary">Added</Typography>
                          <Typography variant="body2" fontWeight={600}>
                            {new Date(bot.created_at).toLocaleDateString()}
                          </Typography>
                        </Grid>
                        <Grid item xs={6}>
                          <Typography variant="caption" color="text.secondary">Status</Typography>
                          <Typography variant="body2" fontWeight={600} color={
                            healthStatus === 'active' ? 'success.main' :
                            healthStatus === 'unreachable' ? 'error.main' :
                            healthStatus === 'paused' ? 'warning.main' : 'text.secondary'
                          }>
                            {healthStatus === 'active' ? 'Active' :
                             healthStatus === 'idle' ? 'Idle' :
                             healthStatus === 'offline' ? 'Offline' :
                             healthStatus === 'unreachable' ? 'Unreachable' :
                             healthStatus === 'paused' ? 'Paused' : 'Active'}
                          </Typography>
                        </Grid>
                      </Grid>

                      {healthStatus === 'unreachable' && (
                        <Alert severity="error" sx={{ mb: 1.5, py: 0.5 }}>
                          Bot hasn't been active in over 30 days. Check your token is still valid.
                        </Alert>
                      )}

                      <CustomBotLifecycleBanner
                        bot={bot}
                        userTier={user.subscription_tier}
                        onReactivated={load}
                      />

                      {/* Actions */}
                      <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
                        <Button
                          size="small"
                          variant="contained"
                          startIcon={<Groups />}
                          onClick={() => navigate(`/groups?bot_id=${bot.id}`)}
                          sx={{ flex: 1 }}
                        >
                          Groups
                        </Button>
                        <Button
                          size="small"
                          variant="outlined"
                          startIcon={pinging[bot.id]
                            ? <CircularProgress size={14} />
                            : <Refresh />}
                          disabled={!!pinging[bot.id]}
                          onClick={() => handlePing(bot)}
                          sx={{ flex: 1 }}
                        >
                          {pinging[bot.id] ? 'Pinging…' : 'Ping'}
                        </Button>
                        <Button
                          size="small"
                          variant="outlined"
                          endIcon={<OpenInNew />}
                          href={`https://t.me/${bot.bot_username}`}
                          target="_blank"
                          rel="noopener noreferrer"
                          sx={{ flex: 1 }}
                        >
                          Open
                        </Button>
                        <Tooltip title="Disconnect bot">
                          <IconButton size="small" color="error" onClick={() => setDeleteTarget(bot)}>
                            <Delete fontSize="small" />
                          </IconButton>
                        </Tooltip>
                      </Stack>
                    </CardContent>
                  </Card>
                </Grid>
              );
            })}
          </Grid>
        )}
      </Container>

      {/* Connect bot dialog — two-step: validate → preview → save */}
      <Dialog open={addOpen} onClose={handleCloseAddDialog} maxWidth="sm" fullWidth>
        <DialogTitle>Connect your own bot</DialogTitle>
        <DialogContent sx={{ pt: '16px !important' }}>
          <Alert severity="info" sx={{ mb: 2 }}>
            <strong>1.</strong> Open <strong>@BotFather</strong> in Telegram and send <code>/newbot</code>.{' '}
            <strong>2.</strong> Copy the token it replies with.{' '}
            <strong>3.</strong> Paste it below and verify.
            Your token is encrypted and never exposed.
          </Alert>

          {onTrial && (
            <Alert severity="warning" sx={{ mb: 2 }}>
              {slots.reconnect_only
                ? 'Your trial’s custom bot is already chosen. You can reconnect that same bot here; another bot needs Pro.'
                : 'Your trial includes one custom bot, and you can’t swap it for another one later. Connect the bot you want to keep.'}
            </Alert>
          )}

          {addError && (
            <Alert severity="error" sx={{ mb: 2 }}>{addError}</Alert>
          )}

          {/* Step 1 — enter token */}
          <TextField
            fullWidth
            label="Bot token"
            value={form.bot_token}
            onChange={(e) => {
              setForm({ bot_token: e.target.value.trim() });
              setPreview(null);   // reset preview if token changes
              setAddError('');
            }}
            placeholder="1234567890:AAAA..."
            type="text"
            autoComplete="off"
            inputProps={{ spellCheck: false, autoCapitalize: 'none', autoCorrect: 'off', 'aria-describedby': 'bot-token-help' }}
            error={Boolean(tokenFormatHint(form.bot_token))}
            helperText={tokenFormatHint(form.bot_token) || 'Nothing is saved until you press Connect Bot.'}
            FormHelperTextProps={{ id: 'bot-token-help' }}
            onKeyDown={(e) => { if (e.key === 'Enter' && !preview && form.bot_token && !validating) { e.preventDefault(); handleValidate(); } }}
            sx={{ mb: 2 }}
            disabled={validating || adding}
          />

          {/* Security disclosure */}
          <Box sx={{ display: 'flex', alignItems: 'flex-start', gap: 0.75, mb: 2, p: 1.25, bgcolor: 'rgba(255,255,255,0.03)', borderRadius: 1.5, border: '1px solid', borderColor: 'divider' }}>
            <Lock sx={{ fontSize: 13, color: 'text.disabled', mt: 0.1, flexShrink: 0 }} />
            <Typography variant="caption" color="text.disabled" lineHeight={1.5}>
              Your token is encrypted with AES-256 before storage. We never log or display it in plaintext.
              Revoke access at any time by regenerating your token in @BotFather.
            </Typography>
          </Box>

          {/* Step 2 — preview after validation */}
          {preview && (
            <Alert severity="success" sx={{ mb: 2 }} role="status">
              <Typography variant="body2" fontWeight={600}>Token accepted by Telegram. The bot is not connected yet. Press Connect bot to save it</Typography>
              <Typography variant="body2">Name: <strong>{preview.bot_name}</strong></Typography>
              <Typography variant="body2">Username: <strong>@{preview.bot_username}</strong></Typography>
              {!preview.can_join_groups && (
                <Typography variant="body2" color="warning.main" mt={0.5}>
                  This bot cannot join groups. Enable "Allow Groups &amp; Channels" in @BotFather settings.
                </Typography>
              )}
            </Alert>
          )}
        </DialogContent>
        <DialogActions>
          <Button onClick={handleCloseAddDialog} disabled={validating || adding}>Cancel</Button>

          {/* Show Verify button until preview is ready */}
          {!preview ? (
            <Button
              variant="contained"
              onClick={handleValidate}
              disabled={validating || !form.bot_token}
            >
              {validating ? <><CircularProgress size={16} sx={{ mr: 1 }} color="inherit" />Verifying…</> : 'Verify token'}
            </Button>
          ) : (
            <Button
              variant="contained"
              color="success"
              onClick={handleAdd}
              disabled={adding}
            >
              {adding ? <><CircularProgress size={16} sx={{ mr: 1 }} color="inherit" />Connecting…</> : 'Connect bot'}
            </Button>
          )}
        </DialogActions>
      </Dialog>

      {/* Disconnect confirm */}
      <Dialog open={!!deleteTarget} onClose={() => setDeleteTarget(null)} fullWidth maxWidth="xs">
        <DialogTitle>Disconnect bot?</DialogTitle>
        <DialogContent>
          <Typography>
            Disconnect <strong>@{deleteTarget?.bot_username}</strong>? It stops working in its groups, and
            their settings, members and scheduled posts for this bot are deleted. This cannot be undone.
          </Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mt: 1.5 }}>
            {onTrial && 'Your trial covers this bot only, so disconnecting it does not free a place for another one. '}
            To keep the settings, move the groups to @{BOT_USERNAME} first.
          </Typography>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setDeleteTarget(null)}>Cancel</Button>
          <Button onClick={() => navigate(`/dashboard/bots/${deleteTarget.id}/lifecycle`)}>Move groups first</Button>
          <Button variant="contained" color="error" onClick={handleDelete}>Disconnect</Button>
        </DialogActions>
      </Dialog>
      <UpsellModal
        open={upsellOpen}
        onClose={() => setUpsellOpen(false)}
        feature="custom_bot"
        limitMessage={upsellMessage}
      />
    </Box>
    </>
  );
}

