import { groupTeam } from './api';
import guildizerApi from './guildizerApi';

const team = (key) => `/api/bot-team/bots/${encodeURIComponent(key)}/team`;

/** Whole-bot sharing with one set of calls for both platforms (see components/ShareBots.jsx). */
export const botSharing = {
  telegram: groupTeam,
  discord: {
    bots: () => guildizerApi.get('/api/bot-team/bots'),
    mine: () => guildizerApi.get('/api/bot-team/mine'),
    botGet: (key) => guildizerApi.get(team(key)),
    botCreateInvite: (key, role) => guildizerApi.post(`${team(key)}/invites`, { role }),
    botCancelInvite: (key, id) => guildizerApi.delete(`${team(key)}/invites/${id}`),
    botSetRole: (key, uid, role) => guildizerApi.put(`${team(key)}/members/${uid}`, { role }),
    botRemoveMember: (key, uid) => guildizerApi.delete(`${team(key)}/members/${uid}`),
    botLeave: (row) => guildizerApi.delete(`/api/bot-team/shares/${row.bot_key}`),
  },
};
