import React from 'react';
import ReactDOM from 'react-dom/client';
// Self-hosted IBM Plex (latin subset only): same-origin, discovered with the main CSS,
// so the headline never re-renders late when a remote font finally arrives.
import '@fontsource/ibm-plex-sans/latin-400.css';
import '@fontsource/ibm-plex-sans/latin-500.css';
import '@fontsource/ibm-plex-sans/latin-600.css';
import '@fontsource/ibm-plex-mono/latin-400.css';
import '@fontsource/ibm-plex-mono/latin-500.css';
import './index.css';
import App from './App';

import { isTelegramMiniApp } from './utils/telegram';
import { isDiscordActivity } from './utils/discordActivity';
import { markIosHomeScreenApp } from './utils/iosApp';

markIosHomeScreenApp();

// The homepage is pre-rendered at build time (scripts/prerender.mjs). For a signed-out visitor outside
// the Telegram Mini App the browser's first render matches that HTML exactly, so React hydrates it
// (attaches to the existing DOM) instead of throwing it away and building it again — the largest
// main-thread cost left on phones. Everyone else, every other route, and PRERENDER=0 builds (empty
// #root) keep the plain client render. A mismatch is not fatal: React re-renders on the client.
const container = document.getElementById('root');
const app = (
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
let signedIn = false;
try { signedIn = !!localStorage.getItem('token'); } catch { /* storage blocked */ }
// ?debug=1 mounts a debug panel the pre-render never had, so it takes the client-render path too.
const canHydrate = container.hasChildNodes() && window.location.pathname === '/' && !signedIn
  && !isTelegramMiniApp() && !isDiscordActivity() && !/[?&]debug=1(&|$)/.test(window.location.search);
if (canHydrate) {
  ReactDOM.hydrateRoot(container, app, {
    // A mismatch silently costs every visitor the speed-up, so make it visible: console + Sentry (when set up).
    onRecoverableError: (err) => {
      console.error('[hydrate] fell back to a client render:', err);
      if (process.env.REACT_APP_SENTRY_DSN) {
        import('@sentry/react').then((S) => S.captureException(err, { tags: { phase: 'hydrate' } })).catch(() => {});
      }
    },
  });
} else {
  ReactDOM.createRoot(container).render(app);
}
