import React, { useEffect, useMemo, useSyncExternalStore } from 'react';
import { Avatar } from '@mui/material';
import { BotIdentityContext } from './botIdentity';

/**
 * Real Telegram pictures (backend/photos.py). Components ask for one key each; keys asked for
 * in the same moment travel in one request, and a picture is asked for once per visit.
 *
 * Keys: u:<user id> (member of the open group, or on the board of the open /task page) · bot (the open group's bot) · g:<chat id> ·
 *       lg:<bot id>:<group id> · b:<bot id> · cb:<custom bot id> · hb:<Echo bot id> · hg:<Echo group id>
 */
const BATCH = 40;
const TRIES = 15;          // a full page of new members takes Telegram up to ~20 s, longer when several people open one at once
const store = new Map();       // "scope|key" -> { src, name, tries }
const listeners = new Set();
let queue = new Set();
let timer = null;

const emit = () => listeners.forEach((fn) => fn());
const subscribe = (fn) => { listeners.add(fn); return () => listeners.delete(fn); };
const plan = (ms) => { if (!timer) timer = setTimeout(flush, ms); };

async function flush() {
  timer = null;
  const byScope = {};
  queue.forEach((id) => {
    const at = id.indexOf('|');
    (byScope[id.slice(0, at)] ||= []).push(id.slice(at + 1));
  });
  queue = new Set();
  let api;
  try { ({ default: api } = await import('../services/api')); } catch { return; }   // letters stay
  await Promise.all(Object.entries(byScope).map(async ([scope, all]) => {
    for (let i = 0; i < all.length; i += BATCH) {
      // Sorted, so the browser can reuse its own copy of the same batch.
      const keys = all.slice(i, i + BATCH).sort();
      try {
        // eslint-disable-next-line no-await-in-loop
        const { data } = await api.get('/api/photos', { params: { keys: keys.join(','), ...(scope ? { scope } : {}) } });
        const pending = new Set(data?.pending || []);
        keys.forEach((k) => {
          const id = `${scope}|${k}`;
          const tries = (store.get(id)?.tries || 0) + 1;
          store.set(id, { src: data?.photos?.[k] || null, name: k === 'bot' ? data?.bot_name || null : undefined, tries });
          if (pending.has(k) && tries < TRIES) queue.add(id);
        });
      } catch { /* a missing picture is never worth an error: the letter stays */ }
    }
  }));
  emit();
  if (queue.size) plan(2000);
}

/** "official:<chat>" or "bot:<bot>:<group>" for a group page's address, else ''. */
export function scopeFromPath(path = window.location.pathname) {
  const own = /^\/bot\/(\d+)\/group\/(\d+)/.exec(path);
  if (own) return `bot:${own[1]}:${own[2]}`;
  const ours = /^\/groups\/(-?\d+)/.exec(path);
  return ours ? `official:${ours[1]}` : '';
}

/** Whose people a u: key means: the open group's, or on a participant's page (/task/<id>) that campaign's. */
function peopleScope() {
  const task = /^\/task\/(\d+)/.exec(window.location.pathname);
  return task ? `campaign:${task[1]}` : scopeFromPath();
}

/** Picture key of a group from the address of its page. */
export function groupPhotoKey(path) {
  const scope = scopeFromPath(path);
  return scope.replace(/^official:/, 'g:').replace(/^bot:/, 'lg:') || null;
}

function useEntry(key) {
  const scope = key === 'bot' ? scopeFromPath() : key?.startsWith('u:') ? peopleScope() : '';
  const usable = key && (scope || !(key === 'bot' || key.startsWith('u:')));
  const id = usable ? `${scope}|${key}` : null;
  useEffect(() => {
    if (!id || store.has(id)) return;
    store.set(id, { src: null, tries: 0 });
    queue.add(id);
    plan(40);
  }, [id]);
  return useSyncExternalStore(subscribe, () => (id ? store.get(id) : undefined));
}

export const useTgPhoto = (key) => useEntry(key)?.src || undefined;

/** An avatar that shows the Telegram picture when there is one, and its children until then. */
export function TgAvatar({ photo, children, ...props }) {
  const src = useTgPhoto(photo);
  return <Avatar src={src} alt="" {...props}>{children}</Avatar>;
}

/**
 * The small round picture next to a person's name in any list; their first letter until it loads.
 * Telegram: found by `id`. Discord: the API sends the address, pass it as `src`. Nobody: nothing.
 */
export function PersonPic({ id, name, src, size = 24, inline = false }) {
  if (!id && !name) return null;
  const letter = (String(name || id || '?').replace(/^@/, '')[0] || '?').toUpperCase();
  return (
    <TgAvatar photo={!src && /^\d+$/.test(String(id ?? '')) ? `u:${id}` : null} {...(src ? { src } : null)} sx={{
      width: size, height: size, fontSize: size * 0.45, flexShrink: 0, bgcolor: 'primary.dark', color: 'primary.contrastText',
      ...(inline ? { display: 'inline-flex', verticalAlign: 'middle', mr: 0.75 } : null),
    }}>
      {letter}
    </TgAvatar>
  );
}

/** Previews below this wear the group's own bot: its name and picture (custom bots only). */
export function TelegramBotIdentity({ children }) {
  const bot = useEntry('bot');
  const value = useMemo(() => (bot?.name ? { name: bot.name, avatar: bot.src || undefined } : null), [bot]);
  return <BotIdentityContext.Provider value={value}>{children}</BotIdentityContext.Provider>;
}
