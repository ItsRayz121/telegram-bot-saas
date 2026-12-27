import React, { useState } from 'react';
import { IconButton, InputAdornment, Popover, Typography, Box } from '@mui/material';
import { HelpOutline, InfoOutlined } from '@mui/icons-material';

/**
 * A small "?" that opens a short explanation on tap or click.
 *
 * Use it instead of a paragraph or an info Alert under a setting: the
 * explanation is there when someone wants it and takes no room otherwise.
 * Works on touch (tap) as well as with a mouse or keyboard.
 *
 * Props:
 *   title     what the tip is about; also the button's accessible name
 *   children  the explanation (string, nodes, or (close) => nodes)
 *   size      'small' (default) | 'medium'
 *   icon      optional element to show instead of the "?" (e.g. a status check)
 *   label     accessible name when `icon` is given (default "Help: <title>")
 *   kind      'help' (default, a "?") | 'info' (an "i", for facts like counts or notes)
 */
export default function HelpTip({ title = 'More info', children, size = 'small', sx, icon = null, label, kind = 'help' }) {
  const [anchor, setAnchor] = useState(null);
  const open = Boolean(anchor);
  const stop = (e) => e.stopPropagation();
  return (
    <>
      <IconButton
        size={size}
        aria-label={label || `${kind === 'info' ? 'Info' : 'Help'}: ${title}`}
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={(e) => { e.stopPropagation(); setAnchor(open ? null : e.currentTarget); }}
        onFocus={stop}
        onMouseDown={stop}
        sx={{ p: 0.5, color: 'text.secondary', '&:hover': { color: 'primary.main' }, ...sx }}
      >
        {icon || (kind === 'info'
          ? <InfoOutlined sx={{ fontSize: size === 'small' ? 18 : 22 }} />
          : <HelpOutline sx={{ fontSize: size === 'small' ? 18 : 22 }} />)}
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
          {typeof children === 'function'
            ? children(() => setAnchor(null))
            : typeof children === 'string'
              ? <Typography variant="body2" color="text.secondary">{children}</Typography>
              : children}
        </Box>
      </Popover>
    </>
  );
}

/** InputProps for a text field whose explanation sits behind a "?" at its right edge. */
export const fieldHelp = (title, text) => ({
  endAdornment: <InputAdornment position="end"><HelpTip title={title} sx={{ mr: -0.75 }}>{text}</HelpTip></InputAdornment>,
});
