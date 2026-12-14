// Command Management card for Guildizer (Discord). Same table as Telegizer, one card per section:
// pass `only` (commands this card owns) or `except` (everything the other cards own).
// `extra` renders above the table (e.g. who may run the moderation commands).
import React, { useCallback } from 'react';
import { toast } from 'react-toastify';
import guildizerApi from '../../services/guildizerApi';
import GuildizerCollapsibleCard from './GuildizerCollapsibleCard';
import CommandManagementTable, { useCommandTable } from '../CommandManagementTable';

// Discord hides these from members without the matching permission (default_permissions), so
// opening one to everyone shows a note on the row saying where to allow it.
const GZ_DANGEROUS = ['/warn', '/warnings', '/removewarning', '/mute', '/unmute', '/kick', '/ban', '/unban', '/tempban', '/purge', '/auditlog'];

export const GZ_LEVELING_COMMANDS = ['/rank', '/leaderboard'];
export const GZ_MOD_COMMANDS = ['/warn', '/warnings', '/removewarning', '/mute', '/unmute', '/kick', '/ban', '/unban',
  '/tempban', '/purge', '/auditlog', '/report'];

export default function GuildizerCommandCard({ id, guildId, only, except = [], accessLabel, sx, extra = null,
  description = 'Each row is one command. Status off turns the command off on this server. The timer starts when the bot replies; then the reply is deleted (also after a restart). Private replies are never touched.' }) {
  const load = useCallback(() => guildizerApi.get(`/api/guilds/${guildId}/command-table`), [guildId]);
  const save = useCallback((commands) => guildizerApi.put(`/api/guilds/${guildId}/command-table`, { commands }), [guildId]);
  const table = useCommandTable({
    load, save,
    onSaved: () => toast.success('Command settings saved!'),
    onError: (e) => toast.error(e?.response?.data?.error || 'Could not save the command settings'),
  });
  const rows = table.rows.filter((r) => (only ? only.includes(r.command) : !except.includes(r.command)));
  const names = rows.map((r) => r.command);
  const note = table.limits?.can_delete_command === false ? table.limits?.note : null;
  return (
    <GuildizerCollapsibleCard id={id} title="Command management" sx={sx}
      help={note ? <>{description}<br /><br />{note}</> : description}>
      {extra}
      <CommandManagementTable
        rows={rows}
        limits={table.limits}
        failures={table.failures}
        loading={table.loading}
        error={table.error}
        onRetry={table.reload}
        saving={table.saving}
        dirty={table.isDirty(names)}
        invalid={rows.some((r) => r._invalid)}
        accessMode="select"
        accessLabel={accessLabel}
        dangerous={GZ_DANGEROUS}
        showNote={false}
        onChange={table.change}
        onSave={() => table.save(names)}
        onDiscard={() => table.discard(names)}
      />
    </GuildizerCollapsibleCard>
  );
}
