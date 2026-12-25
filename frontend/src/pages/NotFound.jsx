import React, { useEffect } from 'react';
import { Box, Typography, Button, Stack } from '@mui/material';
import { SmartToy } from '@mui/icons-material';
import { useNavigate } from 'react-router-dom';
import usePageMeta from '../hooks/usePageMeta';

export default function NotFound() {
  usePageMeta(
    'Page Not Found',
    "The page you were looking for doesn't exist."
  );
  // Vercel serves the app shell with a 200 for unknown URLs, so tell crawlers not to index them.
  useEffect(() => {
    const robots = document.querySelector('meta[name="robots"]');
    if (!robots) return undefined;
    const before = robots.getAttribute('content');
    robots.setAttribute('content', 'noindex');
    return () => robots.setAttribute('content', before);
  }, []);
  const navigate = useNavigate();
  const token = localStorage.getItem('token');

  return (
    <Box
      sx={{
        minHeight: '100vh',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        bgcolor: 'background.default',
        textAlign: 'center',
        p: 3,
      }}
    >
      <Box>
        <SmartToy sx={{ fontSize: 72, color: 'text.disabled', mb: 2 }} />
        <Typography variant="h2" fontWeight={600} color="text.secondary" mb={1}>
          404
        </Typography>
        <Typography variant="h5" fontWeight={600} mb={1}>
          Page not found
        </Typography>
        <Typography variant="body1" color="text.secondary" mb={4} maxWidth={360} mx="auto">
          The page you're looking for doesn't exist or has been moved.
        </Typography>
        <Stack direction="row" spacing={2} justifyContent="center">
          <Button variant="contained" onClick={() => navigate(token ? '/dashboard' : '/')}>
            {token ? 'Go to Dashboard' : 'Go home'}
          </Button>
          <Button variant="outlined" onClick={() => navigate(-1)}>
            Go back
          </Button>
        </Stack>
      </Box>
    </Box>
  );
}
