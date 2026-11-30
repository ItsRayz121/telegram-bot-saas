import React, { useEffect, useRef, useState } from 'react';
import { Alert, Box, Button, CircularProgress, IconButton, InputAdornment, Link, TextField, Typography } from '@mui/material';
import { Visibility, VisibilityOff, Check, MailOutline, ArrowBack } from '@mui/icons-material';
import { PALETTE } from '../../theme';

// Password field with show/hide and a Caps Lock warning (the usual cause of "wrong password").
export function PasswordField({ helper, ...props }) {
  const [show, setShow] = useState(false);
  const [caps, setCaps] = useState(false);
  const onKey = (e) => { if (e.getModifierState) setCaps(e.getModifierState('CapsLock')); };
  return (
    <TextField
      fullWidth
      {...props}
      type={show ? 'text' : 'password'}
      onKeyDown={onKey}
      onKeyUp={onKey}
      onBlur={(e) => { setCaps(false); props.onBlur?.(e); }}
      helperText={caps ? 'Caps Lock is on' : helper}
      FormHelperTextProps={{ sx: caps ? { color: PALETTE.amber } : undefined }}
      InputProps={{
        endAdornment: (
          <InputAdornment position="end">
            <IconButton
              onClick={() => setShow((s) => !s)}
              onMouseDown={(e) => e.preventDefault()}
              edge="end"
              size="small"
              aria-label={show ? 'Hide password' : 'Show password'}
              aria-pressed={show}
            >
              {show ? <VisibilityOff fontSize="small" /> : <Visibility fontSize="small" />}
            </IconButton>
          </InputAdornment>
        ),
      }}
    />
  );
}

// A rule that ticks itself off as the visitor types ("8 or more characters").
export function Requirement({ met, children }) {
  return (
    <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.75, color: met ? PALETTE.green : 'text.secondary', transition: 'color 0.2s ease' }}>
      <Box component="span" sx={{
        width: 16, height: 16, borderRadius: '50%', display: 'grid', placeItems: 'center',
        border: `1px solid ${met ? PALETTE.green : PALETTE.border2}`, bgcolor: met ? `${PALETTE.green}22` : 'transparent',
        transition: 'background-color 0.2s ease, border-color 0.2s ease',
      }}>
        <Check sx={{
          fontSize: 12, transform: met ? 'scale(1)' : 'scale(0.4)', opacity: met ? 1 : 0,
          transition: 'transform 0.22s cubic-bezier(0.34,1.56,0.64,1), opacity 0.15s ease',
          '@media (prefers-reduced-motion: reduce)': { transition: 'none' },
        }} />
      </Box>
      {children}
    </Box>
  );
}

// Form-level error: announced to screen readers, focused so keyboard users land on it, and shaken once
// each failed attempt (`attempt` changes) so a repeated "wrong password" is still noticed.
export function FormError({ message, attempt = 0 }) {
  const ref = useRef(null);
  useEffect(() => {
    if (message) ref.current?.focus();
  }, [message, attempt]);
  if (!message) return null;
  return (
    <Alert
      key={attempt}
      ref={ref}
      tabIndex={-1}
      role="alert"
      severity="error"
      sx={{
        mb: 2.5, outline: 'none',
        '@keyframes authShake': { '0%,100%': { transform: 'none' }, '20%': { transform: 'translateX(-5px)' }, '40%': { transform: 'translateX(4px)' }, '60%': { transform: 'translateX(-3px)' }, '80%': { transform: 'translateX(2px)' } },
        animation: 'authShake 0.36s ease-out',
        '@media (prefers-reduced-motion: reduce)': { animation: 'none' },
      }}
    >
      {message}
    </Alert>
  );
}

// Primary button that keeps its width and says what is happening while busy.
export function SubmitButton({ loading, busyLabel, children, ...props }) {
  return (
    <Button type="submit" fullWidth variant="contained" size="large" disabled={loading} aria-busy={loading || undefined} sx={{ height: 48 }} {...props}>
      {loading ? (
        <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', gap: 1.25 }}>
          <CircularProgress size={18} color="inherit" thickness={5} />
          {busyLabel}
        </Box>
      ) : children}
    </Button>
  );
}

export function SwitchLine({ children }) {
  return (
    <Typography variant="body2" color="text.secondary" sx={{ textAlign: 'center', mt: 3 }}>{children}</Typography>
  );
}


// ── Pieces of the "choose how to continue" screen ─────────────────────────────

export function OrDivider() {
  return (
    <Box role="separator" sx={{ display: 'flex', alignItems: 'center', gap: 2, my: 2.5, color: 'text.secondary', fontSize: '0.8125rem' }}>
      <Box sx={{ flex: 1, height: '1px', bgcolor: PALETTE.border2 }} />
      or
      <Box sx={{ flex: 1, height: '1px', bgcolor: PALETTE.border2 }} />
    </Box>
  );
}

// Secondary method button, same height as Google's large button so the two read as a pair.
export function MethodButton({ children, onClick, icon = <MailOutline fontSize="small" /> }) {
  return (
    <Button
      fullWidth
      variant="outlined"
      color="inherit"
      onClick={onClick}
      startIcon={icon}
      sx={{
        height: 44, borderRadius: '4px', borderColor: PALETTE.border2, color: 'text.primary', fontWeight: 500,
        '&:hover': { borderColor: PALETTE.text3, bgcolor: 'rgba(236,236,238,0.04)' },
      }}
    >
      {children}
    </Button>
  );
}

// Consent line for one-click methods (Google can create an account on either page).
export function TermsNote({ aup = false }) {
  const l = { color: 'text.secondary', textDecorationColor: 'currentColor' };
  return (
    <Typography variant="caption" component="p" color="text.disabled" sx={{ mt: 2.5, lineHeight: 1.6 }}>
      By continuing, you agree to the{' '}
      <Link href="/terms" target="_blank" rel="noopener" sx={l}>Terms</Link>
      {aup ? ', ' : ' and '}
      <Link href="/privacy" target="_blank" rel="noopener" sx={l}>Privacy policy</Link>
      {aup && <>{' '}and{' '}<Link href="/acceptable-use" target="_blank" rel="noopener" sx={l}>Acceptable use policy</Link></>}.
    </Typography>
  );
}

export function BackToOptions({ onClick, children = 'All sign-in options' }) {
  return (
    <Link
      component="button"
      type="button"
      onClick={onClick}
      underline="hover"
      sx={{ alignSelf: 'flex-start', display: 'inline-flex', alignItems: 'center', gap: 0.75, mb: 2, color: 'text.secondary', font: 'inherit', fontSize: '0.875rem' }}
    >
      <ArrowBack sx={{ fontSize: 16 }} /> {children}
    </Link>
  );
}

// Re-keyed per step so each step fades in; nothing moves for reduced-motion users.
export function StepFade({ stepKey, children }) {
  return (
    <Box
      key={stepKey}
      sx={{
        '@keyframes authStep': { from: { opacity: 0, transform: 'translateX(8px)' }, to: { opacity: 1, transform: 'none' } },
        animation: 'authStep 0.22s cubic-bezier(0.22,1,0.36,1) both',
        '@media (prefers-reduced-motion: reduce)': { animation: 'none' },
      }}
    >
      {children}
    </Box>
  );
}
