import React from 'react';
import { Box } from '@mui/material';
import { Telegram, Forum } from '@mui/icons-material';
import { useNavigate } from 'react-router-dom';
import { isDiscordActivity } from '../utils/discordActivity';

// In-app Telegram / Discord switch for the "Communities" and "Bots" tabs of the phone
// bottom bar. Each tab covers both platforms; the last platform picked is remembered so
// the bottom bar opens the same one next time.
const KEY = 'app_platform';

export const PLATFORM_PATHS = {
  communities: { telegram: '/groups', discord: '/guildizer' },
  bots: { telegram: '/custom-bots', discord: '/guildizer/bots' },
};

export function lastPlatform() {
  try { return localStorage.getItem(KEY) === 'discord' ? 'discord' : 'telegram'; } catch { return 'telegram'; }
}

export function rememberPlatform(p) {
  try { localStorage.setItem(KEY, p); } catch { /* private mode */ }
}

const OPTIONS = [
  { key: 'telegram', label: 'Telegram', icon: Telegram },
  { key: 'discord', label: 'Discord', icon: Forum },
];

// section: 'communities' | 'bots'; active: 'telegram' | 'discord'
export default function AppPlatformSwitch({ section, active, sx }) {
  const navigate = useNavigate();
  React.useEffect(() => { rememberPlatform(active); }, [active]);
  const go = (key) => {
    if (key === active) return;
    rememberPlatform(key);
    navigate(PLATFORM_PATHS[section][key]);
  };
  // Inside the Discord Activity only the Discord pages exist.
  if (isDiscordActivity()) return null;
  return (
    <Box
      role="tablist"
      aria-label="Platform"
      data-testid="platform-switch"
      sx={{ display: 'flex', gap: 0.5, p: 0.5, borderRadius: '10px', border: 1, borderColor: 'divider', mb: 2, ...sx }}
    >
      {OPTIONS.map(({ key, label, icon: Icon }) => {
        const selected = key === active;
        return (
          <Box
            key={key}
            component="button"
            type="button"
            role="tab"
            aria-selected={selected}
            onClick={() => go(key)}
            sx={{
              flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 0.75,
              minHeight: 36, border: 0, borderRadius: '7px', cursor: 'pointer', font: 'inherit',
              fontSize: '0.875rem', fontWeight: 500,
              color: selected ? 'text.primary' : 'text.secondary',
              bgcolor: selected ? 'action.selected' : 'transparent',
              transition: 'background-color 0.16s ease, color 0.16s ease',
              '&:hover': { color: 'text.primary' },
              '&:focus-visible': { outline: '2px solid', outlineColor: 'primary.main', outlineOffset: 1 },
            }}
          >
            <Icon sx={{ fontSize: 17 }} />{label}
          </Box>
        );
      })}
    </Box>
  );
}
