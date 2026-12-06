import React, { useState } from 'react';
import { IconButton, Popover, Typography, Box } from '@mui/material';
import { HelpOutline } from '@mui/icons-material';

/**
 * A small "?" that opens a short explanation on tap or click.
 *
 * Use it instead of a paragraph or an info Alert under a setting: the
 * explanation is there when someone wants it and takes no room otherwise.
 * Works on touch (tap) as well as with a mouse or keyboard.
 *
 * Props:
 *   title     what the tip is about; also the button's accessible name
 *   children  the explanation (string or nodes)
 *   size      'small' (default) | 'medium'
 */
export default function HelpTip({ title = 'More info', children, size = 'small', sx }) {
  const [anchor, setAnchor] = useState(null);
  const open = Boolean(anchor);
  const stop = (e) => e.stopPropagation();
  return (
    <>
      <IconButton
        size={size}
        aria-label={`Help: ${title}`}
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={(e) => { e.stopPropagation(); setAnchor(open ? null : e.currentTarget); }}
        onFocus={stop}
        onMouseDown={stop}
        sx={{ p: 0.5, color: 'text.secondary', '&:hover': { color: 'primary.main' }, ...sx }}
      >
        <HelpOutline sx={{ fontSize: size === 'small' ? 18 : 22 }} />
      </IconButton>
      <Popover
        open={open}
        anchorEl={anchor}
        onClose={(e) => { e?.stopPropagation?.(); setAnchor(null); }}
        onClick={stop}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }}
        transformOrigin={{ vertical: 'top', horizontal: 'center' }}
        PaperProps={{ sx: { maxWidth: 320, p: 1.5, borderRadius: 2 } }}
      >
        <Box role="dialog" aria-label={title}>
          {title && title !== 'More info' && (
            <Typography variant="subtitle2" sx={{ mb: 0.5 }}>{title}</Typography>
          )}
          {typeof children === 'string'
            ? <Typography variant="body2" color="text.secondary">{children}</Typography>
            : children}
        </Box>
      </Popover>
    </>
  );
}
