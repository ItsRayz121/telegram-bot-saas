import React, { useState } from 'react';
import { Button, Menu, MenuItem, ListItemText, Divider, Typography } from '@mui/material';
import { ExpandMore } from '@mui/icons-material';

// Adds ?access=full to an "Add Guildizer" link. The API then asks Discord for
// Administrator on top of the normal permissions, so an owner who unticks Administrator
// on Discord's screen still gets everything else.
export function withFullAccess(href) {
  if (!href) return href;
  try {
    const u = new URL(href, window.location.origin);
    u.searchParams.set('access', 'full');
    return u.toString();
  } catch {
    return `${href}${href.includes('?') ? '&' : '?'}access=full`;
  }
}

// "Add Guildizer" with a choice of access. Limited is the recommended default:
// a leaked bot token can then do far less damage. Full access (Administrator) is for
// owners who don't want to add the bot to private channels themselves.
// Without `fullAccess` (switched off on the API) it is a plain link.
export default function AddGuildizerButton({ href, fullAccess = true, children, ...buttonProps }) {
  const [anchor, setAnchor] = useState(null);
  if (!href) return null;
  if (!fullAccess) {
    return <Button {...buttonProps} href={href} target="_blank" rel="noopener noreferrer">{children}</Button>;
  }
  const close = () => setAnchor(null);
  return (
    <>
      <Button
        {...buttonProps}
        endIcon={buttonProps.endIcon || <ExpandMore />}
        aria-haspopup="menu"
        aria-expanded={anchor ? 'true' : undefined}
        onClick={(e) => setAnchor(e.currentTarget)}
      >
        {children}
      </Button>
      <Menu anchorEl={anchor} open={!!anchor} onClose={close} PaperProps={{ sx: { maxWidth: 340 } }}>
        <MenuItem component="a" href={href} target="_blank" rel="noopener noreferrer" onClick={close} sx={{ whiteSpace: 'normal', py: 1.25 }}>
          <ListItemText
            primary="Limited access (recommended)"
            secondary="Only the permissions Guildizer uses. For private channels, add the Guildizer role to them, or let the dashboard create a private log channel."
          />
        </MenuItem>
        <Divider />
        <MenuItem component="a" href={withFullAccess(href)} target="_blank" rel="noopener noreferrer" onClick={close} sx={{ whiteSpace: 'normal', py: 1.25 }}>
          <ListItemText
            primary="Full access (Administrator)"
            secondary="Works in every channel, including private ones, with nothing to set up. Gives the bot full control of the server."
          />
        </MenuItem>
        <Typography variant="caption" color="text.disabled" component="div" sx={{ px: 2, pt: 0.5, pb: 1 }}>
          Either way, keep the Guildizer role above the roles it should moderate.
        </Typography>
      </Menu>
    </>
  );
}
