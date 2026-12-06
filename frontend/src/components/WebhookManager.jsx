import React, { useState, useEffect } from 'react';
import {
  Box, Card, CardContent, Typography, Button, TextField, Grid,
  Switch, Dialog, DialogTitle, DialogContent,
  DialogActions, IconButton, Chip, Tooltip, Collapse,
  Divider,
} from '@mui/material';
import { Add, Delete, Edit, ContentCopy, ExpandMore, ExpandLess, Webhook } from '@mui/icons-material';
import { toast } from 'react-toastify';
import HelpTip from './HelpTip';
import { webhooks } from '../services/api';

const API_BASE = process.env.REACT_APP_API_URL || '';

export default function WebhookManager({ botId, groupId }) {
  const [hookList, setHookList] = useState([]);
  const [open, setOpen] = useState(false);
  const [editHook, setEditHook] = useState(null);
  const [expanded, setExpanded] = useState({});
  const [form, setForm] = useState({ name: '', description: '', message_template: '📡 *{name}*\n\n{payload}' });

  const load = async () => {
    try {
      const res = await webhooks.list(botId, groupId);
      setHookList(res.data.webhooks || []);
    } catch { toast.error('Failed to load webhooks'); }
  };

  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { load(); }, [botId, groupId]);

  const handleCreate = async () => {
    if (!form.name.trim()) { toast.error('Name is required'); return; }
    try {
      if (editHook) {
        await webhooks.update(botId, groupId, editHook.id, form);
        toast.success('Webhook updated');
      } else {
        await webhooks.create(botId, groupId, form);
        toast.success('Webhook created');
      }
      setOpen(false);
      setEditHook(null);
      setForm({ name: '', description: '', message_template: '📡 *{name}*\n\n{payload}' });
      load();
    } catch (e) { toast.error(e.response?.data?.error || 'Failed'); }
  };

  const handleDelete = async (id) => {
    try {
      await webhooks.delete(botId, groupId, id);
      setHookList(prev => prev.filter(h => h.id !== id));
      toast.success('Deleted');
    } catch { toast.error('Failed to delete'); }
  };

  const handleToggle = async (hook) => {
    try {
      await webhooks.update(botId, groupId, hook.id, { is_active: !hook.is_active });
      setHookList(prev => prev.map(h => h.id === hook.id ? { ...h, is_active: !h.is_active } : h));
    } catch { toast.error('Failed to update'); }
  };

  const openEdit = (hook) => {
    setEditHook(hook);
    setForm({ name: hook.name, description: hook.description || '', message_template: hook.message_template });
    setOpen(true);
  };

  // A ready-to-run example. {price} and {change} show how single JSON keys fill the template.
  const testCommand = (hook) => [
    `curl -X POST "${API_BASE || window.location.origin}/api/webhooks/${hook.webhook_token}/trigger" \\`,
    '  -H "Content-Type: application/json" \\',
    `  -d '{"coin":"BTC","price":"97,250","change":"+2.4%"}'`,
  ].join('\n');

  const copyUrl = (token) => {
    navigator.clipboard.writeText(`${API_BASE}/api/webhooks/${token}/trigger`);
    toast.success('Webhook URL copied!');
  };

  return (
    <Box>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 2 }}>
        <Typography variant="subtitle1" fontWeight={600} noWrap>Your webhooks</Typography>
        <HelpTip title="Webhooks">
          Another app (GitHub, a price feed, your own script) sends a POST with a JSON body to the
          webhook URL, and the bot posts a message in this group. In the template, {'{name}'} is the
          webhook's name, {'{payload}'} lists every JSON field, and {'{any_key}'} inserts one field.
        </HelpTip>
        <Box sx={{ flex: 1 }} />
        <Button variant="contained" sx={{ whiteSpace: 'nowrap', flexShrink: 0 }} startIcon={<Add />} onClick={() => { setEditHook(null); setForm({ name: '', description: '', message_template: '📡 *{name}*\n\n{payload}' }); setOpen(true); }}>
          Add webhook
        </Button>
      </Box>


      {hookList.length === 0 ? (
        <Card><CardContent><Typography color="text.secondary" align="center">No webhooks created yet.</Typography></CardContent></Card>
      ) : (
        hookList.map(hook => (
          <Card key={hook.id} sx={{ mb: 1.5 }}>
            <CardContent sx={{ pb: '12px !important' }}>
              <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                  <Webhook color={hook.is_active ? 'primary' : 'disabled'} />
                  <Typography fontWeight={600}>{hook.name}</Typography>
                  <Chip label={hook.is_active ? 'Active' : 'Inactive'} size="small" color={hook.is_active ? 'success' : 'default'} />
                </Box>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                  <Switch size="small" checked={hook.is_active} onChange={() => handleToggle(hook)} />
                  <Tooltip title="Copy webhook URL">
                    <IconButton size="small" onClick={() => copyUrl(hook.webhook_token)}><ContentCopy fontSize="small" /></IconButton>
                  </Tooltip>
                  <IconButton aria-label="Edit" size="small" onClick={() => openEdit(hook)}><Edit fontSize="small" /></IconButton>
                  <IconButton aria-label="Delete" size="small" color="error" onClick={() => handleDelete(hook.id)}><Delete fontSize="small" /></IconButton>
                  <IconButton size="small" onClick={() => setExpanded(p => ({ ...p, [hook.id]: !p[hook.id] }))}>
                    {expanded[hook.id] ? <ExpandLess /> : <ExpandMore />}
                  </IconButton>
                </Box>
              </Box>
              {hook.description && <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>{hook.description}</Typography>}
              <Collapse in={expanded[hook.id]}>
                <Box sx={{ mt: 1.5, p: 1.5, bgcolor: 'background.paper', borderRadius: 1, border: '1px solid', borderColor: 'divider' }}>
                  <Typography variant="caption" color="text.secondary" display="block" mb={0.5}>Webhook URL (POST to this):</Typography>
                  <Typography variant="body2" sx={{ fontFamily: 'monospace', wordBreak: 'break-all', fontSize: 12 }}>
                    {`${API_BASE}/api/webhooks/${hook.webhook_token}/trigger`}
                  </Typography>
                  <Divider sx={{ my: 1 }} />
                  <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                    <Typography variant="caption" color="text.secondary">Test it (paste in a terminal):</Typography>
                    <Tooltip title="Copy test command">
                      <IconButton size="small" aria-label="Copy test command" onClick={() => { navigator.clipboard.writeText(testCommand(hook)); toast.success('Test command copied'); }}>
                        <ContentCopy fontSize="small" />
                      </IconButton>
                    </Tooltip>
                  </Box>
                  <Typography variant="body2" sx={{ fontFamily: 'monospace', wordBreak: 'break-all', fontSize: 12, whiteSpace: 'pre-wrap' }}>
                    {testCommand(hook)}
                  </Typography>
                  {hook.signing_secret !== undefined && hook.signing_secret !== null && (
                    <Typography variant="caption" color="text.secondary" display="block" mt={0.5}>
                      This webhook is signed: add an X-Telegizer-Signature header (sha256= + HMAC-SHA256 of the body with the signing secret).
                    </Typography>
                  )}
                  <Divider sx={{ my: 1 }} />
                  <Typography variant="caption" color="text.secondary" display="block" mb={0.5}>Message template:</Typography>
                  <Typography variant="body2" sx={{ whiteSpace: 'pre-wrap', fontFamily: 'monospace', fontSize: 12 }}>{hook.message_template}</Typography>
                </Box>
              </Collapse>
            </CardContent>
          </Card>
        ))
      )}

      <Dialog open={open} onClose={() => setOpen(false)} maxWidth="sm" fullWidth>
        <DialogTitle>{editHook ? 'Edit Webhook' : 'Create Webhook'}</DialogTitle>
        <DialogContent>
          <Grid container spacing={2} sx={{ mt: 0.5 }}>
            <Grid item xs={12}>
              <TextField fullWidth label="Name" value={form.name} onChange={e => setForm(p => ({ ...p, name: e.target.value }))} />
            </Grid>
            <Grid item xs={12}>
              <TextField fullWidth label="Description (optional)" value={form.description} onChange={e => setForm(p => ({ ...p, description: e.target.value }))} />
            </Grid>
            <Grid item xs={12}>
              <TextField fullWidth multiline rows={4} label="Message template"
                helperText="Use {name}, {payload}, or any JSON key from POST body"
                value={form.message_template} onChange={e => setForm(p => ({ ...p, message_template: e.target.value }))} />
            </Grid>
          </Grid>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setOpen(false)}>Cancel</Button>
          <Button variant="contained" onClick={handleCreate}>{editHook ? 'Save' : 'Create'}</Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}
