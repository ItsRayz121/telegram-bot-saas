import React, { useEffect, useState } from 'react';
import { Box, Typography } from '@mui/material';
import { editLog } from '../services/api';

/** Latest entries of the edited-message log (Telegram). */
export default function EditedMessages({ botId, groupId, fmt }) {
  const [entries, setEntries] = useState(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let live = true;
    editLog(botId, groupId)
      .then(({ data }) => { if (live) setEntries(data.entries || []); })
      .catch(() => { if (live) setFailed(true); });
    return () => { live = false; };
  }, [botId, groupId]);

  if (failed) return <Typography variant="body2" color="error" mt={1}>Couldn’t load the edited messages. Reload the page to try again.</Typography>;
  if (!entries) return null;
  if (!entries.length) return <Typography variant="body2" color="text.secondary" mt={1}>No edits recorded yet.</Typography>;
  return (
    <Box component="ul" sx={{ listStyle: 'none', p: 0, m: 0, mt: 1, maxHeight: 360, overflowY: 'auto' }}>
      {entries.map((e) => (
        <Box component="li" key={e.id} sx={{ py: 1, borderTop: '1px solid', borderColor: 'divider' }}>
          <Typography variant="body2" sx={{ overflowWrap: 'anywhere' }}>{e.detail}</Typography>
          <Typography variant="caption" color="text.secondary">{fmt(e.created_at)}</Typography>
        </Box>
      ))}
    </Box>
  );
}
