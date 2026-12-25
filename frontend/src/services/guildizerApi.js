// API client for the Guildizer (Discord) pillar.
//
// Guildizer runs as a SEPARATE backend (its own Railway service + Postgres), so
// these calls go to guild-api.telegizer.com — a subdomain of telegizer.com, which
// keeps the Discord-login session cookie first-party (no token juggling).
//
// Set REACT_APP_GUILDIZER_API_URL on the Telegizer Vercel project, e.g.
//   REACT_APP_GUILDIZER_API_URL=https://guild-api.telegizer.com
import axios from 'axios';
import { reportRequest } from './connectionMonitor';
import { freshToken } from './authRefresh';
import { isDiscordActivity, getActivityBearer, ACTIVITY_API_PREFIX } from '../utils/discordActivity';

// Inside Discord (Activity) the API is only reachable through Discord's proxy at
// /gapi, and login travels as a Bearer token instead of the cookie.
const IN_ACTIVITY = isDiscordActivity();

export const GUILDIZER_API_URL = IN_ACTIVITY
  ? ACTIVITY_API_PREFIX
  : (process.env.REACT_APP_GUILDIZER_API_URL || '');

const guildizerApi = axios.create({
  baseURL: GUILDIZER_API_URL,
  withCredentials: !IN_ACTIVITY, // website: send/receive the Guildizer session cookie
  headers: { 'Content-Type': 'application/json' },
});

guildizerApi.interceptors.request.use(async (config) => {
  if (IN_ACTIVITY) {
    const bearer = getActivityBearer();
    if (bearer) config.headers.Authorization = `Bearer ${bearer}`;
  } else {
    // Super-admin bridge: attach the Telegizer website token so the Guildizer admin
    // panel can authorise off the existing email login (no separate Discord login).
    // Harmless for non-admin endpoints — only admin_required reads this header.
    // Signing out needs no renewal: it ends the Discord cookie, whoever is signed in.
    const token = config.url === '/auth/signout' ? localStorage.getItem('token') : await freshToken();
    if (token) config.headers['X-Telegizer-Token'] = token;
    // Which of the account's linked Discord accounts to show (the newest when unset).
    const account = activeDiscordAccount.get();
    if (token && account) config.headers['X-Guildizer-Account'] = account;
  }
  config.metadata = { start: Date.now() };
  return config;
});

// Feed the shared connection monitor (same as the Telegizer client) so a Guildizer
// outage or slow network shows the amber/offline indicator instead of failing silently.
guildizerApi.interceptors.response.use(
  (response) => {
    reportRequest({ durationMs: Date.now() - (response.config?.metadata?.start || Date.now()) });
    return response;
  },
  async (error) => {
    reportRequest({
      canceled: axios.isCancel(error),
      networkError: !error.response && !axios.isCancel(error),
      status: error.response?.status,
    });
    // A deploy restarts the Guildizer API for a few seconds. Retry reads through it
    // instead of showing an empty server list. Writes are never retried: the first
    // attempt may already have been applied.
    const cfg = error.config;
    const status = error.response?.status;
    // The token was refused although it looked valid (wrong clock on the device, or it was
    // revoked): renew it once and try again before showing "Connect Discord".
    const sent = cfg?.headers?.['X-Telegizer-Token'];
    if (cfg && status === 401 && sent && !cfg.__tokenRetried && cfg.url !== '/auth/signout') {
      cfg.__tokenRetried = true;
      const token = await freshToken({ force: true });
      if (token && token !== sent) return guildizerApi(cfg);
    }
    const retriable = !axios.isCancel(error) && (!error.response || RETRY_STATUSES.has(status));
    if (cfg && retriable && (cfg.method || 'get').toLowerCase() === 'get') {
      const n = cfg.__retryCount || 0;
      if (n < RETRY_DELAYS_MS.length) {
        cfg.__retryCount = n + 1;
        await new Promise((r) => setTimeout(r, RETRY_DELAYS_MS[n]));
        return guildizerApi(cfg);
      }
    }
    return Promise.reject(error);
  },
);

// Backoff for retried reads: covers a typical restart (about 5 s in total).
export const RETRY_DELAYS_MS = [600, 1500, 3000];
const RETRY_STATUSES = new Set([502, 503, 504]);

// The last server list that loaded, shown when a refresh fails, so servers never
// vanish from the page just because the API was briefly unreachable. Cleared on
// logout and when the Discord login is gone (401).
const CACHE_KEY = 'guildizer_servers_cache';
export const guildListCache = {
  save(guilds) {
    try { localStorage.setItem(CACHE_KEY, JSON.stringify({ savedAt: Date.now(), guilds })); } catch { /* storage full/blocked */ }
  },
  load() {
    try {
      const v = JSON.parse(localStorage.getItem(CACHE_KEY) || 'null');
      return v && Array.isArray(v.guilds) ? v : null;
    } catch {
      return null;
    }
  },
  clear() {
    try { localStorage.removeItem(CACHE_KEY); } catch { /* ignore */ }
  },
};

// Full-page redirect into Discord OAuth (must be top-level navigation).
export const guildizerLoginUrl = () => `${GUILDIZER_API_URL}/auth/discord/login`;

// "Continue with Discord": Discord's screen, then back to /auth/discord with a ticket
// that signs in to (or creates) the Telegizer account. Empty when no API is configured.
export const guildizerSigninUrl = () => (GUILDIZER_API_URL && !IN_ACTIVITY ? `${GUILDIZER_API_URL}/auth/discord/signin` : '');

// Before using a "Continue with Discord" ticket: Guildizer checks it belongs to the
// Discord account that signed in in THIS browser, so a ticket someone sends you can't
// link your Discord account to their Telegizer account.
export const guildizerConfirmSignin = (ticket) => guildizerApi.post('/auth/discord/confirm', { ticket });

// One Telegizer account can link several Discord accounts; this browser remembers
// which one to show. Unset = the most recently linked.
const ACCOUNT_KEY = 'guildizer_account';
export const activeDiscordAccount = {
  get() { try { return localStorage.getItem(ACCOUNT_KEY) || ''; } catch { return ''; } },
  set(id) { try { if (id) localStorage.setItem(ACCOUNT_KEY, String(id)); else localStorage.removeItem(ACCOUNT_KEY); } catch { /* ignore */ } },
};

// The Discord accounts linked to this Telegizer login: [{id, username, avatar_url, current}].
export const guildizerLinkedAccounts = () => guildizerApi.get('/auth/telegizer/accounts');

// Make one linked Discord account the default on every device (it becomes the newest link).
export const guildizerMakePrimary = (id) => guildizerApi.post('/auth/telegizer/primary', { id: String(id) });

// Tie the signed-in Discord account to the signed-in Telegizer account, so the
// Telegizer login alone brings the Discord servers back (any browser, after logout
// or clearing cookies). Called right after a fresh "Connect Discord".
export const guildizerLinkAccount = () => guildizerApi.post('/auth/telegizer/link');

// Back from Discord's sign-in or "Add Guildizer" screen (?connected=1): link the
// accounts once. Best-effort, never throws; the page works either way.
export async function linkAfterConnect(params) {
  if (params.get('connected') !== '1' || IN_ACTIVITY) return;
  try { await guildizerLinkAccount(); } catch { /* retried on the next connect */ }
}

// "Disconnect Discord": removes the link and ends Discord sessions.
// The X-Guildizer-Account header must still name the chosen account while the
// request is sent, so the active pick is cleared only afterwards. `all` unlinks every
// Discord account on this Telegizer login (used before deleting the account).
export async function guildizerUnlinkAccount({ all = false } = {}) {
  guildListCache.clear();
  try {
    return await guildizerApi.post('/auth/telegizer/unlink', all ? { all: true } : {});
  } finally {
    activeDiscordAccount.set('');
  }
}

// Ends this browser's Discord cookie. The Telegizer link stays, so logging back in
// to Telegizer brings the servers straight back. Called on every Telegizer logout,
// so the next person on a shared computer never sees these servers.
export async function guildizerLogout() {
  guildListCache.clear();
  try {
    // This browser only: the Telegizer link stays (see /auth/signout).
    await guildizerApi.post('/auth/signout');
  } catch {
    /* ignore */
  }
}

// Notification + Web Push client for the Guildizer pillar. Shape matches the
// Telegizer `notifications` client so shared helpers (utils/push.js,
// NotificationBell) can be reused with either backend.
export const guildizerNotifications = {
  list: (params) => guildizerApi.get('/api/notifications/history', { params }),
  unreadCount: () => guildizerApi.get('/api/notifications/unread-count'),
  // GZ marks all read in one call (no per-id endpoint); markRead/markAllRead
  // both hit the same route so the shared bell component works unchanged.
  markRead: () => guildizerApi.post('/api/notifications/read'),
  markAllRead: () => guildizerApi.post('/api/notifications/read'),
  getPreferences: () => guildizerApi.get('/api/notifications/preferences'),
  updatePreferences: (data) => guildizerApi.put('/api/notifications/preferences', data),
  vapidKey: () => guildizerApi.get('/api/notifications/vapid-public-key'),
  subscribePush: (subscription) => guildizerApi.post('/api/notifications/subscribe', subscription),
  unsubscribePush: (data) => guildizerApi.post('/api/notifications/unsubscribe', data || {}),
  // Top-of-app announcement banner (show once, dismissible)
  getBanner: () => guildizerApi.get('/api/notifications/banner'),
  dismissBanner: (id) => guildizerApi.post(`/api/notifications/banner/${id}/dismiss`),
};

// Per-user UI preferences (open/closed state of collapsible settings cards).
export const guildizerUiPrefs = {
  get: () => guildizerApi.get('/api/ui-prefs'),
  update: (data) => guildizerApi.put('/api/ui-prefs', data),
};

// Account-level bring-your-own twitterapi.io key for X raid auto-verify.
// Account-scoped (one key covers every guild the user manages).
export const guildizerXVerifyKey = {
  get: () => guildizerApi.get('/api/account/x-verify-key'),
  save: (apiKey) => guildizerApi.post('/api/account/x-verify-key', { api_key: apiKey }),
  delete: () => guildizerApi.delete('/api/account/x-verify-key'),
};

// Engagement campaigns. Mirrors the Telegizer `engagement` client so
// CampaignsTab reads 1:1 against CampaignManager (guildId ↔ botId+groupId).
const camp = (guildId, cid) =>
  `/api/guilds/${guildId}/campaigns${cid != null ? `/${cid}` : ''}`;

export const guildizerEngagement = {
  list: (guildId) => guildizerApi.get(camp(guildId)),
  create: (guildId, body) => guildizerApi.post(camp(guildId), body),
  // Preview only: renders an UNSAVED draft with the real embed builder. Nothing is saved or posted.
  preview: (guildId, body, config) => guildizerApi.post(`${camp(guildId)}/preview`, body, config),
  get: (guildId, cid) => guildizerApi.get(camp(guildId, cid)),
  update: (guildId, cid, body) => guildizerApi.put(camp(guildId, cid), body),
  remove: (guildId, cid) => guildizerApi.delete(camp(guildId, cid)),
  post: (guildId, cid) => guildizerApi.post(`${camp(guildId, cid)}/post`),
  deletePost: (guildId, cid) => guildizerApi.delete(`${camp(guildId, cid)}/post`),
  listSubmissions: (guildId, cid, params) =>
    guildizerApi.get(`${camp(guildId, cid)}/submissions`, { params }),
  reviewSubmission: (guildId, cid, sid, body) =>
    guildizerApi.post(`${camp(guildId, cid)}/submissions/${sid}/review`, body),
  leaderboard: (guildId, cid) => guildizerApi.get(`${camp(guildId, cid)}/leaderboard`),
};

// Campaign workspace (read-only views). Reviewing still goes through
// guildizerEngagement.reviewSubmission, which accepts expected_status.
const ws = (guildId) => `/api/guilds/${guildId}/campaign-workspace`;

export const guildizerCampaignWorkspace = {
  overview: (guildId, params) => guildizerApi.get(`${ws(guildId)}/overview`, { params }),
  campaigns: (guildId, params) => guildizerApi.get(`${ws(guildId)}/campaigns`, { params }),
  queue: (guildId, params) => guildizerApi.get(`${ws(guildId)}/queue`, { params }),
  summary: (guildId, cid, params) => guildizerApi.get(`${ws(guildId)}/campaigns/${cid}/summary`, { params }),
  activity: (guildId, cid) => guildizerApi.get(`${ws(guildId)}/campaigns/${cid}/activity`),
  // Continuous raids: a new original tweet from the owner's X account starts a raid.
  raidAutoGet: (guildId) => guildizerApi.get(`/api/guilds/${guildId}/raid-auto`),
  raidAutoSave: (guildId, data) => guildizerApi.put(`/api/guilds/${guildId}/raid-auto`, data),
  raidAutoRemove: (guildId) => guildizerApi.delete(`/api/guilds/${guildId}/raid-auto`),
  raidAutoCheck: (guildId) => guildizerApi.post(`/api/guilds/${guildId}/raid-auto/check`),
};

export default guildizerApi;
