import React, { useState } from 'react';
import {
  Avatar, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, Typography,
} from '@mui/material';
import { guildizerLoginUrl } from '../../services/guildizerApi';
import { isDiscordActivity } from '../../utils/discordActivity';

export const discordHandle = (me) => (me?.username ? `@${me.username}` : (me?.global_name || 'your Discord account'));

// Discord's sign-in link can't force an account picker (its `prompt` only takes
// consent/none), so we explain where Discord's own "Not you?" link is, then go there.
// Coming back links the chosen account to this Telegizer login (re-linking moves it).
export function SwitchAccountDialog({ open, onClose, me }) {
  return (
    <Dialog open={open} onClose={onClose} maxWidth="xs" fullWidth>
      <DialogTitle>Switch Discord account</DialogTitle>
      <DialogContent>
        <Typography variant="body2" color="text.secondary" paragraph>
          You're connected as <b>{discordHandle(me)}</b>. Discord will open its sign-in screen.
        </Typography>
        <Typography variant="body2" color="text.secondary">
          If it shows the wrong account, click <b>Not you?</b> under the name on Discord's screen,
          sign in with the other account, then press <b>Authorize</b>. Your Telegizer account will
          then use that Discord account.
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

// "Connected as @name · Switch account". Renders nothing until we know who it is.
export default function DiscordAccount({ me, dense = false }) {
  const [open, setOpen] = useState(false);
  if (!me?.id) return null;
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 0, flexWrap: 'wrap' }}>
      <Avatar src={me.avatar_url || undefined} alt="" sx={{ width: dense ? 22 : 28, height: dense ? 22 : 28, fontSize: 12 }}>
        {(me.username || '?').slice(0, 1).toUpperCase()}
      </Avatar>
      <Typography variant="body2" color="text.secondary" noWrap>
        Connected as <b>{discordHandle(me)}</b>
      </Typography>
      {/* Inside Discord (Activity) the account is whoever runs Discord: nothing to switch here. */}
      {!isDiscordActivity() && (
        <Button size="small" variant="text" onClick={() => setOpen(true)} sx={{ textTransform: 'none', flexShrink: 0 }}>
          Not you? Switch account
        </Button>
      )}
      <SwitchAccountDialog open={open} onClose={() => setOpen(false)} me={me} />
    </Box>
  );
}
