import React, { useEffect, useRef, useState } from 'react';
import { Box, Link, Typography } from '@mui/material';
import { parseDiscordMarkdown } from './preview/previewText';

// People paste Telegram HTML as well as Markdown; both end up as the same few marks.
const toMarkdown = (s) => String(s ?? '')
  .replace(/<\/?(b|strong)>/gi, '**').replace(/<\/?(i|em)>/gi, '*').replace(/<br\s*\/?>/gi, '\n');

function nodes(list) {
  return (list || []).map((n, i) => {
    const inner = n.children ? nodes(n.children) : n.v;
    if (n.t === 'bold') return <strong key={i}>{inner}</strong>;
    if (n.t === 'bolditalic') return <strong key={i}><em>{inner}</em></strong>;
    if (n.t === 'italic') return <em key={i}>{inner}</em>;
    if (n.t === 'underline') return <u key={i}>{inner}</u>;
    if (n.t === 'strike') return <s key={i}>{inner}</s>;
    if (n.t === 'code') return <code key={i}>{inner}</code>;
    if (n.t === 'link' && /^https?:\/\//i.test(n.href)) {
      return <Link key={i} href={n.href} target="_blank" rel="noopener noreferrer" onClick={(e) => e.stopPropagation()}>{inner}</Link>;
    }
    return <React.Fragment key={i}>{inner}</React.Fragment>;
  });
}

/** Bold, italics, links and lists from user text. Never raw HTML. */
export function SimpleMarkdown({ text }) {
  return parseDiscordMarkdown(toMarkdown(text)).map((b, i) => (
    <Box key={i} component="span" sx={{ display: 'block', minHeight: '0.5em', fontWeight: b.t === 'heading' ? 600 : undefined }}>
      {b.t === 'li' ? '• ' : ''}{b.children ? nodes(b.children) : b.v}
    </Box>
  ));
}

/** Long user text cut to a few lines; "Show more" opens the rest in place. */
export function ClampedText({ text, lines = 2, markdown = false, more = 'Show more', less = 'Show less', variant = 'body2', component = 'div', sx }) {
  const [open, setOpen] = useState(false);
  const s = String(text ?? '');
  const ref = useRef(null);
  const [cut, setCut] = useState(false);
  // Offer the button only when text is really hidden at this width.
  useEffect(() => {
    const check = () => { const el = ref.current; if (el && !open) setCut(el.scrollHeight > el.clientHeight + 1); };
    check();
    window.addEventListener('resize', check);
    return () => window.removeEventListener('resize', check);
  }, [s, open]);
  return (
    <Box sx={{ minWidth: 0 }}>
      <Typography ref={ref} component={component} variant={variant}
        sx={{ overflowWrap: 'anywhere', ...(open ? null : { display: '-webkit-box', WebkitLineClamp: lines, WebkitBoxOrient: 'vertical', overflow: 'hidden' }), ...sx }}>
        {markdown ? <SimpleMarkdown text={s} /> : s}
      </Typography>
      {(cut || open) && (
        <Link component="button" type="button" variant="caption" underline="hover" aria-expanded={open} onClick={() => setOpen((o) => !o)} sx={{ py: 0.25 }}>
          {open ? less : more}
        </Link>
      )}
    </Box>
  );
}
