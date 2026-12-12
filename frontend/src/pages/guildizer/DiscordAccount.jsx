import React, { useEffect, useState } from 'react';
import {
  Avatar, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, Divider, ListItemIcon, ListItemText,
  Menu, MenuItem, Typography,
} from '@mui/material';
import { Add, Check, ExpandMore, LinkOff, ManageAccounts } from '@mui/icons-material';
import { useNavigate } from 'react-router-dom';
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

// Compact account chip: avatar, display name and @handle, one menu for switching,
// adding another Discord account, managing connections and disconnecting.
// Renders nothing until we know who it is.
export default function DiscordAccount({ me, dense = false, onDisconnect = null, showManage = true }) {
  const [open, setOpen] = useState(false);
  const [anchor, setAnchor] = useState(null);
  const [accounts, setAccounts] = useState([]);
  const navigate = useNavigate();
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
  const name = me.global_name || me.username || 'Discord account';
  const size = dense ? 22 : 28;
  const chip = (
    <>
      <Avatar src={me.avatar_url || undefined} alt="" sx={{ width: size, height: size, fontSize: 12 }}>
        {(name || '?').slice(0, 1).toUpperCase()}
      </Avatar>
      <Box sx={{ minWidth: 0, textAlign: 'left', lineHeight: 1.2 }}>
        <Typography variant="body2" fontWeight={600} noWrap component="span" display="block">{name}</Typography>
        <Typography variant="caption" color="text.secondary" noWrap component="span" display="block">
          <Box component="span" sx={{ position: 'absolute', width: '1px', height: '1px', overflow: 'hidden', whiteSpace: 'nowrap', clip: 'rect(0 0 0 0)' }}>Connected as </Box>
          {discordHandle(me)}
        </Typography>
      </Box>
    </>
  );
  // Inside Discord (Activity) the account is whoever runs Discord: nothing to switch here.
  if (inActivity) return <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 0 }}>{chip}</Box>;

  return (
    <>
      <Button
        onClick={(e) => setAnchor(e.currentTarget)} color="inherit"
        aria-haspopup="menu" aria-expanded={anchor ? 'true' : undefined} aria-label={`Discord account ${discordHandle(me)}`}
        endIcon={<ExpandMore fontSize="small" sx={{ color: 'text.secondary' }} />}
        sx={{
          textTransform: 'none', gap: 1, px: 1, py: 0.5, minWidth: 0, maxWidth: '100%',
          border: '1px solid', borderColor: 'divider', borderRadius: 2, justifyContent: 'flex-start',
        }}
      >
        {chip}
      </Button>
      <Menu anchorEl={anchor} open={!!anchor} onClose={() => setAnchor(null)}>
        {accounts.length > 1 && accounts.map((a) => {
          const current = a.id === String(me.id);
          return (
            <MenuItem key={a.id} selected={current} onClick={() => { setAnchor(null); if (!current) switchDiscordAccount(a.id); }}>
              <ListItemIcon>
                <Avatar src={a.avatar_url || undefined} alt="" sx={{ width: 22, height: 22, fontSize: 11 }}>
                  {(a.username || '?').slice(0, 1).toUpperCase()}
                </Avatar>
              </ListItemIcon>
              <ListItemText primary={a.global_name || discordHandle(a)} secondary={a.global_name ? discordHandle(a) : null} />
              {current && <Check fontSize="small" sx={{ ml: 1.5, color: 'success.main' }} />}
            </MenuItem>
          );
        })}
        {accounts.length > 1 && <Divider />}
        <MenuItem onClick={() => { setAnchor(null); setOpen(true); }}>
          <ListItemIcon><Add fontSize="small" /></ListItemIcon>
          <ListItemText primary="Add another account" />
        </MenuItem>
        {showManage && (
          <MenuItem onClick={() => { setAnchor(null); navigate('/settings#discord'); }}>
            <ListItemIcon><ManageAccounts fontSize="small" /></ListItemIcon>
            <ListItemText primary="Manage connections" />
          </MenuItem>
        )}
        {onDisconnect && (
          <MenuItem onClick={() => { setAnchor(null); onDisconnect(); }} sx={{ color: 'text.secondary' }}>
            <ListItemIcon><LinkOff fontSize="small" /></ListItemIcon>
            <ListItemText primary="Disconnect Discord" />
          </MenuItem>
        )}
      </Menu>
      <SwitchAccountDialog open={open} onClose={() => setOpen(false)} me={me} />
    </>
  );
}
