import React, { useEffect, useState } from 'react';
import {
  Box, Button, Card, CardContent, IconButton, LinearProgress, List, ListItem, ListItemIcon,
  ListItemText, Tooltip, Typography,
} from '@mui/material';
import { CheckCircle, RadioButtonUnchecked, Close } from '@mui/icons-material';
import guildizerApi from '../../services/guildizerApi';
import useBotAccess from './useBotAccess';

// "First five minutes" after the bot joins. Each step links to the tab where it's done.
// The role step is read live (bot-access): a bot role below members' roles means
// Discord silently stops it from moderating them.
export const STEPS = [
  { key: 'log_channel', title: 'Pick a log channel', why: 'See every moderation action in one place.', tab: 'Moderation', sub: 'Behavior' },
  { key: 'moderation', title: 'Turn on moderation', why: 'Start AutoMod or raid protection.', tab: 'Moderation', sub: 'AutoMod' },
  { key: 'welcome', title: 'Set the welcome message', why: 'Greet new members in a channel you choose.', tab: 'Members', sub: 'Welcome' },
  { key: 'role', title: "Check the bot's role is high enough", why: 'Discord stops a bot from moderating anyone whose role sits above its own.', tab: 'Members', sub: 'Roles' },
];

export function roleStep(access) {
  if (!access) return null;                    // unknown (Discord unreachable): don't claim either way
  return !!access.admin || (access.roles_above?.count || 0) === 0;
}

export default function SetupChecklist({ guildId, onOpen }) {
  const [steps, setSteps] = useState(null);
  const { access } = useBotAccess(guildId);

  useEffect(() => {
    let alive = true;
    setSteps(null);
    guildizerApi.get(`/api/guilds/${guildId}/setup-checklist`)
      .then(({ data }) => { if (alive) setSteps(data); })
      .catch(() => { /* optional card: stay hidden */ });
    return () => { alive = false; };
  }, [guildId]);

  if (!steps || steps.dismissed) return null;
  const done = { ...steps, role: roleStep(access) };
  const count = STEPS.filter((s) => done[s.key] === true).length;
  if (count === STEPS.length) return null;

  const dismiss = async () => {
    setSteps((s) => ({ ...s, dismissed: true }));
    try { await guildizerApi.post(`/api/guilds/${guildId}/setup-checklist/dismiss`, { dismissed: true }); } catch { /* hidden for now anyway */ }
  };

  return (
    <Card variant="outlined" sx={{ mt: 2 }} aria-label="Setup checklist">
      <CardContent sx={{ pb: '12px !important' }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
          <Typography variant="subtitle1" fontWeight={600} sx={{ flex: 1 }}>
            First five minutes · {count} of {STEPS.length} done
          </Typography>
          {!steps.read_only && (
            <Tooltip title="Hide this checklist">
              <IconButton size="small" aria-label="Hide checklist" onClick={dismiss}><Close fontSize="small" /></IconButton>
            </Tooltip>
          )}
        </Box>
        <LinearProgress variant="determinate" value={(count / STEPS.length) * 100} sx={{ my: 1, height: 4, borderRadius: 2 }} />
        <List dense disablePadding>
          {STEPS.map((s) => {
            const ok = done[s.key] === true;
            return (
              <ListItem key={s.key} disableGutters
                secondaryAction={!ok && (
                  <Button size="small" onClick={() => onOpen(s.tab, s.sub)}>Open</Button>
                )}>
                <ListItemIcon sx={{ minWidth: 32 }}>
                  {ok ? <CheckCircle color="success" fontSize="small" /> : <RadioButtonUnchecked color="disabled" fontSize="small" />}
                </ListItemIcon>
                <ListItemText
                  primary={s.title}
                  secondary={ok ? null : s.why}
                  primaryTypographyProps={{ sx: ok ? { color: 'text.secondary', textDecoration: 'line-through' } : {} }}
                  sx={{ pr: ok ? 0 : 7 }}
                />
              </ListItem>
            );
          })}
        </List>
      </CardContent>
    </Card>
  );
}
