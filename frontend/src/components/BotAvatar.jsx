import React from 'react';
import { Avatar } from '@mui/material';
import { TelegizerMark } from './TelegizerLogo';
import { GuildizerMark } from './GuildizerLogo';
import { useTgPhoto } from './tgPhotos';

export { BotIdentityContext, useBotIdentity } from './botIdentity';

/** A bot's picture: its own photo (`src`, or a `photo` key of tgPhotos), else our logo for our own bots, else its first letter. */
export default function BotAvatar({ name, src: given, photo, size = 36, brand, sx }) {
  const fetched = useTgPhoto(given ? null : photo);
  const src = given || fetched;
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
