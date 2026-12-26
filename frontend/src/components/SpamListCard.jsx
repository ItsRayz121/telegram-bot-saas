import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogContentText, DialogTitle, Divider,
  FormControlLabel, Stack, Switch, TextField, Typography,
} from '@mui/material';
import { Flag, ShieldOutlined } from '@mui/icons-material';
import { toast } from 'react-toastify';
import EmptyState from './EmptyState';
import HelpTip from './HelpTip';

const errText = (e, fallback) => e?.response?.data?.message || e?.response?.data?.error || fallback;
const day = (iso) => {
  if (!iso) return '';
  const d = new Date(/Z$|[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleDateString([], { day: 'numeric', month: 'short' });
};
const MARK = { automod: 'AutoMod here banned them', admin: 'You banned them for spam', report: 'You reported them', vouch: 'You marked them as not a spammer' };

/**
 * Platform-wide spam list for one Telegram group or Discord server. On Telegram the two
 * switches are part of the page's settings (saved with its Save button); reports, bans
 * and "not a spammer" are saved at once.
 *   api        { list(), report(body), ban(id), vouch(id, body) }
 *   value      settings.spam_list on the page; saved = whether taking part is saved on
 *   brand      'Telegizer' | 'Guildizer'; place 'group' | 'server'; idHelp under the ID field
 */
export default function SpamListCard({
  api, value, saved, onChange, brand = 'Telegizer', place = 'group', idHelp = 'Numeric Telegram ID. /whois shows it.', idMax = 15,
}) {
  const [data, setData] = useState(null);
  const [failed, setFailed] = useState(false);
  const [form, setForm] = useState(null);
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState(null); // { item, action: 'ban' | 'vouch' }

  const load = useCallback(() => api.list()
    .then(({ data: d }) => { setFailed(false); setData(d); })
    .catch(() => setFailed(true)), [api]);

  useEffect(() => { load(); }, [load, saved]);

  const takingPart = value?.enabled !== false;
  const owner = data?.is_owner !== false;
  const flagged = data?.flagged || [];

  const report = async () => {
    setBusy(true);
    try {
      await api.report({ user_id: form.user_id.trim(), note: form.note.trim() });
      toast.success(`Reported. A ${brand} reviewer will check it.`);
      setForm(null);
      await load();
    } catch (e) {
      toast.error(errText(e, "Couldn't send the report"));
    } finally {
      setBusy(false);
    }
  };

  const act = async () => {
    const { item, action } = confirm;
    setBusy(true);
    try {
      if (action === 'ban') await api.ban(item.id);
      else await api.vouch(item.id);
      toast.success(action === 'ban' ? `Banned in this ${place}` : `Noted. This ${place} won\u2019t remove them automatically.`);
      setConfirm(null);
      await load();
    } catch (e) {
      toast.error(errText(e, 'That didn\u2019t work'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Box>
      <FormControlLabel
        control={<Switch checked={takingPart} disabled={!owner} onChange={(e) => onChange('spam_list.enabled', e.target.checked)} />}
        label="Take part in the list"
      />
      <Box sx={{ display: 'flex', alignItems: 'center' }}>
        <FormControlLabel sx={{ mr: 0 }}
          control={<Switch checked={takingPart && value?.auto_ban === true} disabled={!owner || !takingPart}
            onChange={(e) => onChange('spam_list.auto_ban', e.target.checked)} />}
          label="Remove confirmed spammers"
        />
        <HelpTip title="Remove confirmed spammers automatically">
          Only people a {brand} reviewer has confirmed are removed, and only when this is on. Suspected spammers are
          listed below and never removed on their own.
          {!owner && ` Only the ${place} owner can change these switches. You can still report someone and act on the list.`}
        </HelpTip>
      </Box>
      {data?.kill_switch && (
        <Alert severity="warning" sx={{ mt: 1.5 }}>The spam list is paused for maintenance. Nothing is checked or removed for now.</Alert>
      )}
      {failed && (
        <Alert severity="error" sx={{ mt: 1.5 }} action={<Button color="inherit" size="small" onClick={load}>Retry</Button>}>
          The spam list didn’t load.
        </Alert>
      )}

      {data && data.taking_part && (
        <>
          <Divider sx={{ my: 2 }} />
          <Stack direction="row" alignItems="center" sx={{ mb: 1 }}>
            <Typography variant="subtitle2" fontWeight={600} noWrap>
              Flagged members{flagged.length ? ` (${flagged.length})` : ''}
            </Typography>
            <HelpTip title="Flagged members">
              {`Someone is flagged after ${data.min_owners} separate ${place} owners ban them for spam within ${data.window_days} days.`}
            </HelpTip>
            <Box sx={{ flex: 1 }} />
            {!form && (
              <Button size="small" variant="outlined" startIcon={<Flag />} sx={{ flexShrink: 0, whiteSpace: 'nowrap' }} onClick={() => setForm({ user_id: '', note: '' })}>
                Report a spammer
              </Button>
            )}
          </Stack>

          {form && (
            <Box component="form" onSubmit={(e) => { e.preventDefault(); report(); }} sx={{ mb: 2 }}>
              <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5}>
                <TextField autoFocus size="small" label="User ID" value={form.user_id} helperText={idHelp}
                  inputProps={{ inputMode: 'numeric', maxLength: idMax }} sx={{ minWidth: { sm: 180 } }}
                  onChange={(e) => setForm({ ...form, user_id: e.target.value.replace(/\D/g, '') })} />
                <TextField size="small" fullWidth label="What did they do?" value={form.note} inputProps={{ maxLength: 300 }}
                  helperText={`Only ${brand} reviewers see this.`}
                  onChange={(e) => setForm({ ...form, note: e.target.value })} />
              </Stack>
              <Stack direction="row" spacing={1} sx={{ mt: 1 }}>
                <Button type="submit" variant="contained" disabled={busy || !form.user_id || form.note.trim().length < 5}>Send report</Button>
                <Button onClick={() => setForm(null)}>Cancel</Button>
              </Stack>
            </Box>
          )}

          {flagged.length === 0 ? (
            <EmptyState icon={<ShieldOutlined />} text="No flagged members." />
          ) : (
            <Box component="ul" sx={{ listStyle: 'none', p: 0, m: 0 }}>
              {flagged.map((f) => (
                <Box component="li" key={f.id} sx={{ display: 'flex', alignItems: { xs: 'flex-start', sm: 'center' }, flexDirection: { xs: 'column', sm: 'row' }, gap: 1, py: 1.25, borderBottom: '1px solid', borderColor: 'divider' }}>
                  <Box sx={{ flex: 1, minWidth: 0 }}>
                    <Stack direction="row" spacing={1} alignItems="center">
                      <Typography variant="body2" fontWeight={600} sx={{ overflowWrap: 'anywhere' }}>{f.name || `ID ${f.user_id}`}</Typography>
                      <Chip size="small" variant="outlined" color={f.status === 'confirmed' ? 'error' : 'warning'}
                        label={f.status === 'confirmed' ? 'Confirmed' : 'Suspected'} />
                    </Stack>
                    <Typography variant="caption" color="text.secondary" sx={{ display: 'block' }}>
                      {[f.status === 'confirmed' ? `Confirmed by a ${brand} reviewer`
                        : `Banned for spam by ${f.owner_count} ${place} owners`,
                      f.last_signal_at ? `last ${day(f.last_signal_at)}` : null,
                      f.your_mark ? MARK[f.your_mark] : null].filter(Boolean).join(' · ')}
                    </Typography>
                  </Box>
                  <Stack direction="row" spacing={1}>
                    {f.your_mark !== 'vouch' && (
                      <Button size="small" onClick={() => setConfirm({ item: f, action: 'vouch' })}>Not a spammer</Button>
                    )}
                    <Button size="small" color="error" variant="outlined" onClick={() => setConfirm({ item: f, action: 'ban' })}>Ban here</Button>
                  </Stack>
                </Box>
              ))}
            </Box>
          )}
        </>
      )}

      <Dialog open={!!confirm} onClose={() => setConfirm(null)}>
        <DialogTitle>
          {confirm?.action === 'ban' ? 'Ban' : 'Mark as not a spammer:'} {confirm?.item.name || confirm?.item.user_id}{confirm?.action === 'ban' ? ` from this ${place}?` : '?'}
        </DialogTitle>
        <DialogContent>
          <DialogContentText>
            {confirm?.action === 'ban'
              ? `They are banned in this ${place} only. You can unban them later from the member list.`
              : `This ${place} will never remove them automatically, and the ${brand} reviewer sees your answer.`}
          </DialogContentText>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setConfirm(null)}>Cancel</Button>
          <Button variant="contained" color={confirm?.action === 'ban' ? 'error' : 'primary'} disabled={busy} onClick={act}>
            {confirm?.action === 'ban' ? 'Ban here' : 'Not a spammer'}
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}
