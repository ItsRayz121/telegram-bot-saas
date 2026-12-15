import React, { useState, useEffect } from 'react';
import { Box, Button, Typography, Stack, Link } from '@mui/material';
import { initPostHog, initGA } from '../services/tracking';

const STORAGE_KEY = 'telegizer_cookie_consent';

// Storage can throw (site data blocked in Safari, some webviews); treat that as "not decided".
function readConsent() {
  try { return localStorage.getItem(STORAGE_KEY); } catch { return null; }
}
function writeConsent(v) {
  try { localStorage.setItem(STORAGE_KEY, v); } catch { /* storage blocked */ }
}

function bootIfPreviouslyAccepted() {
  if (typeof window === 'undefined') return; // build-time pre-render
  if (readConsent() === 'accepted') {
    initPostHog();
    initGA();
  }
}
bootIfPreviouslyAccepted();

export default function CookieConsent() {
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    if (!readConsent()) {
      setVisible(true);
    }
  }, []);

  const accept = () => {
    writeConsent('accepted');
    setVisible(false);
    initPostHog();
    initGA();
  };

  const decline = () => {
    writeConsent('declined');
    setVisible(false);
    if (window.__posthog_initialized && window.posthog) {
      window.posthog.opt_out_capturing();
    }
  };

  if (!visible) return null;

  // One slim bar instead of a card: on phones the old card covered the hero CTA and
  // half the story. Region, not dialog — it is non-modal and never traps focus.
  // The bar is fixed; on phones it spans the foot of the screen, so the page gets the
  // same height of room after its footer, or the bar would hide the last lines.
  return (
    <>
    <Box aria-hidden="true" sx={{ display: { xs: 'block', sm: 'none' }, height: 'calc(76px + env(safe-area-inset-bottom))' }} />
    <Box
      role="region"
      aria-label="Cookie consent"
      sx={{
        position: 'fixed',
        bottom: { xs: 0, sm: 16 },
        left: { xs: 0, sm: 16 },
        right: { xs: 0, sm: 'auto' },
        maxWidth: { sm: 520 },
        zIndex: 1250, // under dialogs (1300): on a phone it covered their buttons
        bgcolor: 'background.paper',
        border: '1px solid',
        borderColor: 'divider',
        borderWidth: { xs: '1px 0 0 0', sm: '1px' },
        borderRadius: { xs: 0, sm: 2 },
        px: 2,
        py: 1.25,
        pb: { xs: 'calc(10px + env(safe-area-inset-bottom))', sm: 1.25 },
        boxShadow: '0 4px 16px rgba(0,0,0,0.3)',
      }}
    >
      <Stack direction="row" alignItems="center" spacing={1.5}>
        <Typography variant="caption" color="text.secondary" sx={{ flex: 1, lineHeight: 1.45 }}>
          Can we use analytics cookies (Google Analytics, PostHog) to improve the product?{' '}
          <Link href="/privacy" color="primary.light" underline="always" sx={{ textDecorationColor: 'rgba(255,255,255,0.3)', transition: 'color .2s, text-decoration-color .2s', '&:hover': { color: 'text.primary', textDecorationColor: 'currentColor' } }}>
            Privacy
          </Link>
        </Typography>
        <Stack direction="row" spacing={0.5} sx={{ flexShrink: 0 }}>
          <Button size="small" variant="text" color="inherit" onClick={decline} sx={{ color: 'text.secondary', minWidth: 0, minHeight: 36 }}>
            Decline
          </Button>
          <Button size="small" variant="contained" onClick={accept} sx={{ minHeight: 36 }}>
            Accept
          </Button>
        </Stack>
      </Stack>
    </Box>
    </>
  );
}
