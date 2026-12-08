import React, { useState } from 'react';
import { Button, Menu, MenuItem, ListItemText, Divider, Typography } from '@mui/material';
import { ExpandMore } from '@mui/icons-material';

function withAccess(href, level) {
  if (!href) return href;
  try {
    const u = new URL(href, window.location.origin);
    u.searchParams.set('access', level);
    return u.toString();
  } catch {
    return `${href}${href.includes('?') ? '&' : '?'}access=${level}`;
  }
}

// Adds ?access=full to an "Add Guildizer" link. The API then asks Discord for
// Administrator on top of the normal permissions, so an owner who unticks Administrator
// on Discord's screen still gets everything else. (Full is also the API's default.)
export const withFullAccess = (href) => withAccess(href, 'full');
// Adds ?access=limited: only the permissions Guildizer uses, no Administrator.
export const withLimitedAccess = (href) => withAccess(href, 'limited');

// "Add Guildizer" with a choice of access. Full access (Administrator) is the default,
// like most big moderation bots: it works in every channel with nothing to set up.
// Limited is for owners who prefer the smallest permission set.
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
        <MenuItem component="a" href={withFullAccess(href)} target="_blank" rel="noopener noreferrer" onClick={close} sx={{ whiteSpace: 'normal', py: 1.25 }}>
          <ListItemText
            primary="Full access (recommended)"
            secondary="Administrator. Works in every channel, including private ones, with nothing to set up."
          />
        </MenuItem>
        <Divider />
        <MenuItem component="a" href={withLimitedAccess(href)} target="_blank" rel="noopener noreferrer" onClick={close} sx={{ whiteSpace: 'normal', py: 1.25 }}>
          <ListItemText
            primary="Limited access"
            secondary="Only the permissions Guildizer uses. For private channels, add the Guildizer role to them."
          />
        </MenuItem>
        <Typography variant="caption" color="text.disabled" component="div" sx={{ px: 2, pt: 0.5, pb: 1 }}>
          Either way, keep the Guildizer role above the roles it should moderate.
        </Typography>
      </Menu>
    </>
  );
}
