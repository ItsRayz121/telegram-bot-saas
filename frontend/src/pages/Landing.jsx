import React, { useState, useEffect } from 'react';
import {
  Box, AppBar, Toolbar, Typography, Button, Grid, Container, Stack, Skeleton, Link, IconButton, Menu, MenuItem,
} from '@mui/material';
import { Link as RouterLink, useNavigate } from 'react-router-dom';
import { analytics as analyticsApi } from '../services/api';
import { Check, ArrowForward, MenuRounded, CloseRounded } from '@mui/icons-material';
import TelegizerLogo from '../components/TelegizerLogo';
import StoryHero, { Em } from '../components/story/StoryHero';
import { TELEGIZER_STORY } from '../components/story/stories';
import OnDuty from '../components/landing/OnDuty';
import SetupSteps from '../components/landing/SetupSteps';
import Questions from '../components/landing/Questions';
import Reveal, { tie } from '../components/landing/Reveal';
import usePageMeta from '../hooks/usePageMeta';
import { PALETTE, FONT_MONO } from '../theme';

const mono = { fontFamily: FONT_MONO, fontVariantNumeric: 'tabular-nums', letterSpacing: 0 };

// The page follows one evening of a Telegram group whose admin is away: the raid struck out (hero),
// the tools on duty, the report waiting in the morning, then setup, prices and questions.

// ── Content ──────────────────────────────────────────────────────────────────

const PLANS = [
  {
    name: 'Free', for: 'For a group getting started, on the shared\u00a0@telegizer_bot.', price: '0', unit: 'forever', terms: 'No card, no time limit',
    features: ['Unlimited groups', 'Basic moderation', 'Welcome messages', 'Scheduled messages', 'XP system'],
    cta: 'Start free', to: '/register',
  },
  {
    name: 'Pro', for: 'For admins who want their own bot and the\u00a0numbers.', price: '9', unit: '/mo', terms: 'About $0.30 a day · no auto-renew', popular: true,
    features: ['3 custom Telegram bots (1 in the trial)', '5 custom bots on Discord', 'Unlimited groups', 'Advanced AutoMod', 'Analytics', 'AI knowledge base', 'Webhooks', 'Priority support'],
    cta: 'Get Pro', to: '/pricing',
  },
  {
    name: 'Enterprise', for: 'For teams running many groups and\u00a0bots.', price: '49', unit: '/mo', terms: 'About $1.63 a day · no auto-renew',
    features: ['50 custom Telegram bots', '5 custom bots on Discord', 'Everything in Pro', 'SLA', 'Dedicated support'],
    cta: 'Get Enterprise', to: '/pricing',
  },
];

// Real, named testimonials. Add entries here (with the person's permission) and the section appears
// automatically; while the list is empty it is not shown at all. Only `quote` and `name` are required.
//   { quote: '…', name: 'Mira K.', role: 'Admin', community: 'Base builders', members: '12K members',
//     link: 'https://t.me/basebuilders' }
const TESTIMONIALS = [];

// The wider product family. Telegizer (this page) is the Telegram pillar; Echo is the in-app AI
// assistant; Guildizer is the separate Discord product. Cross-sell only, near the end of the page.
const PRODUCT_FAMILY = [
  { name: 'Echo', tag: 'AI assistant', desc: 'Reminders, notes, tasks and daily digests in your own chat.', to: '/echo' },
  { name: 'Guildizer', tag: 'Discord servers', desc: 'The same moderation and growth tools, built for Discord.', to: '/guildizer-landing' },
];

const FAQ = [
  { q: 'Is it safe to add the bot as admin?', a: 'Telegizer only asks for the Telegram permissions it needs: delete messages, ban or restrict users, pin messages and invite links. It never reads private messages or group data outside the scope of bot commands.' },
  { q: 'Which Telegram permissions does the bot need?', a: 'At minimum: delete messages, restrict members, pin messages and add members. Invite link tracking also needs "Invite users via link". Telegram shows the exact prompt when you make the bot admin.' },
  { q: 'What happens if I cancel or my plan expires?', a: 'Groups on the shared @telegizer_bot keep running with the Free features. Your own custom Telegram bots pause a few days after the plan or trial ends, and we remind you first. You can move their groups to @telegizer_bot for free, or renew and switch the bots back on. Settings and member XP are kept.' },
  { q: 'Which coins and payment methods are supported?', a: 'Payments go through NOWPayments and support USDT, BTC, ETH, BNB, TRX, SOL and 300+ other coins. Card payments are not available yet.' },
  { q: 'How long do crypto payments take to confirm?', a: 'Most confirm in 1 to 10 minutes. Bitcoin and Ethereum can take 10 to 30 minutes or more when the network is busy. Your plan activates automatically once the payment confirms.' },
  { q: 'Can I manage several groups with one bot?', a: 'Yes. The shared @telegizer_bot can join unlimited groups on every plan. Your own custom bots come with Pro and Enterprise and can join unlimited groups too. Each group keeps its own settings, rules, XP and schedule. Pro includes up to 3 custom Telegram bots and Enterprise up to 50; both include 5 custom bots on Discord.' },
  { q: 'What is the difference between Free, Pro and Enterprise?', a: 'Free: unlimited groups on the shared @telegizer_bot with basic moderation, welcome messages, scheduled messages, custom commands and XP. Pro ($9/month): up to 3 custom Telegram bots, 5 custom bots on Discord, advanced AutoMod, analytics, AI knowledge base and AI credits. Enterprise ($49/month): 50 custom Telegram bots, 5 custom bots on Discord, everything in Pro, dedicated support and an SLA. Every new account starts with a free 14-day Pro trial, which includes 1 custom Telegram bot.' },
  { q: 'Is my bot token stored securely?', a: 'Bot tokens are encrypted at rest with AES-256 (Fernet) before they are written to the database. They are never stored in plain text and never returned in API responses.' },
  { q: 'Can I change the timezone for scheduled posts?', a: 'Yes. Set a timezone for each group under Settings › General, and override it for any single message or poll.' },
];

// ── Shared pieces ─────────────────────────────────────────────────────────────

function Label({ children, sx }) {
  return <Typography sx={{ ...mono, fontSize: 13, color: 'text.disabled', ...sx }}>{children}</Typography>;
}

function H2({ children, sx }) {
  return (
    <Typography component="h2" sx={{ fontSize: { xs: '1.875rem', md: '2.5rem' }, fontWeight: 500, lineHeight: 1.1, letterSpacing: '-0.03em', textWrap: 'balance', ...sx }}>
      {children}
    </Typography>
  );
}

// ── Analytics preview: the group analytics page, drawn in code ──────────────

// 30 days of member counts for an example group (steady growth with two launch spikes).
const GROWTH = [11840, 11872, 11901, 11915, 11960, 11994, 12010, 12031, 12088, 12204, 12266, 12290, 12301, 12333, 12352,
  12370, 12398, 12415, 12466, 12590, 12631, 12650, 12671, 12688, 12702, 12731, 12760, 12784, 12811, 12847];
const INVITES = [['twitter-bio', 412], ['partner-ama', 268], ['newsletter', 151], ['discord-x', 74], ['website', 52]];

function AnalyticsPreview() {
  const W = 640; const H = 220; const P = 8;
  const min = Math.min(...GROWTH) - 40; const max = Math.max(...GROWTH) + 20;
  const pts = GROWTH.map((v, i) => [P + (i * (W - P * 2)) / (GROWTH.length - 1), H - P - ((v - min) / (max - min)) * (H - P * 2)]);
  const line = pts.map(([x, y], i) => `${i ? 'L' : 'M'}${x.toFixed(1)} ${y.toFixed(1)}`).join(' ');
  const area = `${line} L${pts[pts.length - 1][0].toFixed(1)} ${H} L${P} ${H} Z`;
  const topInvite = INVITES[0][1];
  const kpis = [
    ['Members', '12,847', '+1,007 vs last 30\u00a0days'],
    ['Joined', '1,214', '+18% vs last 30\u00a0days'],
    ['Spam removed', '1,392', '96% within 10 s'],
    ['Active today', '2,306', '18% of members'],
  ];
  return (
    <Box sx={{ p: { xs: 2, md: 3 } }}>
      <Grid container spacing={0} sx={{ mb: 3 }}>
        {kpis.map(([label, value, delta], i) => (
          <Grid item xs={6} md={3} key={label} sx={{ py: 1.5, pl: { md: i ? 3 : 0 }, borderLeft: { md: i ? `1px solid ${PALETTE.border1}` : 'none' } }}>
            <Typography sx={{ fontSize: 13, color: 'text.secondary' }}>{label}</Typography>
            <Typography data-figure sx={{ fontSize: { xs: 22, md: 28 }, fontWeight: 500, lineHeight: 1.2, mt: 0.5, fontVariantNumeric: 'tabular-nums' }}>{value}</Typography>
            <Typography sx={{ ...mono, fontSize: 12, color: i < 2 ? PALETTE.green : 'text.disabled', mt: 0.5 }}>{delta}</Typography>
          </Grid>
        ))}
      </Grid>
      <Grid container spacing={3}>
        <Grid item xs={12} md={8}>
          <Box sx={{ border: `1px solid ${PALETTE.border1}`, borderRadius: '12px', p: 2, bgcolor: PALETTE.bg1 }}>
            <Box sx={{ display: 'flex', justifyContent: 'space-between', mb: 1.5 }}>
              <Typography sx={{ fontSize: 14, fontWeight: 500 }}>Member growth</Typography>
              <Typography sx={{ ...mono, fontSize: 12, color: 'text.disabled' }}>last 30 days</Typography>
            </Box>
            <Box component="svg" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" sx={{ width: '100%', height: { xs: 140, md: 220 }, display: 'block' }} aria-hidden="true">
              <defs>
                <linearGradient id="lpArea" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0" stopColor={PALETTE.blue} stopOpacity="0.22" />
                  <stop offset="1" stopColor={PALETTE.blue} stopOpacity="0" />
                </linearGradient>
              </defs>
              {[0.25, 0.5, 0.75].map((f) => <line key={f} x1="0" x2={W} y1={H * f} y2={H * f} stroke={PALETTE.border1} strokeWidth="1" vectorEffect="non-scaling-stroke" />)}
              <path d={area} fill="url(#lpArea)" />
              <path d={line} fill="none" stroke={PALETTE.blue} strokeWidth="2" vectorEffect="non-scaling-stroke" strokeLinejoin="round" />
            </Box>
            <Box sx={{ display: 'flex', justifyContent: 'space-between', mt: 1 }}>
              {['Oct 29', 'Nov 6', 'Nov 14', 'Nov 22', 'Nov 27'].map((d) => <Typography key={d} sx={{ ...mono, fontSize: 11, color: 'text.disabled' }}>{d}</Typography>)}
            </Box>
          </Box>
        </Grid>
        <Grid item xs={12} md={4}>
          <Box sx={{ border: `1px solid ${PALETTE.border1}`, borderRadius: '12px', p: 2, bgcolor: PALETTE.bg1, height: '100%' }}>
            <Typography sx={{ fontSize: 14, fontWeight: 500, mb: 2 }}>Joins by invite link</Typography>
            <Stack spacing={1.75}>
              {INVITES.map(([name, n], i) => (
                <Box key={name}>
                  <Box sx={{ display: 'flex', justifyContent: 'space-between', mb: 0.75 }}>
                    <Typography sx={{ ...mono, fontSize: 12, color: 'text.secondary' }}>{name}</Typography>
                    <Typography sx={{ ...mono, fontSize: 12 }}>{n}</Typography>
                  </Box>
                  <Box sx={{ height: 4, borderRadius: 2, bgcolor: 'rgba(236,236,238,0.06)' }}>
                    <Box sx={{ height: 4, borderRadius: 2, width: `${(n / topInvite) * 100}%`, bgcolor: i === 0 ? PALETTE.blue : '#4a4b52' }} />
                  </Box>
                </Box>
              ))}
            </Stack>
          </Box>
        </Grid>
      </Grid>
    </Box>
  );
}

// ── Live platform numbers: four figures under a lit rim, only real ones ───────

function formatStat(n) {
  if (n >= 1_000_000) return (n / 1_000_000).toFixed(1).replace(/\.0$/, '') + 'M';
  if (n >= 10_000) return (n / 1_000).toFixed(1).replace(/\.0$/, '') + 'K';
  return n.toLocaleString('en-US');
}

function LivePlatformStats({ stats, statsLoading, proofKeys }) {
  const allCards = [
    { key: 'members', proofKey: 'members_protected', target: stats?.total_members ?? null, label: 'Members tracked', sub: 'across all groups' },
    { key: 'mod', proofKey: 'moderation_actions', target: stats?.total_mod_actions ?? null, label: 'Moderation actions', sub: 'spam removals, bans and mutes' },
    { key: 'new_members', proofKey: 'new_members_week', target: stats?.new_members_this_week ?? null, label: 'New members this week', sub: 'joined groups run by Telegizer' },
    { key: 'groups', proofKey: 'groups_managed', target: stats?.groups_managed ?? stats?.total_groups ?? null, label: 'Groups managed', sub: 'using Telegizer right now' },
    { key: 'groups_ever', proofKey: 'groups_ever', target: stats?.groups_ever ?? null, label: 'Groups served, all time', sub: 'every group that has used it' },
    { key: 'official', proofKey: 'official_groups', target: stats?.official_groups ?? null, label: 'Groups on the shared bot', sub: 'using @telegizer_bot' },
    { key: 'bots', proofKey: 'custom_bots_created', target: stats?.custom_bots ?? null, label: 'Custom bots created', sub: 'private bots built on Telegizer' },
  ];
  // The admin's Public/Private switches decide which counters visitors see.
  // proofKeys: array = known, undefined = still loading (show skeleton cards),
  // null = the proof endpoint failed with no cache (keep the old show-all behaviour).
  const cards = Array.isArray(proofKeys) ? allCards.filter((c) => proofKeys.includes(c.proofKey)) : allCards;
  const shown = cards.slice(0, 4);
  if (!shown.length) return null;

  return (
    <Box component="section" id="proof" sx={{ borderTop: `1px solid ${PALETTE.border1}`, bgcolor: PALETTE.bg1, py: { xs: 9, md: '90px' } }}>
      <Container maxWidth="lg" sx={{ px: { xs: 2.5, sm: 4 } }}>
        <Reveal sx={{ maxWidth: 560, mx: 'auto', textAlign: 'center' }}>
          <Label>live · from the Telegizer database</Label>
          <H2 sx={{ mt: 1.5 }}>Real groups, real numbers</H2>
        </Reveal>
        <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: 'repeat(2, 1fr)', md: `repeat(${shown.length}, 1fr)` }, gap: 2, maxWidth: 1100, mx: 'auto', mt: { xs: 5, md: 6 } }}>
          {shown.map((c, i) => (
            <Reveal key={c.key} delay={i * 0.13} sx={{
              position: 'relative', overflow: 'hidden', p: '28px 22px', borderRadius: '20px', bgcolor: PALETTE.bg2, border: `1px solid ${PALETTE.border1}`,
              '&::before': { content: '""', position: 'absolute', left: 0, right: 0, top: 0, height: 4, bgcolor: PALETTE.blue },
            }}>
              {statsLoading && c.target == null ? (
                <Skeleton variant="text" width={110} height={52} sx={{ bgcolor: 'rgba(236,236,238,0.06)' }} />
              ) : (
                <Typography data-figure sx={{ fontSize: 'clamp(2.2rem, 4vw, 3rem)', fontWeight: 500, lineHeight: 1, letterSpacing: '-0.04em', fontVariantNumeric: 'tabular-nums' }}>
                  {c.target != null ? formatStat(c.target) : '—'}
                </Typography>
              )}
              <Typography sx={{ fontSize: 15, fontWeight: 600, mt: 1.5 }}>{c.label}</Typography>
              <Typography sx={{ fontSize: 13, color: 'text.secondary', mt: 0.25 }}>{c.sub}</Typography>
            </Reveal>
          ))}
        </Box>
        {cards.length > 4 && (
          <Stack direction="row" spacing={3} useFlexGap flexWrap="wrap" justifyContent="center" sx={{ mt: 4 }}>
            {cards.slice(4).map((c) => (
              <Typography key={c.key} sx={{ ...mono, fontSize: '0.8125rem', color: 'text.secondary' }}>
                {statsLoading || c.target == null ? '—' : c.target.toLocaleString('en-US')} <Box component="span" sx={{ color: 'text.disabled' }}>{c.label.toLowerCase()}</Box>
              </Typography>
            ))}
          </Stack>
        )}
      </Container>
    </Box>
  );
}

// ── The morning report ───────────────────────────────────────────────────────

const REPORT_QUESTIONS = [
  ['Which invite link brought people in?', 'twitter-bio · 412 joins'],
  ['How much spam did the bot remove?', '1,392 · 96% within 10 s'],
  ['Is the group still growing?', '+1,007 members in 30 days'],
];

function MorningReport() {
  return (
    <Box component="section" id="report" sx={{ borderTop: `1px solid ${PALETTE.border1}`, py: { xs: 10, md: 14 } }}>
      <Container maxWidth="lg" sx={{ px: { xs: 2.5, sm: 4 } }}>
        <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: '5fr 7fr' }, gap: { xs: 5, md: 8 }, alignItems: 'center' }}>
          <Reveal>
            <Label>the morning after · Pro</Label>
            <H2 sx={{ mt: 1.5, maxWidth: 440 }}>A report is waiting when you come back</H2>
            <Typography color="text.secondary" sx={{ mt: 2, fontSize: '1rem', lineHeight: 1.6, maxWidth: 440 }}>
              Group analytics answers the questions you would otherwise scroll the chat for.
            </Typography>
            <Box component="dl" sx={{ m: 0, mt: 4, borderTop: `1px solid ${PALETTE.border1}` }}>
              {REPORT_QUESTIONS.map(([q, a]) => (
                <Box key={q} sx={{ py: 2, borderBottom: `1px solid ${PALETTE.border1}` }}>
                  <Typography component="dt" sx={{ fontSize: 15, fontWeight: 500 }}>{q}</Typography>
                  <Typography component="dd" sx={{ ...mono, m: 0, mt: 0.5, fontSize: 13, color: PALETTE.blueLt }}>{a}</Typography>
                </Box>
              ))}
            </Box>
          </Reveal>
          <Reveal delay={0.1}>
            {/* The real analytics screen, fading at its foot */}
            <Box aria-hidden="true" sx={{
              borderRadius: '16px', border: `1px solid ${PALETTE.border2}`, overflow: 'hidden', bgcolor: PALETTE.bg2,
              maxHeight: { xs: 520, md: 560 },
              maskImage: 'linear-gradient(to bottom, #000 72%, transparent)', WebkitMaskImage: 'linear-gradient(to bottom, #000 72%, transparent)',
            }}>
              <Box sx={{ height: 40, display: 'flex', alignItems: 'center', gap: 0.75, px: 2, borderBottom: `1px solid ${PALETTE.border1}` }}>
                {[0, 1, 2].map((d) => <Box key={d} sx={{ width: 10, height: 10, borderRadius: '50%', bgcolor: PALETTE.bg4 }} />)}
                <Typography sx={{ ...mono, fontSize: 12, color: 'text.disabled', ml: 1.5 }}>Base builders · Analytics</Typography>
              </Box>
              <AnalyticsPreview />
            </Box>
            <Typography sx={{ ...mono, fontSize: 12, color: 'text.disabled', mt: 1 }}>{tie('Example data, same layout as the group analytics page')}</Typography>
          </Reveal>
        </Box>
      </Container>
    </Box>
  );
}

// ── Pricing: three equal cards, Pro turned light ─────────────────────────────

function Pricing() {
  const navigate = useNavigate();
  return (
    <Box component="section" id="pricing" sx={{ borderTop: `1px solid ${PALETTE.border1}`, py: { xs: 10, md: '100px' } }}>
      <Container maxWidth="lg" sx={{ px: { xs: 2.5, sm: 4 } }}>
        <Box sx={{ maxWidth: 1120, mx: 'auto' }}>
          <Reveal sx={{ textAlign: 'center' }}>
            <Label>pricing</Label>
            <H2 sx={{ mt: 1.75 }}>Start free.<br />Upgrade when the group grows.</H2>
            <Typography color="text.secondary" sx={{ mt: 1.75, fontSize: '1rem', lineHeight: 1.6, maxWidth: 520, mx: 'auto' }}>
              Every new account gets 14 days of Pro. Pay in USDT, BTC, ETH or 300+ other coins. Plans never renew on their own.
            </Typography>
          </Reveal>
          <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: 'repeat(3, 1fr)' }, gap: '22px', mt: { xs: 5, md: '44px' }, alignItems: 'stretch' }}>
            {PLANS.map((p, i) => {
              const hot = p.popular;
              const ink = hot ? '#111214' : 'text.primary';
              return (
                <Reveal key={p.name} delay={[0, 0.17, 0.26][i]} sx={{
                  position: 'relative', display: 'flex', flexDirection: 'column', p: '32px 28px', borderRadius: '24px',
                  // Stacked on a phone, the plan put forward comes first instead of second.
                  order: { xs: hot ? -1 : 0, md: 0 },
                  bgcolor: hot ? PALETTE.text1 : PALETTE.bg1, border: `1px solid ${hot ? PALETTE.text1 : PALETTE.border1}`,
                  boxShadow: hot ? '0 30px 60px -24px rgba(0,0,0,.6)' : 'none', color: ink,
                }}>
                  {hot && (
                    <Typography component="span" sx={{ position: 'absolute', top: -12, left: '50%', transform: 'translateX(-50%)', px: '14px', py: '5px', borderRadius: 999, bgcolor: PALETTE.blue, color: '#0f1012', fontSize: 12, fontWeight: 600, whiteSpace: 'nowrap' }}>
                      Most popular
                    </Typography>
                  )}
                  <Typography component="h3" sx={{ fontSize: 19, lineHeight: 1.5, fontWeight: 600, letterSpacing: '-0.02em', color: ink }}>{p.name}</Typography>
                  <Typography sx={{ mt: 0.75, fontSize: 13.5, lineHeight: 1.5, color: hot ? 'rgba(17,18,20,.68)' : 'text.secondary', minHeight: { md: 40 } }}>{p.for}</Typography>
                  <Box sx={{ display: 'flex', alignItems: 'flex-end', gap: '3px', mt: 2.5 }}>
                    <Typography component="span" sx={{ mb: '7px', fontSize: 22, lineHeight: '33px', fontWeight: 600, color: ink }}>$</Typography>
                    <Typography data-figure component="span" sx={{ fontSize: 46, lineHeight: '41.4px', fontWeight: 600, letterSpacing: '-0.04em', fontVariantNumeric: 'tabular-nums', color: ink }}>{p.price}</Typography>
                    <Typography component="span" sx={{ mb: '7px', ml: 0.5, fontSize: 14, lineHeight: '21px', color: hot ? 'rgba(17,18,20,.68)' : 'text.secondary' }}>{p.unit}</Typography>
                  </Box>
                  <Typography sx={{ ...mono, mt: 1, fontSize: 12, lineHeight: '18px', color: hot ? 'rgba(17,18,20,.62)' : 'text.disabled' }}>{p.terms}</Typography>
                  <Typography sx={{ ...mono, mt: 3, fontSize: 11.5, color: hot ? 'rgba(17,18,20,.62)' : 'text.disabled' }}>What’s included</Typography>
                  <Box component="ul" sx={{ listStyle: 'none', p: 0, m: 0, mt: 1.25, display: 'flex', flexDirection: 'column', gap: '10px', flex: 1 }}>
                    {p.features.map((f) => (
                      <Box component="li" key={f} sx={{ display: 'flex', alignItems: 'flex-start', gap: 1, fontSize: 14, lineHeight: '20px', color: hot ? '#1d1e22' : 'text.primary' }}>
                        <Check sx={{ fontSize: 16, mt: '2px', color: hot ? PALETTE.blueDk : 'text.secondary' }} />{f}
                      </Box>
                    ))}
                  </Box>
                  <Button
                    fullWidth size="large"
                    variant={hot ? 'contained' : 'outlined'}
                    onClick={() => navigate(p.to)}
                    sx={{
                      mt: 3, py: '12px',
                      ...(hot ? {
                        bgcolor: '#111214', color: PALETTE.text1, boxShadow: 'none',
                        '@media (hover: hover)': { '&:hover': { bgcolor: '#26272b', boxShadow: 'none' } },
                      } : {}),
                    }}
                  >
                    {p.cta}
                  </Button>
                </Reveal>
              );
            })}
          </Box>
          <Typography sx={{ mt: 3.5, textAlign: 'center', fontSize: 13.5, fontWeight: 500, color: 'text.secondary' }}>
            14-day money-back guarantee on your first purchase · no auto-renew · every account starts with 14 days of Pro
          </Typography>
          <Typography sx={{ mt: 1.5, textAlign: 'center', fontSize: 14, color: 'text.secondary' }}>
            Comparing plans in detail?{' '}
            <Link component={RouterLink} to="/pricing" sx={{ fontWeight: 600, color: 'text.primary', textUnderlineOffset: '3px', textDecorationThickness: '1px' }}>See the full pricing page</Link>
          </Typography>
        </Box>
      </Container>
    </Box>
  );
}

// Injected by vite.config.mjs (same value in the client and pre-render builds).
// eslint-disable-next-line no-undef
const BUILD_YEAR = typeof __BUILD_YEAR__ !== 'undefined' ? __BUILD_YEAR__ : new Date().getFullYear();
const STATS_CACHE_KEY = 'telegizer_platform_stats_v1';
const PROOF_KEYS_CACHE_KEY = 'telegizer_public_proof_keys_v1';
function loadCachedProofKeys() {
  try {
    const raw = JSON.parse(localStorage.getItem(PROOF_KEYS_CACHE_KEY) || 'null');
    return Array.isArray(raw) ? raw : undefined;
  } catch { return undefined; }
}
// NOTE: no fabricated fallback numbers here. If we have no real data (no cache,
// API down) the entire section is hidden rather than showing invented stats.
function loadCachedStats() {
  try {
    const raw = localStorage.getItem(STATS_CACHE_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch { return null; }
}

const FOOTER_COLS = [
  ['Product', [['Tools', '#features'], ['Setup', '#setup'], ['Pricing', '/pricing'], ['Questions', '#faq']]],
  ['Family', [['Echo', '/echo'], ['Guildizer', '/guildizer-landing']]],
  ['Company', [['Blog', '/blog'], ['About', '/about'], ['Contact', '/contact'], ['Log in', '/login'], ['Register', '/register']]],
  ['Legal', [['Terms', '/terms'], ['Privacy', '/privacy'], ['Acceptable use', '/acceptable-use']]],
];

function FooterLink({ to, children }) {
  const sx = { display: 'inline-block', py: 0.5, color: 'text.secondary', fontSize: 14, textDecoration: 'none', transition: 'color .2s', '@media (hover: hover)': { '&:hover': { color: 'text.primary' } } };
  if (to.startsWith('#') || to === '/blog') return <Link href={to} sx={sx}>{children}</Link>;
  return <Link component={RouterLink} to={to} sx={sx}>{children}</Link>;
}

// ── Page ─────────────────────────────────────────────────────────────────────

export default function Landing() {
  usePageMeta();
  const navigate = useNavigate();
  let token = null;
  try { token = typeof window !== 'undefined' ? localStorage.getItem('token') : null; } catch { /* storage blocked */ }
  // Build year first (matches the pre-rendered HTML for hydration), then the real year after mount.
  const [year, setYear] = useState(BUILD_YEAR);
  useEffect(() => { setYear(new Date().getFullYear()); }, []);

  // Cached numbers are read after mount, not during the first render: the build-time pre-render has no
  // localStorage, and the first browser render must match it for hydration (see src/index.jsx).
  const [platformStats, setPlatformStats] = useState(null);
  const [statsLoading, setStatsLoading] = useState(true);
  const [proofKeys, setProofKeys] = useState(undefined);
  useEffect(() => {
    setPlatformStats((cur) => cur ?? loadCachedStats());
    setProofKeys((cur) => (cur === undefined ? loadCachedProofKeys() : cur));
  }, []);

  useEffect(() => {
    let cancelled = false;
    // Fetch the numbers and the admin's public/private choices together so the
    // counters never flash in and then disappear.
    Promise.allSettled([analyticsApi.getPlatformStats(), analyticsApi.getPublicProof()])
      .then(([stats, proof]) => {
        if (cancelled) return;
        if (stats.status === 'fulfilled') {
          const data = stats.value.data;
          if (data && typeof data.total_members === 'number') {
            setPlatformStats(data);
            try { localStorage.setItem(STATS_CACHE_KEY, JSON.stringify(data)); } catch { /* quota */ }
          }
        } else if (process.env.NODE_ENV !== 'production') {
          console.warn('[platform-stats] fetch failed, using cached data if any:', stats.reason?.message);
        }
        // platformStats stays at cached value or null (section hidden) — never fabricated
        if (proof.status === 'fulfilled' && Array.isArray(proof.value.data?.metrics)) {
          const keys = proof.value.data.metrics.map((m) => m.key);
          setProofKeys(keys);
          try { localStorage.setItem(PROOF_KEYS_CACHE_KEY, JSON.stringify(keys)); } catch { /* quota */ }
        } else {
          setProofKeys((prev) => (prev === undefined ? null : prev)); // keep cache; else show all
        }
        setStatsLoading(false);
      });
    return () => { cancelled = true; };
  }, []);

  // Deep link (/#proof): the section mounts after stats load, so the browser's own
  // hash scroll misses it. Scroll once it exists.
  useEffect(() => {
    if (statsLoading || window.location.hash !== '#proof') return;
    document.getElementById('proof')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }, [statsLoading]);

  // A counter is shown when its proof metric is public (or the choice is unknown).
  const showProof = (key) => !Array.isArray(proofKeys) || proofKeys.includes(key);
  const liveGroups = platformStats?.groups_managed;
  const showLiveLine = liveGroups > 0 && showProof('groups_managed');

  const [menuAt, setMenuAt] = useState(null);
  const go = (to) => { setMenuAt(null); if (to.startsWith('#')) window.location.hash = to; else navigate(to); };
  const navLink = { color: 'text.secondary', fontSize: '0.875rem', px: 1.5, minWidth: 0, '&:hover': { color: 'text.primary', bgcolor: 'transparent' } };

  return (
    <Box sx={{ minHeight: '100vh', bgcolor: 'background.default', overflowX: 'clip' }}>

      {/* ── Nav ── */}
      <AppBar position="sticky" elevation={0} sx={{ bgcolor: PALETTE.bg0 }}>
        <Toolbar sx={{ maxWidth: 1200, mx: 'auto', width: '100%', px: { xs: 2.5, sm: 4 }, minHeight: { xs: 56, sm: 64 } }}>
          <Box sx={{ flexGrow: 1, display: 'flex' }}>
            <Box component="a" href="/" aria-label="Telegizer home" sx={{ display: 'inline-flex' }}><TelegizerLogo size="md" /></Box>
          </Box>
          <Stack direction="row" spacing={0.5} sx={{ display: { xs: 'none', md: 'flex' }, mr: 2 }}>
            <Button href="#features" sx={navLink}>Tools</Button>
            <Button onClick={() => navigate('/pricing')} sx={navLink}>Pricing</Button>
            <Button href="#faq" sx={navLink}>FAQ</Button>
          </Stack>
          {token ? (
            <Button variant="contained" onClick={() => navigate('/dashboard')}>Dashboard</Button>
          ) : (
            <Stack direction="row" spacing={1} alignItems="center">
              <Button onClick={() => navigate('/login')} sx={{ ...navLink, display: { xs: 'none', sm: 'inline-flex' } }}>Log in</Button>
              <Button variant="contained" onClick={() => navigate('/register')}>Start free<Box component="span" sx={{ display: { xs: 'none', sm: 'inline' } }}>&nbsp;forever</Box></Button>
            </Stack>
          )}
          {/* Phones: the three page links (and Log in) live behind one button. */}
          <IconButton
            aria-label="Menu"
            aria-controls="landing-menu"
            aria-haspopup="menu"
            aria-expanded={Boolean(menuAt)}
            onClick={(e) => setMenuAt(menuAt ? null : e.currentTarget)}
            sx={{ display: { xs: 'inline-flex', md: 'none' }, ml: 1, mr: -1, width: 40, height: 40, borderRadius: '8px', color: 'text.primary' }}
          >
            {menuAt ? <CloseRounded /> : <MenuRounded />}
          </IconButton>
          <Menu
            id="landing-menu"
            anchorEl={menuAt}
            open={Boolean(menuAt)}
            onClose={() => setMenuAt(null)}
            anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}
            transformOrigin={{ vertical: 'top', horizontal: 'right' }}
            slotProps={{ paper: { sx: { mt: 1, minWidth: 200, bgcolor: PALETTE.bg2, border: `1px solid ${PALETTE.border1}`, borderRadius: '12px' } } }}
          >
            {[['Tools', '#features'], ['Pricing', '/pricing'], ['FAQ', '#faq'], ...(token ? [] : [['Log in', '/login']])].map(([label, to]) => (
              <MenuItem key={label} onClick={() => go(to)} sx={{ minHeight: 44, fontSize: 15 }}>{label}</MenuItem>
            ))}
          </Menu>
        </Toolbar>
      </AppBar>

      <Box component="main">
        {/* ── Hero: one evening, the raid struck out ── */}
        <StoryHero
          story={TELEGIZER_STORY}
          active="telegram:group"
          eyebrow="Telegram group protection and growth"
          title={<>Raids, scams and spam. <Em>Gone</Em> in under a second.</>}
          sub={tie('Telegizer verifies new members, answers questions with AI and runs quest campaigns with wallet checks, all under your own bot’s name.')}
          primary={{ label: 'Protect my group, free', to: '/register' }}
          secondary={{ label: 'See pricing', to: '/pricing' }}
          note="Free plan · 14-day Pro trial · No card"
          extra={showLiveLine && (
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mt: { xs: 2, sm: 1.5 }, justifyContent: { xs: 'center', sm: 'flex-start' } }}>
              <Box sx={{ width: 6, height: 6, borderRadius: '50%', bgcolor: PALETTE.green, flexShrink: 0 }} />
              {/* Members first: a big member count persuades more than a small group count. */}
              <Typography sx={{ fontSize: '0.875rem', color: 'text.secondary' }}>
                {showProof('members_protected') && platformStats.total_members ? (
                  <><Box component="span" sx={{ color: 'text.primary', fontWeight: 500, fontVariantNumeric: 'tabular-nums' }}>Protecting {platformStats.total_members.toLocaleString('en-US')} members</Box> across {liveGroups.toLocaleString('en-US')} groups</>
                ) : (
                  <>Running in <Box component="span" sx={{ color: 'text.primary', fontWeight: 500, fontVariantNumeric: 'tabular-nums' }}>{liveGroups.toLocaleString('en-US')} groups</Box></>
                )}
              </Typography>
            </Box>
          )}
        />

        {/* ── Live numbers — only rendered with real data (cache or live API) ── */}
        {(platformStats || statsLoading) && (
          <LivePlatformStats stats={platformStats} statsLoading={statsLoading} proofKeys={proofKeys} />
        )}

        {/* ── The tools, each acting in the chat ── */}
        <OnDuty />

        {/* ── The morning report ── */}
        <MorningReport />

        {/* ── Setup ── */}
        <SetupSteps />

        {/* ── Testimonials: only real, named quotes. Hidden until TESTIMONIALS has entries. ── */}
        {TESTIMONIALS.length > 0 && (
          <Box component="section" sx={{ borderTop: `1px solid ${PALETTE.border1}`, py: { xs: 10, md: 14 } }}>
            <Container maxWidth="lg" sx={{ px: { xs: 2.5, sm: 4 } }}>
              <Label>from group admins</Label>
              <H2 sx={{ mt: 1.5, mb: 5 }}>What group admins say</H2>
              <Grid container spacing={3}>
                {TESTIMONIALS.map((t) => (
                  <Grid item xs={12} md={TESTIMONIALS.length === 2 ? 6 : 4} key={t.name}>
                    <Box component="figure" sx={{ m: 0, height: '100%', display: 'flex', flexDirection: 'column', p: 3, borderRadius: '12px', bgcolor: PALETTE.bg2, border: `1px solid ${PALETTE.border1}` }}>
                      <Typography component="blockquote" sx={{ m: 0, fontSize: '1rem', lineHeight: 1.6, flex: 1 }}>“{t.quote}”</Typography>
                      <Box component="figcaption" sx={{ mt: 3 }}>
                        <Typography sx={{ fontSize: '0.875rem', fontWeight: 500 }}>{t.name}</Typography>
                        {t.role && <Typography sx={{ fontSize: '0.8125rem', color: 'text.secondary' }}>{t.role}</Typography>}
                        {t.community && (
                          <Typography sx={{ fontSize: '0.8125rem', color: 'text.secondary' }}>
                            {t.link ? <Link href={t.link} target="_blank" rel="noopener noreferrer" sx={{ color: 'inherit' }}>{t.community}</Link> : t.community}
                          </Typography>
                        )}
                        {t.members && <Typography sx={{ ...mono, fontSize: 12, color: 'text.disabled', mt: 0.5 }}>{t.members}</Typography>}
                      </Box>
                    </Box>
                  </Grid>
                ))}
              </Grid>
            </Container>
          </Box>
        )}

        {/* ── Pricing ── */}
        <Pricing />

        {/* ── Questions ── */}
        <Questions items={FAQ} />

        {/* ── The family: two plain rows ── */}
        <Box component="section" aria-labelledby="family-title" sx={{ borderTop: `1px solid ${PALETTE.border1}`, py: { xs: 7, md: 9 } }}>
          <Container maxWidth="lg" sx={{ px: { xs: 2.5, sm: 4 } }}>
            <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: '4fr 8fr' }, gap: { xs: 3, md: 8 } }}>
              <Box>
                <Label>the telegizer family</Label>
                <Typography id="family-title" component="h2" sx={{ mt: 1.25, fontSize: { xs: 22, md: 24 }, fontWeight: 500, letterSpacing: '-0.02em', lineHeight: 1.2 }}>
                  Same team, two more places you run a community
                </Typography>
              </Box>
              <Box component="ul" sx={{ listStyle: 'none', p: 0, m: 0, borderTop: `1px solid ${PALETTE.border1}` }}>
                {PRODUCT_FAMILY.map((p) => (
                  <Box component="li" key={p.name} sx={{ borderBottom: `1px solid ${PALETTE.border1}` }}>
                    <Box component={RouterLink} to={p.to} sx={{
                      display: 'grid', gridTemplateColumns: { xs: '1fr auto', sm: '160px 1fr auto' }, alignItems: 'center', columnGap: 3, rowGap: 0.5, py: 2.5,
                      color: 'text.primary', textDecoration: 'none',
                      '& .fam-arrow': { transition: 'transform .2s cubic-bezier(.22,1,.36,1)' },
                      '@media (hover: hover)': { '&:hover .fam-arrow': { transform: 'translateX(4px)', color: PALETTE.blueLt } },
                      '&:focus-visible': { outline: `2px solid ${PALETTE.blue}`, outlineOffset: 2 },
                    }}>
                      <Box>
                        <Typography sx={{ fontSize: 17, fontWeight: 500 }}>{p.name}</Typography>
                        <Typography sx={{ ...mono, fontSize: 12, color: 'text.disabled' }}>{p.tag}</Typography>
                      </Box>
                      <Typography sx={{ gridColumn: { xs: '1 / -1', sm: 'auto' }, gridRow: { xs: 2, sm: 'auto' }, fontSize: 15, color: 'text.secondary' }}>{p.desc}</Typography>
                      <ArrowForward className="fam-arrow" sx={{ fontSize: 20, color: 'text.secondary', gridColumn: { xs: 2, sm: 3 }, gridRow: 1 }} />
                    </Box>
                  </Box>
                ))}
              </Box>
            </Box>
          </Container>
        </Box>

        {/* ── Closing: a dark band under one falling glow ── */}
        <Box component="section" aria-labelledby="close-title" sx={{ position: 'relative', overflow: 'hidden', textAlign: 'center', bgcolor: '#0a0b0c', borderTop: `1px solid ${PALETTE.border1}`, px: { xs: 2.5, sm: 4 }, py: { xs: 11, md: 12 } }}>
          <Box aria-hidden="true" sx={{
            position: 'absolute', left: '50%', top: -208, width: 760, maxWidth: '140vw', height: 520, transform: 'translateX(-50%)', pointerEvents: 'none',
            background: 'radial-gradient(50% 50%, rgba(74,159,245,.24) 0%, rgba(74,159,245,.08) 46%, rgba(0,0,0,0) 100%)', filter: 'blur(22px)',
          }} />
          <Box sx={{ position: 'relative', maxWidth: 720, mx: 'auto' }}>
            <Label sx={{ color: 'rgba(236,236,238,.5)' }}>free plan · no card · no time limit</Label>
            <Typography id="close-title" component="h2" sx={{ mt: 2, fontSize: 'clamp(2rem, 3.4vw, 2.9rem)', lineHeight: 1.08, fontWeight: 500, letterSpacing: '-0.03em', textWrap: 'balance' }}>
              Give your group a moderator<br />that never logs off
            </Typography>
            <Typography sx={{ maxWidth: 480, mx: 'auto', mt: 2, textWrap: 'pretty', fontSize: 16.5, lineHeight: 1.6, color: 'rgba(236,236,238,.66)' }}>
              Connect it tonight. The next raid is struck out while you sleep.
            </Typography>
            <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.75} justifyContent="center" alignItems="center" sx={{ mt: 4 }}>
              <Button variant="contained" size="large" onClick={() => navigate('/register')} endIcon={<ArrowForward />} sx={{ px: '30px', py: '13px', whiteSpace: 'nowrap' }}>
                Protect my group, free
              </Button>
              <Button variant="outlined" size="large" onClick={() => navigate('/pricing')} sx={{ px: '30px', py: '13px', whiteSpace: 'nowrap', color: 'rgba(236,236,238,.85)', borderColor: 'rgba(236,236,238,.22)', '@media (hover: hover)': { '&:hover': { bgcolor: 'rgba(236,236,238,.08)', borderColor: 'rgba(236,236,238,.3)' } } }}>
                See pricing
              </Button>
            </Stack>
            <Typography sx={{ mt: 2.5, fontSize: 13, color: 'rgba(236,236,238,.58)' }}>Every new account starts with 14 days of Pro.</Typography>
          </Box>
        </Box>
      </Box>

      {/* ── Footer ── */}
      <Box component="footer" sx={{ borderTop: `1px solid ${PALETTE.border1}`, pt: { xs: 7, md: 9 }, pb: 5, bgcolor: PALETTE.bg1 }}>
        <Container maxWidth="lg" sx={{ px: { xs: 2.5, sm: 4 } }}>
          <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr 1fr', md: '2fr repeat(4, 1fr)' }, gap: { xs: 4, md: 4 } }}>
            <Box sx={{ gridColumn: { xs: '1 / -1', md: 'auto' } }}>
              <TelegizerLogo size="sm" />
              <Typography sx={{ fontSize: 14, color: 'text.secondary', mt: 1.5, maxWidth: 280, lineHeight: 1.55 }}>
                A bot that moderates, welcomes and reports on your Telegram group while you are away.
              </Typography>
            </Box>
            {FOOTER_COLS.map(([title, links]) => (
              <Box key={title} component="nav" aria-label={title}>
                <Typography sx={{ ...mono, fontSize: 12, color: 'text.disabled', mb: 1.25 }}>{title.toLowerCase()}</Typography>
                <Box component="ul" sx={{ listStyle: 'none', p: 0, m: 0 }}>
                  {links.map(([label, to]) => <li key={label}><FooterLink to={to}>{label}</FooterLink></li>)}
                </Box>
              </Box>
            ))}
          </Box>
          <Typography sx={{ ...mono, fontSize: 12, color: 'text.disabled', mt: 7, pt: 3, borderTop: `1px solid ${PALETTE.border1}` }}>
            © {year} Telegizer
          </Typography>
        </Container>
      </Box>
    </Box>
  );
}
