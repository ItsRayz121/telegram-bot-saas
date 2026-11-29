import React, { useState, useEffect } from 'react';
import { Box, Button, Typography, Stack, Link } from '@mui/material';
import { initPostHog, initGA } from '../index';

const STORAGE_KEY = 'telegizer_cookie_consent';

function bootIfPreviouslyAccepted() {
  if (localStorage.getItem(STORAGE_KEY) === 'accepted') {
    initPostHog();
    initGA();
  }
}
bootIfPreviouslyAccepted();

export default function CookieConsent() {
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    if (!localStorage.getItem(STORAGE_KEY)) {
      setVisible(true);
    }
  }, []);

  const accept = () => {
    localStorage.setItem(STORAGE_KEY, 'accepted');
    setVisible(false);
    initPostHog();
    initGA();
  };

  const decline = () => {
    localStorage.setItem(STORAGE_KEY, 'declined');
    setVisible(false);
    if (window.__posthog_initialized && window.posthog) {
      window.posthog.opt_out_capturing();
    }
  };

  if (!visible) return null;

  // One slim bar instead of a card: on phones the old card covered the hero CTA and
  // half the story. Region, not dialog — it is non-modal and never traps focus.
  return (
    <Box
      role="region"
      aria-label="Cookie consent"
      sx={{
        position: 'fixed',
        bottom: { xs: 0, sm: 16 },
        left: { xs: 0, sm: 16 },
        right: { xs: 0, sm: 'auto' },
        maxWidth: { sm: 520 },
        zIndex: 9999,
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
          <Link href="/privacy" color="primary.light" underline="hover">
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
  );
}
