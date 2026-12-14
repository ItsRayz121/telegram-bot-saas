import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Box, Typography, TextField, CircularProgress, Alert,
  List, ListItem, ListItemText, Stack, Switch, IconButton, Button, Collapse,
  Chip, LinearProgress, Divider, Menu, MenuItem, ListItemIcon,
} from '@mui/material';
import {
  Delete, Add, ExpandMore, ExpandLess, UploadFile, Description, Link as LinkIcon, Notes,
} from '@mui/icons-material';
import guildizerApi from '../../../services/guildizerApi';
import GuildizerCollapsibleCard from '../../../components/guildizer/GuildizerCollapsibleCard';
import GuildizerKnowledgeSources from '../../../components/guildizer/GuildizerKnowledgeSources';
import KnowledgeTryBox from '../../../components/guildizer/KnowledgeTryBox';

const ALLOWED = ['pdf', 'docx', 'txt', 'md'];

export default function KnowledgeTab({ guildId }) {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [docs, setDocs] = useState([]);
  const [title, setTitle] = useState('');
  const [content, setContent] = useState('');
  const [busy, setBusy] = useState(false);
  // Add menu: null | 'source' (website / X / YouTube link) | 'text' (a typed entry)
  const [addAnchor, setAddAnchor] = useState(null);
  const [adding, setAdding] = useState(null);

  // Upload state
  const fileRef = useRef(null);
  const [uploading, setUploading] = useState(false);
  const [progress, setProgress] = useState(0);
  const [stage, setStage] = useState('');

  const load = useCallback(async () => {
    try {
      const { data } = await guildizerApi.get(`/api/guilds/${guildId}/knowledge`);
      setDocs(data.documents || []); setError(null);
    } catch { setError('Failed to load the knowledge base.'); }
    setLoading(false);
  }, [guildId]);

  useEffect(() => { load(); }, [load]);

  async function add() {
    setBusy(true);
    try {
      await guildizerApi.post(`/api/guilds/${guildId}/knowledge`, { title, content });
      setTitle(''); setContent(''); setAdding(null);
      await load();
    } catch { setError('Could not save the document.'); }
    setBusy(false);
  }

  async function upload(e) {
    const file = e.target.files?.[0];
    if (!file) return;
    const ext = (file.name.split('.').pop() || '').toLowerCase();
    if (!ALLOWED.includes(ext)) {
      setError(`Unsupported file type. Use: ${ALLOWED.join(', ')}`);
      if (fileRef.current) fileRef.current.value = '';
      return;
    }
    // Reject oversize files BEFORE uploading so we never stall at 99% on the
    // server-side size cap.
    const MAX_BYTES = 5 * 1024 * 1024;
    if (file.size > MAX_BYTES) {
      setError(`"${file.name}" is ${(file.size / 1024 / 1024).toFixed(1)} MB — files must be under 5 MB.`);
      if (fileRef.current) fileRef.current.value = '';
      return;
    }
    setUploading(true); setProgress(0); setStage('Uploading…'); setError(null);
    try {
      const fd = new FormData();
      fd.append('file', file);
      await guildizerApi.post(`/api/guilds/${guildId}/knowledge/upload`, fd, {
        headers: { 'Content-Type': 'multipart/form-data' },
        onUploadProgress: (ev) => {
          if (!ev.total) return;
          const pct = Math.round((ev.loaded / ev.total) * 100);
          setProgress(pct);
          setStage(pct >= 100 ? 'Indexing…' : 'Uploading…');
        },
      });
      await load();
    } catch (err) {
      setError(err.response?.data?.detail || err.response?.data?.error || 'Upload failed.');
    } finally {
      setUploading(false); setProgress(0); setStage('');
      if (fileRef.current) fileRef.current.value = '';
    }
  }

  if (loading) return <Box sx={{ display: 'grid', placeItems: 'center', py: 4 }}><CircularProgress /></Box>;

  return (
    <GuildizerCollapsibleCard id="ai.knowledge_base" title="Knowledge base"
      help="The AI answers /ask (and automatic replies) from your own FAQ, rules and guides instead of guessing. Upload a file (PDF, DOCX, TXT or MD, up to 5 MB), or use Add for a website, X or YouTube link or a typed entry. Text is extracted and indexed; without an OpenAI key it still answers by keyword search.">
      {error && <Alert severity="warning" sx={{ mb: 1 }} onClose={() => setError(null)}>{error}</Alert>}

      {uploading && (
        <Box sx={{ mb: 1.5 }}>
          <Box sx={{ display: 'flex', justifyContent: 'space-between', mb: 0.5 }}>
            <Typography variant="caption" color="text.secondary">{stage}</Typography>
            <Typography variant="caption" color="text.secondary">{progress}%</Typography>
          </Box>
          <LinearProgress variant={stage === 'Indexing…' ? 'indeterminate' : 'determinate'}
            value={progress} sx={{ borderRadius: 1 }} />
        </Box>
      )}
      <input type="file" ref={fileRef} style={{ display: 'none' }}
        accept=".pdf,.txt,.md,.docx" onChange={upload} />
      <Stack direction="row" spacing={1}>
        <Button variant="outlined" startIcon={<UploadFile />} disabled={uploading} sx={{ flex: 1 }}
          onClick={() => fileRef.current?.click()}>
          {uploading ? (stage || 'Processing…') : 'Upload file'}
        </Button>
        <Button variant="outlined" startIcon={<Add />} endIcon={<ExpandMore />} sx={{ flex: 1 }}
          aria-haspopup="menu" aria-expanded={!!addAnchor} onClick={(e) => setAddAnchor(e.currentTarget)}>
          Add
        </Button>
      </Stack>
      <Menu anchorEl={addAnchor} open={!!addAnchor} onClose={() => setAddAnchor(null)}>
        <MenuItem onClick={() => { setAdding('source'); setAddAnchor(null); }}>
          <ListItemIcon><LinkIcon fontSize="small" /></ListItemIcon>Website, X or YouTube link
        </MenuItem>
        <MenuItem onClick={() => { setAdding('text'); setAddAnchor(null); }}>
          <ListItemIcon><Notes fontSize="small" /></ListItemIcon>Text entry
        </MenuItem>
      </Menu>

      {/* Only the chosen form shows; sources already added are listed either way. */}
      <Box sx={{ mt: 2 }}>
        <GuildizerKnowledgeSources guildId={guildId} showAdd={adding === 'source'}
          onAdded={() => setAdding(null)} onCancel={() => setAdding(null)} />
      </Box>

      {adding === 'text' && (
        <Box sx={{ mt: 2 }}>
          <Typography variant="subtitle2" fontWeight={600} mb={0.5}>Add a text entry</Typography>
          <TextField fullWidth size="small" margin="dense" label="Title" value={title} autoFocus
            inputProps={{ maxLength: 200 }} onChange={(e) => setTitle(e.target.value)} />
          <TextField fullWidth multiline minRows={3} size="small" margin="dense" label="Content"
            value={content} inputProps={{ maxLength: 8000 }} onChange={(e) => setContent(e.target.value)} />
          <Stack direction="row" spacing={1} sx={{ mt: 1 }}>
            <Button startIcon={<Add />} variant="contained" size="small"
              disabled={busy || !title.trim() || !content.trim()} onClick={add}>
              Add entry
            </Button>
            <Button size="small" color="inherit" onClick={() => setAdding(null)}>Cancel</Button>
          </Stack>
        </Box>
      )}

      <Divider sx={{ my: 2 }} />
      <KnowledgeTryBox guildId={guildId} />

      {/* ── Indexed documents ────────────────────────────────────────────── */}
      <Typography variant="subtitle2" fontWeight={600} sx={{ mt: 2.5, mb: 0.5 }}>
        Indexed documents ({docs.length})
      </Typography>
      <List dense>
        {docs.map((d) => <DocRow key={d.id} guildId={guildId} doc={d} onChanged={load} />)}
        {docs.length === 0 && <Typography variant="body2" color="text.secondary">No documents yet.</Typography>}
      </List>
    </GuildizerCollapsibleCard>
  );
}

function DocRow({ guildId, doc, onChanged }) {
  const [open, setOpen] = useState(false);
  const [content, setContent] = useState(doc.content);
  const [busy, setBusy] = useState(false);
  const isFile = (doc.file_type || 'text') !== 'text';

  async function save() {
    setBusy(true);
    try {
      await guildizerApi.put(`/api/guilds/${guildId}/knowledge/${doc.id}`, { content });
      await onChanged();
    } catch { /* parent reload surfaces issues */ }
    setBusy(false);
  }

  const meta = isFile
    ? `${doc.chunk_count} chunk${doc.chunk_count === 1 ? '' : 's'} indexed · ${doc.created_at ? new Date(doc.created_at).toLocaleDateString() : ''}`
    : `${(doc.content || '').length} chars · updated ${doc.updated_at ? new Date(doc.updated_at).toLocaleString() : ''}`;

  return (
    <>
      {/* Flex row (not absolute secondaryAction) so the filename/meta truncate and
          the badge + toggles never overlap them. */}
      <ListItem disableGutters divider sx={{ gap: 1, alignItems: 'center' }}>
        {isFile && <Description sx={{ color: 'text.secondary', fontSize: 18, flexShrink: 0 }} />}
        <ListItemText sx={{ my: 0, minWidth: 0 }} primary={doc.filename || doc.title} secondary={meta}
          primaryTypographyProps={{ variant: 'body2', fontWeight: 600, noWrap: true }}
          secondaryTypographyProps={{ variant: 'caption', noWrap: true }} />
        <Stack direction="row" spacing={0.5} alignItems="center" sx={{ flexShrink: 0 }}>
          {isFile && <Chip size="small" label={(doc.file_type || '').toUpperCase()} sx={{ height: 20, fontSize: '0.6875rem' }} />}
          <Switch size="small" checked={doc.enabled}
            onChange={(e) => guildizerApi.put(`/api/guilds/${guildId}/knowledge/${doc.id}`, { enabled: e.target.checked }).then(onChanged)} />
          {!isFile && (
            <IconButton size="small" onClick={() => setOpen((v) => !v)}>
              {open ? <ExpandLess /> : <ExpandMore />}
            </IconButton>
          )}
          <IconButton aria-label="Delete" size="small" color="error"
            onClick={() => guildizerApi.delete(`/api/guilds/${guildId}/knowledge/${doc.id}`).then(onChanged)}>
            <Delete fontSize="small" />
          </IconButton>
        </Stack>
      </ListItem>
      {!isFile && (
        <Collapse in={open}>
          <Box sx={{ pb: 1.5 }}>
            <TextField fullWidth multiline minRows={3} size="small" value={content}
              inputProps={{ maxLength: 8000 }} onChange={(e) => setContent(e.target.value)} />
            <Button size="small" variant="outlined" sx={{ mt: 0.5 }} disabled={busy} onClick={save}>
              Save changes
            </Button>
          </Box>
        </Collapse>
      )}
    </>
  );
}
