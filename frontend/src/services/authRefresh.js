// The one place that renews the Telegizer access token (it lives for a day).
//
// The browser keeps two copies: the cookie, sent to the Telegizer API, and
// localStorage.token, sent to the Guildizer (Discord) API to say who is signed in. The
// refresh call renews the cookie by itself; the copy must be saved too, or the Discord pages
// keep sending yesterday's token and ask to "Connect Discord" again until the next login.
import axios from 'axios';

const BASE_URL = process.env.REACT_APP_API_URL || '';
const FAIL_PAUSE_MS = 60000;

let inFlight = null;
let failedAt = 0;

const readToken = () => { try { return localStorage.getItem('token') || ''; } catch { return ''; } };

// Renew now. Calls made at the same time share one request. Rejects when the session is over.
export function refreshSession() {
  if (!inFlight) {
    const before = readToken();
    inFlight = axios.post(`${BASE_URL}/api/auth/refresh`, {}, { withCredentials: true, timeout: 15000 })
      .then(({ data }) => {
        // Signed out (or in as someone else) while this was on its way: leave that alone.
        if (data?.token && before && readToken() === before) {
          try { localStorage.setItem('token', data.token); } catch { /* storage full/blocked */ }
        }
        return data?.token || '';
      })
      .finally(() => { inFlight = null; });
  }
  return inFlight;
}

// Seconds until the token expires; null when that can't be read.
export function secondsLeft(token) {
  try {
    const part = token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
    const { exp } = JSON.parse(atob(part));
    return typeof exp === 'number' ? exp - Date.now() / 1000 : null;
  } catch {
    return null;
  }
}

// The stored token, renewed first when it has run out (or `force`). Never throws: when it
// can't be renewed the old one is returned and the API answers as it sees fit.
export async function freshToken({ force = false } = {}) {
  const token = readToken();
  if (!token) return '';
  const left = secondsLeft(token);
  if (!force && (left === null || left > 30)) return token;
  if (Date.now() - failedAt < FAIL_PAUSE_MS) return token;
  try {
    await refreshSession();
  } catch {
    failedAt = Date.now();
  }
  return readToken();
}
