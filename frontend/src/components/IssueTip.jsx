import React, { useState } from 'react';
import { Box, Button, IconButton, Popover, Stack, Typography } from '@mui/material';
import { WarningAmberRounded } from '@mui/icons-material';

function readNoted(id) {
  try { return localStorage.getItem(id); } catch { return null; }
}

/**
 * A small amber "!" placed next to a feature when something blocks it (the
 * bot's role is too low, a permission is missing). Tap it for the details and
 * how to fix. "Noted" hides it for this condition: if `signature` changes later
 * (say, another role ends up above the bot) it comes back.
 *
 * Props:
 *   id         localStorage key for "Noted" (one per server + issue)
 *   signature  string that describes the current condition
 *   title      one-line summary, shown in bold
 *   children   the details
 *   fix        how to fix (string or nodes)
 *   action     optional extra node in the popover footer (e.g. "Check again")
 *   onNoted    called after "Noted" (lets a parent row hide itself)
 */
export default function IssueTip({ id, signature = '', title, children, fix, action = null, onNoted, sx }) {
  const [anchor, setAnchor] = useState(null);
  const [noted, setNoted] = useState(() => readNoted(id));
  if (noted !== null && noted === String(signature)) return null;

  const close = () => setAnchor(null);
  const markNoted = () => {
    try { localStorage.setItem(id, String(signature)); } catch { /* private mode */ }
    setNoted(String(signature));
    close();
    onNoted?.();
  };
  const stop = (e) => e.stopPropagation();

  return (
    <>
      <IconButton
        size="small"
        aria-label={`Issue: ${title}`}
        aria-haspopup="dialog"
        onClick={(e) => { e.stopPropagation(); setAnchor(anchor ? null : e.currentTarget); }}
        onFocus={stop}
        onMouseDown={stop}
        sx={{ p: 0.5, color: 'warning.main', ...sx }}
      >
        <WarningAmberRounded sx={{ fontSize: 18 }} />
      </IconButton>
      <Popover
        open={Boolean(anchor)}
        anchorEl={anchor}
        onClose={close}
        onClick={stop}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }}
        transformOrigin={{ vertical: 'top', horizontal: 'center' }}
        PaperProps={{ sx: { maxWidth: 340, p: 1.5, borderRadius: 2 } }}
      >
        <Box role="dialog" aria-label={title}>
          <Typography variant="subtitle2" sx={{ mb: 0.5 }}>{title}</Typography>
          {children && (typeof children === 'string'
            ? <Typography variant="body2" color="text.secondary">{children}</Typography>
            : children)}
          {fix && (
            <Box sx={{ mt: 1 }}>
              <Typography variant="caption" fontWeight={600} sx={{ display: 'block' }}>How to fix</Typography>
              {typeof fix === 'string' ? <Typography variant="body2" color="text.secondary">{fix}</Typography> : fix}
            </Box>
          )}
          <Stack direction="row" spacing={1} justifyContent="flex-end" sx={{ mt: 1.5 }}>
            {action}
            <Button size="small" onClick={markNoted}>Noted</Button>
          </Stack>
        </Box>
      </Popover>
    </>
  );
}
