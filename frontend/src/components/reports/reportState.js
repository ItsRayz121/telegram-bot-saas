// One shape for reports from both products, so the screens don't care which one they show.
export const STATE = {
  open: { label: 'Open', color: 'warning.main', done: '' },
  good: { label: 'Good report', color: 'success.main', done: 'Marked as a good report.' },
  false: { label: 'False report', color: 'text.disabled', done: 'Marked as a false report. No XP changed.' },
  closed: { label: 'Closed', color: 'text.disabled', done: 'Closed without a verdict.' },
};

const utc = (ts) => (ts && !/(Z|[+-]\d\d:?\d\d)$/.test(ts) ? `${ts}Z` : ts);
const at = (name) => (name && /^[A-Za-z0-9_]{4,32}$/.test(name) ? `@${name}` : name);
const details = (d) => d && { ...d, messages: (d.messages || []).map((m) => ({ ...m, at: utc(m.at) })) };

export const fromTelegram = (r) => ({
  id: r.id,
  reporter: at(r.reporter_username) || `ID ${r.reporter_user_id}`,
  target: at(r.reported_username) || (r.reported_user_id ? `ID ${r.reported_user_id}` : 'Unknown'),
  reason: r.reason,
  state: r.status === 'open' ? 'open' : (r.outcome || 'closed'),
  reward: r.reward_xp, penalty: r.penalty_xp,
  at: utc(r.created_at), times_reported: r.times_reported, details: details(r.details),
});

export const fromDiscord = (r) => ({
  id: r.id,
  reporter: r.reporter_name || `ID ${r.reporter_id}`,
  target: r.target_name || (r.target_id ? `ID ${r.target_id}` : 'Unknown'),
  reason: r.reason,
  state: { open: 'open', actioned: 'good', dismissed: 'false' }[r.status] || 'closed',
  reward: r.reward_xp, penalty: r.penalty_xp,
  at: utc(r.created_at), times_reported: r.times_reported,
  // Reports from before messages were saved still have the excerpt of the reported one.
  details: details(r.details) || (r.message_excerpt
    ? { messages: [{ id: r.message_id, text: r.message_excerpt, at: utc(r.created_at), reported: true }] } : null),
});

/** "+20 XP for A, −50 XP for B"; parts that are 0 are left out. */
export function xpText(reward, who, penalty, target) {
  const parts = [reward ? `+${reward} XP for ${who}` : '', penalty ? `−${penalty} XP for ${target}` : ''].filter(Boolean);
  return parts.join(', ') || 'no XP changes';
}
