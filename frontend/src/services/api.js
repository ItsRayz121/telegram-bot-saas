import axios from 'axios';
import { reportRequest } from './connectionMonitor';
import { guildizerLogout } from './guildizerApi';
import { refreshSession } from './authRefresh';

export const API_CONFIG_ERROR =
  !process.env.REACT_APP_API_URL && process.env.NODE_ENV === 'production'
    ? 'REACT_APP_API_URL is not set. All API calls will fail. Contact support or check Vercel environment variables.'
    : null;

if (API_CONFIG_ERROR) {
  console.error('[api]', API_CONFIG_ERROR);
}

const BASE_URL = process.env.REACT_APP_API_URL || '';

// 1-D-01: cookies carry JWT — send credentials on every request
const api = axios.create({
  baseURL: BASE_URL,
  timeout: 30000,
  withCredentials: true,
  headers: { 'Content-Type': 'application/json' },
});

// 1-D-02: attach CSRF token from cookie to every state-changing request.
// When the CSRF cookie is absent the browser isn't sending our cookies at all
// (e.g. the Telegram in-app WebView, which partitions/blocks cross-site cookies
// to api.telegizer.com under SameSite=Strict). In that case fall back to Bearer
// auth with the stored JWT so requests still authenticate — the backend accepts
// the token from the Authorization header as well as from cookies. This is what
// lets the product-tour flag (and everything else) read/write inside Telegram.
api.interceptors.request.use((config) => {
  const csrfToken = document.cookie.match(/csrf_token=([^;]+)/)?.[1];
  if (csrfToken) {
    config.headers['X-CSRF-Token'] = csrfToken;
  } else {
    try {
      const token = localStorage.getItem('token');
      if (token) config.headers['Authorization'] = `Bearer ${token}`;
    } catch {}
  }
  config.metadata = { start: Date.now() };
  return config;
});

let _isRefreshing = false;
let _failedQueue = [];

const _processQueue = (error) => {
  _failedQueue.forEach((p) => (error ? p.reject(error) : p.resolve()));
  _failedQueue = [];
};

const _clearSession = () => {
  guildizerLogout();
  // cookies are cleared by the server on logout; just purge any legacy localStorage state
  localStorage.removeItem('token');
  localStorage.removeItem('refresh_token');
  localStorage.removeItem('user');
  // Already on a sign-in page: reloading it would only loop (and wipe what the visitor typed).
  if (/^\/(login|register|forgot-password|reset-password)\/?$/.test(window.location.pathname)) return;
  window.location.href = '/login';
};

api.interceptors.response.use(
  (response) => {
    reportRequest({ durationMs: Date.now() - (response.config?.metadata?.start || Date.now()) });
    return response;
  },
  async (error) => {
    const original = error.config;
    reportRequest({
      canceled: axios.isCancel(error),
      networkError: !error.response && !axios.isCancel(error),
      status: error.response?.status,
    });

    // Hard redirect if backend rejects due to unverified email
    if (error.response?.status === 403 && error.response?.data?.code === 'EMAIL_NOT_VERIFIED') {
      window.location.href = '/verify-email';
      return Promise.reject(error);
    }

    // On 401, try silent token refresh using the refresh cookie (set automatically by browser).
    // Protected resources that merely live under /api/auth/ (the current user, the
    // onboarding/product-tour state) must refresh-and-retry like any other endpoint —
    // they are NOT credential endpoints. Treating them as such meant an expired access
    // token while dismissing the product tour logged the user out AND silently dropped
    // the POST that persists onboarding_tour_completed, so the tour kept reappearing.
    const PROTECTED_AUTH_RESOURCES = ['/api/auth/me', '/api/auth/onboarding'];
    const isProtectedAuthResource = PROTECTED_AUTH_RESOURCES.some((p) => original.url?.includes(p));
    const isAuthEndpoint = original.url?.includes('/api/auth/') && !isProtectedAuthResource;
    if (error.response?.status === 401 && !original._retry && !isAuthEndpoint) {
      if (_isRefreshing) {
        return new Promise((resolve, reject) => {
          _failedQueue.push({ resolve, reject });
        }).then(() => api(original));
      }

      original._retry = true;
      _isRefreshing = true;

      try {
        // Refresh cookie is scoped to /api/auth/refresh — browser sends it automatically
        await refreshSession();
        _processQueue(null);
        return api(original);
      } catch (refreshErr) {
        _processQueue(refreshErr);
        _clearSession();
        return Promise.reject(refreshErr);
      } finally {
        _isRefreshing = false;
      }
    }

    // A 401 from an endpoint that checks something the visitor just typed (password, 2FA code) means
    // "wrong input", not "session over": hand it back to the form. Clearing the session here reloaded
    // /login, so a wrong password showed no message, a wrong 2FA code dropped back to the email step,
    // and a mistyped current password on change-password / delete-account logged the user out.
    // /api/auth/google/config is a public, pre-login lookup: a 401 there never means "session over".
    const CREDENTIAL_CHECKS = ['/api/auth/login', '/api/auth/google', '/api/auth/google/config', '/api/auth/discord', '/api/auth/discord/config', '/api/auth/telegram/config', '/api/auth/telegram/start', '/api/auth/telegram/poll', '/api/auth/verify-totp-login', '/api/auth/change-password', '/api/auth/account'];
    const isCredentialCheck = CREDENTIAL_CHECKS.some((p) => original.url?.split('?')[0].endsWith(p));
    if (error.response?.status === 401 && isAuthEndpoint && !isCredentialCheck) {
      _clearSession();
    }

    // Capture 5xx errors in Sentry
    if (error.response?.status >= 500) {
      try {
        import('@sentry/react').then(({ captureException }) => captureException(error)).catch(() => {});
      } catch {}
    }

    return Promise.reject(error);
  }
);

// This browser's Telegizer user if its login is still good, else null. A plain request,
// outside the interceptors: a 401 here must not sign out of Guildizer or jump to /login
// (the Discord sign-in page uses it mid-flow, while a fresh Discord login waits to be linked).
export async function liveSessionUser() {
  const token = localStorage.getItem('token');
  if (!token) return null;
  try {
    const r = await axios.get(`${BASE_URL}/api/auth/me`, {
      headers: { Authorization: `Bearer ${token}` }, withCredentials: true, timeout: 8000,
    });
    return r.status === 200 ? (r.data?.user || r.data || {}) : null;
  } catch {
    return null;
  }
}

export const auth = {
  register: (data) => api.post('/api/auth/register', data),
  login: (data) => api.post('/api/auth/login', data),
  google: (data) => api.post('/api/auth/google', data),
  googleConfig: () => api.get('/api/auth/google/config'),
  discord: (data) => api.post('/api/auth/discord', data),
  discordConfig: () => api.get('/api/auth/discord/config'),
  telegramConfig: () => api.get('/api/auth/telegram/config'),
  telegramStart: (data) => api.post('/api/auth/telegram/start', data),
  telegramPoll: (data) => api.post('/api/auth/telegram/poll', data),
  refresh: () => api.post('/api/auth/refresh'),
  getMe: () => api.get('/api/auth/me'),
  logout: () => api.post('/api/auth/logout'),
  changePassword: (data) => api.post('/api/auth/change-password', data),
  forgotPassword: (data) => api.post('/api/auth/forgot-password', data),
  resetPassword: (data) => api.post('/api/auth/reset-password', data),
  // Email verification
  verifyEmail: (data) => api.post('/api/auth/verify-email', data),
  resendVerification: () => api.post('/api/auth/resend-verification'),
  // 2FA login completion
  verifyTotpLogin: (data) => api.post('/api/auth/verify-totp-login', data),
  // Onboarding step tracking (2-B-01)
  markOnboardingStep: (step) => api.patch('/api/auth/onboarding', { step }),
  // Product tour: server-side persistence (P3). completed=false resets it.
  setTourState: (completed) => api.post('/api/auth/me/tour', { completed }),
};

export const totp = {
  setup: () => api.post('/api/auth/2fa/setup'),
  enable: (data) => api.post('/api/auth/2fa/enable', data),
  disable: (data) => api.post('/api/auth/2fa/disable', data),
  getBackupCodeCount: () => api.get('/api/auth/2fa/backup-codes'),
  regenerateBackupCodes: (data) => api.post('/api/auth/2fa/regenerate-backup-codes', data),
};

export const notifications = {
  list: (params) => api.get('/api/notifications', { params }),
  unreadCount: () => api.get('/api/notifications/unread-count'),
  markRead: (id) => api.post(`/api/notifications/${id}/read`),
  markAllRead: () => api.post('/api/notifications/read-all'),
  // Preferences (sound / push opt-in / per-category mute)
  getPreferences: () => api.get('/api/notifications/preferences'),
  updatePreferences: (data) => api.put('/api/notifications/preferences', data),
  // Web Push subscription management
  vapidKey: () => api.get('/api/notifications/vapid-public-key'),
  subscribePush: (subscription) => api.post('/api/notifications/subscribe', subscription),
  unsubscribePush: (data) => api.post('/api/notifications/unsubscribe', data || {}),
  // Top-of-app announcement banner (show once, dismissible)
  getBanner: () => api.get('/api/notifications/banner'),
  dismissBanner: (id) => api.post(`/api/notifications/banner/${id}/dismiss`),
};

// Live chat support widget (user side). Short-polls poll(since) for new replies.
export const support = {
  getChat: () => api.get('/api/support/chat'),
  poll: (since) => api.get('/api/support/chat/poll', { params: { since: since || 0 } }),
  send: (message, product) => api.post('/api/support/chat', { message, product }),
};

// Per-user UI preferences (open/closed state of collapsible settings cards).
export const uiPrefs = {
  get: () => api.get('/api/ui-prefs'),
  update: (data) => api.put('/api/ui-prefs', data),
};

export const bots = {
  getAll: () => api.get('/api/bots'),
  create: (data) => api.post('/api/bots', data),
  get: (id) => api.get(`/api/bots/${id}`),
  delete: (id) => api.delete(`/api/bots/${id}`),
  getGroups: (id) => api.get(`/api/bots/${id}/groups`),
  disconnectGroup: (botId, groupId) => api.delete(`/api/bots/${botId}/groups/${groupId}`),
  toggle: (id) => api.post(`/api/bots/${id}/toggle`),
  getStatus: (id) => api.get(`/api/bots/${id}/status`),
};

// Normalise official-group mod-log event_type → action_type used by the Audit Log UI
const _modTypeMap = (t) => ({
  mod_warn: 'warn', mod_warning: 'warn',
  mod_ban: 'ban', mod_unban: 'unban', mod_kick: 'kick',
  mod_mute: 'mute', mod_unmute: 'unmute',
  mod_tempban: 'tempban', mod_tempmute: 'tempmute',
  mod_purge: 'purge', automod_action: 'purge',
}[t] || t);

// Bot-protection + raid-mode event types, surfaced in the Protection Activity card.
const _PROTECTION_TYPES = [
  'bot_restricted', 'bot_banned', 'bot_join_trusted', 'bot_join_unhandled',
  'bot_join', 'bot_approved', 'raid_mode_activated', 'raid_lockdown_join',
  'shared_ban', 'shared_ban_paused',
  'spam_list_flag', 'spam_list_ban', 'spam_list_manual_ban', 'spam_list_unban',
  'join_request_approved', 'join_request_declined', 'join_request_waiting',
];

const _nightBase = (botId, groupId) => (botId === 'official'
  ? `/api/telegram-groups/${groupId}/night-mode`
  : `/api/bots/${botId}/groups/${groupId}/night-mode`);

// One group's API base, for features that work the same on the official bot and custom bots.
export const groupBase = (botId, groupId) => (botId === 'official'
  ? `/api/telegram-groups/${groupId}` : `/api/bots/${botId}/groups/${groupId}`);

export const sharedBans = (botId, groupId) => {
  const url = `${groupBase(botId, groupId)}/shared-bans`;
  return { list: (params) => api.get(url, { params }), add: (body) => api.post(url, body), remove: (id) => api.delete(`${url}/${id}`) };
};


export const spamList = (botId, groupId) => {
  const url = `${groupBase(botId, groupId)}/spam-list`;
  return {
    list: () => api.get(url),
    report: (body) => api.post(`${url}/report`, body),
    ban: (id) => api.post(`${url}/${id}/ban`),
    vouch: (id, body) => api.post(`${url}/${id}/vouch`, body || {}),
  };
};

export const editLog = (botId, groupId) => api.get(`${groupBase(botId, groupId)}/edit-log`);

export const banAppeals = (botId, groupId) => {
  const url = `${groupBase(botId, groupId)}/appeals`;
  return { list: () => api.get(url), decide: (id, body) => api.post(`${url}/${id}`, body) };
};

export const socialAlerts = (botId, groupId) => {
  const url = `${groupBase(botId, groupId)}/social-alerts`;
  return {
    list: () => api.get(url),
    create: (body) => api.post(url, body),
    update: (id, body) => api.put(`${url}/${id}`, body),
    remove: (id) => api.delete(`${url}/${id}`),
    test: (id) => api.post(`${url}/${id}/test`),
  };
};

export const giveaways = (botId, groupId) => {
  const url = `${groupBase(botId, groupId)}/giveaways`;
  return { list: () => api.get(url), create: (body) => api.post(url, body), act: (id, action, body) => api.post(`${url}/${id}/${action}`, body) };
};

export const quizzes = (botId, groupId) => {
  const url = `${groupBase(botId, groupId)}/quizzes`;
  return {
    get: () => api.get(url),
    saveConfig: (body) => api.put(`${url}/config`, body),
    addQuestion: (body) => api.post(`${url}/questions`, body),
    editQuestion: (id, body) => api.put(`${url}/questions/${id}`, body),
    deleteQuestion: (id) => api.delete(`${url}/questions/${id}`),
    approveAll: () => api.post(`${url}/questions/approve-all`),
    generate: (body) => api.post(`${url}/generate`, body),
    startRound: (body) => api.post(`${url}/rounds`, body),
    act: (id, action) => api.post(`${url}/rounds/${id}/${action}`),
  };
};

export const rewards = (botId, groupId) => {
  const url = `${groupBase(botId, groupId)}/rewards`;
  return {
    get: () => api.get(url),
    create: (body) => api.post(url, body),
    update: (id, body) => api.put(`${url}/${id}`, body),
    remove: (id) => api.delete(`${url}/${id}`),
    postShop: (body) => api.post(`${url}/shop`, body),
    decide: (id, decision) => api.post(`${url}/redemptions/${id}`, { decision }),
    exportCsv: () => api.get(`${url}/redemptions.csv`, { responseType: 'blob' }),
  };
};

export const tickets = (botId, groupId) => {
  const url = `${groupBase(botId, groupId)}/tickets`;
  return {
    get: () => api.get(url),
    saveSettings: (body) => api.put(`${url}/settings`, body),
    postButton: (body) => api.post(`${url}/button`, body),
    thread: (id) => api.get(`${url}/${id}`),
    reply: (id, text) => api.post(`${url}/${id}/reply`, { text }),
    setStatus: (id, status) => api.post(`${url}/${id}/status`, { status }),
  };
};

// Starboard, boost rewards and the leave message: one settings section each.
export const communitySection = (botId, groupId, name) => {
  const url = `${groupBase(botId, groupId)}/${name}`;
  return { get: () => api.get(url), save: (body) => api.put(url, body) };
};

export const games = (botId, groupId) => {
  const url = `${groupBase(botId, groupId)}/games`;
  return {
    get: () => api.get(url),
    start: (body) => api.post(url, body),
    stop: (id) => api.post(`${url}/${id}/stop`),
    saveWords: (body) => api.put(`${url}/words`, body),
  };
};

export const streaks = (botId, groupId) => {
  const url = `${groupBase(botId, groupId)}/streaks`;
  return { get: () => api.get(url), save: (body) => api.put(url, body) };
};

export const suggestions = (botId, groupId) => {
  const url = `${groupBase(botId, groupId)}/suggestions`;
  return { get: () => api.get(url), save: (body) => api.put(url, body), decide: (id, body) => api.post(`${url}/${id}`, body) };
};

export const birthdays = (botId, groupId) => {
  const url = `${groupBase(botId, groupId)}/birthdays`;
  return { get: () => api.get(url), save: (body) => api.put(url, body) };
};

export const joinRequests = {
  status: (botId, groupId) => api.get(`${groupBase(botId, groupId)}/join-requests/status`),
  createLink: (botId, groupId) => api.post(`${groupBase(botId, groupId)}/join-requests/link`),
};

export const settings = {
  // Protection log: official reads BotEvent (/protection-log); custom reads its
  // AuditLog (filtered client-side to the protection action types). Both
  // normalise to the {events:[{event_type, message, metadata, created_at}]} shape.
  getProtectionLog: (botId, groupId, params) =>
    botId === 'official'
      ? api.get(`/api/telegram-groups/${groupId}/protection-log`, { params })
      : api.get(`/api/bots/${botId}/groups/${groupId}/audit-logs`, {
          params: { ...params, action_types: _PROTECTION_TYPES.join(',') },
        }).then(r => ({
          data: {
            events: (r.data.logs || [])
              .filter(l => _PROTECTION_TYPES.includes(l.action_type))
              .map(l => ({
                id: l.id,
                event_type: l.action_type,
                message: l.reason || '',
                metadata: {
                  ...(l.extra_data || {}),
                  target_username: l.target_username || '',
                  target_user_id: l.target_user_id || '',
                  moderator_username: l.moderator_username || '',
                },
                created_at: l.timestamp,
              })),
            total: r.data.total,
            pages: r.data.pages,
            page: r.data.page,
          },
        })),

  getGroupSettings: (botId, groupId) =>
    botId === 'official'
      ? api.get(`/api/official-groups/${groupId}/settings`)
      : api.get(`/api/bots/${botId}/groups/${groupId}/settings`),
  updateGroupSettings: (botId, groupId, data) =>
    botId === 'official'
      ? api.put(`/api/official-groups/${groupId}/settings`, data)
      : api.put(`/api/bots/${botId}/groups/${groupId}/settings`, data),

  exportGroupSettings: (botId, groupId) =>
    botId === 'official'
      ? api.get(`/api/official-groups/${groupId}/settings/export`)
      : api.get(`/api/bots/${botId}/groups/${groupId}/settings/export`),

  // dryRun=true returns the preview; dryRun=false applies the identical merge.
  importGroupSettings: (botId, groupId, file, dryRun) =>
    botId === 'official'
      ? api.post(`/api/official-groups/${groupId}/settings/import`, { file, dry_run: dryRun })
      : api.post(`/api/bots/${botId}/groups/${groupId}/settings/import`, { file, dry_run: dryRun }),

  // Official groups: real OfficialMember directory with pagination/search/filters
  getMembers: (botId, groupId, params) =>
    botId === 'official'
      ? api.get(`/api/telegram-groups/${groupId}/members`, { params })
      : api.get(`/api/bots/${botId}/groups/${groupId}/members`, { params }),

  // Official groups: use mod-log and normalise to the audit-log shape the UI expects
  getAuditLogs: (botId, groupId, params) =>
    botId === 'official'
      ? api.get(`/api/telegram-groups/${groupId}/mod-log`, { params }).then(r => ({
          data: {
            logs: (r.data.events || []).map(e => ({
              id: e.id,
              action_type: _modTypeMap(e.event_type),
              target_username: e.metadata?.target_username || '',
              target_user_id: e.metadata?.target_user_id || e.metadata?.telegram_user_id || '',
              moderator_username: e.metadata?.moderator_username || e.metadata?.moderator_id || '',
              moderator_id: e.metadata?.moderator_id || '',
              reason: e.metadata?.reason || e.message || '',
              timestamp: e.created_at,
              metadata: e.metadata,
            })),
            total: r.data.total,
            pages: r.data.pages,
            page: r.data.page,
          },
        }))
      : api.get(`/api/bots/${botId}/groups/${groupId}/audit-logs`, { params }),

  // Forum topics: cached from bot activity, used to populate topic selectors
  getForumTopics: (botId, groupId) =>
    botId === 'official'
      ? api.get(`/api/telegram-groups/${groupId}/forum-topics`)
      : api.get(`/api/bots/${botId}/groups/${groupId}/forum-topics`),

  // Leaderboard: official reads OfficialMember, custom reads Member table
  getLeaderboard: (botId, groupId, params) =>
    botId === 'official'
      ? api.get(`/api/telegram-groups/${groupId}/leaderboard`, { params })
      : api.get(`/api/bots/${botId}/groups/${groupId}/leaderboard`, { params }),

  // Warnings: official reads OfficialWarning, custom reads AuditLog warn entries
  listWarnings: (botId, groupId, params) =>
    botId === 'official'
      ? api.get(`/api/telegram-groups/${groupId}/warnings`, { params })
      : api.get(`/api/bots/${botId}/groups/${groupId}/warnings`, { params }),

  removeWarning: (botId, groupId, warningId) =>
    botId === 'official'
      ? api.delete(`/api/telegram-groups/${groupId}/warnings/${warningId}`)
      : api.delete(`/api/bots/${botId}/groups/${groupId}/warnings/${warningId}`),

  // Run a moderation action (warn / mute / kick / ban / tempban) on one member.
  moderateMember: (botId, groupId, userId, data) =>
    botId === 'official'
      ? api.post(`/api/telegram-groups/${groupId}/members/${userId}/moderate`, data)
      : api.post(`/api/bots/${botId}/groups/${groupId}/members/${userId}/moderate`, data),

  // Escalation log: lists EscalationEvent records for this group
  listEscalations: (botId, groupId, params) =>
    botId === 'official'
      ? api.get(`/api/telegram-groups/${groupId}/escalations`, { params })
      : api.get(`/api/bots/${botId}/groups/${groupId}/escalations`, { params }),

  patchEscalation: (botId, groupId, eventId, data) =>
    botId === 'official'
      ? api.patch(`/api/telegram-groups/${groupId}/escalations/${eventId}`, data)
      : api.patch(`/api/bots/${botId}/groups/${groupId}/escalations/${eventId}`, data),

  // Scheduled group close (night mode): notice image + live status. The
  // schedule itself is saved with the rest of the settings.
  nightModeStatus: (botId, groupId) => api.get(`${_nightBase(botId, groupId)}/status`),
  uploadNightImage: (botId, groupId, file) => {
    const fd = new FormData();
    fd.append('file', file);
    return api.post(`${_nightBase(botId, groupId)}/image`, fd, { headers: { 'Content-Type': 'multipart/form-data' } });
  },
  getNightImage: (botId, groupId, mediaId) =>
    api.get(`${_nightBase(botId, groupId)}/image/${mediaId}`, { responseType: 'blob' }),

  // AI Activity: AI-generated action log + metrics (reporting layer)
  getAIActivity: (botId, groupId, params) =>
    botId === 'official'
      ? api.get(`/api/telegram-groups/${groupId}/ai-activity`, { params })
      : api.get(`/api/bots/${botId}/groups/${groupId}/ai-activity`, { params }),
  getAIStatus: (botId, groupId) =>
    botId === 'official'
      ? api.get(`/api/telegram-groups/${groupId}/ai-status`)
      : api.get(`/api/bots/${botId}/groups/${groupId}/ai-status`),
  // Feedback / correction on a single AI Activity entry (the learning loop)
  submitAiActivityFeedback: (botId, groupId, activityId, data) =>
    botId === 'official'
      ? api.post(`/api/telegram-groups/${groupId}/ai-activity/${activityId}/feedback`, data)
      : api.post(`/api/bots/${botId}/groups/${groupId}/ai-activity/${activityId}/feedback`, data),

  // Preview only: one example AI answer from typed sample input (a real provider call; see backend/ai_preview.py).
  aiReplySample: (botId, groupId, data, config) =>
    botId === 'official'
      ? api.post(`/api/telegram-groups/${groupId}/ai-reply-sample`, data, config)
      : api.post(`/api/bots/${botId}/groups/${groupId}/ai-reply-sample`, data, config),

  // Official groups: real scheduled-messages endpoints
  getScheduledMessages: (botId, groupId) =>
    botId === 'official'
      ? api.get(`/api/telegram-groups/${groupId}/scheduled-messages`)
      : api.get(`/api/bots/${botId}/groups/${groupId}/scheduled-messages`),
  createScheduledMessage: (botId, groupId, data) =>
    botId === 'official'
      ? api.post(`/api/telegram-groups/${groupId}/scheduled-messages`, data)
      : api.post(`/api/bots/${botId}/groups/${groupId}/scheduled-messages`, data),
  updateScheduledMessage: (botId, groupId, msgId, data) =>
    botId === 'official'
      ? api.put(`/api/telegram-groups/${groupId}/scheduled-messages/${msgId}`, data)
      : api.put(`/api/bots/${botId}/groups/${groupId}/scheduled-messages/${msgId}`, data),
  deleteScheduledMessage: (botId, groupId, msgId) =>
    botId === 'official'
      ? api.delete(`/api/telegram-groups/${groupId}/scheduled-messages/${msgId}`)
      : api.delete(`/api/bots/${botId}/groups/${groupId}/scheduled-messages/${msgId}`),

  // Raids — official groups now have a real endpoint
  createRaid: (botId, groupId, data) =>
    botId === 'official'
      ? api.post(`/api/telegram-groups/${groupId}/raids`, data)
      : api.post(`/api/bots/${botId}/groups/${groupId}/raids`, data),

  // Official groups: real auto-response endpoints
  getAutoResponses: (botId, groupId) =>
    botId === 'official'
      ? api.get(`/api/telegram-groups/${groupId}/auto-responses`)
      : api.get(`/api/bots/${botId}/groups/${groupId}/auto-responses`),
  createAutoResponse: (botId, groupId, data) =>
    botId === 'official'
      ? api.post(`/api/telegram-groups/${groupId}/auto-responses`, data)
      : api.post(`/api/bots/${botId}/groups/${groupId}/auto-responses`, data),
  updateAutoResponse: (botId, groupId, arId, data) =>
    botId === 'official'
      ? api.put(`/api/telegram-groups/${groupId}/auto-responses/${arId}`, data)
      : api.put(`/api/bots/${botId}/groups/${groupId}/auto-responses/${arId}`, data),
  deleteAutoResponse: (botId, groupId, arId) =>
    botId === 'official'
      ? api.delete(`/api/telegram-groups/${groupId}/auto-responses/${arId}`)
      : api.delete(`/api/bots/${botId}/groups/${groupId}/auto-responses/${arId}`),

  // Reports — official groups now have real endpoints
  getReports: (botId, groupId, params) =>
    botId === 'official'
      ? api.get(`/api/telegram-groups/${groupId}/reports`, { params })
      : api.get(`/api/bots/${botId}/groups/${groupId}/reports`, { params }),
  getReport: (botId, groupId, reportId) => api.get(`${groupBase(botId, groupId)}/reports/${reportId}`),
  // outcome: "good" (moves XP) | "false"
  reviewReport: (botId, groupId, reportId, outcome) =>
    api.post(`${groupBase(botId, groupId)}/reports/${reportId}/review`, { outcome }),
  // verdict: "real" | "false" | null (undo)
  reviewRaid: (botId, groupId, eventId, verdict) =>
    api.post(`${groupBase(botId, groupId)}/raid-events/${eventId}/review`, { verdict }),

  getGroupAdmins: (botId, groupId) =>
    botId === 'official'
      ? api.get(`/api/official-groups/${groupId}/admins`)
      : api.get(`/api/bots/${botId}/groups/${groupId}/admins`),
  getBotPermissions: (groupId) =>
    api.get(`/api/official-groups/${groupId}/permissions`),

  getCommandRouting: (botId, groupId) =>
    api.get(`/api/official-groups/${groupId}/command-routing`),
  updateCommandRouting: (botId, groupId, data) =>
    api.put(`/api/official-groups/${groupId}/command-routing`, data),
  refreshForumTopics: (botId, groupId) =>
    api.post(`/api/official-groups/${groupId}/command-routing/refresh-topics`),
  getCustomCommandRouting: (botId, groupId) =>
    api.get(`/api/bots/${botId}/groups/${groupId}/command-routing`),
  updateCustomCommandRouting: (botId, groupId, data) =>
    api.put(`/api/bots/${botId}/groups/${groupId}/command-routing`, data),

  // Unified command table: access + delete command/reply + delay + status per command.
  getCommandTable: (botId, groupId) => (botId === 'official'
    ? api.get(`/api/official-groups/${groupId}/command-table`)
    : api.get(`/api/bots/${botId}/groups/${groupId}/command-table`)),
  updateCommandTable: (botId, groupId, commands) => (botId === 'official'
    ? api.put(`/api/official-groups/${groupId}/command-table`, { commands })
    : api.put(`/api/bots/${botId}/groups/${groupId}/command-table`, { commands })),
};

// Official groups: real knowledge-base endpoints via /api/telegram-groups
export const knowledge = {
  list: (botId, groupId) =>
    botId === 'official'
      ? api.get(`/api/telegram-groups/${groupId}/knowledge`)
      : api.get(`/api/bots/${botId}/groups/${groupId}/knowledge`),
  upload: (botId, groupId, formData) =>
    botId === 'official'
      ? api.post(`/api/telegram-groups/${groupId}/knowledge`, formData, {
          headers: { 'Content-Type': 'multipart/form-data' },
        })
      : api.post(`/api/bots/${botId}/groups/${groupId}/knowledge`, formData, {
          headers: { 'Content-Type': undefined },
        }),
  /**
   * Upload with real progress events.
   * onProgress(pct: number, stage: string) called as upload proceeds.
   * Returns a Promise resolving to the parsed JSON response.
   */
  uploadWithProgress: (botId, groupId, formData, onProgress) => {
    const url = botId === 'official'
      ? `${BASE_URL}/api/telegram-groups/${groupId}/knowledge`
      : `${BASE_URL}/api/bots/${botId}/groups/${groupId}/knowledge`;

    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open('POST', url, true);
      xhr.withCredentials = true;

      // Same rule as the axios interceptor above: in production the CSRF cookie
      // is not readable from this origin, so authenticate with the stored Bearer
      // token. Without it only the auth cookie is sent and the server rejects the
      // upload with "CSRF validation failed".
      const csrfToken = document.cookie.match(/csrf_token=([^;]+)/)?.[1];
      if (csrfToken) {
        xhr.setRequestHeader('X-CSRF-Token', csrfToken);
      } else {
        try {
          const token = localStorage.getItem('token');
          if (token) xhr.setRequestHeader('Authorization', `Bearer ${token}`);
        } catch {}
      }

      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable) {
          // Map upload bytes to 0–90% of the bar; 90–100% is server-side processing
          const pct = Math.round((e.loaded / e.total) * 90);
          onProgress?.(pct, pct < 90 ? 'Uploading…' : 'Processing…');
        }
      };

      xhr.onload = () => {
        let json;
        try { json = JSON.parse(xhr.responseText); } catch { json = {}; }
        if (xhr.status >= 200 && xhr.status < 300) {
          onProgress?.(100, 'Indexed ✓');
          resolve({ data: json, status: xhr.status });
        } else {
          const err = new Error(json.error || `Upload failed (${xhr.status})`);
          err.response = { data: json, status: xhr.status };
          reject(err);
        }
      };

      xhr.onerror = () => {
        const err = new Error('Network error — check your connection and try again');
        reject(err);
      };
      xhr.ontimeout = () => reject(new Error('Upload timed out — try a smaller file'));
      xhr.timeout = 120000; // 2 min for large files + server processing

      xhr.send(formData);
    });
  },
  delete: (botId, groupId, docId) =>
    botId === 'official'
      ? api.delete(`/api/telegram-groups/${groupId}/knowledge/${docId}`)
      : api.delete(`/api/bots/${botId}/groups/${groupId}/knowledge/${docId}`),
  // External sources (website / Telegram channel / X / YouTube / any URL) —
  // supported on both bot lineages.
  listSources: (botId, groupId) =>
    botId === 'official'
      ? api.get(`/api/telegram-groups/${groupId}/knowledge/sources`)
      : api.get(`/api/bots/${botId}/groups/${groupId}/knowledge/sources`),
  createSource: (botId, groupId, payload) =>
    botId === 'official'
      ? api.post(`/api/telegram-groups/${groupId}/knowledge/sources`, payload)
      : api.post(`/api/bots/${botId}/groups/${groupId}/knowledge/sources`, payload),
  syncSource: (botId, groupId, sourceId) =>
    botId === 'official'
      ? api.post(`/api/telegram-groups/${groupId}/knowledge/sources/${sourceId}/sync`)
      : api.post(`/api/bots/${botId}/groups/${groupId}/knowledge/sources/${sourceId}/sync`),
  deleteSource: (botId, groupId, sourceId) =>
    botId === 'official'
      ? api.delete(`/api/telegram-groups/${groupId}/knowledge/sources/${sourceId}`)
      : api.delete(`/api/bots/${botId}/groups/${groupId}/knowledge/sources/${sourceId}`),
  // Stored extracted text + metadata. Reads stored rows only (no provider fetch, no AI).
  previewSource: (botId, groupId, sourceId) =>
    botId === 'official'
      ? api.get(`/api/telegram-groups/${groupId}/knowledge/sources/${sourceId}/preview`)
      : api.get(`/api/bots/${botId}/groups/${groupId}/knowledge/sources/${sourceId}/preview`),
  // { sync_schedule: 'manual'|'daily'|'every_3_days'|'weekly', enabled, label }
  updateSource: (botId, groupId, sourceId, payload) =>
    botId === 'official'
      ? api.patch(`/api/telegram-groups/${groupId}/knowledge/sources/${sourceId}`, payload)
      : api.patch(`/api/bots/${botId}/groups/${groupId}/knowledge/sources/${sourceId}`, payload),
  listSourceVersions: (botId, groupId, sourceId) =>
    botId === 'official'
      ? api.get(`/api/telegram-groups/${groupId}/knowledge/sources/${sourceId}/versions`)
      : api.get(`/api/bots/${botId}/groups/${groupId}/knowledge/sources/${sourceId}/versions`),
  activateSourceVersion: (botId, groupId, sourceId, versionId) =>
    botId === 'official'
      ? api.post(`/api/telegram-groups/${groupId}/knowledge/sources/${sourceId}/versions/${versionId}/activate`)
      : api.post(`/api/bots/${botId}/groups/${groupId}/knowledge/sources/${sourceId}/versions/${versionId}/activate`),
};

// Official groups: real polls endpoints via /api/telegram-groups
// Backend returns a raw array for GET; normalise to { polls: [] } for the PollCreator component
export const polls = {
  list: (botId, groupId) =>
    botId === 'official'
      ? api.get(`/api/telegram-groups/${groupId}/polls`)
          .then(r => ({ data: { polls: Array.isArray(r.data) ? r.data : (r.data.polls || []) } }))
      : api.get(`/api/bots/${botId}/groups/${groupId}/polls`),
  create: (botId, groupId, data) =>
    botId === 'official'
      ? api.post(`/api/telegram-groups/${groupId}/polls`, data)
      : api.post(`/api/bots/${botId}/groups/${groupId}/polls`, data),
  delete: (botId, groupId, pollId) =>
    botId === 'official'
      ? api.delete(`/api/telegram-groups/${groupId}/polls/${pollId}`)
      : api.delete(`/api/bots/${botId}/groups/${groupId}/polls/${pollId}`),
};

export const webhooks = {
  list: (botId, groupId) =>
    botId === 'official'
      ? api.get(`/api/telegram-groups/${groupId}/webhooks`)
      : api.get(`/api/bots/${botId}/groups/${groupId}/webhooks`),
  create: (botId, groupId, data) =>
    botId === 'official'
      ? api.post(`/api/telegram-groups/${groupId}/webhooks`, data)
      : api.post(`/api/bots/${botId}/groups/${groupId}/webhooks`, data),
  update: (botId, groupId, hookId, data) =>
    botId === 'official'
      ? api.put(`/api/telegram-groups/${groupId}/webhooks/${hookId}`, data)
      : api.put(`/api/bots/${botId}/groups/${groupId}/webhooks/${hookId}`, data),
  delete: (botId, groupId, hookId) =>
    botId === 'official'
      ? api.delete(`/api/telegram-groups/${groupId}/webhooks/${hookId}`)
      : api.delete(`/api/bots/${botId}/groups/${groupId}/webhooks/${hookId}`),
};

// Official groups: real invite-link endpoints via /api/telegram-groups
export const invites = {
  list: (botId, groupId, params) =>
    botId === 'official'
      ? api.get(`/api/telegram-groups/${groupId}/invite-links`, { params })
      : api.get(`/api/bots/${botId}/groups/${groupId}/invite-links`, { params }),
  create: (botId, groupId, data) =>
    botId === 'official'
      ? api.post(`/api/telegram-groups/${groupId}/invite-links`, data)
      : api.post(`/api/bots/${botId}/groups/${groupId}/invite-links`, data),
  delete: (botId, groupId, linkId) =>
    botId === 'official'
      ? api.delete(`/api/telegram-groups/${groupId}/invite-links/${linkId}`)
      : api.delete(`/api/bots/${botId}/groups/${groupId}/invite-links/${linkId}`),
  getLinkAnalytics: (botId, groupId, linkId, params) =>
    botId === 'official'
      ? api.get(`/api/telegram-groups/${groupId}/invite-links/${linkId}/analytics`, { params })
      : api.get(`/api/bots/${botId}/groups/${groupId}/invite-links/${linkId}/analytics`, { params }),
};

// Engagement Campaigns — lineage-switched like `invites`.
// official → /api/telegram-groups/<groupId>/campaigns
// custom   → /api/bots/<botId>/groups/<groupId>/campaigns
const campaignBase = (botId, groupId) =>
  botId === 'official'
    ? `/api/telegram-groups/${groupId}/campaigns`
    : `/api/bots/${botId}/groups/${groupId}/campaigns`;

export const engagement = {
  list: (botId, groupId, params) => api.get(campaignBase(botId, groupId), { params }),
  get: (botId, groupId, id) => api.get(`${campaignBase(botId, groupId)}/${id}`),
  create: (botId, groupId, data) => api.post(campaignBase(botId, groupId), data),
  update: (botId, groupId, id, data) => api.patch(`${campaignBase(botId, groupId)}/${id}`, data),
  post: (botId, groupId, id) => api.post(`${campaignBase(botId, groupId)}/${id}/post`),
  deletePost: (botId, groupId, id) => api.delete(`${campaignBase(botId, groupId)}/${id}/post`),
  // NOTE: GroupCRM passes botId as undefined (not 'official') for official groups,
  // so mirror the crm api convention: falsy/'official' → official path.
  memberSubmissions: (botId, groupId, tgUserId) =>
    botId && botId !== 'official'
      ? api.get(`/api/bots/${botId}/groups/${groupId}/member-submissions/${tgUserId}`)
      : api.get(`/api/telegram-groups/${groupId}/member-submissions/${tgUserId}`),
  listSubmissions: (botId, groupId, id, params) =>
    api.get(`${campaignBase(botId, groupId)}/${id}/submissions`, { params }),
  reviewSubmission: (botId, groupId, id, subId, data) =>
    api.post(`${campaignBase(botId, groupId)}/${id}/submissions/${subId}/review`, data),
  // params: { status, from, to } narrow the export to what is on screen (all matching rows, not one page).
  exportCsv: (botId, groupId, id, params) =>
    api.get(`${campaignBase(botId, groupId)}/${id}/submissions/export`, { responseType: 'blob', params }),
  // Screenshot/photo proof for a submission — streamed from Telegram via the bot.
  submissionFile: (botId, groupId, id, subId) =>
    api.get(`${campaignBase(botId, groupId)}/${id}/submissions/${subId}/file`, { responseType: 'blob' }),
  // Per-campaign leaderboard (Pro). 403 (FEATURE_REQUIRES_PRO) on a free owner.
  leaderboard: (botId, groupId, id, params) =>
    api.get(`${campaignBase(botId, groupId)}/${id}/leaderboard`, { params }),
};

// Campaign workspace (overview / directory / review queue / one-campaign summary).
// Read-only, scoped to the group in the URL on the server; reviewing and editing use `engagement`.
const _wsBase = (botId, groupId) =>
  botId && botId !== 'official'
    ? `/api/bots/${botId}/groups/${groupId}/engagement`
    : `/api/telegram-groups/${groupId}/engagement`;
export const engagementWs = {
  overview: (botId, groupId, params) => api.get(`${_wsBase(botId, groupId)}/overview`, { params }),
  campaigns: (botId, groupId, params) => api.get(`${_wsBase(botId, groupId)}/campaigns`, { params }),
  queue: (botId, groupId, params) => api.get(`${_wsBase(botId, groupId)}/queue`, { params }),
  summary: (botId, groupId, id, params) => api.get(`${_wsBase(botId, groupId)}/campaigns/${id}/summary`, { params }),
  activity: (botId, groupId, id) => api.get(`${_wsBase(botId, groupId)}/campaigns/${id}/activity`),
  preview: (botId, groupId, data) => api.post(`${_wsBase(botId, groupId)}/preview`, data),
  // Continuous raids: a new original tweet from the owner's X account starts a raid.
  raidAutoGet: (botId, groupId) => api.get(`${_wsBase(botId, groupId)}/raid-auto`),
  raidAutoSave: (botId, groupId, data) => api.put(`${_wsBase(botId, groupId)}/raid-auto`, data),
  raidAutoRemove: (botId, groupId) => api.delete(`${_wsBase(botId, groupId)}/raid-auto`),
  raidAutoCheck: (botId, groupId) => api.post(`${_wsBase(botId, groupId)}/raid-auto/check`),
};

// Participant-facing campaign API (Mini App task pages — Phase 9).
export const engagementTasks = {
  get: (id) => api.get(`/api/engagement/campaigns/${id}`),
  submit: (id, answers, taskId = null) =>
    api.post(`/api/engagement/campaigns/${id}/submit`, taskId == null ? { answers } : { answers, task_id: taskId }),
  myTasks: () => api.get('/api/engagement/my-tasks'),
  // Public leaderboard + the viewer's own rank (`me`).
  leaderboard: (id, params) => api.get(`/api/engagement/campaigns/${id}/leaderboard`, { params }),
};

// Official groups: real AI-key endpoints via /api/telegram-groups
export const apiKeys = {
  get: (botId, groupId) =>
    botId === 'official'
      ? api.get(`/api/telegram-groups/${groupId}/api-key`)
      : api.get(`/api/bots/${botId}/groups/${groupId}/api-keys`),
  save: (botId, groupId, data) =>
    botId === 'official'
      ? api.post(`/api/telegram-groups/${groupId}/api-key`, data)
      : api.post(`/api/bots/${botId}/groups/${groupId}/api-keys`, data),
  delete: (botId, groupId) =>
    botId === 'official'
      ? api.delete(`/api/telegram-groups/${groupId}/api-key`)
      : api.delete(`/api/bots/${botId}/groups/${groupId}/api-keys`),
  test: (botId, groupId, data) =>
    botId === 'official'
      ? api.post(`/api/telegram-groups/${groupId}/api-key/test`, data)
      : api.post(`/api/bots/${botId}/groups/${groupId}/api-keys/test`, data),
};

// Account-level bring-your-own twitterapi.io key for X auto-verify. Account-scoped
// (one key covers all the user's groups), so no bot/group in the path.
export const xVerifyKey = {
  get: () => api.get('/api/account/x-verify-key'),
  save: (apiKey) => api.post('/api/account/x-verify-key', { api_key: apiKey }),
  delete: () => api.delete('/api/account/x-verify-key'),
};

export const analytics = {
  getBotAnalytics: (botId, params) =>
    api.get(`/api/bots/${botId}/analytics`, { params }),
  getGroupAnalytics: (botId, groupId, params) =>
    botId === 'official'
      ? api.get(`/api/official-groups/${groupId}/analytics`, { params })
      : api.get(`/api/bots/${botId}/groups/${groupId}/analytics`, { params }),
  getPlatformStats: () => api.get('/api/platform-stats'),
  // Which proof metrics the admin has marked public (drives the landing counters).
  getPublicProof: () => api.get('/api/platform/proof'),
  // Official bot ecosystem analytics
  getOfficialGroupAnalytics: (groupId, params) =>
    api.get(`/api/official-groups/${groupId}/analytics`, { params }),
  getOfficialOverview: (params) =>
    api.get('/api/official-groups/analytics/overview', { params }),
};

export const billing = {
  getPlans: () => api.get('/api/billing/plans'),
  getSubscription: () => api.get('/api/billing/subscription'),
  getHistory: (params) => api.get('/api/billing/history', { params }),
  // NOWPayments — crypto (USDT, BTC, ETH, etc.)
  cryptoCheckout: (data) => api.post('/api/billing/crypto/checkout', data),
  // Lemon Squeezy — card payments (1-H-01)
  createLsCheckout: (data) => api.post('/api/billing/lemon-squeezy/checkout', data),
  // Manual payment verification (1-I-02)
  verifyPayment: () => api.post('/api/billing/verify-payment'),
  cancelSubscription: () => api.delete('/api/billing/subscription'),
  // Promo codes
  validatePromo: (data) => api.post('/api/billing/promo/validate', data),
  // 14-day Pro trial
  startTrial: () => api.post('/api/billing/start-trial'),
};

export const referrals = {
  getStats: () => api.get('/api/referrals/stats'),
  applyRewards: () => api.post('/api/referrals/apply-rewards'),
  getLeaderboard: () => api.get('/api/referrals/leaderboard'),
  lookupCode: (code) => api.get('/api/referrals/lookup', { params: { code } }),
};

export const userSettings = {
  deleteAccount: (data) => api.delete('/api/auth/account', { data }),
  exportData:    ()     => api.post('/api/settings/export-data'),
};

// Digest: official groups use /api/official-groups/ (existing official_settings.py blueprint)
export const digest = {
  get: (botId, groupId) =>
    botId === 'official'
      ? api.get(`/api/official-groups/${groupId}/digest`)
      : api.get(`/api/bots/${botId}/groups/${groupId}/digest`),
  update: (botId, groupId, data) =>
    botId === 'official'
      ? api.put(`/api/official-groups/${groupId}/digest`, data)
      : api.put(`/api/bots/${botId}/groups/${groupId}/digest`, data),
  sendNow: (botId, groupId, data) =>
    botId === 'official'
      ? api.post(`/api/official-groups/${groupId}/digest/send-now`, data)
      : api.post(`/api/bots/${botId}/groups/${groupId}/digest/send-now`, data),
};

export const admin = {
  // Users
  getUsers: (params) => api.get('/api/admin/users', { params }),
  getUser: (id) => api.get(`/api/admin/users/${id}`),
  updateSubscription: (id, data) => api.put(`/api/admin/users/${id}/subscription`, data),
  banUser: (id, data) => api.post(`/api/admin/users/${id}/ban`, data),
  unbanUser: (id) => api.post(`/api/admin/users/${id}/unban`),
  updateUserNotes: (id, data) => api.put(`/api/admin/users/${id}/notes`, data),
  deleteUser: (id) => api.delete(`/api/admin/users/${id}`),
  // Blog / Content (one unified site blog: Telegizer + Guildizer)
  listBlogPosts: (params) => api.get('/api/admin/blog/posts', { params }),
  getBlogPost: (id) => api.get(`/api/admin/blog/posts/${id}`),
  createBlogPost: (data) => api.post('/api/admin/blog/posts', data),
  updateBlogPost: (id, data) => api.put(`/api/admin/blog/posts/${id}`, data),
  deleteBlogPost: (id) => api.delete(`/api/admin/blog/posts/${id}`),
  uploadBlogMedia: (formData) => api.post('/api/admin/blog/media', formData, {
    // Let the browser set multipart/form-data WITH its boundary (the instance
    // default of application/json would otherwise break file parsing).
    headers: { 'Content-Type': undefined },
  }),
  listBlogSubscribers: () => api.get('/api/admin/blog/subscribers'),
  getBlogInsights: (days) => api.get('/api/admin/blog/insights', { params: { days } }),
  writeBlogDraft: (topic) => api.post('/api/admin/blog/autodraft', { topic }),
  // Live chat support inbox
  supportUnreadCount: () => api.get('/api/admin/support/unread-count'),
  supportConversations: (params) => api.get('/api/admin/support/conversations', { params }),
  supportThread: (id) => api.get(`/api/admin/support/conversations/${id}`),
  supportReply: (id, message) => api.post(`/api/admin/support/conversations/${id}/reply`, { message }),
  supportSetStatus: (id, status) => api.post(`/api/admin/support/conversations/${id}/status`, { status }),
  // Stats & Revenue
  getStats: () => api.get('/api/admin/stats'),
  getManagedMembersSeries: (range, config) => api.get('/api/admin/managed-members-series', { params: { range }, ...config }),
  getPlatformOverview: (days, config) => api.get('/api/admin/platform-overview', { params: { days }, ...config }),
  grantCustomBotTrial: (id, days) => api.post(`/api/admin/users/${id}/custom-bot-trial`, { days }),
  revokeCustomBotTrial: (id) => api.delete(`/api/admin/users/${id}/custom-bot-trial`),
  getGrowth: (range, config) => api.get('/api/admin/growth', { params: { range }, ...config }),
  getRevenue: () => api.get('/api/admin/revenue'),
  getHealth: () => api.get('/api/admin/health'),
  // Bots
  getAllBots: (params) => api.get('/api/admin/bots', { params }),
  // Suspicious Activity
  getSuspicious: (params) => api.get('/api/admin/suspicious', { params }),
  dismissSuspicious: (id) => api.post(`/api/admin/suspicious/${id}/dismiss`),
  // Referrals
  getReferrals: (params) => api.get('/api/admin/referrals', { params }),
  updateReferralStatus: (id, data) => api.post(`/api/admin/referrals/${id}/status`, data),
  // Official bot ecosystem
  getTelegramGroups: (params) => api.get('/api/admin/telegram-groups', { params }),
  getTelegramGroupDetail: (groupId) => api.get(`/api/admin/telegram-groups/${groupId}/detail`),
  getTelegramGroupStats: () => api.get('/api/admin/telegram-groups/stats'),
  disableTelegramGroup: (groupId) => api.post(`/api/admin/telegram-groups/${groupId}/disable`),
  unlinkTelegramGroup: (groupId) => api.post(`/api/admin/telegram-groups/${groupId}/unlink`),
  getGroupEvents: (groupId, params) => api.get(`/api/admin/telegram-groups/${groupId}/events`, { params }),
  // Custom Bots
  getCustomBots: (params) => api.get('/api/admin/custom-bots', { params }),
  getCustomBotFunnel: (days) => api.get('/api/admin/custom-bots/funnel', { params: { days } }),
  getCustomBotDetail: (id) => api.get(`/api/admin/custom-bots/${id}/detail`),
  disableCustomBot: (id) => api.post(`/api/admin/custom-bots/${id}/disable`),
  enableCustomBot: (id) => api.post(`/api/admin/custom-bots/${id}/enable`),
  pingCustomBot: (id) => api.post(`/api/admin/custom-bots/${id}/ping`),
  // Bot Health
  getBotHealth: (params) => api.get('/api/admin/bot-health', { params }),
  pingBot: (body) => api.post('/api/admin/bot-health/ping', body),
  getBotErrors: (params) => api.get('/api/admin/bot-health/errors', { params }),
  // Bot Health Center (P1) — escalation grades + on-demand sweep
  getBotHealthCenter: () => api.get('/api/admin/bot-health-center'),
  runBotHealthCheck: () => api.post('/api/admin/bot-health-center/run'),
  // Diagnostics (read-only audit snapshot)
  getDiagnostics: () => api.get('/api/admin/diagnostics'),
  // P5: manually run the pending→active promotion check on one group
  reconcileGroup: (groupId) => api.post(`/api/admin/telegram-groups/${groupId}/reconcile`),
  // Reconcile member_count to live Telegram counts (all groups / one group)
  syncMemberCounts: (data) => api.post('/api/admin/telegram-groups/sync-members', data || {}),
  syncGroupMembers: (groupId) => api.post(`/api/admin/telegram-groups/${groupId}/sync-members`),
  // P2: real end-to-end AI self-test (makes live calls through each AI path)
  runAiSelftest: () => api.post('/api/admin/ai-selftest'),
  // Directory
  getDirectory: (params) => api.get('/api/admin/directory', { params }),
  // Telegizer-wide spam list review
  getSpamList: (params) => api.get('/api/admin/spam-list', { params }),
  getSpamEntry: (id) => api.get(`/api/admin/spam-list/${id}`),
  decideSpamEntry: (id, action, data) => api.post(`/api/admin/spam-list/${id}/${action}`, data),
  addSpammer: (data) => api.post('/api/admin/spam-list', data),
  moderateDirectory: (id, data) => api.post(`/api/admin/directory/${id}/moderate`, data),
  // Announcements
  getAnnouncements: (params) => api.get('/api/admin/announcements', { params }),
  getAnnouncementReach: (audience) => api.get('/api/admin/announcements/reach', { params: { audience } }),
  createAnnouncement: (data) => api.post('/api/admin/announcements', data),
  retireAnnouncement: (id) => api.post(`/api/admin/announcements/${id}/retire`),
  deleteAnnouncement: (id) => api.delete(`/api/admin/announcements/${id}`),
  // Audit Logs
  getAuditLogs: (params) => api.get('/api/admin/audit-logs', { params }),
  // Reported Messages
  getReports: (params) => api.get('/api/admin/reports', { params }),
  resolveReport: (source, id) => api.post(`/api/admin/reports/${source}/${id}/resolve`),
  // Feature Adoption
  getFeatureAdoption: () => api.get('/api/admin/feature-adoption'),
  getFeatureUsage: (view) => api.get('/api/admin/feature-usage', { params: { view } }),
  getProofMetrics: () => api.get('/api/admin/proof-metrics'),
  updateProofPublic: (keys) => api.put('/api/admin/proof-metrics/public', { keys }),
  syncProofMembers: () => api.post('/api/admin/proof-metrics/sync-members'),
  getProofDrilldown: (params) => api.get('/api/admin/proof-metrics/drilldown', { params }),
  getCriticalActions: (params) => api.get('/api/admin/critical-actions', { params }),
  resolveCriticalAction: (id, reopen) => api.post(`/api/admin/critical-actions/${id}/resolve`, { reopen: !!reopen }),
  getEventLog: (params) => api.get('/api/admin/event-log', { params }),
  clearBotHealth: (scope, ref) => api.post(`/api/admin/bot-health/clear/${scope}/${ref}`),
  // Fraud Detection
  getFraudClusters: () => api.get('/api/admin/fraud/clusters'),
  getFraudReferralFarming: () => api.get('/api/admin/fraud/referral-farming'),
  getFraudPaymentAnomalies: () => api.get('/api/admin/fraud/payment-anomalies'),
  getFraudChargebacks: () => api.get('/api/admin/fraud/chargebacks'),
  recordChargeback: (userId) => api.post(`/api/admin/fraud/chargebacks/${userId}/increment`),
  // Gift subscription
  giftSubscription: (userId, data) => api.post(`/api/admin/users/${userId}/gift-subscription`, data),
  // Promo codes
  getPromoCodes: () => api.get('/api/admin/promo-codes'),
  createPromoCode: (data) => api.post('/api/admin/promo-codes', data),
  updatePromoCode: (id, data) => api.put(`/api/admin/promo-codes/${id}`, data),
  deletePromoCode: (id) => api.delete(`/api/admin/promo-codes/${id}`),
  getPromoUsage: (id) => api.get(`/api/admin/promo-codes/${id}/usage`),
  // Roles & Access (RBAC — Super Admin only)
  getRoleMatrix: () => api.get('/api/admin/roles/matrix'),
  getAdmins: () => api.get('/api/admin/roles/admins'),
  setAdminRole: (userId, data) => api.put(`/api/admin/roles/admins/${userId}`, data),
  lookupAdminCandidate: (email) => api.get('/api/admin/roles/lookup', { params: { email } }),
  inviteAdmin: (data) => api.post('/api/admin/roles/admins/invite', data),
  // Platform Configuration & Feature Flags (Super Admin only)
  getPlatformConfig: () => api.get('/api/admin/platform-config'),
  updatePlatformSettings: (settings) => api.put('/api/admin/platform-config/settings', { settings }),
  updateFeatureFlag: (key, enabled) => api.put(`/api/admin/feature-flags/${key}`, { enabled }),
  // Secret & API-Key Vault (Super Admin only) — values are write-only & masked
  getSecrets: () => api.get('/api/admin/secrets'),
  setSecret: (name, value) => api.put(`/api/admin/secrets/${name}`, { value }),
  clearSecret: (name) => api.delete(`/api/admin/secrets/${name}`),
  testSecret: (name, value) => api.post(`/api/admin/secrets/${name}/test`, value ? { value } : {}),
  // AI Management (ai.manage)
  getAiConfig: () => api.get('/api/admin/ai-config'),
  updateAiConfig: (settings) => api.put('/api/admin/ai-config', { settings }),
  getAiUsage: (range) => api.get('/api/admin/ai-usage', { params: { range } }),
  // Pricing (Super Admin only)
  getPricing: () => api.get('/api/admin/pricing'),
  updatePricing: (prices) => api.put('/api/admin/pricing', { prices }),
  // Campaigns (platform moderation view)
  getCampaigns: (params) => api.get('/api/admin/campaigns', { params }),
  campaignAction: (id, action) => api.post(`/api/admin/campaigns/${id}/action`, { action }),
  getCampaignSubmissions: (id, params) => api.get(`/api/admin/campaigns/${id}/submissions`, { params }),
  // Support & Compliance
  getComplianceRequests: (params) => api.get('/api/admin/compliance/requests', { params }),
  resolveCompliance: (id, data) => api.post(`/api/admin/compliance/requests/${id}/resolve`, data),
  getComplianceTos: () => api.get('/api/admin/compliance/tos'),
  // System Health & DevOps
  getSystem: () => api.get('/api/admin/system'),
};

// Public, unauthenticated platform config (branding, links, maintenance status)
export const getPublicPlatformConfig = () => api.get('/api/platform/config');

export const telegramGroups = {
  // Preview only: one example AI answer from typed sample input. A real provider call (see backend/ai_preview.py).
  aiReplySample: (groupId, data, config) => api.post(`/api/telegram-groups/${groupId}/ai-reply-sample`, data, config),
  list: () => api.get('/api/telegram-groups'),
  link: (data) => api.post('/api/telegram-groups/link', data),
  get: (groupId) => api.get(`/api/telegram-groups/${groupId}`),
  update: (groupId, data) => api.put(`/api/telegram-groups/${groupId}`, data),
  unlink: (groupId) => api.delete(`/api/telegram-groups/${groupId}`),
  getEvents: (groupId, params) => api.get(`/api/telegram-groups/${groupId}/events`, { params }),
  getPending: () => api.get('/api/telegram-groups/pending'),
  listCommands: (groupId) => api.get(`/api/telegram-groups/${groupId}/commands`),
  createCommand: (groupId, data) => api.post(`/api/telegram-groups/${groupId}/commands`, data),
  updateCommand: (groupId, cmdId, data) => api.put(`/api/telegram-groups/${groupId}/commands/${cmdId}`, data),
  deleteCommand: (groupId, cmdId) => api.delete(`/api/telegram-groups/${groupId}/commands/${cmdId}`),
  // Knowledge base
  listKnowledge: (groupId) => api.get(`/api/telegram-groups/${groupId}/knowledge`),
  uploadKnowledge: (groupId, formData) => api.post(`/api/telegram-groups/${groupId}/knowledge`, formData, { headers: { 'Content-Type': 'multipart/form-data' } }),
  deleteKnowledge: (groupId, docId) => api.delete(`/api/telegram-groups/${groupId}/knowledge/${docId}`),
  // Auto-responses
  listAutoResponses: (groupId) => api.get(`/api/telegram-groups/${groupId}/auto-responses`),
  createAutoResponse: (groupId, data) => api.post(`/api/telegram-groups/${groupId}/auto-responses`, data),
  updateAutoResponse: (groupId, arId, data) => api.put(`/api/telegram-groups/${groupId}/auto-responses/${arId}`, data),
  deleteAutoResponse: (groupId, arId) => api.delete(`/api/telegram-groups/${groupId}/auto-responses/${arId}`),
  // Invite links
  listInviteLinks: (groupId) => api.get(`/api/telegram-groups/${groupId}/invite-links`),
  createInviteLink: (groupId, data) => api.post(`/api/telegram-groups/${groupId}/invite-links`, data),
  deleteInviteLink: (groupId, linkId) => api.delete(`/api/telegram-groups/${groupId}/invite-links/${linkId}`),
  // AI API key
  getApiKey: (groupId) => api.get(`/api/telegram-groups/${groupId}/api-key`),
  setApiKey: (groupId, data) => api.post(`/api/telegram-groups/${groupId}/api-key`, data),
  deleteApiKey: (groupId) => api.delete(`/api/telegram-groups/${groupId}/api-key`),
  // Warnings / mod-log / leaderboard
  listWarnings: (groupId, params) => api.get(`/api/telegram-groups/${groupId}/warnings`, { params }),
  removeWarning: (groupId, warningId) => api.delete(`/api/telegram-groups/${groupId}/warnings/${warningId}`),
  getModLog: (groupId, params) => api.get(`/api/telegram-groups/${groupId}/mod-log`, { params }),
  getLeaderboard: (groupId, params) => api.get(`/api/telegram-groups/${groupId}/leaderboard`, { params }),
  // Scheduled messages
  listScheduledMessages: (groupId) => api.get(`/api/telegram-groups/${groupId}/scheduled-messages`),
  createScheduledMessage: (groupId, data) => api.post(`/api/telegram-groups/${groupId}/scheduled-messages`, data),
  updateScheduledMessage: (groupId, msgId, data) => api.put(`/api/telegram-groups/${groupId}/scheduled-messages/${msgId}`, data),
  deleteScheduledMessage: (groupId, msgId) => api.delete(`/api/telegram-groups/${groupId}/scheduled-messages/${msgId}`),
  // Polls
  listPolls: (groupId) => api.get(`/api/telegram-groups/${groupId}/polls`),
  createPoll: (groupId, data) => api.post(`/api/telegram-groups/${groupId}/polls`, data),
  deletePoll: (groupId, pollId) => api.delete(`/api/telegram-groups/${groupId}/polls/${pollId}`),
  // Digest (alternative to /api/official-groups/ route — both work)
  getDigest: (groupId) => api.get(`/api/telegram-groups/${groupId}/digest`),
  updateDigest: (groupId, data) => api.put(`/api/telegram-groups/${groupId}/digest`, data),
  sendDigest: (groupId, data) => api.post(`/api/telegram-groups/${groupId}/digest/send`, data),
  // Members directory
  listMembers: (groupId, params) => api.get(`/api/telegram-groups/${groupId}/members`, { params }),
  // Raids
  listRaids: (groupId) => api.get(`/api/telegram-groups/${groupId}/raids`),
  createRaid: (groupId, data) => api.post(`/api/telegram-groups/${groupId}/raids`, data),
  // Webhooks
  listWebhooks: (groupId) => api.get(`/api/telegram-groups/${groupId}/webhooks`),
  createWebhook: (groupId, data) => api.post(`/api/telegram-groups/${groupId}/webhooks`, data),
  updateWebhook: (groupId, hookId, data) => api.put(`/api/telegram-groups/${groupId}/webhooks/${hookId}`, data),
  deleteWebhook: (groupId, hookId) => api.delete(`/api/telegram-groups/${groupId}/webhooks/${hookId}`),
  // Invite link analytics
  getLinkAnalytics: (groupId, linkId) => api.get(`/api/telegram-groups/${groupId}/invite-links/${linkId}/analytics`),
  // API key test
  testApiKey: (groupId, data) => api.post(`/api/telegram-groups/${groupId}/api-key/test`, data),
};

export const customBots = {
  list: () => api.get('/api/custom-bots'),
  validateToken: (bot_token) => api.post('/api/custom-bots/validate-token', { bot_token }),
  add: (data) => api.post('/api/custom-bots', data),
  get: (id) => api.get(`/api/custom-bots/${id}`),
  delete: (id) => api.delete(`/api/custom-bots/${id}`),
  ping: (id) => api.post(`/api/custom-bots/${id}/ping`),
  getLifecycleStatus: (id) => api.get(`/api/custom-bots/${id}/lifecycle-status`),
  reactivate: (id) => api.post(`/api/custom-bots/${id}/reactivate`),
  chooseRunning: (bot_ids) => api.put('/api/custom-bots/running', { bot_ids }),
  moveToOfficial: (id) => api.post(`/api/custom-bots/${id}/move-to-official`),
};

export const telegramAccount = {
  generateConnectCode: () => api.post('/api/telegram/generate-connect-code'),
  connectionStatus: () => api.get('/api/telegram/connection-status'),
  disconnect: () => api.delete('/api/telegram/disconnect'),
  // Multi-account management
  listLinkedAccounts: () => api.get('/api/account/telegram-accounts'),
  addLinkedAccount: (data) => api.post('/api/account/telegram-accounts', data),
  removeLinkedAccount: (id) => api.delete(`/api/account/telegram-accounts/${id}`),
  // The account stored on the user itself (listed with no id): unlinks only that one.
  removeSignInAccount: () => api.delete('/api/account/telegram-accounts/sign-in'),
  setPrimaryAccount: (id) => api.post(`/api/account/telegram-accounts/${id}/set-primary`),
};

export const workspace = {
  // Smart Links
  listSmartLinks: () => api.get('/api/workspace/smart-links'),
  createSmartLink: (data) => api.post('/api/workspace/smart-links', data),
  updateSmartLink: (id, data) => api.put(`/api/workspace/smart-links/${id}`, data),
  deleteSmartLink: (id) => api.delete(`/api/workspace/smart-links/${id}`),
  toggleSmartLink: (id) => api.post(`/api/workspace/smart-links/${id}/toggle`),
  // Reminders
  listReminders: (params) => api.get('/api/workspace/reminders', { params }),
  createReminder: (data) => api.post('/api/workspace/reminders', data),
  deleteReminder: (id) => api.delete(`/api/workspace/reminders/${id}`),
};

export const workspaceAI = {
  getSettings: () => api.get('/api/workspace/ai-settings'),
  saveKey: (provider, apiKey, model, baseUrl) =>
    api.post('/api/workspace/ai-settings', { provider, api_key: apiKey, model, base_url: baseUrl }),
  deleteKey: () => api.delete('/api/workspace/ai-settings'),
  testKey: (provider, apiKey, model, baseUrl) =>
    api.post('/api/workspace/ai-settings/test', { provider, api_key: apiKey, model, base_url: baseUrl }),
};

export const digests = {
  getAll: () => api.get('/api/workspace/digests'),
  update: (groupId, config) => api.put(`/api/telegram-groups/${groupId}/digest`, config),
  sendNow: (groupId) => api.post(`/api/telegram-groups/${groupId}/digest/send`),
  getHistory: (groupId) => api.get(`/api/telegram-groups/${groupId}/digest/history`),
};

export const notes = {
  list: (params) => api.get('/api/notes', { params }),
  create: (data) => api.post('/api/notes', data),
  update: (id, data) => api.put(`/api/notes/${id}`, data),
  delete: (id) => api.delete(`/api/notes/${id}`),
  generate: (groupId) => api.post(`/api/notes/generate/${groupId}`),
};

export const assistant = {
  hubSummary: () => api.get('/api/assistant/hub-summary'),
  briefing: () => api.get('/api/assistant/briefing'),
  getDmMessages: (lastId = 0) => api.get(`/api/assistant/dm-messages?last_id=${lastId}`),
  sendDm: (text) => api.post('/api/assistant/send-dm', { text }),
  chat: (message, timezone) => api.post('/api/assistant/chat', { message, timezone }),
  ask: (question) => api.post('/api/assistant/ask', { question }),
  getAutoReplyLogs: () => api.get('/api/assistant/autoreply-logs'),
  getMeetingLinks: (params = {}) => api.get('/api/assistant/meeting-links', { params }),
  dismissMeetingLink: (id) => api.post(`/api/assistant/meeting-links/${id}/dismiss`),
  // Group trend analytics (7/30-day history)
  groupTrends: (days = 7, groupId = null) => api.get('/api/assistant/group-trends', { params: { days, group_id: groupId } }),
  // Inline AI actions (summarize, suggest_automod, write_announcement, explain, improve_message)
  inlineAI: (action, context) => api.post('/api/assistant/inline-ai', { action, context }),
  // Universal search across meetings, reminders, notes, tasks, groups
  search: (q, types = 'meetings,reminders,notes,tasks,groups') => api.get('/api/assistant/search', { params: { q, types } }),
  // Learned user preferences
  getProfile: () => api.get('/api/assistant/profile'),
};

export const meetings = {
  list: (params) => api.get('/api/meetings', { params }),
  create: (data) => api.post('/api/meetings', data),
  update: (id, data) => api.put(`/api/meetings/${id}`, data),
  remove: (id) => api.delete(`/api/meetings/${id}`),
  complete: (id) => api.post(`/api/meetings/${id}/complete`),
  addResource: (id, data) => api.post(`/api/meetings/${id}/resources`, data),
};

export const integrationWebhooks = {
  list:       ()           => api.get('/api/integrations/webhooks'),
  create:     (data)       => api.post('/api/integrations/webhooks', data),
  update:     (id, data)   => api.put(`/api/integrations/webhooks/${id}`, data),
  remove:     (id)         => api.delete(`/api/integrations/webhooks/${id}`),
  delete:     (id)         => api.delete(`/api/integrations/webhooks/${id}`),
  test:       (id)         => api.post(`/api/integrations/webhooks/${id}/test`),
  eventTypes: ()           => api.get('/api/integrations/webhooks/event-types'),
};

export const assistantBot = {
  get: () => api.get('/api/assistant-bot'),
  create: (data) => api.post('/api/assistant-bot', data),
  update: (data) => api.put('/api/assistant-bot', data),
  remove: () => api.delete('/api/assistant-bot'),
  listSpaces: () => api.get('/api/assistant-bot/spaces'),
};

export const tasks = {
  list: (params) => api.get('/api/tasks', { params }),
  create: (data) => api.post('/api/tasks', data),
  update: (id, data) => api.put(`/api/tasks/${id}`, data),
  delete: (id) => api.delete(`/api/tasks/${id}`),
  extract: (groupId) => api.post(`/api/tasks/extract/${groupId}`),
};

export const workspaceKnowledge = {
  list: () => api.get('/api/workspace/knowledge'),
  upload: (formData) => api.post('/api/workspace/knowledge', formData),
  uploadText: (data) => api.post('/api/workspace/knowledge', data),
  delete: (id) => api.delete(`/api/workspace/knowledge/${id}`),
  search: (q) => api.get('/api/workspace/knowledge/search', { params: { q } }),
  ask: (id, question) => api.post(`/api/workspace/knowledge/${id}/ask`, { question }),
};

export const automations = {
  listWorkflows: () => api.get('/api/automations/workflows'),
  createWorkflow: (data) => api.post('/api/automations/workflows', data),
  updateWorkflow: (id, data) => api.put(`/api/automations/workflows/${id}`, data),
  deleteWorkflow: (id) => api.delete(`/api/automations/workflows/${id}`),
  toggleWorkflow: (id) => api.post(`/api/automations/workflows/${id}/toggle`),
  getExecutions: (id, params) => api.get(`/api/automations/workflows/${id}/executions`, { params }),
  listTemplates: () => api.get('/api/automations/templates'),
};

export const miniapp = {
  auth: (initData) => api.post('/api/miniapp/auth', { init_data: initData }),
  me: () => api.get('/api/miniapp/me'),
};

export const forwarding = {
  listRules: () => api.get('/api/forwarding/rules'),
  createRule: (data) => api.post('/api/forwarding/rules', data),
  updateRule: (id, data) => api.put(`/api/forwarding/rules/${id}`, data),
  deleteRule: (id) => api.delete(`/api/forwarding/rules/${id}`),
  toggleRule: (id) => api.post(`/api/forwarding/rules/${id}/toggle`),
  getRuleLogs: (id, params) => api.get(`/api/forwarding/rules/${id}/logs`, { params }),
  listPending: () => api.get('/api/forwarding/pending'),
  approvePending: (logId) => api.post(`/api/forwarding/pending/${logId}/approve`),
  rejectPending: (logId) => api.post(`/api/forwarding/pending/${logId}/reject`),
  listSources: () => api.get('/api/forwarding/sources'),
  checkAccess: (chat_id, role) => api.post('/api/forwarding/check-access', { chat_id, role }),
};

export const marketplace = {
  browse: (params) => api.get('/api/marketplace', { params }),
  deals: (params) => api.get('/api/marketplace/deals', { params }),
  getDeal: (id) => api.get(`/api/marketplace/deals/${id}`),
  createDeal: (data) => api.post('/api/marketplace/deals', data),
  accept: (id) => api.post(`/api/marketplace/deals/${id}/accept`),
  decline: (id, data) => api.post(`/api/marketplace/deals/${id}/decline`, data),
  pay: (id, data) => api.post(`/api/marketplace/deals/${id}/pay`, data),
  deliver: (id, data) => api.post(`/api/marketplace/deals/${id}/deliver`, data),
  complete: (id) => api.post(`/api/marketplace/deals/${id}/complete`),
  dispute: (id, data) => api.post(`/api/marketplace/deals/${id}/dispute`, data),
  cancel: (id) => api.post(`/api/marketplace/deals/${id}/cancel`),
  sendMessage: (id, body) => api.post(`/api/marketplace/deals/${id}/messages`, { body }),
  updatePricing: (lid, data) => api.patch(`/api/marketplace/listing/${lid}/pricing`, data),
};

// Read-only Analytics insights (summaries computed server-side over the whole
// group, not the loaded page). Same official/custom dispatch as `settings`.
const _insightsBase = (botId, groupId) =>
  botId === 'official' || !botId
    ? `/api/telegram-groups/${groupId}/insights`
    : `/api/bots/${botId}/groups/${groupId}/insights`;

export const insights = {
  get: (botId, groupId, kind, params) =>
    api.get(`${_insightsBase(botId, groupId)}/${kind}`, { params }),
  member: (botId, groupId, userId) =>
    api.get(`${_insightsBase(botId, groupId)}/member/${encodeURIComponent(userId)}`),
};

export const crm = {
  overview: (gid, botId) =>
    botId && botId !== 'official'
      ? api.get(`/api/bots/${botId}/groups/${gid}/crm/overview`)
      : api.get(`/api/crm/${gid}/overview`),
  members: (gid, params, botId) =>
    botId && botId !== 'official'
      ? api.get(`/api/bots/${botId}/groups/${gid}/crm/members`, { params })
      : api.get(`/api/crm/${gid}/members`, { params }),
  getMember: (gid, uid, botId) =>
    botId && botId !== 'official'
      ? api.get(`/api/bots/${botId}/groups/${gid}/crm/members/${uid}`)
      : api.get(`/api/crm/${gid}/members/${uid}`),
  updateMember: (gid, uid, data, botId) =>
    botId && botId !== 'official'
      ? api.patch(`/api/bots/${botId}/groups/${gid}/crm/members/${uid}`, data)
      : api.patch(`/api/crm/${gid}/members/${uid}`, data),
  computeScores: (gid, botId) =>
    botId && botId !== 'official'
      ? api.post(`/api/bots/${botId}/groups/${gid}/crm/compute-scores`)
      : api.post(`/api/crm/${gid}/compute-scores`),
};

export const directory = {
  list: (params) => api.get('/api/directory', { params }),
  mine: () => api.get('/api/directory/mine'),
  create: (data) => api.post('/api/directory', data),
  update: (id, data) => api.put(`/api/directory/${id}`, data),
  delete: (id) => api.delete(`/api/directory/${id}`),
  recordView: (id) => api.post(`/api/directory/${id}/view`),
  recordContact: (id) => api.post(`/api/directory/${id}/contact`),
};

export const channels = {
  list: () => api.get('/api/channels'),
  add: (data) => api.post('/api/channels', data),
  get: (id, params) => api.get(`/api/channels/${id}`, { params }),
  delete: (id) => api.delete(`/api/channels/${id}`),
  posts: (id, params) => api.get(`/api/channels/${id}/posts`, { params }),
  refresh: (id) => api.post(`/api/channels/${id}/refresh`),
  computeTcs: (id) => api.post(`/api/channels/${id}/tcs`),
};

// ── Hub API (consolidated from hubApi.js — uses same auth as all other calls) ─
export const hub = {
  // Preview only: one example Echo reply from typed sample input (Enterprise; a real provider call).
  echoReplySample: (botId, data, config) => api.post(`/api/hub/bots/${botId}/ai-reply-sample`, data, config),
  getStatus:            ()           => api.get('/api/hub/status'),
  listBots:             ()           => api.get('/api/hub/bots'),
  getOfficialBot:       ()           => api.get('/api/hub/bots/official'),
  getOfficialSettings:  ()           => api.get('/api/hub/bots/official/settings'),
  updateOfficialSettings: (data)     => api.patch('/api/hub/bots/official/settings', data),
  listOfficialGroups:   ()           => api.get('/api/hub/bots/official/groups'),
  listBotGroups:        (botId)      => api.get(`/api/hub/bots/${botId}/groups`),
  updateGroupSettings:  (id, data)   => api.patch(`/api/hub/bots/official/groups/${id}`, data),
  deleteGroupData:      (id)         => api.delete(`/api/hub/bots/official/groups/${id}/data`),
  getOfficialStats:     ()           => api.get('/api/hub/bots/official/stats'),
  getLimits:            ()           => api.get('/api/hub/limits'),
  disconnectGroup:      (id, deleteData = false) => api.delete(`/api/hub/bots/official/groups/${id}/disconnect${deleteData ? '?delete_data=true' : ''}`),
  pauseGroup:           (id)         => api.post(`/api/hub/bots/official/groups/${id}/pause`),
  resumeGroup:          (id)         => api.post(`/api/hub/bots/official/groups/${id}/resume`),
  exportData:           ()           => api.get('/api/hub/export'),
  deleteAll:            ()           => api.delete('/api/hub/delete-all', { headers: { 'X-Hub-Confirm': 'DELETE' } }),
  updateRetention:      (ttl)        => api.patch('/api/hub/bots/official/settings/retention', { buffer_ttl_hours: ttl }),
  getOverview:          (groupId, botId)    => api.get('/api/hub/overview', { params: { ...(groupId ? { group_id: groupId } : {}), ...(botId ? { bot_id: botId } : {}) } }),
  getExtractionHealth:  ()           => api.get('/api/hub/bots/official/health'),
  listInbox:            (params)     => api.get('/api/hub/inbox', { params }),
  confirmInboxItem:     (id)         => api.patch(`/api/hub/inbox/${id}/confirm`),
  dismissInboxItem:     (id)         => api.patch(`/api/hub/inbox/${id}/dismiss`),
  listTasks:            (params)     => api.get('/api/hub/tasks', { params }),
  createTask:           (data)       => api.post('/api/hub/tasks', data),
  updateTask:           (id, data)   => api.patch(`/api/hub/tasks/${id}`, data),
  deleteTask:           (id)         => api.delete(`/api/hub/tasks/${id}`),
  listReminders:        (params)     => api.get('/api/hub/reminders', { params }),
  createReminder:       (data)       => api.post('/api/hub/reminders', data),
  updateReminder:       (id, data)   => api.patch(`/api/hub/reminders/${id}`, data),
  deleteReminder:       (id)         => api.delete(`/api/hub/reminders/${id}`),
  listNotes:            (params)     => api.get('/api/hub/notes', { params }),
  createNote:           (data)       => api.post('/api/hub/notes', data),
  updateNote:           (id, data)   => api.patch(`/api/hub/notes/${id}`, data),
  deleteNote:           (id)         => api.delete(`/api/hub/notes/${id}`),
  listDecisions:        (params)     => api.get('/api/hub/decisions', { params }),
  dismissDecision:      (id)         => api.patch(`/api/hub/decisions/${id}/dismiss`),
  listMeetings:         (params)     => api.get('/api/hub/meetings', { params }),
  createMeeting:        (data)       => api.post('/api/hub/meetings', data),
  updateMeeting:        (id, data)   => api.patch(`/api/hub/meetings/${id}`, data),
  dismissMeeting:       (id)         => api.patch(`/api/hub/meetings/${id}/dismiss`),
  getAutomations:       (botId)      => api.get(`/api/hub/bots/${botId || 'official'}/automations`),
  updateAutomations:    (data, botId) => api.patch(`/api/hub/bots/${botId || 'official'}/automations`, data),
  listTemplates:        (botId)      => api.get('/api/hub/templates', { params: botId ? { bot_id: botId } : {} }),
  createTemplate:       (data)       => api.post('/api/hub/templates', data),
  updateTemplate:       (id, data)   => api.patch(`/api/hub/templates/${id}`, data),
  deleteTemplate:       (id)         => api.delete(`/api/hub/templates/${id}`),
  createBot:            (data)       => api.post('/api/hub/bots', data),
  updateBot:            (id, data)   => api.patch(`/api/hub/bots/${id}`, data),
  deleteBot:            (id)         => api.delete(`/api/hub/bots/${id}`),
  getBotSettings:       (botId)      => api.get(`/api/hub/bots/${botId}/settings`),
  updateBotSettings:    (botId, data) => api.patch(`/api/hub/bots/${botId}/settings`, data),
  updateBotGroup:       (botId, groupId, data) => api.patch(`/api/hub/bots/${botId}/groups/${groupId}`, data),
  disconnectBotGroup:   (botId, groupId, deleteData = false) =>
    api.delete(`/api/hub/bots/${botId}/groups/${groupId}/disconnect${deleteData ? '?delete_data=true' : ''}`),
  syncBotGroups:        ()            => api.post('/api/hub/bots/sync-groups'),
  listKnowledge:        (botId)      => api.get('/api/hub/knowledge', { params: botId ? { bot_id: botId } : {} }),
  createKnowledge:      (data)       => api.post('/api/hub/knowledge', data),
  updateKnowledge:      (id, data)   => api.patch(`/api/hub/knowledge/${id}`, data),
  deleteKnowledge:      (id)         => api.delete(`/api/hub/knowledge/${id}`),
  useKnowledge:         (id)         => api.post(`/api/hub/knowledge/${id}/use`),
  getMemoryGlobal:      ()           => api.get('/api/hub/memory/global'),
  updateMemoryGlobal:   (data)       => api.patch('/api/hub/memory/global', data),
  listMemoryPeople:     ()           => api.get('/api/hub/memory/people'),
  createMemoryPerson:   (data)       => api.post('/api/hub/memory/people', data),
  updateMemoryPerson:   (id, data)   => api.patch(`/api/hub/memory/people/${id}`, data),
  deleteMemoryPerson:   (id)         => api.delete(`/api/hub/memory/people/${id}`),
  listMemoryProjects:   ()           => api.get('/api/hub/memory/projects'),
  createMemoryProject:  (data)       => api.post('/api/hub/memory/projects', data),
  updateMemoryProject:  (id, data)   => api.patch(`/api/hub/memory/projects/${id}`, data),
  deleteMemoryProject:  (id)         => api.delete(`/api/hub/memory/projects/${id}`),
  listMemorySuggestions: (status)    => api.get('/api/hub/memory/suggestions', { params: { status: status || 'pending' } }),
  resolveMemorySuggestion: (id, status) => api.patch(`/api/hub/memory/suggestions/${id}`, { status }),
  semanticSearch: (query)            => api.post('/api/hub/search/semantic', { query }),
  // Follow-ups (Sprint 8)
  listFollowUps:        (status, groupId) => api.get('/api/hub/follow-ups', { params: { status, group_id: groupId } }),
  resolveFollowUp:      (id)         => api.patch(`/api/hub/follow-ups/${id}/resolve`),
  dismissFollowUp:      (id)         => api.patch(`/api/hub/follow-ups/${id}/dismiss`),
  // Cross-group AI summary (Sprint 8)
  crossGroupSummary:    (range, startDate, endDate) => api.post('/api/hub/cross-group-summary', { range, start_date: startDate, end_date: endDate }),
};

export const googleCalendar = {
  clientId:        ()    => api.get('/api/calendar/client-id'),
  getAuthUrl:      ()    => api.get('/api/calendar/auth-url'),
  status:          ()    => api.get('/api/calendar/status'),
  listEvents:      ()    => api.get('/api/calendar/events'),
  syncReminder:    (id)  => api.post(`/api/calendar/sync-reminder/${id}`),
  syncMeetingLink: (id)  => api.post(`/api/calendar/sync-meeting-link/${id}`),
  syncHubMeeting:  (id)  => api.post(`/api/calendar/sync-hub-meeting/${id}`),
  updateSettings:  (data) => api.patch('/api/calendar/settings', data),
  disconnect:      ()    => api.delete('/api/calendar/disconnect'),
};

export const team = {
  get:          ()              => api.get('/api/team'),
  create:       (data)         => api.post('/api/team', data),
  invite:       (data)         => api.post('/api/team/invite', data),
  getInvite:    (token)        => api.get(`/api/team/invite/${token}`),
  acceptInvite: (token)        => api.post(`/api/team/invite/${token}/accept`),
  removeMember: (userId)       => api.delete(`/api/team/members/${userId}`),
  cancelInvite: (inviteId)     => api.delete(`/api/team/invites/${inviteId}`),
};

export const groupTeam = {
  get:          (gid)             => api.get(`/api/telegram-groups/${gid}/team`),
  createInvite: (gid, role)       => api.post(`/api/telegram-groups/${gid}/team/invites`, { role }),
  admins:       (gid)             => api.get(`/api/telegram-groups/${gid}/team/admins`),
  inviteAdmin:  (gid, telegram_user_id, role) => api.post(`/api/telegram-groups/${gid}/team/invites/direct`, { telegram_user_id, role }),
  resendInvite: (gid, inviteId)   => api.post(`/api/telegram-groups/${gid}/team/invites/${inviteId}/resend`),
  cancelInvite: (gid, inviteId)   => api.delete(`/api/telegram-groups/${gid}/team/invites/${inviteId}`),
  setRole:      (gid, uid, role)  => api.put(`/api/telegram-groups/${gid}/team/members/${uid}`, { role }),
  removeMember: (gid, uid)        => api.delete(`/api/telegram-groups/${gid}/team/members/${uid}`),
  leave:        (gid)             => api.delete(`/api/telegram-groups/${gid}/team/leave`),
  preview:      (code)            => api.get(`/api/group-team/invite/${code}`),
  // whole-bot sharing (every group one bot manages)
  bots:             ()                 => api.get('/api/group-team/bots'),
  botGet:           (key)              => api.get(`/api/group-team/bots/${encodeURIComponent(key)}/team`),
  botCreateInvite:  (key, role)        => api.post(`/api/group-team/bots/${encodeURIComponent(key)}/team/invites`, { role }),
  botCancelInvite:  (key, inviteId)    => api.delete(`/api/group-team/bots/${encodeURIComponent(key)}/team/invites/${inviteId}`),
  botSetRole:       (key, uid, role)   => api.put(`/api/group-team/bots/${encodeURIComponent(key)}/team/members/${uid}`, { role }),
  botRemoveMember:  (key, uid)         => api.delete(`/api/group-team/bots/${encodeURIComponent(key)}/team/members/${uid}`),
  botLeave:         (row)              => api.delete(`/api/group-team/bots/${encodeURIComponent(row.bot_key)}/team/leave`, { params: { share_id: row.id } }),
  mine:             ()                 => api.get('/api/group-team/mine'),
  redeem:       (code)            => api.post('/api/group-team/redeem', { code }),
};

export default api;
