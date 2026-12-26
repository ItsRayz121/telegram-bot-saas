import React, { createContext, useContext } from 'react';
import { Avatar } from '@mui/material';
import { TelegizerMark } from './TelegizerLogo';
import { GuildizerMark } from './GuildizerLogo';

/**
 * Which bot the page is about: { name, avatar }. A page for a custom bot provides it so
 * every message preview below shows that bot's name and picture instead of ours.
 */
export const BotIdentityContext = createContext(null);
export const useBotIdentity = () => useContext(BotIdentityContext) || {};

/** A bot's picture: its own photo, else our logo for our own bots, else its first letter. */
export default function BotAvatar({ name, src, size = 36, brand, sx }) {
  const own = brand || (/guildizer/i.test(name || '') ? 'guildizer' : /telegizer|echo/i.test(name || '') ? 'telegizer' : null);
  const Mark = own === 'guildizer' ? GuildizerMark : TelegizerMark;
  return (
    <Avatar src={src || undefined} alt="" sx={{
      width: size, height: size, fontSize: size * 0.42, flexShrink: 0,
      bgcolor: src ? 'transparent' : own ? '#16181c' : 'primary.dark', color: 'primary.contrastText', ...sx,
    }}>
      {own ? <Mark size={Math.round(size * 0.62)} /> : (String(name || 'B').replace(/^@/, '')[0] || 'B').toUpperCase()}
    </Avatar>
  );
}
