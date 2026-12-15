import React, { useMemo, useState } from 'react';
import { toast } from 'react-toastify';
import guildizerApi from '../../../services/guildizerApi';
import GuildizerCollapsibleCard from '../../../components/guildizer/GuildizerCollapsibleCard';
import SpamListCard from '../../../components/SpamListCard';

export const SPAM_LIST_HELP = 'Discord accounts banned for spam by several unrelated server owners on Guildizer are flagged here. Nothing happens to them unless you act, or you switch on automatic bans of spammers a Guildizer reviewer has confirmed. Only spam ban counts are shared, never your server’s name or messages. Separate from the Telegizer list.';

/** The Guildizer-wide spam list for one server. The switches save at once. */
export default function DiscordSpamList({ guildId }) {
  const url = `/api/guilds/${guildId}/spam-list`;
  const [value, setValue] = useState(null);
  const [saved, setSaved] = useState(0);
  const api = useMemo(() => ({
    list: () => guildizerApi.get(url).then((r) => { if (r?.data?.settings) setValue(r.data.settings); return r; }),
    report: (body) => guildizerApi.post(`${url}/report`, body),
    ban: (id) => guildizerApi.post(`${url}/${id}/ban`),
    vouch: (id, body) => guildizerApi.post(`${url}/${id}/vouch`, body || {}),
  }), [url]);

  const onChange = (key, on) => {
    const before = value;
    const next = { ...(value || {}), [key.split('.')[1]]: on };
    setValue(next);
    guildizerApi.put(`${url}/settings`, next)
      .then(() => { toast.success('Spam list saved'); setSaved((n) => n + 1); })
      .catch((e) => { setValue(before); toast.error(e?.response?.data?.message || "Couldn't save."); });
  };

  return (
    <GuildizerCollapsibleCard id="gz.moderation.spam_list" title="Guildizer spam list" help={SPAM_LIST_HELP}
      status={value ? value.enabled !== false : undefined} sx={{ mb: 2 }}>
      <SpamListCard api={api} value={value} saved={saved} onChange={onChange} brand="Guildizer" place="server" idMax={20}
        idHelp="Discord user ID. Turn on Developer Mode, right-click the person, Copy User ID." />
    </GuildizerCollapsibleCard>
  );
}
