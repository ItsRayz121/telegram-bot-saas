import React, { useState, useEffect, useRef, useCallback } from 'react';
import {
  Box, Card, CardContent, Typography, Button, TextField, Grid,
  Switch, FormControlLabel, IconButton, Chip, Alert, LinearProgress,
  List, ListItem, ListItemText, ListItemSecondaryAction, Divider,
  MenuItem, Select, FormControl, InputLabel, Slider, CircularProgress,
  Collapse, Paper, Tooltip, Checkbox, InputAdornment, Menu, ListItemIcon,
} from '@mui/material';
import { Upload, Delete, Description, Psychology, Key, ExpandMore, ExpandLess, CheckCircle, SmartToy, Tune, EmojiPeople, ImageSearch, Search, Person, Language, Sync, Add, QuestionAnswer, AutoAwesome, CloudUpload } from '@mui/icons-material';
import { toast } from 'react-toastify';
import { PersonPic } from './tgPhotos';
import CollapsibleCard from './CollapsibleCard';
import { knowledge, apiKeys, settings as settingsApi } from '../services/api';
import { AI_PERSONALITIES, REPLY_LENGTHS, EMOJI_LEVELS, FORMALITY_LEVELS } from '../config/aiPersonalities';
import { PreviewPanel } from './preview/MessagePreview';
import AiSamplePreview from './preview/AiSamplePreview';
import SourceTextDrawer from './SourceTextDrawer';

const PROVIDERS = [
  { value: 'openai', label: 'OpenAI' },
  { value: 'openrouter', label: 'OpenRouter' },
  { value: 'anthropic', label: 'Anthropic' },
  { value: 'gemini', label: 'Google Gemini' },
  { value: 'custom', label: 'Custom (OpenAI-compatible)' },
];

const DEFAULT_MODELS = {
  openai: 'gpt-4o-mini',
  openrouter: 'openai/gpt-4o-mini',
  anthropic: 'claude-haiku-4-5-20251001',
  gemini: 'gemini-1.5-flash',
  custom: '',
};

// The full failure reason is shown for a short while after it appears, then it
// collapses to just the "Last sync failed" chip (whose tooltip keeps the reason).
const SYNC_ERROR_VISIBLE_MS = 30000;

function SyncErrorNote({ text }) {
  const [visible, setVisible] = useState(true);
  useEffect(() => {
    const timer = setTimeout(() => setVisible(false), SYNC_ERROR_VISIBLE_MS);
    return () => clearTimeout(timer);
  }, []);
  if (!visible) return null;
  return <Typography variant="caption" color="error" display="block">{text}</Typography>;
}

const SOURCE_TYPE_LABELS = {
  website: 'Website',
  telegram: 'Telegram',
  twitter: 'X / Twitter',
  youtube: 'YouTube',
};

export default function KnowledgeBase({ botId, groupId, settings, updateSetting }) {
  const [docs, setDocs] = useState([]);
  const [uploading, setUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [uploadStage, setUploadStage] = useState('');
  const fileRef = useRef();
  const kb = settings?.knowledge_base || {};

  // External sources (website / Telegram channel / X / YouTube / any URL).
  // Supported on both bot lineages (official and custom).
  const [sources, setSources] = useState([]);
  const [newSourceUrl, setNewSourceUrl] = useState('');
  const [newSourceLabel, setNewSourceLabel] = useState('');
  const [addingSource, setAddingSource] = useState(false);
  const [syncingId, setSyncingId] = useState(null);
  const [previewSource, setPreviewSource] = useState(null);
  // One "Add" menu: null | 'source' (a link) | 'text' (a typed entry, uploaded as a .txt file)
  const [addAnchor, setAddAnchor] = useState(null);
  const [adding, setAdding] = useState(null);
  const [entryTitle, setEntryTitle] = useState('');
  const [entryText, setEntryText] = useState('');

  const loadSources = useCallback(async () => {
    try {
      const res = await knowledge.listSources(botId, groupId);
      setSources(res.data.sources || []);
    } catch { /* silent — section still renders, just empty */ }
  }, [botId, groupId]);

  useEffect(() => { loadSources(); }, [loadSources]);

  const handleAddSource = async () => {
    const url = newSourceUrl.trim();
    if (!url) { toast.error('Enter a URL first'); return; }
    setAddingSource(true);
    try {
      const res = await knowledge.createSource(botId, groupId, { url, label: newSourceLabel.trim() || undefined });
      setSources(prev => [res.data.source, ...prev]);
      setNewSourceUrl('');
      setNewSourceLabel('');
      setAdding(null);
      toast.success('Source added — click Sync to pull its content in');
    } catch (e) {
      toast.error(e.response?.data?.error || 'Failed to add source');
    } finally {
      setAddingSource(false);
    }
  };

  const handleSyncSource = async (source) => {
    setSyncingId(source.id);
    try {
      const res = await knowledge.syncSource(botId, groupId, source.id);
      setSources(prev => prev.map(s => (s.id === source.id ? res.data.source : s)));
      const name = source.label || source.url;
      if (res.data.unchanged) toast.info(`"${name}" has not changed since the last sync`);
      else if (res.data.partial) toast.warn(`"${name}" synced partially; the next sync continues where it stopped`);
      else toast.success(`Synced "${name}"`);
      loadDocs();
    } catch (e) {
      const data = e.response?.data;
      if (data?.source) setSources(prev => prev.map(s => (s.id === source.id ? data.source : s)));
      if (data?.next_available_at) {
        // Cooldown / budget: the stored version keeps being used.
        toast.info(`${data.error} Available again ${new Date(data.next_available_at).toLocaleString()}.`);
      } else {
        toast.error(data?.error || 'Sync failed');
      }
    } finally {
      setSyncingId(null);
    }
  };

  // Schedule / enable-disable. Changing a schedule never fetches by itself.
  const handleUpdateSource = async (source, patch) => {
    try {
      const res = await knowledge.updateSource(botId, groupId, source.id, patch);
      setSources(prev => prev.map(s => (s.id === source.id ? res.data.source : s)));
      if (patch.sync_schedule) {
        toast.success(patch.sync_schedule === 'manual' ? 'Automatic syncing turned off' : 'Schedule saved. The first run is one interval from now.');
      }
    } catch (e) {
      toast.error(e.response?.data?.error || 'Could not update the source');
    }
  };

  const handleDeleteSource = async (source) => {
    try {
      await knowledge.deleteSource(botId, groupId, source.id);
      setSources(prev => prev.filter(s => s.id !== source.id));
      toast.success('Source removed');
      loadDocs();
    } catch {
      toast.error('Failed to remove source');
    }
  };

  // Determine whether the platform AI key is available (Pro/Enterprise plan).
  // The server uses PLATFORM_OPENROUTER_API_KEY as a fallback for all groups
  // whose owner hasn't set a per-group key — Pro/Enterprise plans include this.
  const userTier = (() => {
    try { return JSON.parse(localStorage.getItem('user') || '{}').subscription_tier || 'free'; } catch { return 'free'; }
  })();
  const platformAiIncluded = userTier === 'pro' || userTier === 'enterprise';

  // API Key state
  const [apiKeyOpen, setApiKeyOpen] = useState(false);
  const [showCustomKey, setShowCustomKey] = useState(false);
  const [savedApiKey, setSavedApiKey] = useState(null);
  const [keyForm, setKeyForm] = useState({
    provider: 'openai',
    api_key: '',
    base_url: '',
    model_name: '',
  });
  const [savingKey, setSavingKey] = useState(false);
  const [testingKey, setTestingKey] = useState(false);

  // Escalation admin dropdown state
  const [escalationDropdownOpen, setEscalationDropdownOpen] = useState(false);
  const [escalationAdmins, setEscalationAdmins] = useState([]);
  const [escalationAdminsLoading, setEscalationAdminsLoading] = useState(false);
  const [escalationAdminSearch, setEscalationAdminSearch] = useState('');
  const escalationDropdownRef = useRef(null);

  const loadEscalationAdmins = useCallback(async () => {
    if (escalationAdmins.length > 0) return; // already loaded
    setEscalationAdminsLoading(true);
    try {
      const res = await settingsApi.getGroupAdmins(botId, groupId);
      setEscalationAdmins(res.data.admins || []);
    } catch {
      setEscalationAdmins([]);
    } finally {
      setEscalationAdminsLoading(false);
    }
  }, [botId, groupId, escalationAdmins.length]);

  useEffect(() => {
    if (!escalationDropdownOpen) return;
    loadEscalationAdmins();
  }, [escalationDropdownOpen, loadEscalationAdmins]);

  useEffect(() => {
    const handleClickOutside = (e) => {
      if (escalationDropdownRef.current && !escalationDropdownRef.current.contains(e.target)) {
        setEscalationDropdownOpen(false);
      }
    };
    if (escalationDropdownOpen) document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, [escalationDropdownOpen]);

  const loadDocs = useCallback(async () => {
    try {
      const res = await knowledge.list(botId, groupId);
      setDocs(res.data.documents || []);
    } catch { toast.error('Failed to load knowledge base documents'); }
  }, [botId, groupId]);

  const loadApiKey = useCallback(async () => {
    try {
      const res = await apiKeys.get(botId, groupId);
      const record = res.data.api_key;
      if (record) {
        setSavedApiKey(record);
        setKeyForm(prev => ({
          ...prev,
          provider: record.provider || 'openai',
          base_url: record.base_url || '',
          model_name: record.model_name || '',
          api_key: '', // never pre-fill the key field
        }));
      }
    } catch { }
  }, [botId, groupId]);

  useEffect(() => {
    loadDocs();
    loadApiKey();
  }, [loadDocs, loadApiKey]);

  const handleUpload = async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const allowed = ['pdf', 'txt', 'md', 'docx'];
    const ext = file.name.split('.').pop().toLowerCase();
    if (!allowed.includes(ext)) {
      toast.error(`Unsupported file type. Use: ${allowed.join(', ')}`);
      if (fileRef.current) fileRef.current.value = '';
      return;
    }
    await uploadFile(file);
  };

  // A typed entry becomes a small .txt document, indexed like any upload.
  const handleAddEntry = async () => {
    const title = entryTitle.trim();
    const text = entryText.trim();
    if (!title || !text) return;
    const name = `${title.replace(/[\\/:*?"<>|]+/g, ' ').trim().slice(0, 80) || 'Entry'}.txt`;
    const ok = await uploadFile(new File([`${title}\n\n${text}`], name, { type: 'text/plain' }));
    if (ok) { setEntryTitle(''); setEntryText(''); setAdding(null); }
  };

  const uploadFile = async (file) => {
    let ok = false;
    setUploading(true);
    setUploadProgress(0);
    setUploadStage('Uploading…');
    try {
      const fd = new FormData();
      fd.append('file', file);
      await knowledge.uploadWithProgress(botId, groupId, fd, (pct, stage) => {
        setUploadProgress(pct);
        setUploadStage(stage);
      });
      toast.success(`"${file.name}" uploaded and indexed`);
      ok = true;
      loadDocs();
    } catch (err) {
      const reason = err.response?.data?.error || err.message || 'Upload failed';
      toast.error(reason);
    } finally {
      setUploading(false);
      setUploadProgress(0);
      setUploadStage('');
      if (fileRef.current) fileRef.current.value = '';
    }
    return ok;
  };

  const handleDelete = async (docId, filename) => {
    try {
      await knowledge.delete(botId, groupId, docId);
      toast.success(`"${filename}" removed`);
      setDocs(prev => prev.filter(d => d.id !== docId));
    } catch { toast.error('Failed to delete'); }
  };

  const handleSaveApiKey = async () => {
    if (!keyForm.api_key.trim() && !savedApiKey) {
      toast.error('API key is required');
      return;
    }
    setSavingKey(true);
    try {
      const payload = {
        provider: keyForm.provider,
        base_url: keyForm.base_url || null,
        model_name: keyForm.model_name || DEFAULT_MODELS[keyForm.provider] || null,
      };
      // Only include api_key if user typed something new (not masked or empty)
      if (keyForm.api_key.trim() && !keyForm.api_key.includes('****')) {
        payload.api_key = keyForm.api_key.trim();
      } else if (!savedApiKey) {
        toast.error('Please enter your API key');
        return;
      }
      // If savedApiKey exists and no new key entered, omit api_key from payload.
      // Backend will keep the existing encrypted key and only update metadata.
      const res = await apiKeys.save(botId, groupId, payload);
      setSavedApiKey(res.data.api_key);
      setKeyForm(prev => ({ ...prev, api_key: '' }));
      toast.success(res.data.message || 'API key saved');
    } catch (e) {
      toast.error(e.response?.data?.error || 'Failed to save API key');
    } finally {
      setSavingKey(false);
    }
  };

  const handleDeleteApiKey = async () => {
    try {
      await apiKeys.delete(botId, groupId);
      setSavedApiKey(null);
      setKeyForm({ provider: 'openai', api_key: '', base_url: '', model_name: '' });
      toast.success('API key removed');
    } catch {
      toast.error('Failed to remove API key');
    }
  };

  const handleTestConnection = async () => {
    setTestingKey(true);
    try {
      const payload = {
        provider: keyForm.provider,
        api_key: keyForm.api_key.trim() || (savedApiKey?.api_key_masked || ''),
        base_url: keyForm.base_url || null,
        model_name: keyForm.model_name || null,
      };
      const res = await apiKeys.test(botId, groupId, payload);
      if (res.data.success) {
        toast.success(`${res.data.message}`);
      } else {
        toast.error(`${res.data.error}`);
      }
    } catch (e) {
      toast.error(e.response?.data?.error || 'Test failed');
    } finally {
      setTestingKey(false);
    }
  };

  const showBaseUrl = ['openrouter', 'custom'].includes(keyForm.provider) || !!keyForm.base_url;

  return (
    <Box>
      {/* Basic enable toggle */}
      <CollapsibleCard
        id="tg.ai.knowledge_base"
        icon={<Psychology />}
        title="AI knowledge base"
        help="Upload documents and the bot answers questions from them. Members use /ask in the group, or turn on automatic replies below."
      >
          <FormControlLabel
            control={<Switch checked={!!kb.enabled} onChange={e => updateSetting('knowledge_base.enabled', e.target.checked)} />}
            label="Enable AI Q&A from knowledge base"
          />
      </CollapsibleCard>

      {/* API Key Settings */}
      <Card sx={{ mt: 2, mb: 2 }}>
        <CardContent>
          <Box
            sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', cursor: 'pointer' }}
            onClick={() => setApiKeyOpen(o => !o)}
          >
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', rowGap: 0.5, minWidth: 0 }}>
              <Key color="secondary" />
              <Typography variant="subtitle1" fontWeight={600}>
                AI provider & API key
              </Typography>
              {platformAiIncluded && !savedApiKey && (
                <Chip
                  icon={<CheckCircle />}
                  label="Platform AI on"
                  color="success"
                  size="small"
                />
              )}
              {savedApiKey && (
                <Chip
                  icon={<CheckCircle />}
                  label={`${savedApiKey.provider?.toUpperCase()} configured`}
                  color="success"
                  size="small"
                />
              )}
            </Box>
            {apiKeyOpen ? <ExpandLess /> : <ExpandMore />}
          </Box>

          <Collapse in={apiKeyOpen}>
            <Box sx={{ mt: 2 }}>
              {platformAiIncluded && !savedApiKey ? (
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', mb: showCustomKey ? 2 : 0 }}>
                  <Typography variant="body2" color="text.secondary" sx={{ flex: 1, minWidth: 200 }}>
                    Included in your {userTier.charAt(0).toUpperCase() + userTier.slice(1)} plan. No key needed.
                  </Typography>
                  <Button size="small" variant="outlined" onClick={() => setShowCustomKey(v => !v)}>
                    {showCustomKey ? 'Keep platform AI' : 'Use my own key'}
                  </Button>
                </Box>
              ) : !platformAiIncluded && !savedApiKey ? (
                <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
                  Add an AI provider key to turn on AI answers. Keys are encrypted and never shown in full.
                </Typography>
              ) : null}

              {(!platformAiIncluded || savedApiKey || showCustomKey) && (<>
              {savedApiKey && (
                <Alert severity="success" sx={{ mb: 2 }}>
                  Saved key: <strong>{savedApiKey.provider?.toUpperCase()}</strong> — {savedApiKey.api_key_masked}
                  {savedApiKey.model_name && <> — Model: {savedApiKey.model_name}</>}
                </Alert>
              )}

              <Grid container spacing={2}>
                <Grid item xs={12} sm={4}>
                  <FormControl fullWidth size="small">
                    <InputLabel>Provider</InputLabel>
                    <Select
                      value={keyForm.provider}
                      label="Provider"
                      onChange={e => setKeyForm(p => ({
                        ...p,
                        provider: e.target.value,
                        model_name: p.model_name || DEFAULT_MODELS[e.target.value] || '',
                      }))}
                    >
                      {PROVIDERS.map(p => (
                        <MenuItem key={p.value} value={p.value}>{p.label}</MenuItem>
                      ))}
                    </Select>
                  </FormControl>
                </Grid>
                <Grid item xs={12} sm={8}>
                  <TextField
                    fullWidth size="small"
                    label="API key"
                    type="password"
                    placeholder={savedApiKey ? `Current: ${savedApiKey.api_key_masked} (leave blank to keep)` : 'Enter your API key'}
                    value={keyForm.api_key}
                    onChange={e => setKeyForm(p => ({ ...p, api_key: e.target.value }))}
                    autoComplete="new-password"
                  />
                </Grid>
                {showBaseUrl && (
                  <Grid item xs={12} sm={6}>
                    <TextField
                      fullWidth size="small"
                      label="Base URL (optional)"
                      placeholder="https://openrouter.ai/api/v1"
                      value={keyForm.base_url}
                      onChange={e => setKeyForm(p => ({ ...p, base_url: e.target.value }))}
                    />
                  </Grid>
                )}
                <Grid item xs={12} sm={showBaseUrl ? 6 : 12}>
                  <TextField
                    fullWidth size="small"
                    label="Model (optional)"
                    placeholder={DEFAULT_MODELS[keyForm.provider] || 'e.g. gpt-4o-mini'}
                    value={keyForm.model_name}
                    onChange={e => setKeyForm(p => ({ ...p, model_name: e.target.value }))}
                  />
                </Grid>
                <Grid item xs={12}>
                  <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
                    <Button
                      variant="contained"
                      onClick={handleSaveApiKey}
                      disabled={savingKey}
                      startIcon={savingKey ? <CircularProgress size={16} /> : null}
                    >
                      {savingKey ? 'Saving…' : savedApiKey ? 'Update key' : 'Save key'}
                    </Button>
                    <Button
                      variant="outlined"
                      onClick={handleTestConnection}
                      disabled={testingKey || (!keyForm.api_key && !savedApiKey)}
                      startIcon={testingKey ? <CircularProgress size={16} /> : null}
                    >
                      {testingKey ? 'Testing…' : 'Test connection'}
                    </Button>
                    {savedApiKey && (
                      <Button variant="outlined" color="error" onClick={handleDeleteApiKey}>
                        Remove key
                      </Button>
                    )}
                  </Box>
                </Grid>
              </Grid>
              </>)}
            </Box>
          </Collapse>
        </CardContent>
      </Card>

      {/* Automatic Reply Settings */}
      <CollapsibleCard id="tg.ai.auto_replies" title="Automatic knowledge replies" icon={<QuestionAnswer />}
        help="The bot answers knowledge-base questions on its own, without members typing /ask."
        badge={<Chip label="AI" size="small" color="primary" variant="outlined" sx={{ height: 18, fontSize: '0.6875rem' }} />}>

          <Grid container spacing={2}>
            <Grid item xs={12}>
              <FormControlLabel
                control={
                  <Switch
                    checked={!!kb.auto_reply_enabled}
                    onChange={e => updateSetting('knowledge_base.auto_reply_enabled', e.target.checked)}
                  />
                }
                label="Enable automatic knowledge replies"
              />
            </Grid>

            {kb.auto_reply_enabled && (
              <>
                <Grid item xs={12} sm={6}>
                  <FormControlLabel
                    control={
                      <Switch
                        checked={!!kb.auto_reply_mention_only}
                        onChange={e => updateSetting('knowledge_base.auto_reply_mention_only', e.target.checked)}
                      />
                    }
                    label="Only reply when bot is @mentioned or replied to"
                  />
                </Grid>
                <Grid item xs={12} sm={6}>
                  <FormControlLabel
                    control={
                      <Switch
                        checked={kb.auto_reply_in_groups !== false}
                        onChange={e => updateSetting('knowledge_base.auto_reply_in_groups', e.target.checked)}
                      />
                    }
                    label="Allow automatic replies in group chats"
                  />
                </Grid>
                <Grid item xs={12} sm={6}>
                  <FormControlLabel
                    control={
                      <Switch
                        checked={!!kb.fallback_enabled}
                        onChange={e => updateSetting('knowledge_base.fallback_enabled', e.target.checked)}
                      />
                    }
                    label="Reply with fallback if KB confidence is low"
                  />
                </Grid>
                <Grid item xs={12}>
                  <Typography variant="body2" gutterBottom>
                    Minimum confidence threshold: <strong>{Math.round((kb.confidence_threshold || 0.35) * 100)}%</strong>
                  </Typography>
                  <Slider
                    value={Math.round((kb.confidence_threshold || 0.35) * 100)}
                    min={10}
                    max={90}
                    step={5}
                    marks
                    valueLabelDisplay="auto"
                    valueLabelFormat={v => `${v}%`}
                    onChange={(_, v) => updateSetting('knowledge_base.confidence_threshold', v / 100)}
                    sx={{ maxWidth: 400 }}
                  />
                  <Typography variant="caption" color="text.secondary">
                    Lower = bot replies more often but may be less accurate. Higher = more selective replies.
                  </Typography>
                </Grid>
                <Grid item xs={12} sm={6}>
                  <TextField
                    fullWidth size="small"
                    type="number"
                    label="Min message length (words)"
                    value={kb.min_message_words ?? 5}
                    inputProps={{ min: 2, max: 20 }}
                    onChange={e => updateSetting('knowledge_base.min_message_words', parseInt(e.target.value) || 5)}
                  />
                </Grid>
              </>
            )}
          </Grid>
      </CollapsibleCard>

      {/* AI Personality & Reply Behavior */}
      <CollapsibleCard
        id="tg.ai.reply_personality"
        icon={<SmartToy />}
        title="AI reply personality"
        help="Choose how the AI talks to your community: tone, length and emoji use."
      >

          <Grid container spacing={1.5} mb={2}>
            {AI_PERSONALITIES.map((p) => {
              const selected = (kb.personality || 'professional_support') === p.id;
              return (
                <Grid item xs={12} sm={6} key={p.id}>
                  <Box
                    onClick={() => updateSetting('knowledge_base.personality', p.id)}
                    sx={{
                      p: 1.5,
                      border: '1px solid',
                      borderRadius: 1.5,
                      borderColor: selected ? 'primary.main' : 'divider',
                      bgcolor: selected ? 'rgba(74,159,245,0.06)' : 'transparent',
                      cursor: 'pointer',
                      transition: 'border-color 0.15s, background-color 0.15s',
                      '&:hover': { borderColor: 'primary.light' },
                    }}
                  >
                    <Typography variant="body2" fontWeight={600}>
                      {p.emoji} {p.label}
                    </Typography>
                    <Typography variant="caption" color="text.secondary" display="block" mt={0.25}>
                      {p.description}
                    </Typography>
                  </Box>
                </Grid>
              );
            })}
          </Grid>

          <Divider sx={{ my: 2 }} />

          {/* Custom Instructions */}
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 1 }}>
            <Tune fontSize="small" color="action" />
            <Typography variant="subtitle2" fontWeight={600}>Custom instructions</Typography>
          </Box>
          <Typography variant="caption" color="text.secondary" display="block" mb={1}>
            Add specific rules for your community. Examples: "Always reply in Urdu and English", "Never mention competitor products", "Summarize answers in bullet points", "Always link to our docs site".
          </Typography>
          <TextField
            fullWidth
            multiline
            minRows={3}
            maxRows={7}
            size="small"
            placeholder={'Examples:\n• Reply in both English and Spanish\n• Always end with "Check our docs at docs.example.com"\n• Never use emojis\n• Keep answers under 3 sentences'}
            value={kb.custom_instructions || ''}
            onChange={(e) => updateSetting('knowledge_base.custom_instructions', e.target.value)}
            inputProps={{ maxLength: 1200 }}
            helperText={`${(kb.custom_instructions || '').length}/1200 characters`}
          />

          <Divider sx={{ my: 2 }} />

          {/* Format Controls */}
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 1.5 }}>
            <Tune fontSize="small" color="action" />
            <Typography variant="subtitle2" fontWeight={600}>Reply format</Typography>
          </Box>
          <Grid container spacing={2}>
            <Grid item xs={12} sm={4}>
              <FormControl fullWidth size="small">
                <InputLabel>Reply length</InputLabel>
                <Select
                  label="Reply length"
                  value={kb.reply_length || 'balanced'}
                  onChange={(e) => updateSetting('knowledge_base.reply_length', e.target.value)}
                >
                  {REPLY_LENGTHS.map((opt) => (
                    <MenuItem key={opt.value} value={opt.value}>
                      <Box>
                        <Typography variant="body2">{opt.label}</Typography>
                        <Typography variant="caption" color="text.secondary">{opt.description}</Typography>
                      </Box>
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
            </Grid>
            <Grid item xs={12} sm={4}>
              <FormControl fullWidth size="small">
                <InputLabel>Emoji usage</InputLabel>
                <Select
                  label="Emoji usage"
                  value={kb.emoji_level || 'minimal'}
                  onChange={(e) => updateSetting('knowledge_base.emoji_level', e.target.value)}
                >
                  {EMOJI_LEVELS.map((opt) => (
                    <MenuItem key={opt.value} value={opt.value}>
                      <Box>
                        <Typography variant="body2">{opt.label}</Typography>
                        <Typography variant="caption" color="text.secondary">{opt.description}</Typography>
                      </Box>
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
            </Grid>
            <Grid item xs={12} sm={4}>
              <FormControl fullWidth size="small">
                <InputLabel>Formality level</InputLabel>
                <Select
                  label="Formality level"
                  value={kb.formality_level || 'neutral'}
                  onChange={(e) => updateSetting('knowledge_base.formality_level', e.target.value)}
                >
                  {FORMALITY_LEVELS.map((opt) => (
                    <MenuItem key={opt.value} value={opt.value}>
                      <Box>
                        <Typography variant="body2">{opt.label}</Typography>
                        <Typography variant="caption" color="text.secondary">{opt.description}</Typography>
                      </Box>
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
            </Grid>
          </Grid>

          {/* Preview only. Never runs by itself: the button makes one real AI call with these (unsaved) settings. */}
          <PreviewPanel label="Preview AI reply">
              <AiSamplePreview
                cacheKey={`kb:${botId}:${groupId}`}
                generate={(payload, cfg) => settingsApi.aiReplySample(botId, groupId, payload, cfg)}
                inputs={{
                  personality: kb.personality || 'professional_support',
                  reply_length: kb.reply_length || 'balanced',
                  emoji_level: kb.emoji_level || 'minimal',
                  formality_level: kb.formality_level || 'neutral',
                  custom_instructions: kb.custom_instructions || '',
                }}
                defaultQuestion="When is the next community AMA?"
                defaultContext="The community AMA is held every Friday at 18:00 UTC. Members can post questions in the Announcements thread beforehand."
                contextLabel="Sample fact the bot may use to answer"
                summary={[
                  (AI_PERSONALITIES.find((x) => x.id === (kb.personality || 'professional_support')) || {}).label || 'Professional Customer Support',
                  `Length: ${kb.reply_length || 'balanced'}`, `Emoji: ${kb.emoji_level || 'minimal'}`, `Formality: ${kb.formality_level || 'neutral'}`,
                  kb.custom_instructions ? 'Custom instructions on' : 'No custom instructions',
                ]}
                platform="telegram" format="markdown" fallbackToPlain botName="Telegizer"
                destination="Reply to a member's question in the group"
                costNote="Each sample is one real AI call: it uses your own API key if you added one, otherwise your platform AI quota."
              />
          </PreviewPanel>

          <Alert severity="info" sx={{ mt: 2, fontSize: '0.8rem' }} icon={false}>
            <strong>How it works:</strong> Telegizer builds a layered system prompt: knowledge-base
            context → personality rules → anti-robotic guidelines → your custom instructions.
            Replies adapt to your community's tone while the knowledge rules stay fixed. Retrieved text and
            member messages are treated as data, not instructions, and owner instructions that try to override
            the rules are rejected. No safeguard is perfect, so review AI Activity for unexpected answers.
          </Alert>
      </CollapsibleCard>

      {/* Auto Replies as AI Knowledge */}
      <CollapsibleCard
        id="tg.ai.auto_replies_knowledge"
        icon={<AutoAwesome />}
        title="Auto replies as AI knowledge"
        help="The AI also learns from your saved auto replies, so it can answer even when members word a question differently from the trigger."
      >
          <FormControlLabel
            control={
              <Switch
                checked={!!kb.use_auto_replies_as_knowledge}
                onChange={e => updateSetting('knowledge_base.use_auto_replies_as_knowledge', e.target.checked)}
              />
            }
            label="Use Auto Replies as AI Knowledge"
          />
          {!!kb.use_auto_replies_as_knowledge && (
            <Alert severity="info" sx={{ mt: 1.5, fontSize: '0.8rem' }} icon={false}>
              Go to <strong>Automation → Auto Reply</strong> and enable the <strong>"AI Knowledge"</strong> toggle
              on each trigger you want the AI to learn from. Only enabled triggers marked for AI use are included.
            </Alert>
          )}
      </CollapsibleCard>

      {/* Human-Like Community Interaction */}
      {(() => {
        const sr = settings?.social_replies || {};
        return (
          <CollapsibleCard
            id="tg.ai.social_replies"
            badge={<Chip label="AI" size="small" color="primary" variant="outlined" sx={{ height: 18, fontSize: '0.6875rem' }} />}
            icon={<EmojiPeople />}
            title="Human-like interaction"
            help={'The bot reacts to thank-you messages ("thanks", "helpful", "solved") in its personality. No AI cost, with spam protection.'}
          >
              <FormControlLabel
                control={
                  <Switch
                    checked={!!sr.enabled}
                    onChange={e => updateSetting('social_replies.enabled', e.target.checked)}
                  />
                }
                label="Enable Human-Like Interaction"
              />
              {!!sr.enabled && (
                <Box mt={2}>
                  <Grid container spacing={2}>
                    <Grid item xs={12} sm={6}>
                      <FormControlLabel
                        control={
                          <Switch
                            size="small"
                            checked={sr.react_to_appreciation !== false}
                            onChange={e => updateSetting('social_replies.react_to_appreciation', e.target.checked)}
                          />
                        }
                        label="React with emoji to appreciation"
                      />
                    </Grid>
                    <Grid item xs={12} sm={6}>
                      <FormControlLabel
                        control={
                          <Switch
                            size="small"
                            checked={sr.reply_to_appreciation !== false}
                            onChange={e => updateSetting('social_replies.reply_to_appreciation', e.target.checked)}
                          />
                        }
                        label="Reply with text acknowledgment"
                      />
                    </Grid>
                    <Grid item xs={12} sm={6}>
                      <FormControl fullWidth size="small">
                        <InputLabel>Interaction style</InputLabel>
                        <Select
                          label="Interaction style"
                          value={sr.mode || 'friendly'}
                          onChange={e => updateSetting('social_replies.mode', e.target.value)}
                        >
                          <MenuItem value="minimal">
                            <Box>
                              <Typography variant="body2">Minimal</Typography>
                              <Typography variant="caption" color="text.secondary">Emoji reaction only, no text reply</Typography>
                            </Box>
                          </MenuItem>
                          <MenuItem value="professional">
                            <Box>
                              <Typography variant="body2">Professional</Typography>
                              <Typography variant="caption" color="text.secondary">Formal text reply, no decorative emojis</Typography>
                            </Box>
                          </MenuItem>
                          <MenuItem value="friendly">
                            <Box>
                              <Typography variant="body2">Friendly</Typography>
                              <Typography variant="caption" color="text.secondary">Warm reply with occasional emojis</Typography>
                            </Box>
                          </MenuItem>
                          <MenuItem value="community_manager">
                            <Box>
                              <Typography variant="body2">Community manager</Typography>
                              <Typography variant="caption" color="text.secondary">Energetic, engaging, personality-matched</Typography>
                            </Box>
                          </MenuItem>
                        </Select>
                      </FormControl>
                    </Grid>
                    <Grid item xs={12} sm={6}>
                      <TextField
                        fullWidth size="small"
                        type="number"
                        label="Cooldown per user (minutes)"
                        value={sr.cooldown_minutes ?? 5}
                        inputProps={{ min: 1, max: 60 }}
                        onChange={e => updateSetting('social_replies.cooldown_minutes', parseInt(e.target.value) || 5)}
                        helperText="Min gap between replies to the same user"
                      />
                    </Grid>
                  </Grid>
                  <Alert severity="info" sx={{ mt: 2, fontSize: '0.8rem' }} icon={false}>
                    <strong>Reply style is determined by your AI Personality setting above.</strong> The interaction
                    style controls formality and emoji intensity. Cooldown prevents the bot from responding to the
                    same user more than once per interval.
                  </Alert>
                </Box>
              )}
          </CollapsibleCard>
        );
      })()}

      {/* Image AI / Multimodal */}
      {(() => {
        const img = settings?.image_ai || {};
        return (
          <CollapsibleCard
            id="tg.ai.image_ai"
            badge={<Chip label="AI" size="small" color="primary" variant="outlined" sx={{ height: 18, fontSize: '0.6875rem' }} />}
            icon={<ImageSearch />}
            title="Image understanding"
            help="The AI reads screenshots, error messages and images sent with a caption. Uses GPT-4o mini (about $0.0003 per image). Most images are filtered out and never sent to the AI."
          >
              <FormControlLabel
                control={
                  <Switch
                    checked={!!img.enabled}
                    onChange={e => updateSetting('image_ai.enabled', e.target.checked)}
                  />
                }
                label="Enable image understanding"
              />
              {!!img.enabled && (
                <Box mt={2}>
                  <Grid container spacing={2}>
                    <Grid item xs={12} sm={6}>
                      <FormControlLabel
                        control={
                          <Switch
                            size="small"
                            checked={img.mention_only !== false}
                            onChange={e => updateSetting('image_ai.mention_only', e.target.checked)}
                          />
                        }
                        label="Only when bot is @mentioned"
                      />
                    </Grid>
                    <Grid item xs={12} sm={6}>
                      <FormControlLabel
                        control={
                          <Switch
                            size="small"
                            checked={img.require_caption !== false}
                            onChange={e => updateSetting('image_ai.require_caption', e.target.checked)}
                          />
                        }
                        label="Require caption/text with image"
                      />
                    </Grid>
                    <Grid item xs={12} sm={6}>
                      <FormControlLabel
                        control={
                          <Switch
                            size="small"
                            checked={img.escalation_enabled !== false}
                            onChange={e => updateSetting('image_ai.escalation_enabled', e.target.checked)}
                          />
                        }
                        label="Escalate to admins when confidence low"
                      />
                    </Grid>
                    <Grid item xs={12} sm={6}>
                      <FormControl fullWidth size="small">
                        <InputLabel>Cost mode</InputLabel>
                        <Select
                          label="Cost mode"
                          value={img.cost_mode || 'balanced'}
                          onChange={e => updateSetting('image_ai.cost_mode', e.target.value)}
                        >
                          <MenuItem value="aggressive_savings">
                            <Box>
                              <Typography variant="body2">Aggressive savings</Typography>
                              <Typography variant="caption" color="text.secondary">Only analyze if @mentioned + error keywords in caption</Typography>
                            </Box>
                          </MenuItem>
                          <MenuItem value="balanced">
                            <Box>
                              <Typography variant="body2">Balanced (Recommended)</Typography>
                              <Typography variant="caption" color="text.secondary">Analyze if caption has question/error keywords</Typography>
                            </Box>
                          </MenuItem>
                          <MenuItem value="quality">
                            <Box>
                              <Typography variant="body2">Quality</Typography>
                              <Typography variant="caption" color="text.secondary">Analyze any image when bot is @mentioned</Typography>
                            </Box>
                          </MenuItem>
                        </Select>
                      </FormControl>
                    </Grid>
                    <Grid item xs={12} sm={6}>
                      <Typography variant="body2" gutterBottom>
                        Confidence threshold: <strong>{Math.round((img.confidence_threshold || 0.65) * 100)}%</strong>
                      </Typography>
                      <Slider
                        value={Math.round((img.confidence_threshold || 0.65) * 100)}
                        min={30}
                        max={90}
                        step={5}
                        marks
                        valueLabelDisplay="auto"
                        valueLabelFormat={v => `${v}%`}
                        onChange={(_, v) => updateSetting('image_ai.confidence_threshold', v / 100)}
                        sx={{ maxWidth: 300 }}
                      />
                      <Typography variant="caption" color="text.secondary">
                        Below this → escalate to admins
                      </Typography>
                    </Grid>
                    <Grid item xs={12} sm={6}>
                      <TextField
                        fullWidth size="small"
                        type="number"
                        label="Max image size (MB)"
                        value={img.max_image_size_mb ?? 5}
                        inputProps={{ min: 1, max: 10 }}
                        onChange={e => updateSetting('image_ai.max_image_size_mb', parseInt(e.target.value) || 5)}
                      />
                    </Grid>
                    {img.escalation_enabled !== false && (
                      <Grid item xs={12}>
                        <Box ref={escalationDropdownRef} sx={{ position: 'relative' }}>
                          <Box
                            onClick={() => setEscalationDropdownOpen(o => !o)}
                            sx={{
                              display: 'flex', alignItems: 'center', justifyContent: 'space-between',
                              px: 1.5, py: 1, border: '1px solid', borderRadius: 1,
                              borderColor: escalationDropdownOpen ? 'primary.main' : 'divider',
                              cursor: 'pointer', bgcolor: 'background.paper',
                              '&:hover': { borderColor: 'text.primary' },
                            }}
                          >
                            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                              <Person sx={{ fontSize: 16, color: 'text.secondary' }} />
                              <Typography variant="body2" color={(img.escalation_admin_ids || []).length ? 'text.primary' : 'text.secondary'}>
                                {(img.escalation_admin_ids || []).length > 0
                                  ? `${(img.escalation_admin_ids || []).length} admin${(img.escalation_admin_ids || []).length !== 1 ? 's' : ''} selected`
                                  : 'Select escalation admins'}
                              </Typography>
                            </Box>
                            {escalationDropdownOpen ? <ExpandLess sx={{ fontSize: 18, color: 'text.secondary' }} /> : <ExpandMore sx={{ fontSize: 18, color: 'text.secondary' }} />}
                          </Box>

                          {escalationDropdownOpen && (
                            <Paper elevation={4} sx={{
                              position: 'absolute', top: '100%', left: 0, right: 0, zIndex: 1300,
                              mt: 0.5, border: '1px solid', borderColor: 'divider',
                              maxHeight: 260, display: 'flex', flexDirection: 'column',
                            }}>
                              <Box sx={{ p: 1, borderBottom: '1px solid', borderColor: 'divider' }}>
                                <TextField
                                  size="small" fullWidth
                                  placeholder="Search admins…"
                                  value={escalationAdminSearch}
                                  onChange={e => setEscalationAdminSearch(e.target.value)}
                                  onClick={e => e.stopPropagation()}
                                  InputProps={{
                                    startAdornment: (
                                      <InputAdornment position="start">
                                        <Search sx={{ fontSize: 16 }} />
                                      </InputAdornment>
                                    ),
                                  }}
                                />
                              </Box>
                              <Box sx={{ overflowY: 'auto', flex: 1 }}>
                                {escalationAdminsLoading ? (
                                  <Box sx={{ display: 'flex', justifyContent: 'center', p: 2 }}>
                                    <CircularProgress size={20} />
                                  </Box>
                                ) : escalationAdmins.length === 0 ? (
                                  <Typography variant="caption" color="text.secondary" sx={{ p: 1.5, display: 'block' }}>
                                    No admins found. Ensure the bot is an admin in this group.
                                  </Typography>
                                ) : (
                                  escalationAdmins
                                    .filter(a => {
                                      const q = escalationAdminSearch.toLowerCase();
                                      return !q ||
                                        (a.first_name || '').toLowerCase().includes(q) ||
                                        (a.username || '').toLowerCase().includes(q);
                                    })
                                    .map(admin => {
                                      const selectedIds = img.escalation_admin_ids || [];
                                      const isSelected = selectedIds.includes(String(admin.user_id));
                                      return (
                                        <Box
                                          key={admin.user_id}
                                          onClick={() => {
                                            const cur = (img.escalation_admin_ids || []).map(String);
                                            const uid = String(admin.user_id);
                                            updateSetting('image_ai.escalation_admin_ids',
                                              isSelected ? cur.filter(id => id !== uid) : [...cur, uid]);
                                          }}
                                          sx={{
                                            display: 'flex', alignItems: 'center', gap: 1,
                                            px: 1.5, py: 0.75, cursor: 'pointer',
                                            '&:hover': { bgcolor: 'action.hover' },
                                            borderBottom: '1px solid', borderColor: 'divider',
                                          }}
                                        >
                                          <Checkbox size="small" checked={isSelected} disableRipple sx={{ p: 0 }} onChange={() => {}} />
                                          <PersonPic id={admin.user_id} name={admin.first_name} />
                                          <Box sx={{ flex: 1, minWidth: 0 }}>
                                            <Typography variant="body2" noWrap>
                                              {admin.first_name}{admin.username ? ` @${admin.username}` : ''}
                                            </Typography>
                                          </Box>
                                          {admin.can_dm
                                            ? <Chip label="Can receive DM" color="success" size="small" sx={{ fontSize: '0.6875rem', height: 20 }} />
                                            : <Tooltip title="Ask this admin to start a DM with the bot first.">
                                                <Chip label="Must start bot" color="warning" size="small" sx={{ fontSize: '0.6875rem', height: 20 }} />
                                              </Tooltip>
                                          }
                                        </Box>
                                      );
                                    })
                                )}
                              </Box>
                            </Paper>
                          )}
                        </Box>
                        <Typography variant="caption" color="text.secondary" sx={{ mt: 0.5, display: 'block' }}>
                          Selected admins receive DMs when AI confidence is low.
                        </Typography>
                      </Grid>
                    )}
                  </Grid>
                  <Alert severity="info" sx={{ mt: 2, fontSize: '0.8rem' }} icon={false}>
                    <strong>How it works:</strong> Smart gating checks caption keywords before calling the API —
                    most images never cost anything. Requires an OpenAI-compatible API key configured above.
                    For escalation to work, admins must have started a DM with the bot.
                  </Alert>
                </Box>
              )}
          </CollapsibleCard>
        );
      })()}

      {/* Add knowledge: upload a file, or Add → a link or a typed entry. One form at a time. */}
      <CollapsibleCard id="tg.ai.kb_upload" title="Add knowledge" icon={<CloudUpload />}
        help={<>
          Upload a PDF, DOCX, TXT or MD file (up to 5 MB), or use Add for a link or a typed entry. The text is
          indexed so the bot can search it.{savedApiKey ? ` Uses your ${savedApiKey.provider?.toUpperCase()} key.` : ''}
          <br /><br />
          Links (Pro): your website, Telegram channel, X account, YouTube channel or any page. Press Sync to pull
          its content in. Sources stay Manual unless you pick a schedule; a member's question never triggers a
          fetch. Every 3 days suits stable project information; daily suits a busy announcement feed. X syncs at
          most once per account every 24 hours. The document icon shows the exact text the assistant searches.
        </>}>
          {!platformAiIncluded && !savedApiKey && (
            <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
              Needs an AI key: add one under AI provider &amp; API key above.
            </Typography>
          )}
          {uploading && (
            <Box sx={{ mb: 2 }}>
              <Box sx={{ display: 'flex', justifyContent: 'space-between', mb: 0.5 }}>
                <Typography variant="caption" color="text.secondary">{uploadStage}</Typography>
                <Typography variant="caption" color="text.secondary">{uploadProgress}%</Typography>
              </Box>
              <LinearProgress variant="determinate" value={uploadProgress} sx={{ borderRadius: 1 }} />
            </Box>
          )}
          <input type="file" ref={fileRef} style={{ display: 'none' }} accept=".pdf,.txt,.md,.docx" onChange={handleUpload} />
          <Box sx={{ display: 'flex', gap: 1 }}>
            <Button variant="outlined" startIcon={<Upload />} onClick={() => fileRef.current.click()} disabled={uploading} sx={{ flex: 1 }}>
              {uploading ? uploadStage || 'Processing…' : 'Upload file'}
            </Button>
            <Button variant="outlined" startIcon={<Add />} endIcon={<ExpandMore />} sx={{ flex: 1 }}
              aria-haspopup="menu" aria-expanded={!!addAnchor} onClick={(e) => setAddAnchor(e.currentTarget)}>
              Add
            </Button>
          </Box>
          <Menu anchorEl={addAnchor} open={!!addAnchor} onClose={() => setAddAnchor(null)}>
            <MenuItem onClick={() => { setAdding('source'); setAddAnchor(null); }}>
              <ListItemIcon><Language fontSize="small" /></ListItemIcon>
              Website, channel, X or YouTube link
              <Chip label="Pro" size="small" color="primary" variant="outlined" sx={{ ml: 1, height: 18, fontSize: '0.6875rem' }} />
            </MenuItem>
            <MenuItem onClick={() => { setAdding('text'); setAddAnchor(null); }}>
              <ListItemIcon><Description fontSize="small" /></ListItemIcon>Text entry
            </MenuItem>
          </Menu>

          {adding === 'text' && (
            <Box sx={{ mt: 2 }}>
              <TextField fullWidth size="small" margin="dense" label="Title" value={entryTitle} autoFocus
                inputProps={{ maxLength: 200 }} onChange={(e) => setEntryTitle(e.target.value)} />
              <TextField fullWidth multiline minRows={3} size="small" margin="dense" label="Content"
                value={entryText} inputProps={{ maxLength: 8000 }} onChange={(e) => setEntryText(e.target.value)} />
              <Box sx={{ display: 'flex', gap: 1, mt: 1 }}>
                <Button variant="contained" size="small" startIcon={<Add />} onClick={handleAddEntry}
                  disabled={uploading || !entryTitle.trim() || !entryText.trim()}>
                  Add entry
                </Button>
                <Button size="small" color="inherit" onClick={() => setAdding(null)}>Cancel</Button>
              </Box>
            </Box>
          )}

          {adding === 'source' && (
          <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', mt: 2 }}>
            <TextField
              size="small"
              placeholder="https://yourproject.com or https://t.me/yourchannel"
              value={newSourceUrl}
              onChange={e => setNewSourceUrl(e.target.value)}
              sx={{ flex: '1 1 320px' }}
            />
            <TextField
              size="small"
              placeholder="Label (optional)"
              value={newSourceLabel}
              onChange={e => setNewSourceLabel(e.target.value)}
              sx={{ flex: '0 1 180px' }}
            />
            <Button
              variant="outlined"
              startIcon={addingSource ? <CircularProgress size={16} /> : <Add />}
              onClick={handleAddSource}
              disabled={addingSource || !newSourceUrl.trim()}
            >
              Add source
            </Button>
            <Button color="inherit" onClick={() => setAdding(null)}>Cancel</Button>
          </Box>

          )}

          {/* Links already added stay listed (sync, schedule, view text, remove). */}
          {sources.length > 0 && (
            <Typography variant="subtitle2" fontWeight={600} sx={{ mt: 2.5, mb: 0.5 }}>External sources</Typography>
          )}
          {sources.length > 0 && (
            <List disablePadding>
              {sources.map((s, i) => {
                const failed = s.last_sync_status === 'error';
                const partial = s.last_sync_status === 'partial';
                const isX = s.source_type === 'twitter';
                return (
                  <React.Fragment key={s.id}>
                    {i > 0 && <Divider />}
                    <ListItem disableGutters sx={{ alignItems: 'flex-start', flexWrap: 'wrap', gap: 1, py: 1.5, opacity: s.enabled === false ? 0.65 : 1 }}>
                      <Language sx={{ mt: 0.5, color: 'text.secondary' }} />
                      <Box sx={{ flex: '1 1 260px', minWidth: 0 }}>
                        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
                          <Typography variant="body2" fontWeight={600} noWrap sx={{ maxWidth: '100%' }}>{s.label || s.url}</Typography>
                          <Chip label={SOURCE_TYPE_LABELS[s.source_type] || s.source_type} size="small" />
                          {s.enabled === false && <Chip label="Disabled" size="small" />}
                          {failed && (
                            <Tooltip title={s.last_sync_error || 'unknown error'}>
                              <Chip label="Last sync failed" size="small" color="error" variant="outlined" />
                            </Tooltip>
                          )}
                          {partial && <Chip label="Incomplete import" size="small" color="warning" variant="outlined" />}
                          {s.schedule_paused_reason && <Chip label="Schedule paused" size="small" color="warning" variant="outlined" />}
                        </Box>
                        {failed ? (
                          <SyncErrorNote
                            key={`${s.id}:${s.last_synced_at || ''}`}
                            text={`Last sync failed: ${s.last_sync_error || 'unknown error'}${s.last_success_at ? ' · the last good version is still used' : ''}`}
                          />
                        ) : (
                          <Typography variant="caption" color="text.secondary" display="block">
                            {s.last_success_at
                              ? `Fetched ${new Date(s.last_success_at).toLocaleString()} · ${(s.last_sync_chars || 0).toLocaleString()} chars`
                              : s.last_synced_at ? 'Not fetched successfully yet' : 'Not synced yet'}
                          </Typography>
                        )}
                        {partial && s.last_sync_error && (
                          <Typography variant="caption" color="warning.main" display="block">{s.last_sync_error}</Typography>
                        )}
                        {s.schedule_paused_reason && (
                          <Typography variant="caption" color="warning.main" display="block">{s.schedule_paused_reason}</Typography>
                        )}
                        {s.next_sync_at && !s.schedule_paused_reason && s.enabled !== false && (
                          <Typography variant="caption" color="text.secondary" display="block">
                            Next scheduled sync: {new Date(s.next_sync_at).toLocaleString()}
                          </Typography>
                        )}
                      </Box>
                      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, flexWrap: 'wrap' }}>
                        <FormControl size="small" sx={{ minWidth: 140 }}>
                          <InputLabel id={`sched-${s.id}`}>Sync</InputLabel>
                          <Select
                            labelId={`sched-${s.id}`} label="Sync" value={s.sync_schedule || 'manual'}
                            onChange={(e) => handleUpdateSource(s, { sync_schedule: e.target.value })}
                          >
                            <MenuItem value="manual">Manual only</MenuItem>
                            <MenuItem value="daily">Daily</MenuItem>
                            <MenuItem value="every_3_days">Every 3 days</MenuItem>
                            <MenuItem value="weekly">Weekly</MenuItem>
                          </Select>
                        </FormControl>
                        <Tooltip title={s.enabled === false ? 'Enable: use this source in answers' : 'Disable: stop using this source in answers (its text is kept)'}>
                          <Switch size="small" checked={s.enabled !== false} inputProps={{ 'aria-label': `Use ${s.label || s.url} in answers` }}
                            onChange={(e) => handleUpdateSource(s, { enabled: e.target.checked })} />
                        </Tooltip>
                        <Tooltip title="View extracted text">
                          <IconButton size="small" aria-label={`View extracted text for ${s.label || s.url}`} onClick={() => setPreviewSource(s)}>
                            <Description fontSize="small" />
                          </IconButton>
                        </Tooltip>
                        <Tooltip describeChild title="Sync now">
                          <span>
                            <IconButton size="small" aria-label={`Sync ${s.label || s.url} now`}
                              onClick={() => handleSyncSource(s)} disabled={syncingId === s.id || s.enabled === false}>
                              {syncingId === s.id ? <CircularProgress size={16} /> : <Sync fontSize="small" />}
                            </IconButton>
                          </span>
                        </Tooltip>
                        <Tooltip title="Remove source and its stored text">
                          <IconButton size="small" color="error" aria-label={`Remove ${s.label || s.url}`} onClick={() => handleDeleteSource(s)}>
                            <Delete fontSize="small" />
                          </IconButton>
                        </Tooltip>
                      </Box>
                      {isX && (s.sync_schedule || 'manual') !== 'manual' && (
                        <Typography variant="caption" color="text.secondary" sx={{ flexBasis: '100%', pl: 4 }}>
                          X is synced at most once every 24 hours, whether manually or on a schedule.
                        </Typography>
                      )}
                    </ListItem>
                  </React.Fragment>
                );
              })}
            </List>
          )}
          <SourceTextDrawer
            open={Boolean(previewSource)} onClose={() => setPreviewSource(null)}
            botId={botId} groupId={groupId} source={previewSource}
            onChanged={(updated) => { if (updated) setSources(prev => prev.map(x => (x.id === updated.id ? updated : x))); loadDocs(); }}
          />
      </CollapsibleCard>

      {/* Document list */}
      <CollapsibleCard id="tg.ai.kb_documents" title={`Indexed documents (${docs.length})`} icon={<Description />}>
          {docs.length === 0 ? (
            <Typography variant="body2" color="text.secondary">No documents uploaded yet.</Typography>
          ) : (
            <List disablePadding>
              {docs.map((doc, i) => (
                <React.Fragment key={doc.id}>
                  {i > 0 && <Divider />}
                  <ListItem disableGutters>
                    <Description sx={{ mr: 1.5, color: 'text.secondary' }} />
                    <ListItemText
                      primary={doc.filename}
                      secondary={`${doc.chunk_count} chunks indexed · ${new Date(doc.created_at).toLocaleDateString()}`}
                    />
                    <ListItemSecondaryAction>
                      <Chip label={doc.file_type.toUpperCase()} size="small" sx={{ mr: 1 }} />
                      <IconButton aria-label="Delete" size="small" color="error" onClick={() => handleDelete(doc.id, doc.filename)}>
                        <Delete fontSize="small" />
                      </IconButton>
                    </ListItemSecondaryAction>
                  </ListItem>
                </React.Fragment>
              ))}
            </List>
          )}
      </CollapsibleCard>
    </Box>
  );
}
