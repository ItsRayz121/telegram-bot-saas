import React, { useEffect, useState } from 'react';
import { Alert, Box, Button, Stack, CircularProgress, Typography } from '@mui/material';
import { LockOutlined } from '@mui/icons-material';
import HelpTip from '../../../components/HelpTip';
import guildizerApi from '../../../services/guildizerApi';

const ERR = {
  not_in_server: 'The bot can’t find that channel. It was deleted, or it is private and the bot needs View Channel on it.',
  not_a_text_channel: 'Pick a text channel.',
  discord_unavailable: "Couldn't reach Discord to check it.",
};

// Under a staff log / alert channel picker: warns when @everyone can see the channel
// (moderation records would be public) and can send one test message so a missing
// permission shows up now, not when a real event fires. Nothing is saved here.
export default function LogChannelCheck({ guildId, channelId, onRecheck }) {
  const [res, setRes] = useState(null);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);

  async function run(test) {
    setBusy(true); setErr(null);
    try {
      const { data } = await guildizerApi.post(`/api/guilds/${guildId}/log-channel/check`, { channel_id: channelId, test });
      setRes(data);
    } catch (e) {
      setRes(null);
      // read-only team viewers can't run checks (POST) - stay quiet rather than warn on every channel
      setErr(e?.response?.status === 403 ? null : (ERR[e?.response?.data?.error] || "Couldn't check the channel."));
    } finally { setBusy(false); }
  }
  useEffect(() => {
    setRes(null); setErr(null);
    if (channelId) run(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [channelId, guildId]);

  if (!channelId) return null;
  return (
    <Stack spacing={1} sx={{ mt: 1 }}>
      {err && <Alert severity="warning">{err}</Alert>}
      {res?.public && (
        <Alert severity="warning">
          <b>#{res.channel.name}</b> is visible to everyone in the server. Moderation logs can name members and
          reasons — make the channel staff-only in Discord (deny View Channel for @everyone).
        </Alert>
      )}
      {res?.bot?.missing?.length > 0 && (
        <Alert severity="error"
          action={<Button size="small" color="inherit" disabled={busy} onClick={() => { run(false); onRecheck?.(); }}>Check again</Button>}>
          Guildizer can’t post in <b>#{res.channel.name}</b> yet (missing {res.bot.missing.join(', ')}).
          <Box component="ol" sx={{ pl: 2.5, my: 0.5 }}>
            <li>In Discord, right-click <b>#{res.channel.name}</b> → <b>Edit Channel</b> → <b>Permissions</b>.</li>
            <li><b>Add members or roles</b> → pick <b>Guildizer</b>.</li>
            <li>Allow View Channel, Send Messages, Embed Links and Read Message History, then save.</li>
          </Box>
          Tip: do it once on the category and every private channel in it is covered.
        </Alert>
      )}
      {res?.test?.ok && <Alert severity="success">Test message sent to #{res.channel.name}.</Alert>}
      {res?.test && !res.test.ok && (
        <Alert severity="error">
          {res.test.error === 'missing_permission'
            ? `Guildizer can't post in #${res.channel.name}. Give it View Channel + Send Messages there.`
            : "Discord rejected the test message."}
        </Alert>
      )}
      <Stack direction="row" alignItems="center" spacing={1} sx={{ minWidth: 0 }}>
        {res && !res.public && !res.bot?.missing?.length && (
          <Stack direction="row" alignItems="center" spacing={0.5} sx={{ flex: 1, minWidth: 0, color: 'success.main' }}>
            <LockOutlined sx={{ fontSize: 16 }} />
            <Typography variant="body2" noWrap>Private{res.bot ? ' · bot can post' : ''}</Typography>
            <HelpTip kind="info" title="Channel check">
              {`#${res.channel.name} is hidden from @everyone${res.bot ? ' and Guildizer can post there' : ''}.`}
            </HelpTip>
          </Stack>
        )}
        <Button size="small" variant="outlined" disabled={busy} onClick={() => run(true)} sx={{ flexShrink: 0, ml: 'auto' }}
          startIcon={busy ? <CircularProgress size={14} /> : null}>Send test</Button>
      </Stack>
    </Stack>
  );
}
