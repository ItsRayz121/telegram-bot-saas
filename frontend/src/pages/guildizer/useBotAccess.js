import { useCallback, useEffect, useState } from 'react';
import guildizerApi from '../../services/guildizerApi';

// What the bot can do in a server (GET /api/guilds/<id>/bot-access): Administrator or
// not, permissions unticked on the add screen, roles above its own, and per text channel
// what it lacks to post. Read live from Discord, so one request is shared by every
// component on the page and kept for a minute.
const TTL = 60_000;
const cache = new Map();      // guildId -> { data, at, promise }
const listeners = new Map();  // guildId -> Set<fn>

function notify(guildId, data) {
  (listeners.get(guildId) || new Set()).forEach((fn) => fn(data));
}

export function loadBotAccess(guildId, { force = false } = {}) {
  const hit = cache.get(guildId);
  if (!force && hit?.promise) return hit.promise;
  if (!force && hit?.data && Date.now() - hit.at < TTL) return Promise.resolve(hit.data);
  const promise = guildizerApi.get(`/api/guilds/${guildId}/bot-access`)
    .then(({ data }) => {
      cache.set(guildId, { data, at: Date.now() });
      notify(guildId, data);
      return data;
    })
    .catch(() => {
      cache.delete(guildId);
      notify(guildId, null);
      return null;
    });
  cache.set(guildId, { ...(hit || {}), promise });
  return promise;
}

export function clearBotAccess() {
  cache.clear();
}

export default function useBotAccess(guildId, enabled = true) {
  const [data, setData] = useState(() => cache.get(guildId)?.data || null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!guildId || !enabled) return undefined;
    const set = listeners.get(guildId) || new Set();
    const fn = (d) => setData(d);
    set.add(fn);
    listeners.set(guildId, set);
    setLoading(true);
    loadBotAccess(guildId).finally(() => setLoading(false));
    return () => { set.delete(fn); };
  }, [guildId, enabled]);

  const refresh = useCallback(() => {
    setLoading(true);
    return loadBotAccess(guildId, { force: true }).finally(() => setLoading(false));
  }, [guildId]);

  return { access: data, loading, refresh };
}

// Names of what the bot lacks in one channel, or [] when it can post (or we don't know).
export function missingIn(access, channelId) {
  return access?.channels?.[String(channelId)]?.missing || [];
}
