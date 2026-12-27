import React, { useEffect, useState } from 'react';
import {
  Alert, Box, Button, Checkbox, Chip, CircularProgress, FormControlLabel, ListItemText, MenuItem, Select, Stack, Paper, Switch, Table,
  TableBody, TableCell, TableContainer, TableHead, TableRow, TextField, Tooltip, Typography, useMediaQuery,
} from '@mui/material';
import { useTheme } from '@mui/material/styles';
import InfoOutlined from '@mui/icons-material/InfoOutlined';
import WarningAmberRounded from '@mui/icons-material/WarningAmberRounded';
import CheckRounded from '@mui/icons-material/CheckRounded';
import CloseRounded from '@mui/icons-material/CloseRounded';
import { fieldHelp } from './HelpTip';
import { formatDuration } from './DurationPicker';

// One shared command-management table for Telegizer (Telegram) and Guildizer (Discord):
//   Command | Who Can Access | Where | Delete Command | Delete Reply | Time (Seconds) | Status
// Every row is independent. The server owns the behaviour: this component only edits rows and
// hands them to onChange(command, patch); the page saves them with onSave().
//
// Props
//   rows        [{command, roles, scope, topic_ids, delete_command, delete_reply, seconds, enabled}]
//   topics      known Telegram forum topics [{thread_id, name}] (accessMode "topics")
//   limits      {min_seconds, max_seconds, can_delete_command, note}
//   accessMode  "topics": Who = Everyone / Admins / Members (multi-select), Where = Everywhere / Selected topics (Telegram)
//               "fixed":  read-only text from accessLabel(row) (Discord: channel limits live in Leveling)
//               "select": Who = Everyone / Admins only, one choice per row (Discord); accessLabel(row) adds a note
//   dangerous   commands that warn when opened to everyone (e.g. /ban)
//   showNote    false = the page shows limits.note itself (e.g. as a "?" beside the card title)
//   failures    jobs that failed in the last 24h (usually: bot is missing the delete right)
const HEAD_CELL = { fontWeight: 600, fontSize: '0.6875rem', color: 'text.secondary', lineHeight: 1.2, py: 1, px: 0.75, verticalAlign: 'bottom' };

export function validSeconds(value, limits) {
  const n = Number(value);
  return Number.isInteger(n) && n >= (limits?.min_seconds ?? 1) && n <= (limits?.max_seconds ?? 86400);
}

// Common cleanup delays. A saved value outside the list is added so it still shows.
const TIME_PRESETS = [3, 5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 300, 600, 900, 1800, 3600, 7200, 21600, 43200, 86400];

// A native <select>: on a phone it opens the system picker (a scroll wheel on iPhone),
// so nobody has to type seconds.
function TimeSelect({ value, limits, onCommit, disabled, command, fullWidth = false }) {
  const min = limits?.min_seconds ?? 1;
  const max = limits?.max_seconds ?? 86400;
  const opts = [...new Set([...TIME_PRESETS.filter((v) => v >= min && v <= max), Number(value)])]
    .filter((v) => Number.isFinite(v))
    .sort((a, b) => a - b);
  return (
    <TextField
      select size="small" value={Number(value)} disabled={disabled} fullWidth={fullWidth}
      SelectProps={{ native: true }}
      onChange={(e) => {
        const n = Number(e.target.value);
        onCommit(validSeconds(n, limits) ? n : null);
      }}
      inputProps={{ 'aria-label': `Delete ${command} after` }}
      sx={{ minWidth: 88, '& .MuiInputBase-root': { height: CONTROL_H }, '& select': { py: 0, pl: 1, fontSize: '0.8rem' } }}
    >
      {opts.map((v) => <option key={v} value={v}>{formatDuration(v, { short: true })}</option>)}
    </TextField>
  );
}

// Picking a time when nothing is set to delete means "delete the reply after this":
// the timer is never a dead control.
export function commitTime(row, n, canDeleteCommand) {
  if (n === null) return { _invalid: true };
  const patch = { seconds: n, _invalid: false };
  if (!row.delete_reply && !(canDeleteCommand && row.delete_command)) patch.delete_reply = true;
  return patch;
}

const ROLE_LABEL = { admins: 'Admins', members: 'Members' };
// One height for every control in a command row, so selects and toggles line up.
const CONTROL_H = 36;
const sxSelect = { fontSize: '0.8rem', height: CONTROL_H, '& .MuiSelect-select': { py: 0.5, pl: 1, pr: '24px !important' } };

// [] = everyone. Picking "Everyone" clears the roles; picking both Admins and Members is the same as Everyone.
export function nextRoles(picked) {
  const list = picked.filter((v) => v !== 'everyone');
  if (picked.length && picked[picked.length - 1] === 'everyone') return [];
  return list.length === 2 || list.length === 0 ? [] : list;
}

function RolesSelect({ row, onChange }) {
  const roles = row.roles || [];
  return (
    <Select
      multiple size="small" fullWidth sx={sxSelect} displayEmpty
      value={roles.length ? roles : ['everyone']}
      onChange={(e) => onChange({ roles: nextRoles(typeof e.target.value === 'string' ? e.target.value.split(',') : e.target.value) })}
      renderValue={() => (roles.length
        ? <Stack direction="row" gap={0.5} flexWrap="wrap">{roles.map((r) => <Chip key={r} size="small" label={ROLE_LABEL[r] || r} sx={{ height: 20, fontSize: '0.72rem' }} />)}</Stack>
        : 'Everyone')}
      inputProps={{ 'aria-label': `Who can use ${row.command}` }}
    >
      <MenuItem value="everyone"><Checkbox size="small" checked={!roles.length} /><ListItemText primary="Everyone" /></MenuItem>
      <MenuItem value="admins"><Checkbox size="small" checked={roles.includes('admins')} /><ListItemText primary="Admins" /></MenuItem>
      <MenuItem value="members"><Checkbox size="small" checked={roles.includes('members')} /><ListItemText primary="Members" /></MenuItem>
    </Select>
  );
}

// Discord: one choice per command. "Admins only" on a moderation command means members with that
// command's own permission (Ban Members for /ban); on any other command, Administrator or Manage Server.
function AccessSelect({ row, onChange, sx }) {
  return (
    <Select
      size="small" value={row.access || 'everyone'} fullWidth sx={{ ...sxSelect, ...sx }}
      onChange={(e) => onChange({ access: e.target.value })}
      inputProps={{ 'aria-label': `Who can run ${row.command}` }}
    >
      <MenuItem value="everyone">Everyone</MenuItem>
      <MenuItem value="admins">Admins only</MenuItem>
    </Select>
  );
}

function OpenWarning({ row, dangerous }) {
  if (!dangerous?.includes(row.command) || row.access !== 'everyone') return null;
  return (
    <Stack direction="row" spacing={0.5} alignItems="flex-start" sx={{ mt: 0.5, color: 'warning.main' }}>
      <WarningAmberRounded sx={{ fontSize: 15, mt: '1px', flexShrink: 0 }} />
      <Typography variant="caption" sx={{ lineHeight: 1.35 }}>
        Any member can run this. Discord still hides it until you allow it in Server Settings › Integrations ›
        Guildizer. Nobody can use it on someone with an equal or higher role.
      </Typography>
    </Stack>
  );
}

function TopicPicker({ row, topics, onChange }) {
  const ids = row.topic_ids || [];
  if (!topics.length) {
    return (
      <TextField
        size="small" fullWidth label="Topic ID or link" placeholder="e.g. 12345 or https://t.me/c/123/456"
        value={row._manual ?? (ids[0] || '')}
        onChange={(e) => {
          const raw = e.target.value;
          const m = raw.match(/(\d+)\s*$/);
          onChange({ _manual: raw, topic_ids: m ? [m[1]] : [] });
        }}
        InputProps={fieldHelp('Topic', 'No forum topics detected yet. Paste a topic link or enter its ID.')}
      />
    );
  }
  return (
    <Stack direction="row" flexWrap="wrap" gap={1}>
      {topics.map((t) => (
        <FormControlLabel
          key={t.thread_id}
          control={(
            <Switch
              size="small" checked={ids.includes(String(t.thread_id))}
              onChange={(e) => onChange({
                topic_ids: e.target.checked
                  ? [...new Set([...ids, String(t.thread_id)])]
                  : ids.filter((x) => x !== String(t.thread_id)),
              })}
            />
          )}
          label={t.name}
        />
      ))}
    </Stack>
  );
}

function DirtyDot() {
  return (
    <Tooltip title="Edited, not saved yet">
      <Box
        component="span" aria-label="unsaved change" data-testid="row-dirty"
        sx={{ display: 'inline-block', width: 7, height: 7, borderRadius: '50%', bgcolor: 'warning.main', ml: 0.75, flexShrink: 0 }}
      />
    </Tooltip>
  );
}

function WhereSelect({ row, onChange, sx }) {
  return (
    <Select
      size="small" value={row.scope} fullWidth sx={{ ...sxSelect, ...sx }}
      onChange={(e) => onChange({ scope: e.target.value })}
      inputProps={{ 'aria-label': `Where ${row.command} works` }}
    >
      <MenuItem value="all_group">Everywhere</MenuItem>
      <MenuItem value="specific_topics">Selected topics</MenuItem>
    </Select>
  );
}

// A pill-shaped on/off toggle. A real checkbox sits underneath, so it keeps keyboard,
// screen-reader and form behaviour; the pill is only how it looks.
function TogglePill({ checked, disabled, onChange, label, ariaLabel }) {
  return (
    <Box
      component="label"
      sx={{
        display: 'inline-flex', alignItems: 'center', justifyContent: 'center', gap: 0.5, height: CONTROL_H, px: 1, borderRadius: 1.5,
        border: 1, fontSize: '0.78rem', fontWeight: 500, userSelect: 'none', whiteSpace: 'nowrap', minWidth: 0,
        cursor: disabled ? 'default' : 'pointer', opacity: disabled ? 0.45 : 1,
        borderColor: checked ? 'primary.main' : 'divider',
        bgcolor: checked ? (t) => `${t.palette.primary.main}1f` : 'transparent',
        color: checked ? 'primary.main' : 'text.secondary',
        transition: 'background-color .15s, border-color .15s, color .15s',
        '&:has(input:focus-visible)': { outline: 2, outlineColor: 'primary.main', outlineOffset: 2 },
      }}
    >
      <input
        type="checkbox" checked={checked} disabled={disabled} aria-label={ariaLabel}
        onChange={(e) => onChange(e.target.checked)}
        style={{ position: 'absolute', opacity: 0, width: 1, height: 1, margin: 0 }}
      />
      <Box component="span" aria-hidden sx={{ display: 'flex', '& svg': { fontSize: 14 } }}>
        {checked ? <CheckRounded /> : <CloseRounded />}
      </Box>
      {label}
    </Box>
  );
}

// Phone layout: one compact card per command, nothing cut off, no sideways scroll.
//   /verify ·                                   [on/off]
//   [Who can use it: Everyone      ▾] [Where ▾]
//   Auto-delete after the bot replies
//   (✓ Command)    (✓ Reply)           [10s  ▾]
function CommandCard({ row, accessMode, accessLabel, dangerous, topics, limits, canDeleteCommand, set }) {
  const label = { fontSize: '0.72rem', color: 'text.secondary', mb: 0.25, display: 'block' };
  return (
    <Paper variant="outlined" sx={{ p: 1.5, borderRadius: 2, opacity: row.enabled ? 1 : 0.7 }}>
      <Stack direction="row" alignItems="center" spacing={1}>
        <Typography sx={{ fontFamily: 'monospace', fontWeight: 600, fontSize: '0.9rem', whiteSpace: 'nowrap' }}>
          {row.command}
        </Typography>
        {row._dirty && <DirtyDot />}
        <Box sx={{ flex: 1 }} />
        <Typography variant="caption" color="text.secondary">{row.enabled ? 'On' : 'Off'}</Typography>
        <Switch
          size="small" checked={row.enabled}
          onChange={(e) => set(row.command, { enabled: e.target.checked })}
          inputProps={{ 'aria-label': `${row.command} enabled` }}
        />
      </Stack>
      {accessMode === 'topics' ? (
        // Same 3-column grid as the auto-delete row below: "Who" spans the two toggle
        // columns, "Where" sits exactly above the timer at the same width.
        <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 1, mt: 1 }}>
          <Box sx={{ gridColumn: 'span 2', minWidth: 0 }}>
            <Typography component="span" sx={label}>Who can use it</Typography>
            <RolesSelect row={row} onChange={(patch) => set(row.command, patch)} />
          </Box>
          <Box sx={{ minWidth: 0 }}>
            <Typography component="span" sx={label}>Where</Typography>
            <WhereSelect row={row} onChange={(patch) => set(row.command, patch)} />
          </Box>
        </Box>
      ) : accessMode === 'select' ? (
        <>
          {/* Half and half: the label (and any channel note) left, the choice right. */}
          <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: 1, mt: 1, alignItems: 'center' }}>
            <Box sx={{ minWidth: 0 }}>
              <Typography sx={{ fontSize: '0.8rem', fontWeight: 500 }}>Who can run</Typography>
              {accessLabel && accessLabel(row) && (
                <Typography sx={{ fontSize: '0.72rem', color: 'text.secondary' }} noWrap>{accessLabel(row)}</Typography>
              )}
            </Box>
            <AccessSelect row={row} onChange={(patch) => set(row.command, patch)} />
          </Box>
          <OpenWarning row={row} dangerous={dangerous} />
        </>
      ) : (
        <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
          Who: {accessLabel ? accessLabel(row) : 'Everyone'}
        </Typography>
      )}
      {accessMode === 'topics' && row.scope === 'specific_topics' && (
        <Box sx={{ mt: 1 }}><TopicPicker row={row} topics={topics} onChange={(patch) => set(row.command, patch)} /></Box>
      )}
      <Typography component="span" sx={{ ...label, mt: 1 }}>Auto-delete after the bot replies</Typography>
      {/* Three equal columns: the two toggles and the timer share one width and height. */}
      <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 1, alignItems: 'center' }}>
        <TogglePill
          label="Command" ariaLabel={`Delete ${row.command} message`}
          checked={canDeleteCommand && row.delete_command} disabled={!canDeleteCommand}
          onChange={(v) => set(row.command, { delete_command: v })}
        />
        <TogglePill
          label="Reply" ariaLabel={`Delete ${row.command} reply`}
          checked={row.delete_reply}
          onChange={(v) => set(row.command, { delete_reply: v })}
        />
        <TimeSelect
          value={row.seconds} limits={limits} command={row.command} fullWidth
          onCommit={(n) => set(row.command, commitTime(row, n, canDeleteCommand))}
        />
      </Box>
    </Paper>
  );
}

export default function CommandManagementTable({
  rows, topics = [], limits = {}, accessMode = 'topics', accessLabel, dangerous = [], showNote = true, failures = 0,
  onChange, onSave, onDiscard, saving = false, dirty = true, invalid = false, loading = false, error = false, onRetry,
}) {
  const canDeleteCommand = limits.can_delete_command !== false;
  const set = (command, patch) => onChange(command, patch);
  const theme = useTheme();
  const compact = useMediaQuery(theme.breakpoints.down('md'));

  if (loading) return <Box sx={{ py: 3, textAlign: 'center' }}><CircularProgress size={22} /></Box>;

  if (error && !rows.length) {
    return (
      <Alert severity="error" action={onRetry ? <Button color="inherit" size="small" onClick={onRetry}>Retry</Button> : null}>
        Could not load the commands (connection problem?). Your settings are unchanged.
      </Alert>
    );
  }

  const head = { ...HEAD_CELL, whiteSpace: 'nowrap' };
  const tip = (title) => (
    <Tooltip title={title}><InfoOutlined sx={{ fontSize: 12, ml: 0.25, verticalAlign: 'middle' }} /></Tooltip>
  );

  return (
    <Box>
      {failures > 0 && (
        <Alert severity="warning" sx={{ mb: 1.5 }}>
          {failures} cleanup{failures > 1 ? 's' : ''} failed in the last 24 hours. Give the bot the “Delete messages” admin
          right, then new cleanups will work.
        </Alert>
      )}
      {showNote && !canDeleteCommand && limits.note && (
        <Stack direction="row" spacing={0.75} alignItems="flex-start" sx={{ mb: 1.25, color: 'text.secondary' }}>
          <InfoOutlined sx={{ fontSize: 16, mt: '2px', flexShrink: 0 }} />
          <Typography variant="caption">{limits.note}</Typography>
        </Stack>
      )}
      {!compact && (
        <Stack direction="row" justifyContent="flex-end" sx={{ mb: 1 }}>
          <Button variant="contained" size="small" disabled={saving || invalid || !dirty} onClick={onSave}>
            {saving ? <CircularProgress size={16} sx={{ mr: 1 }} /> : null}
            Save commands
          </Button>
        </Stack>
      )}
      {compact ? (
        <Stack spacing={1}>
          {rows.map((row) => (
            <CommandCard
              key={row.command} row={row} accessMode={accessMode} accessLabel={accessLabel} dangerous={dangerous} topics={topics}
              limits={limits} canDeleteCommand={canDeleteCommand} set={set}
            />
          ))}
        </Stack>
      ) : (
        <TableContainer sx={{ border: 1, borderColor: 'divider', borderRadius: 2 }}>
          <Table size="small" sx={{ width: '100%', '& td': { px: 1, py: 0.75, fontSize: '0.8rem' } }}>
            <TableHead>
              <TableRow>
                <TableCell sx={head}>Command</TableCell>
                <TableCell sx={{ ...head, minWidth: 140 }}>Who can access</TableCell>
                {accessMode === 'topics' && <TableCell sx={{ ...head, minWidth: 140 }}>Where</TableCell>}
                <TableCell sx={head} align="center">
                  Delete command
                  {tip(canDeleteCommand ? "Deletes the member's command message" : 'Not possible on Discord: a slash command is not a message the bot can delete')}
                </TableCell>
                <TableCell sx={head} align="center">Delete reply{tip("Deletes the bot's answer to the command")}</TableCell>
                <TableCell sx={head} align="center">
                  Time{tip("Counted from the moment the bot's reply is sent. Both messages are removed together.")}
                </TableCell>
                <TableCell sx={head} align="center">Status</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {rows.map((row) => (
                <React.Fragment key={row.command}>
                  <TableRow hover sx={{ '& td': { borderBottom: row.scope === 'specific_topics' && accessMode === 'topics' ? 0 : undefined } }}>
                    <TableCell sx={{ whiteSpace: 'nowrap' }}>
                      <Typography component="span" sx={{ fontFamily: 'monospace', fontWeight: 600, fontSize: '0.8rem' }}>
                        {row.command}
                      </Typography>
                      {row._dirty && <DirtyDot />}
                    </TableCell>
                    <TableCell>
                      {accessMode === 'topics' ? (
                        <RolesSelect row={row} onChange={(patch) => set(row.command, patch)} />
                      ) : accessMode === 'select' ? (
                        <Box sx={{ maxWidth: 220 }}>
                          <AccessSelect row={row} onChange={(patch) => set(row.command, patch)} />
                          {accessLabel && accessLabel(row) && (
                            <Typography sx={{ fontSize: '0.72rem', color: 'text.secondary', mt: 0.25 }}>{accessLabel(row)}</Typography>
                          )}
                          <OpenWarning row={row} dangerous={dangerous} />
                        </Box>
                      ) : (
                        <Typography variant="body2" color="text.secondary">{accessLabel ? accessLabel(row) : 'Everyone'}</Typography>
                      )}
                    </TableCell>
                    {accessMode === 'topics' && (
                      <TableCell><WhereSelect row={row} onChange={(patch) => set(row.command, patch)} /></TableCell>
                    )}
                    <TableCell align="center">
                      <Switch
                        size="small" checked={canDeleteCommand && row.delete_command}
                        disabled={!canDeleteCommand}
                        onChange={(e) => set(row.command, { delete_command: e.target.checked })}
                        inputProps={{ 'aria-label': `Delete ${row.command} message` }}
                      />
                    </TableCell>
                    <TableCell align="center">
                      <Switch
                        size="small" checked={row.delete_reply}
                        onChange={(e) => set(row.command, { delete_reply: e.target.checked })}
                        inputProps={{ 'aria-label': `Delete ${row.command} reply` }}
                      />
                    </TableCell>
                    <TableCell align="center">
                      <TimeSelect
                        value={row.seconds} limits={limits} command={row.command}
                        onCommit={(n) => set(row.command, commitTime(row, n, canDeleteCommand))}
                      />
                    </TableCell>
                    <TableCell align="center">
                      <Switch
                        size="small" checked={row.enabled}
                        onChange={(e) => set(row.command, { enabled: e.target.checked })}
                        inputProps={{ 'aria-label': `${row.command} enabled` }}
                      />
                    </TableCell>
                  </TableRow>
                  {accessMode === 'topics' && row.scope === 'specific_topics' && (
                    <TableRow>
                      <TableCell colSpan={7} sx={{ pt: 0 }}>
                        <TopicPicker row={row} topics={topics} onChange={(patch) => set(row.command, patch)} />
                      </TableCell>
                    </TableRow>
                  )}
                </React.Fragment>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
      )}
      {(dirty || saving) && (
        <Paper
          elevation={6}
          sx={{
            position: 'sticky', bottom: 12, zIndex: 5, mt: 1.5, px: 1.5, py: 0.75, borderRadius: 2,
            border: 1, borderColor: 'primary.main',
          }}
        >
          <Stack direction="row" alignItems="center" spacing={1}>
            <Typography variant="body2" sx={{ flex: 1, minWidth: 0 }}>
              {invalid
                ? <Typography component="span" variant="body2" color="error">
                    Pick a time between {formatDuration(limits.min_seconds ?? 1)} and {formatDuration(limits.max_seconds ?? 86400)}.
                  </Typography>
                : 'Unsaved changes'}
            </Typography>
            {onDiscard && (
              <Button size="small" color="inherit" disabled={saving} onClick={onDiscard}>Discard</Button>
            )}
            <Button variant="contained" size="small" disabled={saving || invalid || !dirty} onClick={onSave}>
              {saving ? <CircularProgress size={16} sx={{ mr: 1 }} /> : null}
              Save
            </Button>
          </Stack>
        </Paper>
      )}
    </Box>
  );
}

// State + load/save wiring shared by every page that shows the table.
//   load(): Promise<{data}>   save(commands): Promise<{data}> (both talk to the real backend)
export function useCommandTable({ load, save, onSaved, onError }) {
  const [state, setState] = useState({ rows: [], topics: [], limits: {}, failures: 0 });
  const [saved, setSaved] = useState('[]');
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(false);

  const apply = (data) => {
    const rows = data.commands || [];
    setState({ rows, topics: data.topics || [], limits: data.limits || {}, failures: data.delete_failures_24h || 0 });
    setSaved(JSON.stringify(rows));
  };

  const reload = React.useCallback(async () => {
    setLoading(true);
    setError(false);
    try { apply((await load()).data); } catch (e) { setError(true); if (onError) onError(e); } finally { setLoading(false); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [load]);
  useEffect(() => { reload(); }, [reload]);

  const clean = (r) => ({
    command: r.command, roles: r.roles || [], scope: r.scope, topic_ids: r.topic_ids || [], delete_command: !!r.delete_command,
    delete_reply: !!r.delete_reply, seconds: r.seconds, enabled: !!r.enabled,
    // Discord rows carry "who can run"; Telegram rows don't, so nothing extra is sent there.
    ...(r.access ? { access: r.access } : {}),
  });
  const change = (command, patch) => setState((s) => ({
    ...s, rows: s.rows.map((r) => (r.command === command ? { ...r, ...patch } : r)),
  }));
  const invalid = state.rows.some((r) => r._invalid);
  // Dirty for the given commands only (a section's own rows); no argument = any row.
  const isDirty = (names) => {
    const before = JSON.parse(saved);
    return state.rows.some((r) => (!names || names.includes(r.command))
      && JSON.stringify(clean(r)) !== JSON.stringify(clean(before.find((b) => b.command === r.command) || {})));
  };
  const dirty = isDirty();

  const doSave = async (visible) => {
    // Only the visible rows that changed are sent, so another section's rows are never overwritten.
    const before = JSON.parse(saved);
    const changed = state.rows.filter((r) => (!visible || visible.includes(r.command))
      && JSON.stringify(clean(r)) !== JSON.stringify(clean(before.find((b) => b.command === r.command) || {})));
    if (!changed.length) return;
    setSaving(true);
    try {
      const res = await save(changed.map(clean));
      apply(res.data);
      if (onSaved) onSaved();
    } catch (e) { if (onError) onError(e); } finally { setSaving(false); }
  };

  // Reset the given commands (or all) back to the last saved values.
  const discard = (names) => {
    const before = JSON.parse(saved);
    setState((s) => ({
      ...s,
      rows: s.rows.map((r) => (!names || names.includes(r.command)
        ? (before.find((b) => b.command === r.command) || r) : r)),
    }));
  };
  // Rows carry a _dirty flag so the table can mark edited rows.
  const rows = state.rows.map((r) => ({
    ...r,
    _dirty: JSON.stringify(clean(r)) !== JSON.stringify(clean(JSON.parse(saved).find((b) => b.command === r.command) || {})),
  }));

  return { ...state, rows, loading, saving, dirty, isDirty, invalid, error, change, discard, save: doSave, reload };
}
