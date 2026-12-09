import React, { useState } from 'react';
import { Box, Chip, Link, Typography } from '@mui/material';

// "3 groups" under a linked account in Settings > Connections; click to list them.
// items: [{ id, title|name, custom_bot?|bot? }]. noun: 'group' | 'server'.
export default function AccountGroups({ items = [], noun = 'group', emptyText }) {
  const [open, setOpen] = useState(false);
  const n = items.length;
  if (!n) {
    return emptyText
      ? <Typography variant="caption" color="text.disabled" component="div">{emptyText}</Typography>
      : null;
  }
  const label = `${n} ${noun}${n === 1 ? '' : 's'}`;
  return (
    <Box>
      <Link component="button" type="button" variant="caption" underline="hover"
        aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        {open ? `Hide ${label}` : (noun === 'group' ? `${label} added` : label)}
      </Link>
      {open && (
        <Box component="ul" sx={{ listStyle: 'none', p: 0, m: 0, mt: 0.5, display: 'flex', flexWrap: 'wrap', gap: 0.5 }}>
          {items.map((g) => {
            const custom = g.custom_bot || (g.bot && g.bot !== 'official');
            return (
              <Box component="li" key={g.id}>
                <Chip size="small" variant="outlined"
                  label={`${g.title || g.name}${custom ? ' · custom bot' : ''}`}
                  sx={{ maxWidth: 240 }} />
              </Box>
            );
          })}
        </Box>
      )}
    </Box>
  );
}
