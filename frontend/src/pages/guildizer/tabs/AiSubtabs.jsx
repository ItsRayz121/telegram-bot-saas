/**
 * AI & Integrations area subtabs (Telegizer-parity IA): Knowledge Base.
 * (The Escalation subtab reuses ProtectionTab section="escalation".)
 *
 * Knowledge Base = the existing KB document manager plus the AI reply-behaviour
 * settings (kb_replies section on the moderation config).
 */
import React, { useEffect, useMemo, useState } from 'react';
import {
  Grid, Box, Typography, TextField, MenuItem, Button, Switch, Chip,
  FormControlLabel, Alert, Snackbar, Card, CardActionArea, Slider,
} from '@mui/material';
import { CheckCircle, Key } from '@mui/icons-material';
import HelpTip from '../../../components/HelpTip';
import guildizerApi from '../../../services/guildizerApi';
import GuildizerCollapsibleCard from '../../../components/guildizer/GuildizerCollapsibleCard';
import KnowledgeTab from './KnowledgeTab';
import Quizzes from '../../../components/quizzes/Quizzes';
import MiniGames from '../../../components/games/MiniGames';

export function KnowledgeBaseSubtab({ guildId }) {
  return (
    <Grid container spacing={2}>
      <Grid item xs={12}>
        <AiProviderCard guildId={guildId} />
      </Grid>
      <Grid item xs={12}>
        <KnowledgeTab guildId={guildId} />
      </Grid>
      <Grid item xs={12}>
        <AutoKnowledgeRepliesCard guildId={guildId} />
      </Grid>
      <Grid item xs={12}>
        <ReplyPersonalityCard guildId={guildId} />
      </Grid>
      <Grid item xs={12}>
        <AutoRepliesAsKnowledgeCard guildId={guildId} />
      </Grid>
      <Grid item xs={12}>
        <HumanLikeCard guildId={guildId} />
      </Grid>
      <Grid item xs={12}>
        <ImageUnderstandingCard guildId={guildId} />
      </Grid>
    </Grid>
  );
}

// Image Understanding (Multimodal AI) — vision Q&A on screenshots/errors/charts.
// Distinct from Moderation's NSFW image removal. Writes the image_understanding
// section on the moderation config.
function ImageUnderstandingCard({ guildId }) {
  const [cfg, setCfg] = useState(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    guildizerApi.get(`/api/guilds/${guildId}/moderation`)
      .then(({ data }) => setCfg(data.image_understanding || {})).catch(() => {});
  }, [guildId]);
  const set = (patch) => setCfg((c) => ({ ...c, ...patch }));

  async function save() {
    setSaving(true);
    try {
      const { data } = await guildizerApi.put(`/api/guilds/${guildId}/moderation`, { image_understanding: cfg });
      setCfg(data.image_understanding || cfg); setSaved(true);
    } catch { /* keep */ }
    setSaving(false);
  }
  if (!cfg) return null;
  const conf = Math.round((cfg.confidence_threshold ?? 0.65) * 100);
  return (
    <GuildizerCollapsibleCard id="ai.image_understanding" status={!!cfg.enabled} title="Image understanding"
      help="The bot reads screenshots, error messages and charts shared with a question, and replies. Most images never reach the AI. Unsure answers go to staff through Escalation.">
      <FormControlLabel control={<Switch checked={!!cfg.enabled} onChange={(e) => set({ enabled: e.target.checked })} />}
        label="Enable image understanding" />
      {cfg.enabled && (
        <Grid container spacing={1.5} sx={{ mt: 0.5 }}>
          <Grid item xs={12} sm={6}>
            <FormControlLabel control={<Switch size="small" checked={cfg.mention_only !== false} onChange={(e) => set({ mention_only: e.target.checked })} />}
              label="Only when the bot is @mentioned" />
          </Grid>
          <Grid item xs={12} sm={6}>
            <FormControlLabel control={<Switch size="small" checked={cfg.require_caption !== false} onChange={(e) => set({ require_caption: e.target.checked })} />}
              label="Needs a caption" />
          </Grid>
          <Grid item xs={12} sm={6}>
            <FormControlLabel control={<Switch size="small" checked={cfg.escalate_low_confidence !== false} onChange={(e) => set({ escalate_low_confidence: e.target.checked })} />}
              label="Escalate when unsure" />
          </Grid>
          <Grid item xs={12} sm={6}>
            <TextField select size="small" fullWidth label="Cost mode"
              value={cfg.cost_mode || 'balanced'} onChange={(e) => set({ cost_mode: e.target.value })}>
              <MenuItem value="aggressive_savings">Lowest cost</MenuItem>
              <MenuItem value="balanced">Balanced (recommended)</MenuItem>
              <MenuItem value="quality">Best quality</MenuItem>
            </TextField>
          </Grid>
          <Grid item xs={12} sm={6}>
            <Typography variant="body2" gutterBottom>Confidence threshold: <strong>{conf}%</strong></Typography>
            <Slider value={conf} min={30} max={90} step={5} marks valueLabelDisplay="auto"
              valueLabelFormat={(v) => `${v}%`} onChange={(_, v) => set({ confidence_threshold: v / 100 })} sx={{ maxWidth: 300 }} />
          </Grid>
          <Grid item xs={12} sm={6}>
            <TextField type="number" size="small" fullWidth label="Max image size (MB)"
              value={cfg.max_image_size_mb ?? 5} inputProps={{ min: 1, max: 10 }}
              onChange={(e) => set({ max_image_size_mb: Number(e.target.value) || 5 })} />
          </Grid>
        </Grid>
      )}
      <Button variant="contained" size="small" sx={{ mt: 1.5, display: 'block' }} onClick={save} disabled={saving}>
        {saving ? 'Saving…' : 'Save changes'}
      </Button>
      <Snackbar open={saved} autoHideDuration={2500} onClose={() => setSaved(false)} message="Saved"
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }} />
    </GuildizerCollapsibleCard>
  );
}

const KEY_ERR = {
  bad_key: 'That does not look like an OpenAI key (it starts with sk-).',
  bad_model: 'Pick a model from the list.',
};

// AI provider: one status chip (green = AI works for this server, red = no AI), an
// optional own OpenAI key (used first for this server; the platform key stays as the
// fallback) and the model for OpenAI calls. The key is never shown again after saving.
export function AiProviderCard({ guildId }) {
  const [st, setSt] = useState(null);
  const [cfg, setCfg] = useState(null);
  const [key, setKey] = useState('');
  const [keyOpen, setKeyOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);

  useEffect(() => {
    guildizerApi.get(`/api/guilds/${guildId}/ai-status`).then(({ data }) => setSt(data)).catch(() => setSt(false));
    guildizerApi.get(`/api/guilds/${guildId}/ai-settings`).then(({ data }) => setCfg(data)).catch(() => setCfg(false));
  }, [guildId]);

  async function send(method, url, body) {
    setBusy(true); setErr(null);
    try {
      const { data } = await guildizerApi[method](url, body);
      setCfg(data); setKey(''); setKeyOpen(false);
    } catch (e) { setErr(KEY_ERR[e?.response?.data?.error] || "Couldn't save. Try again."); }
    setBusy(false);
  }

  const own = cfg && cfg.has_own_key && cfg.byok_enabled !== false;
  const platformOn = st && st.provider_connected;
  const live = own || platformOn;
  const label = own ? 'Your key' : platformOn ? 'Platform AI' : 'No AI';
  return (
    <GuildizerCollapsibleCard id="ai.platform_ai" title="AI provider"
      help="Guildizer's platform AI is included in your plan and powers AI moderation, knowledge-base replies, AI welcomes and the reply personalities. You can add your own OpenAI key instead: it is used first for this server, and the platform key takes over if your key fails."
      badge={st === null && cfg === null ? null : (
        <Chip size="small" color={live ? 'success' : 'error'} variant="outlined" label={label} />
      )}>
      {cfg && (
        <Box sx={{ display: 'grid', gap: 1.5 }}>
          {/* The "?" sits beside the field, not inside it, so it never covers the dropdown arrow. */}
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
            <TextField select size="small" fullWidth label="Model" value={cfg.model || 'gpt-4o-mini'}
              disabled={busy} onChange={(e) => send('put', `/api/guilds/${guildId}/ai-settings`, { model: e.target.value })}>
              {(cfg.models || []).map((m) => <MenuItem key={m} value={m}>{m}</MenuItem>)}
            </TextField>
            <HelpTip title="Model">
              The model used with your own OpenAI key. Bigger models answer better and cost more on your key. The platform
              AI always uses its default model, so this applies only when you use your own key.
            </HelpTip>
          </Box>
          {own ? (
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 0 }}>
              <Key sx={{ fontSize: 18, color: 'success.main' }} />
              <Typography variant="body2" sx={{ flex: 1, minWidth: 0 }} noWrap>Your OpenAI key ···{cfg.key_last4}</Typography>
              <Button size="small" color="error" disabled={busy}
                onClick={() => send('delete', `/api/guilds/${guildId}/ai-settings/key`)}>Remove</Button>
            </Box>
          ) : !keyOpen ? (
            // The key field only appears once the owner chooses to use their own key.
            <Button variant="outlined" size="small" startIcon={<Key />} sx={{ justifySelf: 'start' }} onClick={() => setKeyOpen(true)}>
              Use my key
            </Button>
          ) : (
            <Box sx={{ display: 'flex', gap: 1, alignItems: 'flex-start' }}>
              <TextField size="small" fullWidth type="password" placeholder="sk-…" value={key} autoFocus
                autoComplete="off" onChange={(e) => setKey(e.target.value)}
                inputProps={{ 'aria-label': 'Your OpenAI API key' }} />
              <Button variant="contained" size="small" sx={{ height: 40, flexShrink: 0 }} disabled={busy || !key.trim()}
                onClick={() => send('put', `/api/guilds/${guildId}/ai-settings`, { api_key: key.trim() })}>Save key</Button>
              <Button size="small" color="inherit" sx={{ height: 40, flexShrink: 0, minWidth: 0 }} disabled={busy}
                onClick={() => { setKeyOpen(false); setKey(''); setErr(null); }}>Cancel</Button>
            </Box>
          )}
          {cfg.byok_enabled === false && cfg.has_own_key && (
            <Typography variant="caption" color="text.secondary">Own keys are paused right now; the platform AI is used.</Typography>
          )}
          {err && <Alert severity="error" sx={{ py: 0 }}>{err}</Alert>}
        </Box>
      )}
    </GuildizerCollapsibleCard>
  );
}

const PERSONALITIES = [
  ['professional_support', 'Professional support', 'Calm, concise, trusted support-agent feel. Best for SaaS, services and product communities.'],
  ['friendly', 'Friendly moderator', 'Warm, conversational, community-first. Best for hobby groups, fan communities and welcoming servers.'],
  ['expert', 'Serious expert', 'Knowledgeable, precise, structured. Best for technical, financial and B2B communities.'],
  ['community_manager', 'Web3 community manager', 'Crypto-native tone, ecosystem-focused, educational but casual. Best for crypto and Web3 projects.'],
  ['concise', 'Concise', 'Short, direct answers with minimal fluff.'],
];

// Human-Like Community Interaction (social_replies) — surfaced on the AI tab for
// Telegizer parity; writes the same moderation config as the Moderation tab.
function HumanLikeCard({ guildId }) {
  const [cfg, setCfg] = useState(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    guildizerApi.get(`/api/guilds/${guildId}/moderation`)
      .then(({ data }) => setCfg(data.social_replies || {})).catch(() => {});
  }, [guildId]);
  const set = (patch) => setCfg((c) => ({ ...c, ...patch }));

  async function save() {
    setSaving(true);
    try {
      const { data } = await guildizerApi.put(`/api/guilds/${guildId}/moderation`, { social_replies: cfg });
      setCfg(data.social_replies || cfg); setSaved(true);
    } catch { /* keep */ }
    setSaving(false);
  }
  if (!cfg) return null;
  return (
    <GuildizerCollapsibleCard id="ai.human_like" status={!!cfg.enabled} title="Human-like interaction"
      help={'The bot reacts and replies naturally to appreciation ("thanks", "helpful", "solved") in its personality. No AI cost, with spam protection.'}>
      <FormControlLabel control={<Switch checked={!!cfg.enabled} onChange={(e) => set({ enabled: e.target.checked })} />}
        label="Enable human-like interaction" />
      {cfg.enabled && (
        <>
          <FormControlLabel control={<Switch checked={cfg.react_to_appreciation !== false} onChange={(e) => set({ react_to_appreciation: e.target.checked })} />}
            label="React with emoji to appreciation" />
          <FormControlLabel control={<Switch checked={cfg.reply_to_appreciation !== false} onChange={(e) => set({ reply_to_appreciation: e.target.checked })} />}
            label="Reply with a text acknowledgment" />
          <TextField select size="small" margin="dense" fullWidth label="Interaction style"
            value={cfg.mode || 'friendly'} onChange={(e) => set({ mode: e.target.value })}>
            {[['minimal', 'Minimal'], ['professional', 'Professional'], ['friendly', 'Friendly'], ['community_manager', 'Community Manager']]
              .map(([v, l]) => <MenuItem key={v} value={v}>{l}</MenuItem>)}
          </TextField>
          <TextField type="number" size="small" margin="dense" fullWidth label="Cooldown per user (minutes)"
            value={cfg.cooldown_minutes ?? 5} inputProps={{ min: 1, max: 1440 }}
            onChange={(e) => set({ cooldown_minutes: Number(e.target.value) })} />
        </>
      )}
      <Button variant="contained" size="small" sx={{ mt: 1 }} onClick={save} disabled={saving}>
        {saving ? 'Saving…' : 'Save changes'}
      </Button>
      <Snackbar open={saved} autoHideDuration={2500} onClose={() => setSaved(false)} message="Saved"
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }} />
    </GuildizerCollapsibleCard>
  );
}

// Automatic Knowledge Replies — the behaviour toggles (the "AI Reply
// Personality" half now lives in its own card below, for Telegizer parity).
// Both cards write the kb_replies section; the backend merges field-by-field
// so they never clobber each other.
function AutoKnowledgeRepliesCard({ guildId }) {
  const [cfg, setCfg] = useState(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    guildizerApi.get(`/api/guilds/${guildId}/moderation`)
      .then(({ data }) => setCfg(data.kb_replies || {}))
      .catch(() => setError('Failed to load AI reply settings.'));
  }, [guildId]);

  const set = (patch) => setCfg((c) => ({ ...c, ...patch }));

  async function save() {
    setSaving(true); setError(null);
    try {
      const { data } = await guildizerApi.put(`/api/guilds/${guildId}/moderation`, {
        kb_replies: {
          enabled: cfg.enabled, mention_only: cfg.mention_only,
          low_confidence_fallback: cfg.low_confidence_fallback,
          min_words: cfg.min_words, reply_length: cfg.reply_length,
          emoji_usage: cfg.emoji_usage, formality: cfg.formality,
        },
      });
      setCfg(data.kb_replies || cfg);
      setSaved(true);
    } catch { setError('Save failed.'); }
    setSaving(false);
  }

  if (!cfg) return null;

  return (
    <GuildizerCollapsibleCard id="ai.auto_knowledge_replies" status={!!cfg.enabled} title="Automatic knowledge replies"
      help="How the bot answers from the knowledge base on its own. /ask always works; automatic replies follow these rules, at most one per member every 30 seconds."
      badge={<Chip label="AI" size="small" color="primary" variant="outlined" sx={{ height: 18, fontSize: '0.6875rem' }} />}>
      <FormControlLabel sx={{ display: 'flex' }} control={<Switch checked={!!cfg.enabled} onChange={(e) => set({ enabled: e.target.checked })} />}
        label="Answer questions automatically" />
      <FormControlLabel sx={{ display: 'flex' }} control={<Switch checked={!!cfg.mention_only} onChange={(e) => set({ mention_only: e.target.checked })} />}
        label="Only when @mentioned or replied to" />
      <FormControlLabel sx={{ display: 'flex' }} control={<Switch checked={!!cfg.low_confidence_fallback} onChange={(e) => set({ low_confidence_fallback: e.target.checked })} />}
        label="Fallback line when unsure" />
      <Grid container spacing={1}>
        <Grid item xs={6}>
          <TextField type="number" size="small" margin="dense" fullWidth label="Min. words"
            value={cfg.min_words ?? 3} inputProps={{ min: 1, max: 50 }}
            onChange={(e) => set({ min_words: Number(e.target.value) })} />
        </Grid>
        <Grid item xs={6}>
          <TextField select size="small" margin="dense" fullWidth label="Reply length"
            value={cfg.reply_length || 'medium'} onChange={(e) => set({ reply_length: e.target.value })}>
            {['short', 'medium', 'long'].map((v) => <MenuItem key={v} value={v}>{v}</MenuItem>)}
          </TextField>
        </Grid>
        <Grid item xs={6}>
          <TextField select size="small" margin="dense" fullWidth label="Emoji"
            value={cfg.emoji_usage || 'some'} onChange={(e) => set({ emoji_usage: e.target.value })}>
            {['none', 'some', 'lots'].map((v) => <MenuItem key={v} value={v}>{v}</MenuItem>)}
          </TextField>
        </Grid>
        <Grid item xs={6}>
          <TextField select size="small" margin="dense" fullWidth label="Formality"
            value={cfg.formality || 'casual'} onChange={(e) => set({ formality: e.target.value })}>
            {['casual', 'neutral', 'formal'].map((v) => <MenuItem key={v} value={v}>{v}</MenuItem>)}
          </TextField>
        </Grid>
      </Grid>
      {error && <Alert severity="error" sx={{ mt: 1, py: 0 }}>{error}</Alert>}
      <Button variant="contained" size="small" sx={{ mt: 1 }} onClick={save} disabled={saving}>
        {saving ? 'Saving…' : 'Save changes'}
      </Button>
      <Snackbar open={saved} autoHideDuration={2500} onClose={() => setSaved(false)} message="Saved"
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }} />
    </GuildizerCollapsibleCard>
  );
}

// AI Reply Personality — its own card (Telegizer parity). Writes only the
// personality + custom_instructions keys of kb_replies (merged server-side).
function ReplyPersonalityCard({ guildId }) {
  const [cfg, setCfg] = useState(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    guildizerApi.get(`/api/guilds/${guildId}/moderation`)
      .then(({ data }) => setCfg(data.kb_replies || {}))
      .catch(() => setError('Failed to load personality settings.'));
  }, [guildId]);

  const set = (patch) => setCfg((c) => ({ ...c, ...patch }));
  // Open when instructions are already saved; otherwise only after the owner picks the option.
  const [customOpen, setCustomOpen] = useState(false);
  // Focus the box only when the owner opens it, never when saved text opens it on load
  // (on a phone that would pop the keyboard the moment the tab appears).
  const [customTapped, setCustomTapped] = useState(false);
  const hadText = !!cfg?.custom_instructions;
  useEffect(() => { if (hadText) setCustomOpen(true); }, [hadText]);
  const customOn = customOpen || !!(cfg?.custom_instructions || '').trim();

  async function save() {
    setSaving(true); setError(null);
    try {
      const { data } = await guildizerApi.put(`/api/guilds/${guildId}/moderation`, {
        kb_replies: { personality: cfg.personality, custom_instructions: cfg.custom_instructions || '' },
      });
      setCfg(data.kb_replies || cfg);
      setSaved(true);
    } catch { setError('Save failed.'); }
    setSaving(false);
  }

  if (!cfg) return null;

  return (
    <GuildizerCollapsibleCard id="ai.reply_personality" title="AI reply personality"
      help="How the AI sounds when it answers from the knowledge base."
      badge={<Chip label="AI" size="small" color="primary" variant="outlined" sx={{ height: 18, fontSize: '0.6875rem' }} />}>
      <Grid container spacing={1}>
        {PERSONALITIES.map(([value, title, desc]) => {
          const active = (cfg.personality || 'professional_support') === value;
          return (
            <Grid item xs={12} sm={6} key={value}>
              <Card variant="outlined" sx={{ borderColor: active ? 'primary.main' : 'divider', borderWidth: active ? 2 : 1, display: 'flex', alignItems: 'center' }}>
                <CardActionArea onClick={() => set({ personality: value })} sx={{ px: 1.25, py: 1, flex: 1, minWidth: 0 }}>
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, minWidth: 0 }}>
                    {active && <CheckCircle color="primary" sx={{ fontSize: 16, flexShrink: 0 }} />}
                    <Typography variant="body2" fontWeight={active ? 600 : 500} noWrap>{title}</Typography>
                  </Box>
                </CardActionArea>
                <HelpTip title={title} sx={{ mr: 0.5 }}>{desc}</HelpTip>
              </Card>
            </Grid>
          );
        })}
        {/* Custom instructions: a sixth option, the same size as the presets. Its box opens only when chosen. */}
        <Grid item xs={12} sm={6}>
          <Card variant="outlined" sx={{ borderColor: customOn ? 'primary.main' : 'divider', borderWidth: customOn ? 2 : 1, display: 'flex', alignItems: 'center' }}>
            <CardActionArea onClick={() => { setCustomTapped(true); setCustomOpen((o) => !o); }} aria-expanded={customOpen} sx={{ px: 1.25, py: 1, flex: 1, minWidth: 0 }}>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, minWidth: 0 }}>
                {customOn && <CheckCircle color="primary" sx={{ fontSize: 16, flexShrink: 0 }} />}
                <Typography variant="body2" fontWeight={customOn ? 600 : 500} noWrap>Custom instructions</Typography>
              </Box>
            </CardActionArea>
            <HelpTip title="Custom instructions" sx={{ mr: 0.5 }}>
              Your own rules, added to every knowledge-base answer on top of the personality you picked. For example:
              always reply in English and Spanish.
            </HelpTip>
          </Card>
        </Grid>
      </Grid>
      {customOpen && (
        <TextField multiline minRows={2} size="small" margin="dense" fullWidth autoFocus={customTapped}
          label="Custom instructions"
          placeholder={'e.g. Always reply in English and Spanish\nNever recommend competitor tools\nLink to docs.example.com when relevant'}
          value={cfg.custom_instructions || ''} inputProps={{ maxLength: 1200 }}
          onChange={(e) => set({ custom_instructions: e.target.value })}
          helperText={`${(cfg.custom_instructions || '').length}/1200`} />
      )}
      {error && <Alert severity="error" sx={{ mt: 1, py: 0 }}>{error}</Alert>}
      <Button variant="contained" size="small" sx={{ mt: 1 }} onClick={save} disabled={saving}>
        {saving ? 'Saving…' : 'Save changes'}
      </Button>
      <Snackbar open={saved} autoHideDuration={2500} onClose={() => setSaved(false)} message="Saved"
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }} />
    </GuildizerCollapsibleCard>
  );
}

// Auto Replies as AI Knowledge — surfaces auto-reply rules flagged "use as AI
// knowledge" so the /ask AI can answer from them too (Telegizer parity). The
// per-rule toggle itself lives on Automation → Auto Reply.
function AutoRepliesAsKnowledgeCard({ guildId }) {
  const [rules, setRules] = useState(null);

  useEffect(() => {
    guildizerApi.get(`/api/guilds/${guildId}/auto-responses`)
      .then(({ data }) => setRules(data.responses || [])).catch(() => setRules([]));
  }, [guildId]);

  const knowledgeRules = (rules || []).filter((r) => r.use_as_ai_knowledge);

  return (
    <GuildizerCollapsibleCard id="ai.auto_replies_as_knowledge" title="Auto replies as AI knowledge"
      help="Auto-reply rules flagged as AI knowledge are also used by /ask to answer related questions, not just exact trigger matches. Turn the switch on per rule in Automation → Auto Reply."
      badge={<Chip label="AI" size="small" color="primary" variant="outlined" sx={{ height: 18, fontSize: '0.6875rem' }} />}>
      {rules === null ? (
        <Typography variant="body2" color="text.secondary">Loading…</Typography>
      ) : knowledgeRules.length === 0 ? (
        <Typography variant="body2" color="text.secondary">None yet.</Typography>
      ) : (
        <Box>
          <Typography variant="body2" fontWeight={600} mb={0.5}>
            {knowledgeRules.length} rule{knowledgeRules.length === 1 ? '' : 's'} feeding the AI:
          </Typography>
          {knowledgeRules.map((r) => (
            <Chip key={r.id} size="small" variant="outlined" sx={{ mr: 0.5, mb: 0.5 }}
              label={r.trigger?.length > 30 ? `${r.trigger.slice(0, 30)}…` : r.trigger} />
          ))}
        </Box>
      )}
    </GuildizerCollapsibleCard>
  );
}


const TEXT_CHANNELS = new Set([0, 5]);

/** Quizzes: question bank, AI questions, automatic quizzes and top players (shared with Telegizer). */
export function QuizzesSubtab({ guildId, channels = [], onOpenKnowledge }) {
  const api = useMemo(() => {
    const url = `/api/guilds/${guildId}/quizzes`;
    return {
      get: () => guildizerApi.get(url),
      saveConfig: (body) => guildizerApi.put(`${url}/config`, body),
      addQuestion: (body) => guildizerApi.post(`${url}/questions`, body),
      editQuestion: (id, body) => guildizerApi.put(`${url}/questions/${id}`, body),
      deleteQuestion: (id) => guildizerApi.delete(`${url}/questions/${id}`),
      approveAll: () => guildizerApi.post(`${url}/questions/approve-all`),
      generate: (body) => guildizerApi.post(`${url}/generate`, body),
      startRound: (body) => guildizerApi.post(`${url}/rounds`, body),
      act: (id, action) => guildizerApi.post(`${url}/rounds/${id}/${action}`),
    };
  }, [guildId]);
  const list = channels.filter((c) => TEXT_CHANNELS.has(c.type));
  const target = {
    fromConfig: (c) => ({ channel_id: c.channel_id || '' }),
    ready: (form, forSettings) => (forSettings ? !form.auto || !!form.channel_id : !!form.channel_id),
    text: (r) => `#${channels.find((c) => String(c.id) === String(r.channel_id))?.name || 'deleted channel'}`,
    fields: (form, set) => {
      const known = list.some((c) => String(c.id) === String(form.channel_id));
      return (
        <TextField select label="Post in" value={known ? form.channel_id : ''} onChange={(e) => set({ channel_id: e.target.value })}
          error={!!form.channel_id && !known} helperText={form.channel_id && !known ? 'That channel doesn’t exist any more. Choose another.' : ''}>
          {list.map((c) => <MenuItem key={c.id} value={c.id}># {c.name}</MenuItem>)}
        </TextField>
      );
    },
  };
  const gamesApi = useMemo(() => {
    const url = `/api/guilds/${guildId}/games`;
    return {
      get: () => guildizerApi.get(url),
      start: (body) => guildizerApi.post(url, body),
      stop: (id) => guildizerApi.post(`${url}/${id}/stop`),
      saveWords: (body) => guildizerApi.put(`${url}/words`, body),
    };
  }, [guildId]);
  return (
    <>
      <Quizzes api={api} place="server" Card={GuildizerCollapsibleCard} target={target} onOpenKnowledge={onOpenKnowledge}
        billingUrl={`/guildizer/servers/${guildId}?tab=Settings&sub=Billing`} />
      <MiniGames api={gamesApi} Card={GuildizerCollapsibleCard} idPrefix="gz.games"
        target={{ ready: (form) => !!form.channel_id, fields: target.fields }} />
    </>
  );
}
