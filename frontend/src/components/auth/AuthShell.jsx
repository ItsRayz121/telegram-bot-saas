import React from 'react';
import { Box, Link, Typography } from '@mui/material';
import { Link as RouterLink } from 'react-router-dom';
import TelegizerLogo from '../TelegizerLogo';
import AuthScene from './AuthScene';
import { PALETTE } from '../../theme';

// Shared frame for login, sign-up and 2FA: the form on the left, and on wide screens a panel on the
// right that plays one short scene of the product at work. Phones get the form alone.
export default function AuthShell({ title, subtitle, children, footer, above, scene = 'login' }) {
  return (
    <Box sx={{
      minHeight: '100dvh', bgcolor: PALETTE.bg0, display: 'grid',
      gridTemplateColumns: { xs: '1fr', md: 'minmax(420px, 1fr) minmax(0, 1.1fr)' },
    }}>
      <Box sx={{ display: 'flex', flexDirection: 'column', px: { xs: 2.5, sm: 6, lg: 10 }, py: { xs: 3, sm: 5 } }}>
        <Link component={RouterLink} to="/" aria-label="Telegizer home" underline="none" sx={{ alignSelf: 'flex-start', display: 'inline-flex', borderRadius: 1 }}>
          <TelegizerLogo size="md" />
        </Link>

        <Box
          component="main"
          sx={{
            flex: 1, display: 'flex', flexDirection: 'column', justifyContent: 'center',
            width: '100%', maxWidth: 400, mx: { xs: 'auto', md: 0 }, py: { xs: 5, sm: 6 },
            '@keyframes authIn': { from: { opacity: 0, transform: 'translateY(6px)' }, to: { opacity: 1, transform: 'none' } },
            animation: 'authIn 0.28s cubic-bezier(0.22,1,0.36,1) both',
            '@media (prefers-reduced-motion: reduce)': { animation: 'none' },
          }}
        >
          {above}
          <Typography component="h1" sx={{ fontSize: { xs: '1.625rem', sm: '1.875rem' }, fontWeight: 500, letterSpacing: '-0.02em', lineHeight: 1.2 }}>
            {title}
          </Typography>
          {subtitle && (
            <Typography color="text.secondary" sx={{ mt: 1, mb: 4, fontSize: '0.9375rem', lineHeight: 1.55 }}>{subtitle}</Typography>
          )}
          {children}
        </Box>

        {footer && <Box sx={{ maxWidth: 400, mx: { xs: 'auto', md: 0 }, width: '100%' }}>{footer}</Box>}
      </Box>

      <Box
        aria-hidden="true"
        sx={{
          display: { xs: 'none', md: 'flex' }, alignItems: 'center', justifyContent: 'center',
          bgcolor: PALETTE.bg1, borderLeft: `1px solid ${PALETTE.border1}`, p: 6, position: 'relative', overflow: 'hidden',
        }}
      >
        <AuthScene variant={scene} />
      </Box>
    </Box>
  );
}

// Small print shared by both pages.
export function LegalLinks() {
  return (
    <Typography variant="caption" color="text.disabled" sx={{ display: 'flex', gap: 2 }}>
      <Link component={RouterLink} to="/terms" color="inherit" underline="hover">Terms</Link>
      <Link component={RouterLink} to="/privacy" color="inherit" underline="hover">Privacy</Link>
      <Link component={RouterLink} to="/contact" color="inherit" underline="hover">Help</Link>
    </Typography>
  );
}
