// Build-time entry: renders the homepage to static HTML (scripts/prerender.mjs runs this in Node).
// It renders the whole <App> (not just the page) so the markup matches the browser's first render and
// src/index.jsx can hydrate it instead of rebuilding the DOM.
import React from 'react';
import { renderToString } from 'react-dom/server';
import createCache from '@emotion/cache';
import { CacheProvider } from '@emotion/react';
import createEmotionServer from '@emotion/server/create-instance';
import { StaticRouter } from 'react-router-dom';
import App from './App';

export function render(url = '/') {
  // Same key as Emotion's default client cache, so the browser adopts these style tags instead of duplicating them.
  const cache = createCache({ key: 'css' });
  const { extractCriticalToChunks, constructStyleTagsFromChunks } = createEmotionServer(cache);
  const html = renderToString(
    <CacheProvider value={cache}>
      <App Router={StaticRouter} routerProps={{ location: url }} />
    </CacheProvider>,
  );
  return { html, styles: constructStyleTagsFromChunks(extractCriticalToChunks(html)) };
}
