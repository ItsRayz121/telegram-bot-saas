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
      // An older request that finishes after a newer one must not overwrite it.
      if (cache.get(guildId)?.promise !== promise) return cache.get(guildId)?.data ?? data;
      cache.set(guildId, { data, at: Date.now() });
      notify(guildId, data);
      return data;
    })
    .catch(() => {
      const cur = cache.get(guildId);
      if (cur?.promise !== promise) return cur?.data ?? null;
      // A failed re-check keeps what we knew: a slow Discord must not make a warning vanish.
      if (cur?.data) {
        cache.set(guildId, { data: cur.data, at: cur.at });
        return cur.data;
      }
      cache.delete(guildId);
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
    let alive = true;
    setData(cache.get(guildId)?.data || null);   // never show another server's data
    const set = listeners.get(guildId) || new Set();
    const fn = (d) => { if (alive) setData(d); };
    set.add(fn);
    listeners.set(guildId, set);
    setLoading(true);
    loadBotAccess(guildId)
      .then((d) => { if (alive && d) setData(d); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; set.delete(fn); };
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
