// "enterprise" -> "Enterprise". Unknown or missing plans read as Free.
export const planLabel = (plan) => {
  const p = String(plan || 'free');
  return p.charAt(0).toUpperCase() + p.slice(1);
};
