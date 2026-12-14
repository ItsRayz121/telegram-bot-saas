import React, { useState } from 'react';
import { Box, Button, MenuItem, TextField } from '@mui/material';
import HelpTip from './HelpTip';

// Preset packs for the AutoMod banned-words box: pick a pack, press Add, and onAdd(words)
// gets that pack's list; the parent merges them (deduped) into its own banned-words state.
// Shared by Telegizer (Telegram) and Guildizer (Discord).
export default function BlockedWordPresets({ packs, onAdd, sx }) {
  const [pick, setPick] = useState('');
  if (!packs?.length) return null;
  const pack = packs.find((p) => p.key === pick);
  return (
    <Box sx={{ mt: 1.25, display: 'flex', alignItems: 'center', gap: 1, ...sx }}>
      <TextField
        select size="small" label="Preset pack" value={pick} onChange={(e) => setPick(e.target.value)}
        sx={{ flex: 1, minWidth: 0 }}
      >
        {packs.map((p) => (
          <MenuItem key={p.key} value={p.key}>{p.label} · {p.words.length} words</MenuItem>
        ))}
      </TextField>
      <Button
        variant="outlined" size="small" disabled={!pack} sx={{ height: 40, flexShrink: 0 }}
        onClick={() => { onAdd(pack.words); setPick(''); }}
      >
        Add
      </Button>
      <HelpTip title="Preset packs">
        Adds a ready-made list of common scam and spam phrases to your blocked words. The lists are
        conservative; you can edit or remove any word after adding.
        {pack ? ` This pack: ${pack.words.slice(0, 6).join(', ')}…` : ''}
      </HelpTip>
    </Box>
  );
}
