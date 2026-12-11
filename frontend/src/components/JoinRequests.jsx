import React, { useEffect, useState } from 'react';
import {
  Alert, Box, Button, FormControl, FormControlLabel, Grid, InputLabel, MenuItem, Select, Switch, TextField, Typography,
} from '@mui/material';
import { ContentCopy, LinkOutlined } from '@mui/icons-material';
import { toast } from 'react-toastify';
import DurationPicker from './DurationPicker';
import { MessagePreview, PreviewPanel } from './preview/MessagePreview';
import { joinRequests as api } from '../services/api';

// Mirrors DEFAULT_TEXT in backend/join_requests.py.
const DEFAULT_TEXT = "Hi {name}! Answer below and you'll be let into {group}.";

/** Join-request screening for Telegram groups that approve new members. Saved with the page. */
export default function JoinRequests({ botId, groupId, value, onChange, groupName }) {
  const [status, setStatus] = useState(null);
  const [link, setLink] = useState('');
  const [busy, setBusy] = useState(false);
  const on = !!value.enabled;
  const method = value.method || 'button';

  useEffect(() => {
    if (!on) return undefined;
    let live = true;
    api.status(botId, groupId).then(({ data }) => { if (live) setStatus(data); }).catch(() => {});
    return () => { live = false; };
  }, [on, botId, groupId]);

  const createLink = async () => {
    setBusy(true);
    try {
      const { data } = await api.createLink(botId, groupId);
      setLink(data.link);
    } catch (e) {
      toast.error(e.response?.data?.error || "Couldn't create the link");
    } finally {
      setBusy(false);
    }
  };
  const copy = () => navigator.clipboard.writeText(link).then(() => toast.success('Link copied'), () => toast.error("Couldn't copy"));

  const text = (value.message || DEFAULT_TEXT).split('{name}').join('Sam').split('{group}').join(groupName || 'your group');
  const handled = status ? status.approved + status.declined + status.waiting : 0;

  return (
    <Box>
      <FormControlLabel control={<Switch checked={on} onChange={(e) => onChange('enabled', e.target.checked)} />} label="Screen join requests" />

      {on && status?.kill_switch && <Alert severity="warning" sx={{ mt: 1.5 }}>Screening is paused for maintenance. Requests wait for an admin.</Alert>}
      {on && status?.can_invite === false && (
        <Alert severity="warning" sx={{ mt: 1.5 }}>The bot can’t see join requests yet. In Telegram, give it the admin right “Invite users via link”.</Alert>
      )}
      {on && status?.approval_on === false && (
        <Alert severity="info" sx={{ mt: 1.5 }}>
          This group lets people join without asking. Turn on “Approve new members” in Telegram (group settings, then Group type), or share an approval link from below.
        </Alert>
      )}

      {on && (
        <>
          <Grid container spacing={2} sx={{ mt: 0.5 }}>
            <Grid item xs={12} sm={6}>
              <FormControl fullWidth size="small">
                <InputLabel id="jr-method">Question</InputLabel>
                <Select labelId="jr-method" label="Question" value={method} onChange={(e) => onChange('method', e.target.value)}>
                  <MenuItem value="button">Press a button</MenuItem>
                  <MenuItem value="math">Solve a small sum</MenuItem>
                  <MenuItem value="none">No question, only the checks below</MenuItem>
                </Select>
              </FormControl>
            </Grid>
            {method !== 'none' && (
              <>
                <Grid item xs={12} sm={6}>
                  <FormControl fullWidth size="small">
                    <InputLabel id="jr-fail">If they fail or don’t answer</InputLabel>
                    <Select labelId="jr-fail" label="If they fail or don’t answer" value={value.on_fail || 'decline'} onChange={(e) => onChange('on_fail', e.target.value)}>
                      <MenuItem value="decline">Decline the request</MenuItem>
                      <MenuItem value="leave">Leave it for an admin</MenuItem>
                    </Select>
                  </FormControl>
                </Grid>
                <Grid item xs={12} sm={6}>
                  <DurationPicker size="small" unit="minutes" label="Time to answer" min={1} presets={[1, 2, 5, 10, 30, 60, 360, 1440]}
                    value={value.timeout_minutes ?? 5} onChange={(v) => onChange('timeout_minutes', v)} />
                </Grid>
              </>
            )}
          </Grid>

          <FormControlLabel sx={{ mt: 1 }}
            control={<Switch checked={!!value.require_username} onChange={(e) => onChange('require_username', e.target.checked)} />}
            label="Decline people without a Telegram username" />

          {method !== 'none' && (
            <>
              <TextField fullWidth multiline minRows={2} size="small" sx={{ mt: 2 }} label="Message" placeholder={DEFAULT_TEXT}
                value={value.message || ''} inputProps={{ maxLength: 1000 }} helperText="{name} and {group} are filled in."
                onChange={(e) => onChange('message', e.target.value)} />
              <PreviewPanel label="Preview message">
                <MessagePreview platform="telegram" kind="join question" syntax="none" plain text={method === 'math' ? `${text}\n\n7 + 5 = ?` : text}
                  buttons={method === 'math' ? [['9', '12', '14', '8'].map((t) => ({ text: t }))] : [[{ text: "I'm human, let me in" }]]} />
              </PreviewPanel>
            </>
          )}

          <Box sx={{ mt: 2, display: 'flex', gap: 1, flexWrap: 'wrap', alignItems: 'center' }}>
            {link ? (
              <>
                <Typography variant="body2" sx={{ overflowWrap: 'anywhere' }}>{link}</Typography>
                <Button size="small" startIcon={<ContentCopy />} onClick={copy}>Copy</Button>
              </>
            ) : (
              <Button size="small" variant="outlined" startIcon={<LinkOutlined />} disabled={busy} onClick={createLink}>Create approval link</Button>
            )}
          </Box>
          {handled > 0 && (
            <Typography variant="body2" color="text.secondary" sx={{ mt: 2 }}>
              Last 7 days: {status.approved} let in, {status.declined} declined, {status.waiting} left for an admin.
            </Typography>
          )}
        </>
      )}
    </Box>
  );
}
