import React, { createContext, useContext, useMemo } from 'react';

/**
 * Which bot the page is about: { name, avatar }. A page for a custom bot provides it so
 * every message preview below shows that bot's name and picture instead of ours.
 */
export const BotIdentityContext = createContext(null);
export const useBotIdentity = () => useContext(BotIdentityContext) || {};

/** bot: { name, avatar_url } of the custom bot serving the server, or null for Guildizer. */
export function DiscordBotIdentity({ bot, children }) {
  const { name, avatar_url: avatar } = bot || {};
  const value = useMemo(() => (name ? { name, avatar: avatar || undefined } : null), [name, avatar]);
  return <BotIdentityContext.Provider value={value}>{children}</BotIdentityContext.Provider>;
}
