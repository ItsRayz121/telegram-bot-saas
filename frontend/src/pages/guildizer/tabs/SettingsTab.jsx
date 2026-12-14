import React, { useEffect, useState, useMemo } from 'react';
import {
  Box, Grid, Typography, Switch, FormControlLabel,
  TextField, MenuItem, Button, Chip, CircularProgress, Alert, Snackbar,
} from '@mui/material';
import guildizerApi from '../../../services/guildizerApi';
import GuildizerCollapsibleCard from '../../../components/guildizer/GuildizerCollapsibleCard';
import { useSaveBar } from './saveBar';
import { MessagePreview, PreviewPanel } from '../../../components/preview/MessagePreview';
import { DISCORD_VARS, fillTemplate, linkChannelNames } from '../../../components/preview/previewText';

const TEXT_TYPES = new Set([0, 5]);

export default function SettingsTab({ guildId, channels = [], roles = [] }) {
  const [cfg, setCfg] = useState(null);
  const [orig, setOrig] = useState(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState(null);

  const textChannels = channels.filter((c) => TEXT_TYPES.has(c.type));
  const assignableRoles = roles.filter((r) => r.name !== '@everyone' && !r.managed);

  useEffect(() => {
    guildizerApi.get(`/api/guilds/${guildId}/settings`)
      .then(({ data }) => { setCfg(data); setOrig(JSON.stringify(data)); })
      .catch(() => setError('Failed to load settings.'))
      .finally(() => setLoading(false));
  }, [guildId]);

  const set = (patch) => setCfg((c) => ({ ...c, ...patch }));
  const setW2 = (patch) => setCfg((c) => ({ ...c, welcome2: { ...c.welcome2, ...patch } }));
  const toggleRole = (id) => {
    const has = cfg.autorole_ids.includes(id);
    set({ autorole_ids: has ? cfg.autorole_ids.filter((r) => r !== id) : [...cfg.autorole_ids, id] });
  };

  async function save() {
    setSaving(true); setError(null);
    try {
      const { data } = await guildizerApi.put(`/api/guilds/${guildId}/settings`, cfg);
      setCfg(data); setOrig(JSON.stringify(data)); setSaved(true);
    } catch { setError('Save failed.'); }
    finally { setSaving(false); }
  }

  const dirty = useMemo(() => cfg != null && orig != null && JSON.stringify(cfg) !== orig, [cfg, orig]);
  const sb = useSaveBar({ save, dirty, saving });

  if (loading) return <Box sx={{ display: 'grid', placeItems: 'center', py: 4 }}><CircularProgress /></Box>;
  if (!cfg) return <Alert severity="warning">{error || 'No settings.'}</Alert>;

  return (
    <Grid container spacing={1.5}>
      <Grid item xs={12}>
        <GuildizerCollapsibleCard id="members.welcome.welcome_message" status={!!cfg.welcome_enabled} title="Welcome message">
          <FormControlLabel
            control={<Switch checked={cfg.welcome_enabled} onChange={(e) => set({ welcome_enabled: e.target.checked })} />}
            label="Send a message when a member joins"
          />
          <TextField select fullWidth size="small" margin="normal" label="Channel"
            value={cfg.welcome_channel_id || ''} onChange={(e) => set({ welcome_channel_id: e.target.value || null })}>
            <MenuItem value="">— none —</MenuItem>
            {textChannels.map((c) => <MenuItem key={c.id} value={c.id}># {c.name}</MenuItem>)}
          </TextField>
          <TextField fullWidth multiline minRows={2} size="small" margin="normal" label="Message"
            value={cfg.welcome_message} inputProps={{ maxLength: 2000 }}
            onChange={(e) => set({ welcome_message: e.target.value })}
            helperText="Placeholders: {user} {server} {member_count}" />
          <FormControlLabel
            control={<Switch checked={!!cfg.welcome2?.use_embed} onChange={(e) => setW2({ use_embed: e.target.checked })} />}
            label="Send as a rich embed (avatar + image)"
          />
          <FormControlLabel
            control={<Switch checked={!!cfg.welcome2?.ai_welcome} onChange={(e) => setW2({ ai_welcome: e.target.checked })} />}
            label="Add an AI-personalized welcome line (needs AI key)"
          />
          <TextField fullWidth multiline minRows={2} size="small" margin="dense" label="Rules text (optional)"
            value={cfg.welcome2?.rules_text || ''} inputProps={{ maxLength: 1024 }}
            onChange={(e) => setW2({ rules_text: e.target.value })}
            helperText="Shown under the welcome message." />
          <TextField fullWidth size="small" margin="dense" label="Image URL (embed only)"
            value={cfg.welcome2?.image_url || ''}
            onChange={(e) => setW2({ image_url: e.target.value })} />
          <TextField type="number" fullWidth size="small" margin="dense"
            label="Auto-delete after seconds (0 = keep)"
            value={cfg.welcome2?.delete_after_seconds ?? 0} inputProps={{ min: 0, max: 3600 }}
            onChange={(e) => setW2({ delete_after_seconds: Number(e.target.value) })} />
          {/* Preview only: built from the unsaved form; mirrors bot_core._send_welcome. Nothing is posted. */}
          <PreviewPanel label="Preview welcome message">
            {cfg.welcome2?.use_embed ? (
              <MessagePreview platform="discord" syntax="none" kind="welcome embed" botName="Guildizer" maxLength={4096} text=""
                embed={{
                  author: 'Welcome, Alex!',
                  description: linkChannelNames(fillTemplate(cfg.welcome_message || '', DISCORD_VARS, 'single').text, channels),
                  fields: cfg.welcome2?.rules_text ? [{ name: '\u{1F4DC} Rules', value: linkChannelNames(String(cfg.welcome2.rules_text).slice(0, 1024), channels) }] : [],
                  imageLabel: cfg.welcome2?.image_url || undefined,
                }}
                destination="The welcome channel, when a member joins"
                notes={[
                  ...(cfg.welcome2?.ai_welcome ? ['An AI-written line is added after the message when each member joins; it is not part of this preview.'] : []),
                  ...(String(cfg.welcome2?.rules_text || '').length > 1024 ? ['Rules text longer than 1024 characters is cut off in the embed.'] : []),
                ]} />
            ) : (
              <MessagePreview platform="discord" syntax="single" vars={DISCORD_VARS} kind="welcome message" botName="Guildizer"
                text={linkChannelNames(`${cfg.welcome_message || ''}${cfg.welcome2?.rules_text ? `${cfg.welcome_message ? '\n\n' : ''}\u{1F4DC} ${cfg.welcome2.rules_text}` : ''}`, channels)}
                destination="The welcome channel, when a member joins"
                notes={cfg.welcome2?.ai_welcome ? ['An AI-written line is added after the message when each member joins; it is not part of this preview.'] : []} />
            )}
          </PreviewPanel>
        </GuildizerCollapsibleCard>
      </Grid>

      <Grid item xs={12}>
        <GuildizerCollapsibleCard id="members.welcome.dm_new_members" status={!!cfg.welcome2?.dm_enabled} title="DM new members">
          <FormControlLabel
            control={<Switch checked={!!cfg.welcome2?.dm_enabled} onChange={(e) => setW2({ dm_enabled: e.target.checked })} />}
            label="Send a private DM when a member joins"
          />
          <TextField fullWidth multiline minRows={2} size="small" margin="dense" label="DM message"
            value={cfg.welcome2?.dm_message || ''} inputProps={{ maxLength: 2000 }}
            onChange={(e) => setW2({ dm_message: e.target.value })}
            helperText="Placeholders: {user} {server} {member_count}. Members with DMs closed are skipped." />
          {cfg.welcome2?.dm_enabled && (
            <PreviewPanel label="Preview DM">
              <MessagePreview platform="discord" syntax="single" vars={DISCORD_VARS} kind="direct message" botName="Guildizer"
                text={cfg.welcome2?.dm_message || ''} destination="Private DM to the new member" />
            </PreviewPanel>
          )}
        </GuildizerCollapsibleCard>
      </Grid>

      <Grid item xs={12}>
        <GuildizerCollapsibleCard id="members.welcome.leave_message" status={!!cfg.leave_enabled} title="Leave message">
          <FormControlLabel
            control={<Switch checked={cfg.leave_enabled} onChange={(e) => set({ leave_enabled: e.target.checked })} />}
            label="Send a message when a member leaves"
          />
          <TextField select fullWidth size="small" margin="normal" label="Channel"
            value={cfg.leave_channel_id || ''} onChange={(e) => set({ leave_channel_id: e.target.value || null })}>
            <MenuItem value="">— none —</MenuItem>
            {textChannels.map((c) => <MenuItem key={c.id} value={c.id}># {c.name}</MenuItem>)}
          </TextField>
          <TextField fullWidth multiline minRows={2} size="small" margin="normal" label="Message"
            value={cfg.leave_message} inputProps={{ maxLength: 2000 }}
            onChange={(e) => set({ leave_message: e.target.value })} />
          <PreviewPanel label="Preview leave message">
            <MessagePreview platform="discord" syntax="single" vars={DISCORD_VARS} kind="leave message" botName="Guildizer"
              text={cfg.leave_message || ''} destination="The leave channel, when a member leaves" />
          </PreviewPanel>
        </GuildizerCollapsibleCard>
      </Grid>

      <Grid item xs={12}>
        <GuildizerCollapsibleCard id="members.welcome.auto_roles" status={!!cfg.autorole_enabled} title="Auto-roles">
          <FormControlLabel
            control={<Switch checked={cfg.autorole_enabled} onChange={(e) => set({ autorole_enabled: e.target.checked })} />}
            label="Assign roles automatically on join"
          />
          {assignableRoles.length === 0 && <Typography variant="body2" color="text.secondary">No assignable roles.</Typography>}
          <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1, mt: 1 }}>
            {assignableRoles.map((r) => (
              <Chip key={r.id} label={r.name} clickable
                color={cfg.autorole_ids.includes(r.id) ? 'primary' : 'default'}
                variant={cfg.autorole_ids.includes(r.id) ? 'filled' : 'outlined'}
                onClick={() => toggleRole(r.id)}
                sx={{ '& .MuiChip-label': { display: 'flex', alignItems: 'center' } }} />
            ))}
          </Box>
          <Typography variant="caption" color="text.disabled" display="block" mt={1}>
            Guildizer's role must sit above any role it assigns.
          </Typography>
        </GuildizerCollapsibleCard>
      </Grid>

      {!sb && (
        <Grid item xs={12} sx={{ display: 'flex', justifyContent: 'flex-end', gap: 2, alignItems: 'center' }}>
          {error && <Alert severity="error" sx={{ py: 0 }}>{error}</Alert>}
          <Button variant="contained" onClick={save} disabled={saving || !dirty}>
            {saving ? 'Saving…' : dirty ? 'Save changes' : 'Saved'}
          </Button>
        </Grid>
      )}
      {sb && error && <Grid item xs={12}><Alert severity="error">{error}</Alert></Grid>}

      <Snackbar open={saved} autoHideDuration={2500} onClose={() => setSaved(false)}
        message="Saved" anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }} />
    </Grid>
  );
}
