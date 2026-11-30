// "Continue with Google" via Google Identity Services. Renders Google's own button (recognisable,
// brand-correct, handles the popup / FedCM itself) and hands the signed ID token to our callback;
// the API verifies it server-side (/api/auth/google). Whether to show it at all comes from the API
// (/api/auth/google/config), so the admin kill switch hides the button without a deploy.
import { auth } from '../services/api';

const GIS_SRC = 'https://accounts.google.com/gsi/client';

let scriptPromise = null;
let configPromise = null;
let initializedFor = null;
let currentHandler = null;

export function loadGoogleScript() {
  if (window.google?.accounts?.id) return Promise.resolve();
  if (!scriptPromise) {
    scriptPromise = new Promise((resolve, reject) => {
      // googleSheets.js loads the same script; reuse its tag if it is already on the page.
      const existing = document.querySelector(`script[src="${GIS_SRC}"]`);
      const s = existing || document.createElement('script');
      const done = () => (window.google?.accounts?.id ? resolve() : reject(new Error('Google sign-in did not load')));
      s.addEventListener('load', done);
      s.addEventListener('error', () => { scriptPromise = null; reject(new Error('Google sign-in is blocked by the browser or network')); });
      if (!existing) { s.src = GIS_SRC; s.async = true; document.head.appendChild(s); }
      else if (window.google?.accounts?.id) resolve();
      // A reused tag may have failed or finished long ago (its events will not fire again): give up
      // after 8 s so the page falls back to the email option instead of a permanent placeholder.
      if (existing) {
        setTimeout(() => { if (!window.google?.accounts?.id) { scriptPromise = null; reject(new Error('Google sign-in did not load')); } }, 8000);
      }
    });
  }
  return scriptPromise;
}

export function getGoogleConfig() {
  if (!configPromise) {
    configPromise = auth.googleConfig()
      .then((r) => r.data || { enabled: false })
      .catch(() => { configPromise = null; return { enabled: false }; });
  }
  return configPromise;
}

/**
 * Render the official button into `el`. Resolves true when shown, false when Google sign-in is off,
 * unconfigured or blocked (the caller then simply doesn't show the Google option).
 * text: 'continue_with' | 'signin_with' | 'signup_with'
 */
export async function renderGoogleButton(el, { text = 'continue_with', onCredential }) {
  const cfg = await getGoogleConfig();
  if (!cfg.enabled || !cfg.client_id || !el) return false;
  await loadGoogleScript();
  currentHandler = onCredential;
  if (initializedFor !== cfg.client_id) {
    window.google.accounts.id.initialize({
      client_id: cfg.client_id,
      callback: (resp) => { if (resp?.credential && currentHandler) currentHandler(resp.credential); },
      ux_mode: 'popup',
      auto_select: false,
      itp_support: true,
      cancel_on_tap_outside: true,
    });
    initializedFor = cfg.client_id;
  }
  const width = Math.min(400, Math.max(220, Math.round(el.getBoundingClientRect().width || 320)));
  el.replaceChildren(); // clear a previous render (e.g. after coming back from the email step)
  window.google.accounts.id.renderButton(el, {
    type: 'standard', theme: 'outline', size: 'large', shape: 'rectangular',
    text, logo_alignment: 'center', width,
  });
  return true;
}
