import React from 'react';
import { Box, TextField, Typography } from '@mui/material';
import HelpTip from '../HelpTip';

/** XP a good report gives and takes. value: the reports settings, onChange(patch). */
export default function ReportXpFields({ value = {}, onChange }) {
  const field = (key, label, fallback) => (
    <TextField
      size="small" type="number" label={label} fullWidth value={value[key] ?? fallback}
      onChange={(e) => onChange({ [key]: Math.max(0, Math.min(1000, parseInt(e.target.value || '0', 10) || 0)) })}
      inputProps={{ min: 0, max: 1000 }}
    />
  );
  return (
    <Box sx={{ mt: 2 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', mb: 1 }}>
        <Typography variant="subtitle2">XP for a good report</Typography>
        <HelpTip title="XP for a good report">Applied only when an admin marks a report as good. Use 0 to turn a part off. A false report changes no XP.</HelpTip>
      </Box>
      <Box sx={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 1.5 }}>
        {field('reward_xp', 'Reporter gets', 20)}
        {field('penalty_xp', 'Reported loses', 50)}
      </Box>
    </Box>
  );
}
