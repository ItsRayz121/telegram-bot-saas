import React, { useEffect, useRef, useState } from 'react';
import { Box } from '@mui/material';

// The page's one reveal: a block rises 24 px and fades in, once, as it enters the screen.
// Both the build-time render and the first browser render start hidden, so hydration matches.
// Reduced motion: shown at once, nothing moves.

// Keeps the last two words of a sentence together, so no word sits alone on the last line.
export const tie = (t) => (typeof t === 'string' ? t.replace(/ (\S+)$/, '\u00a0$1') : t);

export function useInView({ once = true, rootMargin = '0px 0px -8% 0px', threshold = 0 } = {}) {
  const ref = useRef(null);
  const [inView, setInView] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof IntersectionObserver === 'undefined') { setInView(true); return undefined; }
    const io = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) { setInView(true); if (once) io.disconnect(); } else if (!once) setInView(false);
    }, { rootMargin, threshold });
    io.observe(el);
    return () => io.disconnect();
  }, [once, rootMargin, threshold]);
  return [ref, inView];
}

export default function Reveal({ children, delay = 0, component = 'div', sx, ...rest }) {
  const [ref, inView] = useInView();
  return (
    <Box
      ref={ref}
      component={component}
      data-reveal={inView ? 'in' : 'wait'}
      sx={{
        opacity: inView ? 1 : 0,
        transform: inView ? 'none' : 'translateY(24px)',
        transition: `opacity 0.7s cubic-bezier(.22,1,.36,1) ${delay}s, transform 0.7s cubic-bezier(.22,1,.36,1) ${delay}s`,
        '@media (prefers-reduced-motion: reduce)': { opacity: 1, transform: 'none', transition: 'none' },
        ...sx,
      }}
      {...rest}
    >
      {children}
    </Box>
  );
}
