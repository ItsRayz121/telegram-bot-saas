// Shrinks the critical CSS that Emotion extracts for the pre-rendered homepage, without changing what it
// means in any browser the app supports (browserslist: >0.2%, not dead):
//  - drops legacy vendor prefixes Emotion's stylis prefixer adds for flexbox, transform and transition
//    (unprefixed since Safari 9 / Chrome 29 / Firefox 28) and the -moz/-ms user-select copies;
//  - unwraps `@media (min-width:0px){…}` blocks MUI emits for `xs` values (always true).
// Kept on purpose: -webkit-user-select, -webkit-backdrop-filter, -webkit-sticky, -webkit-text-decoration
// and anything else Safari may still need. Only the pre-rendered <style> text is changed: the browser adopts
// those tags by id and never re-inserts them, and styles Emotion adds at runtime are untouched.

const DROP_PROP = new RegExp(
  '^-(?:'
  + '(?:webkit|ms)-box-(?:flex|align|pack|orient|direction|ordinal-group|lines|flex-group|flex-wrap)'
  + '|webkit-flex(?:-[a-z]+)?|ms-flex(?:-[a-z]+)?'
  + '|webkit-align-(?:items|self|content)|webkit-justify-content|webkit-order'
  + '|(?:webkit|moz|ms)-transform|(?:webkit|moz|ms)-transition'
  + '|(?:moz|ms)-user-select'
  + ')$',
);
const DROP_DISPLAY = /^display:(?:-webkit-box|-webkit-flex|-ms-flexbox|-webkit-inline-box|-webkit-inline-flex|-ms-inline-flexbox)$/;

function slimBody(body) {
  // Declarations are `prop:value` separated by `;`. Values never contain `;` in Emotion output for the
  // properties we drop, so splitting is safe; anything else is passed through untouched.
  return body.split(';').filter((d) => {
    const t = d.trim();
    if (!t) return false;
    const i = t.indexOf(':');
    if (i < 0) return true;
    return !DROP_PROP.test(t.slice(0, i)) && !DROP_DISPLAY.test(t.replace(/\s+/g, ''));
  }).join(';');
}

// Walk the stylesheet with a brace-depth parser so nested @media / @supports blocks are handled.
export function slimCss(css) {
  let out = '';
  let i = 0;
  while (i < css.length) {
    const open = css.indexOf('{', i);
    if (open < 0) { out += css.slice(i); break; }
    const prelude = css.slice(i, open);
    // Find the matching close brace.
    let depth = 1; let j = open + 1;
    while (j < css.length && depth) { if (css[j] === '{') depth += 1; else if (css[j] === '}') depth -= 1; j += 1; }
    const inner = css.slice(open + 1, j - 1);
    const p = prelude.trim();
    if (p.startsWith('@media') && /^@media\s*\(min-width:\s*0(?:px)?\)$/.test(p)) {
      out += slimCss(inner); // always-true query: keep the rules, drop the wrapper
    } else if (p.startsWith('@media') || p.startsWith('@supports') || p.startsWith('@layer')) {
      out += `${prelude}{${slimCss(inner)}}`;
    } else if (p.startsWith('@keyframes') || p.startsWith('@-webkit-keyframes') || p.startsWith('@font-face')) {
      out += `${prelude}{${inner.replace(/\{([^{}]*)\}/g, (m, b) => `{${slimBody(b)}}`)}}`;
    } else {
      out += `${prelude}{${slimBody(inner)}}`;
    }
    i = j;
  }
  return out;
}

// Applies slimCss to the text of every <style> tag in an HTML fragment.
export function slimStyleTags(html) {
  return html.replace(/(<style\b[^>]*>)([\s\S]*?)(<\/style>)/g, (m, a, css, b) => a + slimCss(css) + b);
}
