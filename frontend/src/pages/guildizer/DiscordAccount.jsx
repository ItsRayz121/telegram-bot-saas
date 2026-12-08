import React, { useEffect, useState } from 'react';
import {
  Avatar, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, ListItemIcon, ListItemText,
  Menu, MenuItem, Typography,
} from '@mui/material';
import { Add, Check, SwapHoriz } from '@mui/icons-material';
import {
  activeDiscordAccount, guildListCache, guildizerLinkedAccounts, guildizerLoginUrl,
} from '../../services/guildizerApi';
import { isDiscordActivity } from '../../utils/discordActivity';

export const discordHandle = (me) => (me?.username ? `@${me.username}` : (me?.global_name || 'your Discord account'));

// Discord's sign-in link can't force an account picker (its `prompt` only takes
// consent/none), so we explain where Discord's own "Not you?" link is, then go there.
// Coming back links the chosen account to this Telegizer login, next to any others.
export function SwitchAccountDialog({ open, onClose, me }) {
  return (
    <Dialog open={open} onClose={onClose} maxWidth="xs" fullWidth>
      <DialogTitle>Add another Discord account</DialogTitle>
      <DialogContent>
        <Typography variant="body2" color="text.secondary" paragraph>
          You're connected as <b>{discordHandle(me)}</b>. Discord will open its sign-in screen.
        </Typography>
        <Typography variant="body2" color="text.secondary">
          If it shows this account, click <b>Not you?</b> under the name on Discord's screen,
          sign in with the other account, then press <b>Authorize</b>. Both accounts stay on
          your Telegizer account, and you can switch between them here.
        </Typography>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" onClick={() => { window.location.href = guildizerLoginUrl(); }}>
          Continue to Discord
        </Button>
      </DialogActions>
    </Dialog>
  );
}

export function switchDiscordAccount(id) {
  activeDiscordAccount.set(id);
  guildListCache.clear();
  window.location.reload();
}

// "Connected as @name · Switch / Add account". Renders nothing until we know who it is.
export default function DiscordAccount({ me, dense = false }) {
  const [open, setOpen] = useState(false);
  const [anchor, setAnchor] = useState(null);
  const [accounts, setAccounts] = useState([]);
  const inActivity = isDiscordActivity();

  useEffect(() => {
    if (!me?.id || inActivity || !localStorage.getItem('token')) return undefined;
    let alive = true;
    guildizerLinkedAccounts()
      .then(({ data }) => { if (alive) setAccounts(Array.isArray(data?.accounts) ? data.accounts : []); })
      .catch(() => {});
    return () => { alive = false; };
  }, [me?.id, inActivity]);

  if (!me?.id) return null;
  const others = accounts.filter((a) => a.id !== String(me.id));
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 0, flexWrap: 'wrap' }}>
      <Avatar src={me.avatar_url || undefined} alt="" sx={{ width: dense ? 22 : 28, height: dense ? 22 : 28, fontSize: 12 }}>
        {(me.username || '?').slice(0, 1).toUpperCase()}
      </Avatar>
      <Typography variant="body2" color="text.secondary" noWrap>
        Connected as <b>{discordHandle(me)}</b>
      </Typography>
      {/* Inside Discord (Activity) the account is whoever runs Discord: nothing to switch here. */}
      {!inActivity && (others.length > 0 ? (
        <Button
          size="small" variant="text" startIcon={<SwapHoriz fontSize="small" />}
          onClick={(e) => setAnchor(e.currentTarget)}
          aria-haspopup="menu" aria-expanded={anchor ? 'true' : undefined}
          sx={{ textTransform: 'none', flexShrink: 0 }}
        >
          Switch account
        </Button>
      ) : (
        <Button size="small" variant="text" onClick={() => setOpen(true)} sx={{ textTransform: 'none', flexShrink: 0 }}>
          Not you? Add another account
        </Button>
      ))}
      <Menu anchorEl={anchor} open={!!anchor} onClose={() => setAnchor(null)}>
        {accounts.map((a) => {
          const current = a.id === String(me.id);
          return (
            <MenuItem key={a.id} selected={current} onClick={() => { setAnchor(null); if (!current) switchDiscordAccount(a.id); }}>
              <ListItemIcon>
                <Avatar src={a.avatar_url || undefined} alt="" sx={{ width: 22, height: 22, fontSize: 11 }}>
                  {(a.username || '?').slice(0, 1).toUpperCase()}
                </Avatar>
              </ListItemIcon>
              <ListItemText primary={discordHandle(a)} />
              {current && <Check fontSize="small" sx={{ ml: 1.5, color: 'success.main' }} />}
            </MenuItem>
          );
        })}
        <MenuItem onClick={() => { setAnchor(null); setOpen(true); }}>
          <ListItemIcon><Add fontSize="small" /></ListItemIcon>
          <ListItemText primary="Add another Discord account" />
        </MenuItem>
      </Menu>
      <SwitchAccountDialog open={open} onClose={() => setOpen(false)} me={me} />
    </Box>
  );
}
