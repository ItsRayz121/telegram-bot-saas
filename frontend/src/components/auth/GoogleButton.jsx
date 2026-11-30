import React, { useEffect, useRef, useState } from 'react';
import { Box, Skeleton } from '@mui/material';
import { renderGoogleButton } from '../../utils/googleIdentity';
import { isTelegramMiniApp } from '../../utils/telegram';

// Google's official "Continue with Google" button. Reserves its height while loading so nothing
// jumps, and reports through onAvailability(false) when Google sign-in is off, unconfigured, blocked,
// or we are inside the Telegram Mini App (where Google popups do not work) — the page then shows only
// the email option instead of a dead button.
export default function GoogleButton({ text = 'continue_with', onCredential, onAvailability, busy = false }) {
  const ref = useRef(null);
  const [state, setState] = useState('loading'); // loading | ready | off
  const handler = useRef(onCredential);
  handler.current = onCredential;
  const report = useRef(onAvailability);
  report.current = onAvailability;

  useEffect(() => {
    let alive = true;
    const off = () => { if (alive) { setState('off'); report.current?.(false); } };
    if (isTelegramMiniApp()) { off(); return undefined; }
    renderGoogleButton(ref.current, { text, onCredential: (c) => handler.current?.(c) })
      .then((ok) => { if (!alive) return; if (ok) { setState('ready'); report.current?.(true); } else off(); })
      .catch(off);
    return () => { alive = false; };
  }, [text]);

  if (state === 'off') return null;
  return (
    <Box sx={{ position: 'relative', minHeight: 44, display: 'flex', alignItems: 'center' }} aria-busy={state === 'loading' || busy || undefined}>
      {state === 'loading' && (
        <Skeleton variant="rounded" height={40} sx={{ position: 'absolute', inset: '2px 0', bgcolor: 'rgba(236,236,238,0.06)', borderRadius: '4px' }} />
      )}
      <Box
        ref={ref}
        sx={{
          width: '100%', display: 'flex', justifyContent: 'center', colorScheme: 'light',
          opacity: busy ? 0.5 : 1, pointerEvents: busy ? 'none' : 'auto', transition: 'opacity 0.2s ease',
        }}
      />
    </Box>
  );
}
