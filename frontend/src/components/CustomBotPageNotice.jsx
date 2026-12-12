import React from 'react';
import { Link as RouterLink } from 'react-router-dom';
import { Alert, Button } from '@mui/material';

/** Page of a Telegram group, as listed by /api/telegram-groups. A group run by the owner's own bot
    has its own page, because that bot keeps its own settings and members. */
export function groupPagePath(g) {
  if (g.custom_page) return `/bot/${g.custom_page.bot_id}/group/${g.custom_page.group_id}`;
  if (g.source === 'legacy' && g.legacy_bot_id && g.id) return `/bot/${g.legacy_bot_id}/group/${g.id}`;
  return `/groups/${g.telegram_group_id}`;
}

/** Shown on the official bot's page of a group that a custom bot runs. */
export default function CustomBotPageNotice({ group, suffix = '' }) {
  if (!group?.custom_page) return null;
  const { bot_username: bot } = group.custom_page;
  return (
    <Alert severity="warning" sx={{ borderRadius: 0 }}
      action={<Button component={RouterLink} to={`${groupPagePath(group)}${suffix}`} color="inherit" size="small" sx={{ whiteSpace: 'nowrap' }}>Open its page</Button>}>
      {bot ? `@${bot}` : 'Your own bot'} runs this group and has its own page. Most changes made here don’t reach it.
    </Alert>
  );
}
