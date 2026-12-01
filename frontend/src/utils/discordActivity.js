// The Guildizer dashboard running inside Discord, as a Discord Activity (Discord's
// equivalent of a Telegram Mini App).
//
// Discord loads the site in an iframe at https://<client_id>.discordsays.com, which
// proxies to us through the URL mappings set in the Developer Portal:
//   /gapi -> guild-api.telegizer.com      (Guildizer API)
//   /     -> telegizer.com                (this app)
// Nothing outside those mappings can be reached from inside the iframe.
//
// Login is different from the website: the iframe can't rely on our session cookie,
// so we ask Discord for an OAuth code (SDK `authorize`), swap it at
// /auth/activity/token for a session token, and keep that token in memory only.
// It is sent as `Authorization: Bearer` (see services/guildizerApi.js). Every launch
// logs in again; with prompt "none" a returning user sees no consent screen.

// Public: the official Guildizer application id (same value as in the bot invite link).
const CLIENT_ID = process.env.REACT_APP_DISCORD_CLIENT_ID || '1514145107559845949';

export const ACTIVITY_API_PREFIX = '/gapi';

// Only our own proxy host counts. Discord's launch params (frame_id + instance_id) are
// trusted on localhost only, for local testing: on the real site anyone could add them
// to a URL and flip the app into Activity mode.
export function detectDiscordActivity(loc) {
  try {
    const host = (loc.hostname || '').toLowerCase();
    if (host === `${CLIENT_ID}.discordsays.com`) return true;
    if (host !== 'localhost' && host !== '127.0.0.1') return false;
    const q = new URLSearchParams(loc.search || '');
    return q.has('frame_id') && q.has('instance_id');
  } catch {
    return false;
  }
}

// Decided once, at load: client-side navigation later drops Discord's query params.
const IS_ACTIVITY = typeof window !== 'undefined' && detectDiscordActivity(window.location);

export const isDiscordActivity = () => IS_ACTIVITY;

let sdk = null;
let bearer = null;
let started = null;

export const getActivityBearer = () => bearer;

export class ActivityError extends Error {
  // kind: 'disabled' (server switch off) | 'declined' (user closed the consent screen) | 'failed'
  constructor(kind, message) {
    super(message || kind);
    this.kind = kind;
  }
}

async function exchange(code) {
  let res;
  try {
    res = await fetch(`${ACTIVITY_API_PREFIX}/auth/activity/token`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code }),
    });
  } catch (e) {
    throw new ActivityError('failed', e?.message);
  }
  if (res.status === 404) throw new ActivityError('disabled');
  if (!res.ok) throw new ActivityError('failed', `token exchange ${res.status}`);
  return res.json();
}

async function boot() {
  const { DiscordSDK } = await import('@discord/embedded-app-sdk');
  const instance = new DiscordSDK(CLIENT_ID);
  await instance.ready();
  sdk = instance;
  let code;
  try {
    ({ code } = await instance.commands.authorize({
      client_id: CLIENT_ID,
      response_type: 'code',
      state: '',
      prompt: 'none',
      scope: ['identify', 'guilds'],
    }));
  } catch (e) {
    throw new ActivityError('declined', e?.message);
  }
  const { session, access_token: accessToken, user } = await exchange(code);
  bearer = session;
  try {
    await instance.commands.authenticate({ access_token: accessToken });
  } catch {
    // Only needed for SDK commands that act as the user; the dashboard works without it.
  }
  ready = { guildId: instance.guildId || null, channelId: instance.channelId || null, user };
  return ready;
}

let ready = null;

// The finished login, or null. Lets a remounting shell skip its loading state.
export const activityContext = () => ready;

// Memoised: every caller shares one login. A failure clears it so Retry can run again.
export function startActivity() {
  if (!started) {
    started = boot().catch((e) => {
      started = null;
      throw e instanceof ActivityError ? e : new ActivityError('failed', e?.message);
    });
  }
  return started;
}

// Inside Discord a plain link or window.open is blocked: ask Discord to open it
// (the user sees Discord's "leaving Discord" prompt).
const nativeOpen = typeof window !== 'undefined' ? window.open.bind(window) : null;

export function openExternal(url) {
  if (IS_ACTIVITY && sdk) {
    return sdk.commands.openExternalLink({ url }).catch(() => {});
  }
  if (nativeOpen) nativeOpen(url, '_blank', 'noopener,noreferrer');
  return Promise.resolve();
}

// Website origin, for links that point at our own pages (/terms, /pricing): inside
// Discord those must open on the real site, not inside the proxy.
const SITE_ORIGIN = process.env.REACT_APP_SITE_URL || 'https://telegizer.com';

// Where an outbound URL should open in the browser, or null to let the app handle it.
// `here` is the iframe's own origin (https://<id>.discordsays.com).
export function externalTarget(href, here, { newTab = false } = {}) {
  let url;
  try {
    url = new URL(href, here);
  } catch {
    return null;
  }
  if (!/^https?:$/.test(url.protocol)) return url.protocol === 'mailto:' ? url.href : null;
  if (url.origin === new URL(here).origin) {
    // In-app navigation stays in the Activity; a new-tab link to one of our pages opens the site.
    return newTab ? `${SITE_ORIGIN}${url.pathname}${url.search}${url.hash}` : null;
  }
  return url.href;
}

let linksInstalled = false;

// Every outbound link and window.open in the app goes through Discord inside an
// Activity: the iframe can't open tabs or leave the proxy itself. Installed once.
export function installExternalLinkHandler() {
  if (!IS_ACTIVITY || linksInstalled) return;
  linksInstalled = true;
  document.addEventListener('click', (e) => {
    if (e.defaultPrevented || e.button !== 0) return;
    const a = e.target.closest && e.target.closest('a[href]');
    if (!a) return;
    const target = externalTarget(a.getAttribute('href'), window.location.href, { newTab: a.target === '_blank' });
    if (!target) return;
    e.preventDefault();
    openExternal(target);
  }, true);
  window.open = (href) => {
    const target = href ? externalTarget(String(href), window.location.href, { newTab: true }) : null;
    if (target) openExternal(target);
    return null;
  };
}

// Test-only: reset module state between cases.
export function __resetForTests() {
  sdk = null;
  bearer = null;
  started = null;
  ready = null;
}
