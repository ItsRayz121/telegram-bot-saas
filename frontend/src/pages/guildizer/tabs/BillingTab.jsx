import React, { useEffect, useState } from 'react';
import {
  Box, Grid, Typography, Button, Chip, List, ListItem, ListItemText, CircularProgress, Alert, Stack,
  Table, TableBody, TableCell, TableHead, TableRow, TextField,
} from '@mui/material';
import { Link as RouterLink } from 'react-router-dom';
import guildizerApi from '../../../services/guildizerApi';
import GuildizerCollapsibleCard from '../../../components/guildizer/GuildizerCollapsibleCard';
import { planLabel } from '../../../utils/planLabel';
import { isDiscordActivity, openExternal } from '../../../utils/discordActivity';

export default function BillingTab({ guildId }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState(null);

  useEffect(() => {
    guildizerApi.get(`/api/guilds/${guildId}/billing`)
      .then(({ data }) => setData(data))
      .catch(() => setMsg('Failed to load billing.'))
      .finally(() => setLoading(false));
  }, [guildId]);

  async function upgrade() {
    setBusy(true); setMsg(null);
    try {
      const { data } = await guildizerApi.post(`/api/guilds/${guildId}/billing/checkout`);
      if (isDiscordActivity()) {
        // Inside Discord the iframe can't navigate to the checkout: open it in the browser.
        await openExternal(data.invoice_url);
        setBusy(false);
        setMsg('Checkout opened in your browser. Your plan updates here once the payment confirms.');
        return;
      }
      window.location.href = data.invoice_url; // hosted NOWPayments checkout
    } catch (e) {
      setMsg(e?.response?.status === 503 ? "Payments aren't configured on this instance yet." : 'Could not start checkout.');
      setBusy(false);
    }
  }

  if (loading) return <Box sx={{ display: 'grid', placeItems: 'center', py: 4 }}><CircularProgress /></Box>;
  if (!data) return <Alert severity="warning">{msg || 'No billing info.'}</Alert>;

  const pro = data.pricing.pro;
  const planName = planLabel(data.is_pro ? data.plan || 'pro' : 'free');
  const ends = data.is_pro && !data.via_account && data.plan_expires_at
    ? new Date(data.plan_expires_at).toLocaleDateString() : null;

  return (
    <Grid container spacing={1.5}>
      <Grid item xs={12}>
        <GuildizerCollapsibleCard id="settings.billing.plan" title="Plan" defaultOpen
          help={data.via_account
            ? `This server is covered by the ${planName} plan of its owner, or of the person whose custom bot runs it. Nothing to buy here.`
            : 'A server uses the paid plan of its owner, or of the person whose custom bot runs it. A plan bought here covers this server.'}
          badge={<Chip label={planName} color={data.is_pro ? 'success' : 'default'} size="small" />}>
          {msg && <Alert severity="info" sx={{ mb: 1.5 }}>{msg}</Alert>}
          <Stack direction="row" alignItems="center" justifyContent="space-between" gap={1.5} flexWrap="wrap">
            <Typography variant="body2" color="text.secondary">
              {data.via_account ? `Included with the ${planName} plan` : ends ? `Active until ${ends}` : data.is_pro ? `${planName} is active` : 'This server is on Free'}
            </Typography>
            {!data.via_account && (data.configured ? (
              <Button size="small" variant={data.is_pro ? 'outlined' : 'contained'} onClick={upgrade} disabled={busy}>
                {busy ? 'Starting…' : data.is_pro ? 'Extend Pro' : `Upgrade to Pro, $${pro.price_usd}/mo`}
              </Button>
            ) : !data.is_pro && (
              <Button size="small" variant="contained" component={RouterLink} to="/billing">See plans</Button>
            ))}
          </Stack>
        </GuildizerCollapsibleCard>
      </Grid>

      {data.compare?.length > 0 && (
        <Grid item xs={12}>
          <GuildizerCollapsibleCard id="settings.billing.pro_includes" title="What each plan includes"
            help="Limits for one server. Pro, Business and Enterprise accounts have the same limits here. Moderation and safety tools are free on every plan.">
            <Table size="small" sx={{ '& td, & th': { px: 1 }, '& tr:last-child td': { border: 0 } }}>
              <TableHead>
                <TableRow><TableCell>Limit</TableCell><TableCell align="right">Free</TableCell><TableCell align="right">Paid</TableCell></TableRow>
              </TableHead>
              <TableBody>
                {data.compare.map((r) => (
                  <TableRow key={r.label}>
                    <TableCell>{r.label}</TableCell>
                    <TableCell align="right">{r.free}</TableCell>
                    <TableCell align="right" sx={{ fontWeight: 600 }}>{r.pro}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </GuildizerCollapsibleCard>
        </Grid>
      )}

      <Grid item xs={12}>
        <PromoCard guildId={guildId} />
      </Grid>
      <Grid item xs={12}>
        <HistoryCard guildId={guildId} />
      </Grid>
    </Grid>
  );
}

function PromoCard({ guildId }) {
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState(null);

  async function redeem() {
    setBusy(true); setMsg(null);
    try {
      const { data } = await guildizerApi.post(`/api/guilds/${guildId}/billing/promo`, { code: code.trim() });
      setMsg({ ok: true, text: `${data.days_added} days of Pro added! Active until ${new Date(data.plan_expires_at).toLocaleDateString()}.` });
      setCode('');
    } catch (e) {
      const err = e?.response?.data?.error;
      setMsg({ ok: false, text: err === 'already_redeemed_here' ? 'This server already used that code.' : err === 'invalid_code' ? 'That code is invalid or exhausted.' : 'Something went wrong.' });
    }
    setBusy(false);
  }

  return (
    <GuildizerCollapsibleCard id="settings.billing.promo_code" title="Promo code"
      help="Redeem a code to add Pro days to this server.">
      {msg && <Alert severity={msg.ok ? 'success' : 'error'} sx={{ mb: 1 }}>{msg.text}</Alert>}
      <Stack direction="row" spacing={1}>
        <TextField size="small" fullWidth label="Code" value={code} onChange={(e) => setCode(e.target.value)} />
        <Button variant="contained" size="small" disabled={busy || !code.trim()} onClick={redeem}>Redeem</Button>
      </Stack>
    </GuildizerCollapsibleCard>
  );
}

function HistoryCard({ guildId }) {
  const [rows, setRows] = useState(null);

  useEffect(() => {
    guildizerApi.get(`/api/guilds/${guildId}/billing/history`)
      .then(({ data }) => setRows(data.history || []))
      // Payments are only shown to people with Manage Server; helpers don't get the card.
      .catch((e) => setRows(e?.response?.status === 403 ? null : []));
  }, [guildId]);

  if (rows === null) return null;
  return (
    <GuildizerCollapsibleCard id="settings.billing.payment_history" title="Payment history"
      help="Past and pending checkouts for this server. Pending means a checkout was started but not finished; start a new one to upgrade.">
      {rows.length === 0 && <Typography variant="body2" color="text.secondary">No payments yet.</Typography>}
      <List dense>
        {rows.map((r) => (
          <ListItem key={r.id} disableGutters
            secondaryAction={<Chip size="small" variant="outlined"
              color={r.status === 'active' ? 'success' : r.status === 'pending' ? 'warning' : 'default'}
              label={r.status} />}>
            <ListItemText
              primary={`$${r.amount} ${r.currency} — ${r.plan}`}
              secondary={r.created_at ? new Date(r.created_at).toLocaleString() : ''} />
          </ListItem>
        ))}
      </List>
    </GuildizerCollapsibleCard>
  );
}
