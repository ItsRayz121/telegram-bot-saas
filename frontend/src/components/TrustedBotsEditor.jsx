import React, { useState } from 'react';
import { Box, Button, Chip, Stack, TextField, Typography } from '@mui/material';
import { Add, SmartToyOutlined } from '@mui/icons-material';
import HelpTip from './HelpTip';
import EmptyState from './EmptyState';

/**
 * Telegram trusted-bot list: press Add, type the username, Save. Chips remove.
 * Usernames are stored lowercase without the @ (bot_policy.trusted_bot_usernames).
 */
export function normaliseBotUsername(v) {
  return (v || '').trim().replace(/^@+/, '').replace(/^https?:\/\/t\.me\//i, '').toLowerCase();
}

export default function TrustedBotsEditor({ value = [], onChange, disabled = false }) {
  const [adding, setAdding] = useState(false);
  const [input, setInput] = useState('');
  const [error, setError] = useState('');
  const list = value || [];

  const save = () => {
    const uname = normaliseBotUsername(input);
    if (!uname) { setError('Enter the bot username'); return; }
    if (!/^[a-z0-9_]{3,64}$/.test(uname)) { setError('Letters, numbers and _ only'); return; }
    if (!list.includes(uname)) onChange([...list, uname]);
    setInput(''); setError(''); setAdding(false);
  };
  const cancel = () => { setInput(''); setError(''); setAdding(false); };

  return (
    <Box>
      <Stack direction="row" alignItems="center" spacing={0.5} sx={{ mb: 1 }}>
        <Typography variant="subtitle2" fontWeight={600}>Trusted bots</Typography>
        <HelpTip kind="info" title="Trusted bots">
          These bots are never restricted by Bot protection. Approving a bot from an alert adds it here automatically.
        </HelpTip>
        <Box sx={{ flex: 1 }} />
        {!adding && (
          <Button size="small" variant="outlined" startIcon={<Add />} disabled={disabled} onClick={() => setAdding(true)}>
            Add
          </Button>
        )}
      </Stack>

      {adding && (
        <Box sx={{ display: 'flex', gap: 1, alignItems: 'flex-start', mb: 1.5, flexWrap: { xs: 'wrap', sm: 'nowrap' } }}>
          <TextField
            autoFocus fullWidth size="small" label="Bot username" placeholder="@example_bot"
            value={input} error={!!error} helperText={error || ' '}
            onChange={(e) => { setInput(e.target.value); setError(''); }}
            onKeyDown={(e) => {
              if (e.key === 'Enter') { e.preventDefault(); save(); }
              if (e.key === 'Escape') { e.preventDefault(); cancel(); }
            }}
          />
          <Box sx={{ display: 'flex', gap: 1, flexShrink: 0 }}>
            <Button variant="contained" onClick={save} sx={{ height: 40, minWidth: 80 }}>Save</Button>
            <Button onClick={cancel} sx={{ height: 40, minWidth: 80 }}>Cancel</Button>
          </Box>
        </Box>
      )}

      {list.length === 0 && !adding ? (
        <EmptyState icon={<SmartToyOutlined />} text="No trusted bots yet." />
      ) : (
        <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1 }}>
          {list.map((u) => (
            <Chip
              key={u} label={`@${u}`} disabled={disabled}
              onDelete={() => onChange(list.filter((x) => x !== u))}
            />
          ))}
        </Box>
      )}
    </Box>
  );
}
