import React, { useEffect, useState, useMemo } from 'react';
import {
  Box, Grid, Typography, Switch, FormControlLabel, TextField,
  MenuItem, Button, Chip, CircularProgress, Alert,
  Snackbar, Stack, IconButton,
} from '@mui/material';
import { Add, Delete } from '@mui/icons-material';
import { MessagePreview, PreviewPanel } from '../../../components/preview/MessagePreview';
import { toast } from 'react-toastify';
import { useSearchParams } from 'react-router-dom';
import guildizerApi from '../../../services/guildizerApi';
import GuildizerCollapsibleCard from '../../../components/guildizer/GuildizerCollapsibleCard';
import { useSaveBar } from './saveBar';
import { CreateRoleDialog } from './RoleHub';
import GuildizerCommandCard, { GZ_LEVELING_COMMANDS } from '../../../components/guildizer/GuildizerCommandCard';
import HelpTip from '../../../components/HelpTip';
import BotAccessBanner from '../BotAccessBanner';
import BotAvatar, { useBotIdentity } from '../../../components/BotAvatar';
import Streaks from '../../../components/streaks/Streaks';

const TEXT_TYPES = new Set([0, 5]);
const PENALTY_ROWS = [['warn', 'Warn'], ['timeout', 'Timeout'], ['kick', 'Kick'], ['ban', 'Ban']];
const PENALTY_MODES = [['none', 'None'], ['fixed', 'Fixed XP'], ['percent', '% of XP'], ['reset', 'Reset to 0']];
// Mirrors backend leveling.compute_penalty (display only; the server computes the real debit).
const penaltyPreview = (xp, mode, v) => {
  if (mode === 'reset') return xp;
  if (mode === 'percent') return Math.min(xp, Math.floor((xp * Math.min(100, v) + 50) / 100));
  return Math.min(xp, v);
};
const VOICE_TYPE = 2;

// What /rank looks like with the chosen colours (sample member, display only).
function RankCardPreview({ card }) {
  const start = card.bg_color_start || '#1a1a2e';
  const end = card.bg_color_end || '#16213e';
  const accent = card.accent_color || '#5865F2';
  const bot = useBotIdentity();
  return (
    <Box data-testid="rank-card-preview"
      style={{ background: `linear-gradient(135deg, ${start}, ${end})` }}
      sx={{ borderRadius: 2, p: 1.5, display: 'flex', alignItems: 'center', gap: 1.5, color: '#fff', maxWidth: 420 }}>
      <BotAvatar name={bot.name || 'Guildizer'} src={bot.avatar} size={44} />
      <Box sx={{ flex: 1, minWidth: 0 }}>
        <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 1 }}>
          <Typography variant="body2" fontWeight={700} noWrap>alex</Typography>
          <Typography variant="caption" sx={{ opacity: 0.85, whiteSpace: 'nowrap' }}>Level 7 · #3</Typography>
        </Box>
        <Box sx={{ mt: 0.75, height: 8, borderRadius: 4, bgcolor: 'rgba(255,255,255,0.15)', overflow: 'hidden' }}>
          <Box style={{ background: accent }} sx={{ width: '64%', height: '100%', borderRadius: 4 }} />
        </Box>
        <Typography variant="caption" sx={{ opacity: 0.75 }}>64 / 100 XP</Typography>
      </Box>
    </Box>
  );
}

export default function LevelingTab({ guildId, channels = [], roles = [], onOpenDigest }) {
  const streaksApi = useMemo(() => {
    const url = `/api/guilds/${guildId}/streaks`;
    return { get: () => guildizerApi.get(url), save: (body) => guildizerApi.put(url, body) };
  }, [guildId]);
  const [cfg, setCfg] = useState(null);
  const [orig, setOrig] = useState(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState(null);
  const [sampleXp, setSampleXp] = useState(200);
  const [createFor, setCreateFor] = useState(null);     // milestone index awaiting a new role
  const [extraRoles, setExtraRoles] = useState([]);       // roles created here, before the page re-syncs
  const [safeIds, setSafeIds] = useState(null);          // role ids the server says are safe to auto-assign

  const textChannels = channels.filter((c) => TEXT_TYPES.has(c.type));
  const voiceChannels = channels.filter((c) => c.type === VOICE_TYPE);
  const assignableRoles = roles.filter((r) => !r.managed && r.name !== '@everyone');
  const allRoles = [...assignableRoles, ...extraRoles.filter((x) => !assignableRoles.some((r) => r.id === x.id))];
  const rewardRoles = safeIds ? allRoles.filter((r) => safeIds.has(r.id) || extraRoles.some((x) => x.id === r.id)) : allRoles;
  const [, setParams] = useSearchParams();
  const roleName = (id) => allRoles.find((r) => r.id === id)?.name || id;

  useEffect(() => {
    // Which roles are safe to hand out automatically (no moderation/management permissions).
    guildizerApi.get(`/api/guilds/${guildId}/roles/overview`)
      .then(({ data }) => setSafeIds(new Set(data.roles.filter((r) => r.assignable).map((r) => r.id))))
      .catch(() => setSafeIds(null));
  }, [guildId]);

  useEffect(() => {
    guildizerApi.get(`/api/guilds/${guildId}/leveling`)
      .then((s) => { setCfg(s.data); setOrig(JSON.stringify(s.data)); })
      .catch(() => setError('Failed to load leveling.'))
      .finally(() => setLoading(false));
  }, [guildId]);

  const set = (patch) => setCfg((c) => ({ ...c, ...patch }));
  const setL2 = (patch) => setCfg((c) => ({ ...c, leveling2: { ...c.leveling2, ...patch } }));
  const setVoice = (patch) => setCfg((c) => ({ ...c, voice: { ...c.voice, ...patch } }));

  async function save() {
    setSaving(true); setError(null);
    try { const armed = ['warn', 'timeout', 'kick', 'ban'].some((k) => cfg.leveling2?.[`penalty_${k}_mode`] === 'reset');
      const { data } = await guildizerApi.put(`/api/guilds/${guildId}/leveling`, armed ? { ...cfg, confirm_reset: true } : cfg); setCfg(data); setOrig(JSON.stringify(data)); setSaved(true); }
    catch (e) {
      setError(e?.response?.data?.error === 'role_not_assignable'
        ? 'A milestone uses a role with moderation or management permissions. Pick a plain role instead.'
        : 'Save failed.');
    } finally { setSaving(false); }
  }

  const dirty = useMemo(() => cfg != null && orig != null && JSON.stringify(cfg) !== orig, [cfg, orig]);
  const sb = useSaveBar({ save, dirty, saving });

  if (loading) return <Box sx={{ display: 'grid', placeItems: 'center', py: 4 }}><CircularProgress /></Box>;
  if (!cfg) return <Alert severity="warning">{error || 'No settings.'}</Alert>;

  const l2 = cfg.leveling2 || {};
  const rewards = l2.role_rewards || [];
  const numL2 = (label, key, max = 1000) => (
    <TextField type="number" size="small" margin="dense" fullWidth label={label}
      value={l2[key] ?? 0} inputProps={{ min: 0, max }} onChange={(e) => setL2({ [key]: Number(e.target.value) })} />
  );

  return (
    <Grid container spacing={1.5}>
      <Grid item xs={12}>
        <GuildizerCollapsibleCard id="members.leveling.xp_level_system" status={!!cfg.levels_enabled} title="XP & level system"
          action={<Button size="small" onClick={() => setParams({ tab: 'Analytics', sub: 'Leaderboard' })}>Leaderboard</Button>}>
          <FormControlLabel control={<Switch checked={cfg.levels_enabled} onChange={(e) => set({ levels_enabled: e.target.checked })} />} label="Award XP for chatting (100 XP per level)" />
          <TextField type="number" size="small" margin="dense" fullWidth label="XP per message"
            value={cfg.xp_per_message} inputProps={{ min: 0, max: 1000 }} onChange={(e) => set({ xp_per_message: Number(e.target.value) })} />
          <TextField type="number" size="small" margin="dense" fullWidth label="Cooldown between awards (seconds)"
            value={cfg.xp_cooldown_seconds} inputProps={{ min: 0, max: 3600 }} onChange={(e) => set({ xp_cooldown_seconds: Number(e.target.value) })} />
          {numL2('XP per reaction received (0 = off)', 'xp_per_reaction')}
          {numL2('Reaction XP cooldown (seconds)', 'reaction_cooldown_seconds', 3600)}
          <FormControlLabel control={<Switch checked={cfg.announce_level_up} onChange={(e) => set({ announce_level_up: e.target.checked })} />} label="Announce level-ups" />
          <FormControlLabel
            control={<Switch checked={!!l2.ai_levelup} onChange={(e) => setL2({ ai_levelup: e.target.checked })} />}
            label={(
              <Stack direction="row" spacing={1} alignItems="center">
                <span>AI level-up line</span>
                <Chip label="Pro" color="primary" size="small" sx={{ height: 18, fontSize: '0.6875rem', fontWeight: 600 }} />
                <HelpTip title="AI level-up line">Adds a fresh AI congratulations sentence under the level-up message.</HelpTip>
              </Stack>
            )}
          />
          <TextField select size="small" margin="dense" fullWidth label="Announce in channel"
            value={cfg.levelup_channel_id || ''} onChange={(e) => set({ levelup_channel_id: e.target.value || null })}>
            <MenuItem value="">— same channel as message —</MenuItem>
            {textChannels.map((c) => <MenuItem key={c.id} value={c.id}># {c.name}</MenuItem>)}
          </TextField>
          <TextField size="small" margin="dense" fullWidth label="Level-up message" placeholder="🎉 {user} reached level {level}!"
            value={cfg.levelup_message} inputProps={{ maxLength: 1000 }} onChange={(e) => set({ levelup_message: e.target.value })}
            helperText="Placeholders: {user} {username} {level}" />
          {/* Preview only: mirrors leveling.render_levelup. Nothing is posted. */}
          <PreviewPanel label="Preview level-up message">
            <MessagePreview platform="discord" syntax="single" kind="level-up message" botName="Guildizer"
              vars={{ user: '<@123456789012345678>', username: 'alex', level: '7' }}
              text={cfg.levelup_message || '\u{1F389} {user} reached **level {level}**!'}
              destination={cfg.levelup_channel_id ? 'The chosen announce channel' : 'The channel where the member levelled up'}
              notes={[
                ...(cfg.announce_level_up === false ? ['Level-up announcements are switched off, so this message is not posted.'] : []),
                ...(l2.ai_levelup ? ['A short AI congratulations line is added under this message; it is not part of this preview.'] : []),
                ...(l2.levelup_delete_after_seconds ? [`The message is deleted after ${l2.levelup_delete_after_seconds} seconds.`] : []),
              ]} />
          </PreviewPanel>
          {numL2('Delete level-up message after (seconds, 0 = keep)', 'levelup_delete_after_seconds', 86400)}
          <TextField
            select size="small" margin="dense" fullWidth
            label="Channels where /rank & /leaderboard work"
            value={l2.command_channel_ids || []}
            SelectProps={{
              multiple: true,
              renderValue: (sel) => (sel && sel.length)
                ? `${sel.length} channel${sel.length > 1 ? 's' : ''}`
                : 'All channels',
            }}
            onChange={(e) => setL2({
              command_channel_ids: typeof e.target.value === 'string'
                ? e.target.value.split(',')
                : e.target.value,
            })}
            helperText="Empty = every channel.">
            {textChannels.map((c) => <MenuItem key={c.id} value={c.id}># {c.name}</MenuItem>)}
          </TextField>
        </GuildizerCollapsibleCard>
      </Grid>

      <Grid item xs={12}>
        <GuildizerCollapsibleCard id="members.leveling.xp_penalties" title="XP penalties"
          help="XP removed for each moderation action. XP never drops below 0 and earned roles are kept. One action costs one deduction: a warning that escalates to a timeout, kick or ban is charged only that penalty. The preview uses the sample XP below; percent rounds half up.">
          <Box sx={{ display: 'grid', gap: 1 }}>
            {PENALTY_ROWS.map(([kind, label]) => {
              const mode = l2[`penalty_${kind}_mode`] || 'fixed';
              const val = l2[`penalty_${kind}`] ?? 0;
              const eff = mode === 'fixed' && !val ? 'none' : mode;
              const hasAmount = eff === 'fixed' || eff === 'percent';
              return (
                <Box key={kind} data-testid="penalty-row" sx={{
                  display: 'grid', alignItems: 'center', gap: 1, p: 1, borderRadius: 2, border: 1, borderColor: 'divider',
                  gridTemplateColumns: { xs: '64px minmax(0,1fr) 72px', sm: '96px minmax(0,1fr) 110px 80px' },
                }}>
                  <Typography variant="body2" fontWeight={600}>{label}</Typography>
                  <TextField select size="small" label="Mode" value={eff === 'none' ? 'none' : mode} fullWidth
                    onChange={(e) => {
                      const m = e.target.value;
                      if (m === 'reset' && !window.confirm(`Reset a member's XP to zero every time they get a ${label.toLowerCase()}? This is severe.`)) return;
                      setL2({
                        [`penalty_${kind}_mode`]: m === 'none' ? 'fixed' : m,
                        // a leftover fixed amount (e.g. 500) must not become "100 %" when the mode flips to percent
                        ...(m === 'none' ? { [`penalty_${kind}`]: 0 } : {}),
                        ...(m === 'percent' ? { [`penalty_${kind}`]: val >= 1 && val <= 100 ? val : 10 } : {}),
                      });
                    }}>
                    {PENALTY_MODES.map(([v, l]) => <MenuItem key={v} value={v}>{l}</MenuItem>)}
                  </TextField>
                  <Box sx={{ gridColumn: { xs: '2 / 3', sm: 'auto' }, gridRow: { xs: 2, sm: 'auto' } }}>
                    {hasAmount && (
                      <TextField type="number" size="small" fullWidth label={eff === 'percent' ? '%' : 'XP'} value={val}
                        inputProps={{ min: 0, max: eff === 'percent' ? 100 : 10000 }}
                        onChange={(e) => setL2({ [`penalty_${kind}`]: Math.max(0, Math.min(eff === 'percent' ? 100 : 10000, Number(e.target.value))) })} />
                    )}
                  </Box>
                  <Typography variant="body2" color={eff === 'none' ? 'text.disabled' : 'error.light'} textAlign="right"
                    sx={{ gridColumn: { xs: '3 / 4', sm: 'auto' }, gridRow: { xs: 1, sm: 'auto' } }}>
                    {eff === 'none' ? '—' : `−${penaltyPreview(sampleXp, eff, val)} XP`}
                  </Typography>
                </Box>
              );
            })}
          </Box>
          <TextField type="number" size="small" label="Sample member XP" value={sampleXp} sx={{ width: 170, mt: 1.5 }}
            inputProps={{ min: 0, max: 1000000 }} onChange={(e) => setSampleXp(Math.max(0, Number(e.target.value)))} />
        </GuildizerCollapsibleCard>
      </Grid>

      {/* Rank Card Style sits before Level → role rewards to match Telegizer's XP card order. */}
      <Grid item xs={12}>
        <GuildizerCollapsibleCard id="members.leveling.rank_card_style" title="Rank card style"
          help="Colours for the image /rank shows: a gradient background and an accent XP bar.">
          <RankCardPreview card={l2.rank_card || {}} />
          <Grid container spacing={1.5} sx={{ mt: 0.5 }}>
            {[
              ['Background start', 'bg_color_start', '#1a1a2e'],
              ['Background end', 'bg_color_end', '#16213e'],
              ['Accent', 'accent_color', '#5865F2'],
            ].map(([label, key, fallback]) => (
              <Grid item xs={4} key={key}>
                <Typography variant="caption" color="text.secondary" display="block" mb={0.5}>{label}</Typography>
                <input type="color" value={(l2.rank_card || {})[key] || fallback}
                  onChange={(e) => setL2({ rank_card: { ...(l2.rank_card || {}), [key]: e.target.value } })}
                  style={{ width: '100%', height: 40, borderRadius: 8, border: '1px solid #323338', cursor: 'pointer', background: 'transparent' }} />
              </Grid>
            ))}
          </Grid>
        </GuildizerCollapsibleCard>
      </Grid>

      <Grid item xs={12}>
        <GuildizerCollapsibleCard id="members.leveling.level_role_rewards" title="Level → role milestones"
          help="Each rank is a Discord role given once when a member reaches the level. Set it by level or by XP: 100 XP per level, so level N starts at (N − 1) × 100 XP and an XP value is rounded down to its level. Guildizer's role must sit above any role it gives. Roles with moderation or management permissions can't be used. XP penalties never remove an earned rank.">
          <BotAccessBanner guildId={guildId} show="roles" />
          {rewards.map((r, i) => {
            const upd = (patch) => setL2({ role_rewards: rewards.map((x, j) => (j === i ? { ...x, ...patch } : x)) });
            const next = rewards[i + 1];
            return (
              <Box key={i} data-testid="milestone-row" sx={{
                display: 'grid', alignItems: 'center', gap: 1, mb: 1, p: 1, borderRadius: 2, border: 1, borderColor: 'divider',
                gridTemplateColumns: { xs: 'minmax(0,1fr) minmax(0,1fr) 36px', sm: 'minmax(0,1fr) minmax(0,1fr) minmax(0,2fr) auto 36px' },
              }}>
                {/* Level and XP are the same thing on the fixed curve (100 XP per level): edit either. */}
                <TextField type="number" size="small" label="Level" value={r.level}
                  inputProps={{ min: 1, max: 1000 }}
                  onChange={(e) => upd({ level: Math.max(1, Math.min(1000, Number(e.target.value) || 1)) })} />
                <TextField type="number" size="small" label="XP" key={`xp-${r.level}`}
                  defaultValue={((Number(r.level) || 1) - 1) * 100}
                  inputProps={{ min: 0, max: 99900, step: 100, 'aria-label': `XP for milestone ${i + 1}` }}
                  onBlur={(e) => upd({ level: Math.max(1, Math.min(1000, Math.floor((Number(e.target.value) || 0) / 100) + 1)) })}
                  onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.querySelector('input')?.blur(); }} />
                <IconButton aria-label="Delete milestone" size="small" onClick={() => setL2({ role_rewards: rewards.filter((_, j) => j !== i) })}
                  sx={{ gridColumn: { xs: '3 / 4', sm: '5 / 6' }, gridRow: 1 }}>
                  <Delete fontSize="small" />
                </IconButton>
                <TextField select size="small" label="Role" value={r.role_id || ''} fullWidth
                  sx={{ gridColumn: { xs: '1 / 3', sm: '3 / 4' }, gridRow: { xs: 2, sm: 1 }, minWidth: 0 }}
                  onChange={(e) => upd({ role_id: e.target.value })}>
                  {rewardRoles.map((ar) => <MenuItem key={ar.id} value={ar.id}>{ar.name}</MenuItem>)}
                  {r.role_id && !rewardRoles.some((ar) => ar.id === r.role_id) && (
                    <MenuItem value={r.role_id}>{roleName(r.role_id)}</MenuItem>
                  )}
                </TextField>
                <Button size="small" onClick={() => setCreateFor(i)}
                  sx={{ whiteSpace: 'nowrap', gridColumn: { xs: '3 / 4', sm: '4 / 5' }, gridRow: { xs: 2, sm: 1 }, minWidth: 0, px: { xs: 0.5, sm: 1 } }}>
                  New
                </Button>
                {next && next.level <= r.level && (
                  <Typography variant="caption" color="warning.main" sx={{ gridColumn: '1 / -1' }}>Levels should increase down the list.</Typography>
                )}
              </Box>
            );
          })}
          <TextField select size="small" label="When a higher rank is earned" value={l2.role_reward_mode || 'stack'} sx={{ mt: 0.5, mb: 1, minWidth: 260 }}
            onChange={(e) => setL2({ role_reward_mode: e.target.value })}
            helperText={(l2.role_reward_mode || 'stack') === 'replace' ? 'Lower ladder roles are removed (only ones on this ladder).' : 'Keep every rank earned so far.'}>
            <MenuItem value="stack">Keep earlier ranks</MenuItem>
            <MenuItem value="replace">Replace with the new rank</MenuItem>
          </TextField>
          <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
            <Button size="small" startIcon={<Add />}
              disabled={rewards.length >= 20 || rewardRoles.length === 0}
              onClick={() => setL2({ role_rewards: [...rewards, { level: (rewards[rewards.length - 1]?.level || 0) + 5, role_id: rewardRoles[0]?.id }] })}>
              Add milestone
            </Button>
            {rewards.length > 0 && (
              <Button size="small" variant="outlined"
                onClick={() => guildizerApi.post(`/api/guilds/${guildId}/leveling/resync-roles`)
                  .then(() => toast.success('Checking every member against the ladder. Missing roles are granted within a few minutes.'))
                  .catch(() => toast.error('Save the ladder first, then try again.'))}>
                Sync roles for existing members
              </Button>
            )}
            {rewards.length === 0 && (
              <Button size="small" variant="outlined" disabled={rewardRoles.length === 0}
                onClick={() => setL2({
                  // Starter tiers. Each row defaults to your first role: pick or create the matching role, then Save.
                  role_rewards: [1, 5, 10, 20, 30, 40, 50, 60, 75, 100]
                    .map((level) => ({ level, role_id: rewardRoles[0]?.id })),
                })}>
                Load 10-level template
              </Button>
            )}
          </Stack>
          {rewards.length === 0 && rewardRoles.length === 0 && (
            <Typography variant="caption" color="text.secondary" display="block" mt={1}>
              No safe roles yet — use <b>New role</b> on a milestone, or create roles in your server first.
            </Typography>
          )}
          <CreateRoleDialog guildId={guildId} open={createFor != null} onClose={() => setCreateFor(null)}
            onCreated={(role, existed) => {
              setExtraRoles((er) => [...er.filter((x) => x.id !== role.id), role]);
              if (createFor != null) setL2({ role_rewards: rewards.map((x, j) => (j === createFor ? { ...x, role_id: role.id } : x)) });
              if (existed) setCreateFor(null);
            }} />
        </GuildizerCollapsibleCard>
      </Grid>

      <Grid item xs={12}>
        <GuildizerCollapsibleCard id="members.leveling.voice" title="Voice"
          help="Voice XP is given every 5 minutes to members active in voice. The AFK channel, deafened members and near-empty channels don't count. Needs XP turned on above.">
          <Grid container spacing={1}>
            <Grid item xs={6}>
              <TextField type="number" size="small" margin="dense" fullWidth label="XP / minute"
                value={cfg.voice?.xp_per_minute ?? 0} inputProps={{ min: 0, max: 100 }}
                helperText="0 = off"
                onChange={(e) => setVoice({ xp_per_minute: Number(e.target.value) })} />
            </Grid>
            <Grid item xs={6}>
              <TextField type="number" size="small" margin="dense" fullWidth label="Min. people"
                value={cfg.voice?.min_humans ?? 2} inputProps={{ min: 1, max: 20 }}
                onChange={(e) => setVoice({ min_humans: Number(e.target.value) })} />
            </Grid>
          </Grid>
          <Box sx={{ display: 'flex', alignItems: 'center' }}>
            <FormControlLabel sx={{ mr: 0 }} control={<Switch checked={!!cfg.voice?.j2c_enabled} onChange={(e) => setVoice({ j2c_enabled: e.target.checked })} />}
              label="Join-to-create rooms" />
            <HelpTip title="Join-to-create rooms">Members who join the lobby get their own temporary voice room, deleted when empty. Needs Manage Channels and Move Members.</HelpTip>
          </Box>
          <TextField select size="small" margin="dense" fullWidth label="Lobby voice channel"
            value={cfg.voice?.j2c_lobby_channel_id || ''} onChange={(e) => setVoice({ j2c_lobby_channel_id: e.target.value || null })}>
            <MenuItem value="">— pick a voice channel —</MenuItem>
            {voiceChannels.map((c) => <MenuItem key={c.id} value={c.id}>🔊 {c.name}</MenuItem>)}
          </TextField>
          <TextField size="small" margin="dense" fullWidth label="Room name template" placeholder="{user}'s room"
            value={cfg.voice?.j2c_name_template ?? ''} inputProps={{ maxLength: 100 }}
            onChange={(e) => setVoice({ j2c_name_template: e.target.value })}
            helperText="Placeholder: {user}" />
          <TextField type="number" size="small" margin="dense" fullWidth label="Room user limit (0 = no limit)"
            value={cfg.voice?.j2c_user_limit ?? 0} inputProps={{ min: 0, max: 99 }}
            onChange={(e) => setVoice({ j2c_user_limit: Number(e.target.value) })} />
        </GuildizerCollapsibleCard>
      </Grid>


      <Grid item xs={12}>
        <Streaks api={streaksApi} Card={GuildizerCollapsibleCard} withTimezone onOpenDigest={onOpenDigest} />
      </Grid>

      <Grid item xs={12}>
        <GuildizerCommandCard
          id="members.leveling.command_management"
          guildId={guildId}
          only={GZ_LEVELING_COMMANDS}
          accessLabel={(row) => ((row.command === '/rank' || row.command === '/leaderboard') && (l2.command_channel_ids || []).length
            ? `In ${l2.command_channel_ids.length} channel${l2.command_channel_ids.length > 1 ? 's' : ''}`
            : '')}
        />
      </Grid>

      {!sb && (
        <Grid item xs={12} sx={{ display: 'flex', justifyContent: 'flex-end', gap: 2, alignItems: 'center' }}>
          {error && <Alert severity="error" sx={{ py: 0 }}>{error}</Alert>}
          <Button variant="contained" onClick={save} disabled={saving || !dirty}>{saving ? 'Saving…' : dirty ? 'Save changes' : 'Saved'}</Button>
        </Grid>
      )}
      {sb && error && <Grid item xs={12}><Alert severity="error">{error}</Alert></Grid>}

      <Snackbar open={saved} autoHideDuration={2500} onClose={() => setSaved(false)} message="Saved"
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }} />
    </Grid>
  );
}
