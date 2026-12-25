import React, { useState, useEffect } from 'react';
import {
  Box, AppBar, Toolbar, Typography, Button, Card, CardContent,
  Grid, Chip, List, ListItem, ListItemIcon, ListItemText,
  CircularProgress, IconButton, Dialog, DialogTitle, DialogContent,
  DialogActions, Stack, Alert, Accordion, AccordionSummary, AccordionDetails,
  Divider, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, Paper,
} from '@mui/material';
import { Check, Close, ArrowBack, CurrencyBitcoin, LocalOffer, ExpandMore, Star } from '@mui/icons-material';
import Switch from '@mui/material/Switch';
import { useNavigate, useLocation } from 'react-router-dom';
import { toast } from 'react-toastify';
import { billing } from '../services/api';
import usePageMeta from '../hooks/usePageMeta';
import TelegizerLogo from '../components/TelegizerLogo';

const PLANS = [
  {
    id: 'free',
    name: 'Free',
    monthlyPrice: 0,
    annualPrice: 0,
    color: 'default',
    tagline: 'Perfect to get started',
    features: [
      '@telegizer_bot · unlimited groups',
      'Welcome messages',
      'Verification system',
      'XP & levels',
      'Scheduled messages & polls',
      'Raid coordinator',
      'Basic moderation',
      'Custom commands',
      'Echo assistant: reminders, tasks, notes, daily AI allowance',
      'Echo finds meetings and tasks in 2 of your groups',
      'AI features with your own API key',
    ],
  },
  {
    id: 'pro',
    name: 'Pro',
    monthlyPrice: 9,
    annualPrice: 86,
    color: 'primary',
    popular: true,
    tagline: 'For serious community builders',
    features: [
      '3 custom Telegram bots (1 during the trial) · unlimited groups',
      '5 custom bots on Discord',
      '@telegizer_bot · unlimited groups',
      'Everything in Free',
      'AI Auto-Reply (knowledge base Q&A)',
      'AI Group Digests (daily / weekly)',
      'Echo with full AI credits, in up to 10 groups',
      '200k AI credits / day included',
      'Analytics dashboard (90 days)',
      'Message forwarding & automations',
      'Webhook integrations',
      'Member CRM',
      'Priority support',
    ],
  },
  {
    id: 'enterprise',
    name: 'Enterprise',
    monthlyPrice: 49,
    annualPrice: 392,
    color: 'secondary',
    tagline: 'For agencies & large communities',
    features: [
      '50 custom Telegram bots',
      '5 custom bots on Discord',
      'Unlimited groups',
      'Everything in Pro',
      'White-label custom bots',
      'Advanced member CRM',
      'Marketplace access',
      'Dedicated support channel',
      'SLA guarantee',
      'Custom integrations',
    ],
  },
];

// Full feature comparison table rows
const COMPARISON = [
  { label: 'Custom bots on Telegram',       free: '—',       pro: '3 (1 during the trial)', ent: '50' },
  { label: 'Custom bots on Discord',        free: '—',       pro: '5',         ent: '5' },
  { label: 'Groups per custom bot',         free: '—',       pro: 'Unlimited', ent: 'Unlimited' },
  { label: '@telegizer_bot groups',         free: 'Unlimited', pro: 'Unlimited', ent: 'Unlimited' },
  { label: 'Members per group',       free: 'Unlimited', pro: 'Unlimited',       ent: 'Unlimited' },
  { label: 'Welcome messages',        free: true,        pro: true,              ent: true },
  { label: 'Verification system',     free: true,        pro: true,              ent: true },
  { label: 'XP & leveling',           free: true,        pro: true,              ent: true },
  { label: 'Scheduled messages',      free: true,        pro: true,              ent: true },
  { label: 'Polls',                   free: true,        pro: true,              ent: true },
  { label: 'Auto-responses',          free: true,        pro: true,              ent: true },
  { label: 'Basic moderation',        free: true,        pro: true,              ent: true },
  { label: 'Webhook integrations',    free: false,       pro: true,              ent: true },
  { label: 'Invite link tracking',    free: true,        pro: true,              ent: true },
  { label: 'Analytics',               free: '7 days',    pro: '90 days',         ent: '90 days' },
  { label: 'AI auto-reply (Q&A)',     free: false,       pro: true,              ent: true },
  { label: 'AI group digests',        free: false,       pro: true,              ent: true },
  { label: 'Echo reminders, tasks and notes', free: true, pro: true,             ent: true },
  { label: 'Echo AI chat',            free: 'Daily allowance', pro: true,          ent: true },
  { label: 'Groups Echo reads for meetings and tasks', free: '2', pro: '10',     ent: 'Unlimited' },
  { label: 'AI credits / day',        free: 'Echo only',  pro: '200k',            ent: '500k' },
  { label: 'Bring your own API key',  free: true,        pro: true,              ent: true },
  { label: 'Message forwarding',      free: false,       pro: true,              ent: true },
  { label: 'Automation workflows',    free: false,       pro: true,              ent: true },
  { label: 'Member CRM',              free: false,       pro: true,              ent: true },
  { label: 'Custom commands',         free: true,        pro: true,              ent: true },
  { label: 'White-label bot',         free: false,       pro: false,             ent: true },
  { label: 'Social alerts per group', free: '1 active',  pro: '10 active',       ent: '25 active' },
  { label: 'Giveaways per group',     free: '1 running', pro: '10 running',      ent: '25 running' },
  { label: 'Raid coordinator',        free: true,        pro: true,              ent: true },
  { label: 'Marketplace access',      free: false,       pro: false,             ent: true },
  { label: 'SLA guarantee',           free: false,       pro: false,             ent: true },
  { label: 'Support',                 free: 'Community', pro: 'Priority email',  ent: 'Dedicated channel' },
];

export default function Pricing() {
  usePageMeta(
    'Pricing — Free, Pro & Enterprise plans',
    'Telegizer pricing: start free, Pro from $9/month, Enterprise $49/month. 14-day Pro trial, crypto payments, no auto-renew, 14-day money-back guarantee on your first purchase.'
  );
  const navigate = useNavigate();
  const location = useLocation();
  const [loading] = useState('');
  const [dialogOpen, setDialogOpen] = useState(false);
  const [selectedTier, setSelectedTier] = useState(null);
  const [methodLoading, setMethodLoading] = useState('');
  const [currentTier, setCurrentTier] = useState('free');
  const [subExpires, setSubExpires] = useState(null);
  const [annual, setAnnual] = useState(false);
  const [trialLoading, setTrialLoading] = useState(false);
  const [trialStarted, setTrialStarted] = useState(false);
  // Promo code auto-applied from ?promo=CODE (e.g. the custom-bot reactivation
  // discount link) — no manual entry field, just a URL param.
  const [promoCode, setPromoCode] = useState('');
  const [promoInfo, setPromoInfo] = useState(null); // billing.validatePromo() response
  const [promoChecking, setPromoChecking] = useState(false);
  // Live prices from the backend — the same source checkout charges against,
  // so the displayed price can never drift from the invoiced amount.
  // Defaults mirror backend billing_config.PRICE_DEFAULTS as a fallback.
  const [livePrices, setLivePrices] = useState({
    pro: { monthly: 9, annual: 86 },
    enterprise: { monthly: 49, annual: 392 },
  });
  const token = localStorage.getItem('token');

  useEffect(() => {
    const params = new URLSearchParams(location.search);
    const code = params.get('promo');
    if (code) setPromoCode(code.trim().toUpperCase());
  }, [location.search]);

  // Preview the discount against whichever tier is in view (defaults to Pro,
  // re-checked against the exact tier once the upgrade dialog is open).
  useEffect(() => {
    if (!promoCode || !token) { setPromoInfo(null); return; }
    setPromoChecking(true);
    billing.validatePromo({ code: promoCode, tier: selectedTier || 'pro', annual })
      .then((res) => setPromoInfo(res.data))
      .catch(() => setPromoInfo(null))
      .finally(() => setPromoChecking(false));
  }, [promoCode, annual, token, selectedTier]);

  useEffect(() => {
    billing.getPlans()
      .then((res) => {
        const plans = res.data?.plans || {};
        setLivePrices((prev) => {
          const next = { ...prev };
          ['pro', 'enterprise'].forEach((tier) => {
            const p = plans[tier];
            if (p && typeof p.price === 'number' && p.price > 0) {
              next[tier] = {
                monthly: p.price / 100,
                annual: typeof p.price_annual === 'number' && p.price_annual > 0
                  ? p.price_annual / 100
                  : prev[tier].annual,
              };
            }
          });
          return next;
        });
      })
      .catch(() => { /* keep fallback defaults */ });
  }, []);

  // Trial state from the cached user (set by login / register / TMA auth).
  // Every new account starts a 14-day Pro trial at registration (trial_used=true),
  // so the "start trial" CTA must only show for accounts that truly still have it.
  const storedUser = (() => {
    try { return JSON.parse(localStorage.getItem('user') || '{}'); } catch { return {}; }
  })();
  const trialEndsAt = storedUser.trial_ends_at ? new Date(storedUser.trial_ends_at) : null;
  // On an active trial: tier reads "pro" but there is no paid expiry date.
  const onTrial = currentTier === 'pro' && !subExpires && !!trialEndsAt && trialEndsAt > new Date();
  const trialDaysLeft = onTrial ? Math.max(1, Math.ceil((trialEndsAt - new Date()) / 86400000)) : 0;
  const trialAvailable = token && currentTier === 'free' && !trialStarted && !storedUser.trial_used;

  const priceFor = (planId) => {
    if (planId === 'free') return { monthly: 0, annual: 0 };
    return livePrices[planId] || { monthly: 0, annual: 0 };
  };
  const savingsPct = (planId) => {
    const { monthly, annual: yr } = priceFor(planId);
    if (!monthly || !yr) return 0;
    return Math.max(0, Math.round(100 - (yr / (monthly * 12)) * 100));
  };
  const maxSavingsPct = Math.max(savingsPct('pro'), savingsPct('enterprise'));
  const monthsFree = (planId) => {
    const { monthly, annual: yr } = priceFor(planId);
    if (!monthly || !yr) return 0;
    return Math.max(0, Math.round(12 - yr / monthly));
  };

  // Load current subscription so we can show correct "Current Plan" state
  useEffect(() => {
    if (!token) return;
    billing.getSubscription()
      .then((res) => {
        const sub = res.data.subscription;
        setCurrentTier(sub.tier || 'free');
        setSubExpires(sub.expires || null);
      })
      .catch(() => {
        // Fallback to localStorage user
        try {
          const u = JSON.parse(localStorage.getItem('user') || '{}');
          setCurrentTier(u.subscription_tier || 'free');
        } catch { /* ignore */ }
      });
  }, [token]);

  // A trial user's tier reads "pro" but they haven't bought it — Pro must stay
  // purchasable during the trial or there is no way to pay until it expires.
  const isCurrentPlan = (planId) => planId === currentTier && !(planId === 'pro' && onTrial);

  const handleUpgrade = (tier) => {
    if (!token) { navigate('/register'); return; }
    if (tier === 'free' || isCurrentPlan(tier)) return;
    setSelectedTier(tier);
    setDialogOpen(true);
  };

  const handlePaymentMethod = async () => {
    setMethodLoading('crypto');
    try {
      const res = await billing.cryptoCheckout({
        tier: selectedTier,
        annual,
        promo_code: promoInfo?.valid ? promoCode : undefined,
      });

      if (res.data.admin_upgrade) {
        toast.success(res.data.message || `Plan switched to ${selectedTier}`);
        setCurrentTier(selectedTier);
        setDialogOpen(false);
        setTimeout(() => navigate('/dashboard'), 1200);
        return;
      }

      window.location.href = res.data.url;
    } catch (err) {
      toast.error(err.response?.data?.error || 'Failed to start checkout. Please try again.');
    } finally {
      setMethodLoading('');
    }
  };

  const handleCloseDialog = () => {
    if (methodLoading) return;
    setDialogOpen(false);
    setSelectedTier(null);
  };

  const handleStartTrial = async () => {
    if (!token) { navigate('/register?trial=1'); return; }
    setTrialLoading(true);
    try {
      await billing.startTrial();
      setTrialStarted(true);
      setCurrentTier('pro');
      toast.success('14-day Pro trial activated! Enjoy full access.');
      setTimeout(() => navigate('/dashboard'), 1500);
    } catch (err) {
      toast.error(err.response?.data?.error || 'Could not start trial. Please try again.');
    } finally {
      setTrialLoading(false);
    }
  };

  const getPlanButtonLabel = (plan) => {
    if (plan.id === 'free') return 'Free Forever';
    if (isCurrentPlan(plan.id)) return 'Current Plan';
    if (plan.id === 'pro' && onTrial) return 'Upgrade Now — Keep Pro';
    return `Get ${plan.name}`;
  };

  return (
    <Box sx={{ minHeight: '100vh', bgcolor: 'background.default' }}>
      <AppBar position="sticky" elevation={0} sx={{ borderBottom: '1px solid', borderColor: 'divider' }}>
        <Toolbar>
          {token && (
            <IconButton aria-label="Back" edge="start" onClick={() => navigate('/dashboard')} sx={{ mr: 1 }}>
              <ArrowBack />
            </IconButton>
          )}
          <Box sx={{ flexGrow: 1, display: 'flex' }}>
            <Box component="a" href="/" aria-label="Telegizer home" sx={{ display: 'inline-flex' }}><TelegizerLogo size="md" /></Box>
          </Box>
          {!token && (
            <Stack direction="row" spacing={1}>
              <Button onClick={() => navigate('/login')} sx={{ color: 'text.secondary' }}>Log in</Button>
              <Button variant="contained" onClick={() => navigate('/register')}>Start free</Button>
            </Stack>
          )}
        </Toolbar>
      </AppBar>

      <Box sx={{ maxWidth: 1100, mx: 'auto', p: { xs: 2, md: 3 }, textAlign: 'center' }}>
        <Typography variant="h1" mb={1.5} mt={{ xs: 4, md: 8 }} sx={{ fontSize: { xs: '2.25rem', sm: '2.75rem', md: '3.25rem' }, fontWeight: 500, letterSpacing: '-0.03em' }}>
          Pricing
        </Typography>
        <Typography color="text.secondary" mb={4} sx={{ fontSize: { xs: '1rem', md: '1.125rem' } }}>
          Start free and upgrade when your groups need more
        </Typography>

        {/* Annual / Monthly toggle */}
        <Stack direction="row" spacing={1} alignItems="center" justifyContent="center" mb={4}>
          <Typography variant="body2" color={annual ? 'text.secondary' : 'text.primary'} fontWeight={annual ? 400 : 600}>
            Monthly
          </Typography>
          <Switch checked={annual} onChange={(e) => setAnnual(e.target.checked)} color="primary" inputProps={{ 'aria-label': 'Bill annually' }} />
          <Typography variant="body2" color={annual ? 'text.primary' : 'text.secondary'} fontWeight={annual ? 600 : 400}>
            Annual
          </Typography>
          <Chip
            label={`Save up to ~${maxSavingsPct}%`}
            size="small"
            color="success"
            icon={<LocalOffer fontSize="small" />}
            sx={{ fontWeight: 600 }}
          />
        </Stack>

        {promoCode && promoInfo?.valid && (
          <Chip
            icon={<LocalOffer fontSize="small" />}
            color="success"
            label={`Code ${promoInfo.code} applied — ${
              promoInfo.discount_type === 'percent' ? `${promoInfo.discount_value}% off`
                : promoInfo.discount_type === 'trial_days' ? `${promoInfo.discount_value} bonus trial days`
                : `$${promoInfo.discount_value} off`
            } your first payment`}
            sx={{ mb: 3, fontWeight: 600 }}
          />
        )}
        {promoCode && !promoChecking && promoInfo && promoInfo.valid === false && (
          <Alert severity="warning" sx={{ mb: 3, maxWidth: 480, mx: 'auto' }}>
            Promo code "{promoCode}" {promoInfo.error || 'could not be applied'}.
          </Alert>
        )}

        {subExpires && (
          <Chip
            label={`${currentTier.charAt(0).toUpperCase() + currentTier.slice(1)} plan — expires ${new Date(subExpires).toLocaleDateString()}`}
            color="primary"
            sx={{ mb: 3 }}
          />
        )}

        {/* Active-trial banner — nudge to purchase before the trial ends */}
        {onTrial && (
          <Box
            sx={{
              mb: 4, p: { xs: 2, sm: 2.5 }, borderRadius: 2,
              background: '#18191c',
              border: '1px solid rgba(226,163,54,0.35)',
              display: 'flex', alignItems: 'center', justifyContent: 'space-between',
              flexWrap: 'wrap', gap: 2,
            }}
          >
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
              <Star sx={{ color: '#e2a336', fontSize: 22, flexShrink: 0 }} />
              <Box sx={{ textAlign: 'left' }}>
                <Typography fontWeight={600} fontSize="0.95rem">
                  Pro trial active — {trialDaysLeft} day{trialDaysLeft > 1 ? 's' : ''} left
                </Typography>
                <Typography variant="caption" color="text.secondary">
                  Upgrade now and your paid plan starts today — no interruption when the trial ends.
                </Typography>
              </Box>
            </Box>
            <Button
              variant="contained"
              size="small"
              onClick={() => handleUpgrade('pro')}
              sx={{ fontWeight: 600, px: 3 }}
            >
              Upgrade now
            </Button>
          </Box>
        )}

        {/* Trial banner — only for accounts that still have an unused trial */}
        {trialAvailable && (
          <Box
            sx={{
              mb: 4, p: { xs: 2, sm: 2.5 }, borderRadius: 2,
              background: '#18191c',
              border: '1px solid rgba(74,159,245,0.28)',
              display: 'flex', alignItems: 'center', justifyContent: 'space-between',
              flexWrap: 'wrap', gap: 2,
            }}
          >
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
              <Star sx={{ color: '#e2a336', fontSize: 22, flexShrink: 0 }} />
              <Box sx={{ textAlign: 'left' }}>
                <Typography fontWeight={600} fontSize="0.95rem">
                  Try Pro free for 14 days
                </Typography>
                <Typography variant="caption" color="text.secondary">
                  Full access · No credit card · No auto-renew
                </Typography>
              </Box>
            </Box>
            <Button
              variant="contained"
              size="small"
              onClick={handleStartTrial}
              disabled={trialLoading}
              startIcon={trialLoading ? <CircularProgress size={14} color="inherit" /> : <Star sx={{ fontSize: 16 }} />}
              sx={{ fontWeight: 600, px: 3 }}
            >
              {trialLoading ? 'Starting…' : 'Start free trial'}
            </Button>
          </Box>
        )}

        <Grid container spacing={3} justifyContent="center" sx={{ mb: 2 }}>
          {PLANS.map((plan) => (
            <Grid item xs={12} sm={6} md={4} key={plan.id}>
              <Box sx={{ position: 'relative', pt: '14px', height: '100%' }}>
                {plan.id === 'pro' && onTrial ? (
                  <Chip label={`Trial — ${trialDaysLeft}d left`} color="warning" size="small" icon={<Star fontSize="small" />}
                    sx={{ position: 'absolute', top: 0, left: '50%', transform: 'translateX(-50%)', zIndex: 1, fontWeight: 600, whiteSpace: 'nowrap' }}
                  />
                ) : plan.popular && !isCurrentPlan(plan.id) && (
                  <Chip label="Most popular" size="small"
                    sx={{ position: 'absolute', top: 0, left: '50%', transform: 'translateX(-50%)', zIndex: 1, fontWeight: 600, whiteSpace: 'nowrap' }}
                  />
                )}
                {isCurrentPlan(plan.id) && (
                  <Chip label="Your plan" size="small"
                    sx={{ position: 'absolute', top: 0, left: '50%', transform: 'translateX(-50%)', zIndex: 1, fontWeight: 600, whiteSpace: 'nowrap' }}
                  />
                )}
                <Card sx={{
                  height: '100%', display: 'flex', flexDirection: 'column',
                  border: '1px solid',
                  borderColor: plan.popular || isCurrentPlan(plan.id) ? '#3a3b41' : 'divider',
                  background: plan.popular ? '#1f2024' : undefined,
                  borderRadius: '16px',
                }}>
                  <CardContent sx={{ flexGrow: 1, p: { xs: 2.5, md: 3 } }}>
                    <Typography variant="h5" fontWeight={600}>{plan.name}</Typography>
                    <Typography variant="caption" color="text.secondary" display="block" mb={2}>{plan.tagline}</Typography>

                    {/* Price — always from livePrices (same source the backend charges) */}
                    <Box sx={{ mb: 2 }}>
                      {plan.id === 'free' ? (
                        <>
                          <Typography component="span" fontWeight={600} sx={{ fontSize: { xs: '1.9rem', sm: '2.4rem', md: '2.8rem' } }}>$0</Typography>
                          <Typography component="span" variant="body1" color="text.secondary"> / forever</Typography>
                        </>
                      ) : annual ? (
                        <>
                          <Typography component="span" fontWeight={600} sx={{ fontSize: { xs: '1.9rem', sm: '2.4rem', md: '2.8rem' } }}>
                            ${(priceFor(plan.id).annual / 12).toFixed(2).replace(/\.00$/, '')}
                          </Typography>
                          <Typography component="span" variant="body1" color="text.secondary">/month</Typography>
                          <Typography variant="caption" display="block" color="success.main" fontWeight={600}>
                            ${priceFor(plan.id).annual}/year · ~{savingsPct(plan.id)}% off
                          </Typography>
                        </>
                      ) : (
                        <>
                          <Typography component="span" fontWeight={600} sx={{ fontSize: { xs: '1.9rem', sm: '2.4rem', md: '2.8rem' } }}>
                            ${priceFor(plan.id).monthly}
                          </Typography>
                          <Typography component="span" variant="body1" color="text.secondary">/month</Typography>
                          {priceFor(plan.id).annual > 0 && (
                            <Typography variant="caption" display="block" color="text.disabled">
                              or ${priceFor(plan.id).annual}/yr billed annually
                            </Typography>
                          )}
                        </>
                      )}
                    </Box>

                    <Button
                      fullWidth variant={isCurrentPlan(plan.id) ? 'outlined' : plan.popular ? 'contained' : 'outlined'}
                      color={isCurrentPlan(plan.id) ? 'success' : plan.color === 'default' ? 'inherit' : plan.color}
                      onClick={() => handleUpgrade(plan.id)}
                      disabled={loading === plan.id || plan.id === 'free' || isCurrentPlan(plan.id)}
                      sx={{ mb: plan.id === 'pro' && trialAvailable ? 1 : 2.5 }}
                    >
                      {loading === plan.id ? <CircularProgress size={20} color="inherit" /> : getPlanButtonLabel(plan)}
                    </Button>
                    {plan.id === 'pro' && trialAvailable && (
                      <Button
                        fullWidth variant="text" size="small"
                        onClick={handleStartTrial}
                        disabled={trialLoading}
                        sx={{ mb: 1.5, color: 'primary.light', fontSize: '0.78rem' }}
                      >
                        {trialLoading ? 'Starting trial…' : 'or try free for 14 days →'}
                      </Button>
                    )}

                    <List dense disablePadding>
                      {plan.features.map((feature) => (
                        <ListItem key={feature} disableGutters sx={{ py: 0.3 }}>
                          <ListItemIcon sx={{ minWidth: 26 }}>
                            <Check fontSize="small" sx={{ color: 'text.secondary' }} />
                          </ListItemIcon>
                          <ListItemText
                            primary={feature}
                            primaryTypographyProps={{
                              variant: 'body2',
                              fontWeight: 400,
                            }}
                          />
                        </ListItem>
                      ))}
                    </List>
                  </CardContent>
                </Card>
              </Box>
            </Grid>
          ))}
        </Grid>

        <Typography variant="body2" color="text.secondary" mt={3} mb={0.5}>
          14-day money-back guarantee on your first purchase
        </Typography>
        <Typography variant="caption" color="text.disabled">
          Payments via crypto — USDT, BTC, ETH, BNB, TRX, SOL and 300+ coins via NOWPayments
        </Typography>

        {/* ── Full Feature Comparison Table ── */}
        <Divider sx={{ my: 6 }} />
        <Typography variant="overline" color="text.disabled" display="block" mb={1}>
          Compare plans
        </Typography>
        <Typography variant="h5" mb={4}>
          Everything side by side
        </Typography>
        <TableContainer component={Paper} variant="outlined" tabIndex={0} role="region" aria-label="Plan comparison table (scrolls sideways on small screens)" sx={{ textAlign: 'left', mb: 2, borderRadius: 2, overflowX: 'auto', WebkitOverflowScrolling: 'touch' }}>
          <Table size="small">
            <TableHead>
              <TableRow sx={{ bgcolor: 'rgba(255,255,255,0.04)' }}>
                <TableCell sx={{ fontWeight: 600, fontSize: '0.8rem', width: '40%' }}>Feature</TableCell>
                <TableCell align="center" sx={{ fontWeight: 600, fontSize: '0.8rem' }}>Free</TableCell>
                <TableCell align="center" sx={{ fontWeight: 600, fontSize: '0.8rem', color: 'primary.main' }}>Pro</TableCell>
                <TableCell align="center" sx={{ fontWeight: 600, fontSize: '0.8rem', color: 'secondary.main' }}>Enterprise</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {COMPARISON.map((row, i) => (
                <TableRow key={row.label} sx={{ bgcolor: i % 2 === 0 ? 'transparent' : 'rgba(255,255,255,0.02)' }}>
                  <TableCell sx={{ fontSize: '0.8rem', py: 1 }}>{row.label}</TableCell>
                  {[row.free, row.pro, row.ent].map((val, ci) => (
                    <TableCell key={ci} align="center" sx={{ py: 1 }}>
                      {val === true ? (
                        <Check fontSize="small" color="success" />
                      ) : val === false ? (
                        <Close fontSize="small" sx={{ color: 'text.disabled', opacity: 0.4 }} />
                      ) : (
                        <Typography variant="caption" fontWeight={600}>{val}</Typography>
                      )}
                    </TableCell>
                  ))}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>

        {/* FAQ */}
        <Divider sx={{ my: 6 }} />
        <Typography variant="overline" color="primary.main" fontWeight={600} display="block" mb={1}>
          FAQ
        </Typography>
        <Typography variant="h5" mb={4}>
          Frequently asked questions
        </Typography>
        <Box sx={{ textAlign: 'left', maxWidth: 720, mx: 'auto', mb: 4 }}>
          {[
            {
              q: 'What happens if I cancel or my plan expires?',
              a: 'Groups on the shared @telegizer_bot keep running with the Free features. Your own custom Telegram bots pause a few days after the plan or trial ends, and we remind you first. You can move their groups to @telegizer_bot for free, or renew and switch the bots back on. Settings and member XP are kept.',
            },
            {
              q: 'How many custom Telegram bots can I use during the free trial?',
              a: 'One. Choose the bot you want to keep, because it cannot be swapped for another one during the trial. A paid Pro plan runs 3 custom Telegram bots and Enterprise runs 50.',
            },
            {
              q: 'What coins and payment methods are supported?',
              a: 'We accept USDT, BTC, ETH, BNB, TRX, SOL, and 300+ coins via NOWPayments. All payments are processed on-chain — no card or bank transfer required.',
            },
            {
              q: 'How long do crypto payments take to confirm?',
              a: 'Most payments confirm in 1–10 minutes. Bitcoin and Ethereum can take 10–30+ minutes during congestion. Your plan activates automatically once the blockchain confirms — no manual steps.',
            },
            {
              q: 'Is my bot token stored securely?',
              a: 'Yes. Bot tokens are encrypted at rest using AES-256 (Fernet) before being written to the database. They are never stored in plain text and never appear in API responses.',
            },
            {
              q: 'Can I manage multiple groups with one bot?',
              a: 'Yes. One bot can be added to unlimited Telegram groups. Each group has its own settings, moderation rules, XP system, and scheduled content.',
            },
            {
              q: 'Can I get a refund?',
              a: 'Yes. Your first subscription purchase has a 14-day money-back guarantee: if you are not satisfied, contact support with your payment ID within 14 days of payment for a full refund. Later billing periods are not refundable. Crypto refunds are processed at current exchange rates.',
            },
          ].map(({ q, a }) => (
            <Accordion key={q} disableGutters elevation={0}
              sx={{ border: '1px solid', borderColor: 'divider', mb: 1, borderRadius: '8px !important', '&:before': { display: 'none' } }}>
              <AccordionSummary expandIcon={<ExpandMore />}>
                <Typography fontWeight={600}>{q}</Typography>
              </AccordionSummary>
              <AccordionDetails>
                <Typography variant="body2" color="text.secondary" lineHeight={1.7}>{a}</Typography>
              </AccordionDetails>
            </Accordion>
          ))}
        </Box>
      </Box>

      {/* Payment dialog — crypto only */}
      <Dialog open={dialogOpen} onClose={handleCloseDialog} maxWidth="xs" fullWidth>
        <DialogTitle sx={{ fontWeight: 600, textAlign: 'center', pb: 1 }}>
          Complete your upgrade
        </DialogTitle>
        <DialogContent>
          <Typography variant="body2" color="text.secondary" textAlign="center" mb={3}>
            {selectedTier && (
              <>
                <strong>{selectedTier.charAt(0).toUpperCase() + selectedTier.slice(1)}</strong> Plan
                {' — '}<strong>{annual ? 'Annual' : 'Monthly'}</strong>
                {' · '}<strong>${annual ? priceFor(selectedTier).annual : priceFor(selectedTier).monthly}</strong>
                {annual && monthsFree(selectedTier) >= 1 && (
                  <> · <span style={{ color: '#4cc38a' }}>~{monthsFree(selectedTier)} month{monthsFree(selectedTier) > 1 ? 's' : ''} free</span></>
                )}
              </>
            )}
          </Typography>

          <Button
            fullWidth
            variant="contained"
            color="warning"
            size="large"
            startIcon={methodLoading ? <CircularProgress size={18} color="inherit" /> : <CurrencyBitcoin />}
            onClick={handlePaymentMethod}
            disabled={!!methodLoading}
            sx={{ py: 1.8, mb: 2 }}
          >
            {methodLoading ? 'Redirecting…' : 'Pay with Crypto'}
          </Button>

          <Typography variant="caption" color="text.disabled" display="block" textAlign="center" mb={1}>
            USDT · BTC · ETH · BNB · TRX · SOL and 300+ coins via NOWPayments
          </Typography>

          <Alert severity="info" sx={{ mt: 2 }} icon={false}>
            <Typography variant="caption">
              Your plan activates automatically within 1–10 minutes of blockchain confirmation.
              No manual steps needed.
            </Typography>
          </Alert>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button onClick={handleCloseDialog} disabled={!!methodLoading} fullWidth variant="text">
            Cancel
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}

