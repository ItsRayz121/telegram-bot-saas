import React from 'react';
import { useScrollReveal } from '../hooks/useScrollReveal';
import {
  Box, AppBar, Toolbar, Typography, Button, Card, CardContent,
  Grid, Chip, Container, Stack, Avatar,
  Accordion, AccordionSummary, AccordionDetails,
} from '@mui/material';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import {
  Shield, Schedule, BarChart, People, CheckCircle,
  AutoAwesome, Bolt, Warning, TrendingDown, AccessTime,
  ArrowForward, CurrencyBitcoin, Lock, Telegram, Forum, SmartToy, Close,
} from '@mui/icons-material';
import StoryHero, { Em } from '../components/story/StoryHero';
import { GUILDIZER_STORY } from '../components/story/stories';
import { useNavigate } from 'react-router-dom';
import usePageMeta from '../hooks/usePageMeta';

const ACCENT = '#5865F2'; // Discord blurple

const PAIN_POINTS = [
  {
    icon: <Lock fontSize="large" />,
    title: 'A raid or nuke can wipe your server',
    desc: 'Mass-join raids, deleted channels, and a single compromised admin can destroy months of work in minutes.',
  },
  {
    icon: <Warning fontSize="large" />,
    title: 'Scams slip past Discord\'s defaults',
    desc: 'Fake Nitro links, phishing DMs, and bot spam flood your channels faster than your mods can react.',
  },
  {
    icon: <TrendingDown fontSize="large" />,
    title: 'Engagement fizzles after the hype',
    desc: 'Without roles, levels, and reasons to return, members lurk for a day and then go silent.',
  },
  {
    icon: <AccessTime fontSize="large" />,
    title: 'You\'re moderating instead of building',
    desc: 'Every welcome, every role, every ban — handled by you, around the clock, by hand.',
  },
];

// Before → After (BAB framework). Same server, same admin — minus the manual grind.
const BEFORE_AFTER = {
  before: [
    'One raid can wipe months of work',
    'Scam links slip past Discord\'s defaults',
    'You assign every role by hand',
    'Members lurk for a day, then go silent',
    'You moderate instead of build',
  ],
  after: [
    'Anti-Nuke locks down attacks instantly',
    'AutoMod scrubs scams and spam 24/7',
    'Self-roles let members pick their own',
    'Leveling & XP keep people coming back',
    'Automation runs it — you grow the server',
  ],
};

const FEATURES = [
  {
    icon: <Shield fontSize="large" />,
    title: 'AutoMod — Set it. Forget it.',
    desc: 'Auto-remove spam, invite links, slurs, and walls of text. Warn → mute → ban automatically. Your server stays clean 24/7.',
    badge: 'Most Used', badgeColor: 'warning', plan: 'Free',
  },
  {
    icon: <Lock fontSize="large" />,
    title: 'Anti-Nuke Guard',
    desc: 'Catches mass bans, mass deletions, webhook floods and admin permissions being handed out, then removes the attacker’s roles.',
    plan: 'Free',
  },
  {
    icon: <People fontSize="large" />,
    title: 'Self-Roles & Reaction Roles',
    desc: 'Let members pick their own roles from buttons or reactions — no manual assignment, no role clutter.',
    plan: 'Free',
  },
  {
    icon: <Bolt fontSize="large" />,
    title: 'Leveling & Voice XP',
    desc: 'Reward active chatters and voice users with XP, levels, and automatic role rewards.',
    plan: 'Free',
  },
  {
    icon: <Forum fontSize="large" />,
    title: 'Tickets & Support Threads',
    desc: 'Members open private ticket threads from a panel; your staff get a full transcript when the ticket closes.',
    badge: 'Pro', badgeColor: 'primary', plan: 'Pro', planColor: 'primary',
  },
  {
    icon: <AutoAwesome fontSize="large" />,
    title: 'Starboard',
    desc: 'The best messages get pinned to a starboard automatically once they hit your reaction threshold.',
    plan: 'Free',
  },
  {
    icon: <CheckCircle fontSize="large" />,
    title: 'Welcome & Onboarding',
    desc: 'Greet new members, assign starter roles, and DM the rules — automatically, the moment they join.',
    plan: 'Free',
  },
  {
    icon: <BarChart fontSize="large" />,
    title: 'Server Analytics',
    desc: 'Member growth, join sources, peak activity hours, and moderation stats — all in one dashboard.',
    badge: 'Pro', badgeColor: 'primary', plan: 'Pro', planColor: 'primary',
  },
  {
    icon: <Schedule fontSize="large" />,
    title: 'Scheduled & Embed Posts',
    desc: 'Compose rich embeds and auto-publish announcements on a schedule, in any timezone.',
    plan: 'Free',
  },
];

const PLANS = [
  {
    name: 'Free', price: '$0', daily: null, period: 'forever', color: 'default',
    features: ['Shared Guildizer bot', 'Unlimited servers', 'Basic moderation', 'Anti-Nuke Guard', 'Welcome messages', 'Leveling & XP'],
    cta: 'Start Free', ctaVariant: 'outlined', tier: null,
  },
  {
    name: 'Pro', price: '$9', daily: '$0.30/day', period: '/month', color: 'primary', popular: true,
    features: ['5 custom bots on Discord', 'Unlimited servers', 'Advanced AutoMod', 'Tickets', 'Analytics', 'Priority support'],
    cta: 'Get Pro', ctaVariant: 'contained', tier: 'pro',
  },
  {
    name: 'Enterprise', price: '$49', daily: '$1.63/day', period: '/month', color: 'secondary',
    features: ['5 custom bots on Discord', 'All Pro features', 'Webhook integrations', 'SLA guarantee', 'Dedicated support'],
    cta: 'Get Enterprise', ctaVariant: 'outlined', tier: 'enterprise',
  },
];

const STEPS = [
  { n: '1', title: 'Create your free account', desc: 'Email + password. Done in 30 seconds.' },
  { n: '2', title: 'Click "Add to Discord"', desc: 'Authorize Guildizer with the permissions it needs — nothing more.' },
  { n: '3', title: 'Pick your server', desc: 'Your server appears in the dashboard automatically.' },
  { n: '4', title: 'Set your roles & channels', desc: 'Tell Guildizer your mod-log channel, mute role, and welcome channel.' },
  { n: '5', title: 'Turn on automation', desc: 'Enable AutoMod, anti-nuke, leveling, and tickets — done.' },
];

const FAQS = [
  {
    q: 'What permissions does Guildizer need?',
    a: 'The standard button asks for Administrator, so moderation, logs and anti-nuke work in every channel without setup. You can untick it on Discord’s screen: Guildizer then uses the specific permissions listed there (such as Manage Roles, Kick/Ban Members, Manage Messages and View Audit Log), and the dashboard tells you if one it needs is missing.',
  },
  {
    q: 'What does Anti-Nuke protect against?',
    a: 'It watches for destructive admin actions (mass bans, deletions, webhook floods, admin permissions being handed out) and removes the person’s elevated roles. You set the limits. It can’t act on the server owner or on anyone whose role is above Guildizer’s, so keep its role near the top.',
  },
  {
    q: 'Does one plan cover both Telegram and Discord?',
    a: 'Yes. A single Pro or Enterprise subscription unlocks paid features across Guildizer (Discord) and Telegizer (Telegram) on the same account — one plan, every platform.',
  },
  {
    q: 'What happens if I cancel or my plan expires?',
    a: 'Your bot keeps running, but paid features (tickets, analytics, etc.) become read-only. You keep all free features indefinitely and everything comes back the moment you renew.',
  },
  {
    q: 'What coins and payment methods are supported?',
    a: 'Payments are processed via NOWPayments and support USDT, BTC, ETH, BNB, SOL, and 300+ other coins. Card payments are not available at this time.',
  },
  {
    q: 'Can I run my own branded Discord bot?',
    a: 'Yes. Pro and Enterprise both include 5 custom bots on Discord, each with its own name, avatar, settings and automation.',
  },
];

const PRODUCT_FAMILY = [
  {
    icon: <Telegram fontSize="large" />, name: 'Telegizer', tag: 'Telegram groups',
    desc: 'Moderation, scheduled content, member systems, and growth analytics for your Telegram groups — all from one dashboard.',
    cta: 'Explore Telegizer', to: '/',
  },
  {
    icon: <SmartToy fontSize="large" />, name: 'Echo', tag: 'AI assistant',
    desc: 'Your personal AI assistant on Telegram — reminders, notes, tasks, smart links, and daily digests, right inside chat.',
    cta: 'Explore Echo', to: '/echo',
  },
  {
    icon: <Forum fontSize="large" />, name: 'Guildizer', tag: 'Discord servers',
    desc: 'The same automation, moderation, and growth tools — rebuilt natively for your Discord servers.',
    chip: "You're here", to: null,
  },
];

function GuildizerBrand() {
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
      <Forum sx={{ color: ACCENT }} />
      <Typography variant="h6" fontWeight={600} sx={{ letterSpacing: '-0.02em' }}>
        Guildizer
      </Typography>
    </Box>
  );
}

export default function GuildizerLanding() {
  usePageMeta(
    'Guildizer — Discord Server Management',
    'Guildizer automates Discord moderation, anti-nuke protection, self-roles, leveling, tickets, and analytics — from one dashboard. Free plan available.'
  );
  const navigate = useNavigate();
  const token = localStorage.getItem('token');

  const [painRef, painVisible] = useScrollReveal(0.08);
  const [solutionRef, solutionVisible] = useScrollReveal(0.15);
  const [babRef, babVisible] = useScrollReveal(0.1);
  const [featuresRef, featuresVisible] = useScrollReveal(0.05);
  const [stepsRef, stepsVisible] = useScrollReveal(0.1);
  const [pricingRef, pricingVisible] = useScrollReveal(0.05);
  const [faqRef, faqVisible] = useScrollReveal(0.1);
  const [familyRef, familyVisible] = useScrollReveal(0.1);
  const [ctaRef, ctaVisible] = useScrollReveal(0.15);

  const reveal = (visible, delay = 0) => ({
    opacity: visible ? 1 : 0,
    transform: visible ? 'none' : 'translateY(22px)',
    transition: `opacity 0.55s ease ${delay}ms, transform 0.55s cubic-bezier(0.22,1,0.36,1) ${delay}ms`,
  });

  return (
    <Box sx={{ minHeight: '100vh', bgcolor: 'background.default' }}>

      {/* ── Nav ── */}
      <AppBar position="sticky" elevation={0} sx={{ borderBottom: '1px solid', borderColor: 'divider', bgcolor: 'background.default' }}>
        <Toolbar sx={{ maxWidth: 1200, mx: 'auto', width: '100%', px: { xs: 2, md: 3 } }}>
          <Box sx={{ flexGrow: 1, cursor: 'pointer' }} onClick={() => navigate('/guildizer-landing')}>
            <GuildizerBrand />
          </Box>
          <Button onClick={() => navigate('/pricing')} sx={{ mr: 1, display: { xs: 'none', sm: 'inline-flex' }, color: 'text.secondary' }}>
            Pricing
          </Button>
          {token ? (
            <Button variant="contained" onClick={() => navigate('/guildizer')} >
              Dashboard
            </Button>
          ) : (
            <Stack direction="row" spacing={1}>
              <Button onClick={() => navigate('/login')} sx={{ color: 'text.secondary' }}>Log in</Button>
              <Button variant="contained" onClick={() => navigate('/register')} >
                Start free<Box component="span" sx={{ display: { xs: 'none', sm: 'inline' } }}>&nbsp;forever</Box>
              </Button>
            </Stack>
          )}
        </Toolbar>
      </AppBar>

      {/* ── Hero: the same story format as Telegizer and Echo ── */}
      <Box component="main">
      <StoryHero
        story={GUILDIZER_STORY}
        active="discord:server"
        eyebrow="Discord server protection and growth"
        title={<>Raids, scams and spam. <Em>Gone</Em> in under a second.</>}
        sub="Guildizer verifies new members, hands out roles, answers questions with AI and runs quest campaigns with wallet checks, all under your own bot’s name."
        primary={{ label: 'Protect my server, free', to: '/register' }}
        secondary={{ label: 'See pricing', to: '/pricing' }}
        note="Free plan · 14-day Pro trial · No card"
      />

      {/* ── Stats Strip ── */}
      <Box sx={{ bgcolor: '#131416', borderTop: '1px solid', borderBottom: '1px solid', borderColor: 'divider', py: 3 }}>
        <Container maxWidth="md">
          <Grid container justifyContent="center" spacing={0}>
            {[
              { value: '300+', label: 'Cryptos Accepted' },
              { value: '15+', label: 'Server Tools' },
              { value: '24/7', label: 'Always Running' },
              { value: '5 min', label: 'Setup Time' },
            ].map((s, i) => (
              <Grid item xs={6} sm={3} key={s.label} sx={{
                textAlign: 'center', py: 1.5,
                borderLeft: { xs: i % 2 !== 0 ? '1px solid' : 'none', sm: i > 0 ? '1px solid' : 'none' },
                borderTop: { xs: i >= 2 ? '1px solid' : 'none', sm: 'none' }, borderColor: 'divider',
              }}>
                <Typography variant="h4" fontWeight={500} sx={{ fontSize: { xs: '1.6rem', sm: '2rem', md: '2.125rem' } }}>{s.value}</Typography>
                <Typography variant="caption" color="text.secondary">{s.label}</Typography>
              </Grid>
            ))}
          </Grid>
        </Container>
      </Box>

      {/* ── Pain ── */}
      <Box sx={{ bgcolor: '#0f1012' }}>
        <Container maxWidth="lg" sx={{ py: { xs: 8, md: 12 } }}>
          <Box ref={painRef} sx={{ textAlign: 'center', mb: 6, ...reveal(painVisible) }}>
            <Typography variant="overline" color="text.disabled">The problem</Typography>
            <Typography variant="h4" fontWeight={500} mt={1} mb={1.5}>Running a Discord server shouldn't feel like a full-time job</Typography>
            <Typography variant="body1" color="text.secondary" sx={{ maxWidth: 560, mx: 'auto' }}>
              If you're moderating a server without automation, here's what your day looks like:
            </Typography>
          </Box>
          <Grid container spacing={3}>
            {PAIN_POINTS.map((p, i) => (
              <Grid item xs={12} sm={6} key={p.title} sx={reveal(painVisible, i * 80)}>
                <Card sx={{ height: '100%', p: { xs: 1.5, sm: 1 }, borderColor: 'divider' }}>
                  <CardContent>
                    <Box sx={{ color: 'error.main', mb: 1.5 }}>{p.icon}</Box>
                    <Typography variant="h6" fontWeight={600} mb={1}>{p.title}</Typography>
                    <Typography variant="body2" color="text.secondary" lineHeight={1.7}>{p.desc}</Typography>
                  </CardContent>
                </Card>
              </Grid>
            ))}
          </Grid>
        </Container>
      </Box>

      {/* ── Solution bridge ── */}
      <Box ref={solutionRef} sx={{ bgcolor: '#131416', borderTop: '1px solid', borderBottom: '1px solid', borderColor: 'divider', py: { xs: 6, md: 8 }, textAlign: 'center', px: 2, ...reveal(solutionVisible) }}>
        <Container maxWidth="sm">
          <Typography variant="overline" color="text.disabled">How it helps</Typography>
          <Typography variant="h4" fontWeight={500} mt={1} mb={2}>
            Replace repetitive moderation with{' '}
            <Box component="span" sx={{ color: 'inherit' }}>reliable automation</Box>
          </Typography>
          <Typography variant="body1" color="text.secondary" lineHeight={1.8}>
            Add Guildizer to your server and configure what you want automated — spam removal,
            anti-nuke, self-roles, leveling, tickets. It runs in the background so you can focus on
            your community, not the admin work.
          </Typography>
        </Container>
      </Box>

      {/* ── Before / After (BAB) ── */}
      <Box ref={babRef} sx={{ bgcolor: '#0f1012', borderBottom: '1px solid', borderColor: 'divider', py: { xs: 8, md: 11 }, ...reveal(babVisible) }}>
        <Container maxWidth="lg">
          <Box sx={{ textAlign: 'center', mb: 6 }}>
            <Typography variant="overline" color="text.disabled">The difference</Typography>
            <Typography variant="h4" fontWeight={500} mt={1} mb={1}>
              Before Guildizer vs{' '}
              <Box component="span" sx={{ color: 'inherit' }}>after</Box>
            </Typography>
            <Typography variant="body1" color="text.secondary" sx={{ maxWidth: 560, mx: 'auto' }}>
              Same server, same you — minus the manual grind.
            </Typography>
          </Box>
          <Grid container spacing={{ xs: 3, md: 0 }} alignItems="stretch" justifyContent="center">
            {/* Before */}
            <Grid item xs={12} md={5} sx={reveal(babVisible, 80)}>
              <Card sx={{ height: '100%', p: 1, borderColor: 'divider' }}>
                <CardContent>
                  <Typography variant="overline" color="text.disabled">
                    Without Guildizer
                  </Typography>
                  <Stack spacing={1.5} mt={1.5}>
                    {BEFORE_AFTER.before.map((t) => (
                      <Box key={t} sx={{ display: 'flex', alignItems: 'flex-start', gap: 1 }}>
                        <Close fontSize="small" sx={{ color: 'error.main', mt: '2px', flexShrink: 0 }} />
                        <Typography variant="body2" color="text.secondary" lineHeight={1.6}>{t}</Typography>
                      </Box>
                    ))}
                  </Stack>
                </CardContent>
              </Card>
            </Grid>
            {/* Bridge arrow */}
            <Grid item xs={12} md={2} sx={{ display: 'flex', alignItems: 'center', justifyContent: 'center', py: { xs: 1, md: 0 } }}>
              <Box sx={{
                width: 40, height: 40, borderRadius: '50%', bgcolor: '#27282d',
                display: 'flex', alignItems: 'center', justifyContent: 'center',
                transform: { xs: 'rotate(90deg)', md: 'none' },
              }}>
                <ArrowForward sx={{ color: '#fff' }} />
              </Box>
            </Grid>
            {/* After */}
            <Grid item xs={12} md={5} sx={reveal(babVisible, 160)}>
              <Card sx={{ height: '100%', p: 1, borderColor: 'divider' }}>
                <CardContent>
                  <Typography variant="overline" color="text.disabled">
                    With Guildizer
                  </Typography>
                  <Stack spacing={1.5} mt={1.5}>
                    {BEFORE_AFTER.after.map((t) => (
                      <Box key={t} sx={{ display: 'flex', alignItems: 'flex-start', gap: 1 }}>
                        <CheckCircle fontSize="small" sx={{ color: 'success.main', mt: '2px', flexShrink: 0 }} />
                        <Typography variant="body2" color="text.primary" lineHeight={1.6}>{t}</Typography>
                      </Box>
                    ))}
                  </Stack>
                </CardContent>
              </Card>
            </Grid>
          </Grid>
        </Container>
      </Box>

      {/* ── Features ── */}
      <Box sx={{ bgcolor: '#0f1012' }}>
        <Container maxWidth="lg" sx={{ py: { xs: 8, md: 12 } }}>
          <Box ref={featuresRef} sx={{ textAlign: 'center', mb: 6, ...reveal(featuresVisible) }}>
            <Typography variant="overline" color="text.disabled">Features</Typography>
            <Typography variant="h4" fontWeight={500} mt={1} mb={1}>
              One dashboard.{' '}
              <Box component="span" sx={{ color: 'inherit' }}>Full control.</Box>
            </Typography>
            <Typography variant="body1" color="text.secondary">
              Everything your server needs, built in — no extra bots, no plugins to juggle.
            </Typography>
          </Box>
          <Grid container spacing={3}>
            {FEATURES.map((f, i) => (
              <Grid item xs={12} sm={6} md={4} key={f.title} sx={reveal(featuresVisible, (i % 3) * 70)}>
                <Card sx={{ height: '100%', p: 1, position: 'relative' }}>
                  {(f.badge || f.plan) && (
                    <Box sx={{ position: 'absolute', top: 12, right: 12, display: 'flex', gap: 0.5 }}>
                      {f.badge ? (
                        <Chip label={f.badge} size="small" variant="outlined" sx={{ fontSize: 11, height: 20 }} />
                      ) : (
                        <Chip label={f.plan} size="small" variant="outlined" sx={{ fontSize: 11, height: 20 }} />
                      )}
                    </Box>
                  )}
                  <CardContent sx={{ pt: (f.badge || f.plan) ? 4.5 : 2 }}>
                    <Box sx={{ color: 'text.secondary', mb: 1.5, '& svg': { fontSize: 22 } }}>{f.icon}</Box>
                    <Typography variant="h6" fontWeight={600} mb={1}>{f.title}</Typography>
                    <Typography variant="body2" color="text.secondary" lineHeight={1.7}>{f.desc}</Typography>
                  </CardContent>
                </Card>
              </Grid>
            ))}
          </Grid>
        </Container>
      </Box>

      {/* ── How It Works ── */}
      <Box sx={{ bgcolor: '#131416', borderTop: '1px solid', borderColor: 'divider', py: { xs: 8, md: 10 } }}>
        <Container maxWidth="sm">
          <Box ref={stepsRef} sx={{ textAlign: 'center', mb: 6, ...reveal(stepsVisible) }}>
            <Typography variant="overline" color="text.disabled">Setup</Typography>
            <Typography variant="h4" fontWeight={500} mt={1} mb={1}>Up and running in 5 minutes</Typography>
            <Typography variant="body1" color="text.secondary">No coding. No DevOps. Just add the bot and automate.</Typography>
          </Box>
          <Stack spacing={3}>
            {STEPS.map((s, i) => (
              <Box key={s.n} sx={{ display: 'flex', alignItems: 'flex-start', gap: 2, ...reveal(stepsVisible, i * 60) }}>
                <Avatar className="mono" sx={{ bgcolor: '#27282d', color: 'text.primary', border: '1px solid #3a3b41', width: 32, height: 32, fontSize: '0.8125rem', fontWeight: 500, flexShrink: 0 }}>{s.n}</Avatar>
                <Box>
                  <Typography fontWeight={600} mb={0.25}>{s.title}</Typography>
                  <Typography variant="body2" color="text.secondary">{s.desc}</Typography>
                </Box>
              </Box>
            ))}
          </Stack>
          <Box sx={{ textAlign: 'center', mt: 5, ...reveal(stepsVisible, STEPS.length * 60) }}>
            <Button variant="contained" size="large" onClick={() => navigate('/register')} endIcon={<ArrowForward />}
              sx={{ py: 1.5, px: 4 }}>
              Get started free
            </Button>
          </Box>
        </Container>
      </Box>

      {/* ── Pricing ── */}
      <Box sx={{ bgcolor: '#0f1012', borderTop: '1px solid', borderColor: 'divider', py: { xs: 8, md: 12 } }}>
        <Container maxWidth="lg">
          <Box ref={pricingRef} sx={{ textAlign: 'center', mb: 6, ...reveal(pricingVisible) }}>
            <Typography variant="overline" color="text.disabled">Pricing</Typography>
            <Typography variant="h4" fontWeight={500} mt={1} mb={1}>
              Simple,{' '}
              <Box component="span" sx={{ color: 'inherit' }}>transparent pricing</Box>
            </Typography>
            <Typography variant="body1" color="text.secondary">
              One subscription covers Discord <Box component="span" sx={{ color: '#fff' }}>and</Box> Telegram. Start free, upgrade when you need more.
            </Typography>
          </Box>
          <Grid container spacing={3} justifyContent="center">
            {PLANS.map((plan, i) => (
              <Grid item xs={12} sm={6} md={4} key={plan.name} sx={reveal(pricingVisible, i * 90)}>
                <Box sx={{ position: 'relative', pt: '14px', height: '100%' }}>
                  {plan.popular && (
                    <Chip label="Most popular" size="small" sx={{ position: 'absolute', top: 0, left: '50%', transform: 'translateX(-50%)', zIndex: 1, fontWeight: 500, bgcolor: '#27282d', color: 'text.primary', border: '1px solid #3a3b41' }} />
                  )}
                  <Card sx={{ height: '100%', display: 'flex', flexDirection: 'column', border: '1px solid', borderColor: plan.popular ? '#3a3b41' : 'divider', bgcolor: plan.popular ? '#1f2024' : undefined, borderRadius: '16px' }}>
                    <CardContent sx={{ flexGrow: 1, p: 3 }}>
                      <Typography variant="h5" fontWeight={500} mb={0.5}>{plan.name}</Typography>
                      <Box sx={{ mb: 0.5 }}>
                        <Typography component="span" variant="h3" fontWeight={600}>{plan.price}</Typography>
                        <Typography component="span" variant="body1" color="text.secondary">{plan.period}</Typography>
                      </Box>
                      {plan.daily && <Typography variant="caption" color="text.disabled" display="block" mb={2}>That's only {plan.daily}</Typography>}
                      <Button fullWidth variant={plan.ctaVariant} size="large" sx={{ mb: 3 }}
                        onClick={() => plan.tier ? navigate('/pricing') : navigate('/register')}>
                        {plan.cta}
                      </Button>
                      <Stack spacing={1}>
                        {plan.features.map((f) => (
                          <Box key={f} sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                            <CheckCircle fontSize="small" color="success" />
                            <Typography variant="body2">{f}</Typography>
                          </Box>
                        ))}
                      </Stack>
                    </CardContent>
                  </Card>
                </Box>
              </Grid>
            ))}
          </Grid>
          <Box sx={{ textAlign: 'center', mt: 4 }}>
            <Box sx={{ display: 'inline-flex', alignItems: 'center', gap: { xs: 1.5, sm: 3 }, flexWrap: 'wrap', justifyContent: 'center' }}>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }}>
                <CurrencyBitcoin fontSize="small" color="warning" />
                <Typography variant="body2" color="text.secondary">300+ cryptos accepted</Typography>
              </Box>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }}>
                <Lock fontSize="small" color="success" />
                <Typography variant="body2" color="text.secondary">14-day money-back on first purchase</Typography>
              </Box>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }}>
                <CheckCircle fontSize="small" sx={{ color: 'text.secondary' }} />
                <Typography variant="body2" color="text.secondary">No auto-renew</Typography>
              </Box>
            </Box>
          </Box>
        </Container>
      </Box>

      {/* ── FAQ ── */}
      <Box ref={faqRef} sx={{ py: { xs: 8, md: 10 }, bgcolor: '#131416', borderTop: '1px solid', borderColor: 'divider', ...reveal(faqVisible) }}>
        <Container maxWidth="md">
          <Typography variant="overline" color="text.disabled" display="block" textAlign="center">FAQ</Typography>
          <Typography variant="h4" fontWeight={500} textAlign="center" mb={5}>Frequently asked questions</Typography>
          {FAQS.map(({ q, a }) => (
            <Accordion key={q} disableGutters elevation={0} sx={{ border: '1px solid', borderColor: 'divider', mb: 1, borderRadius: '8px !important', '&:before': { display: 'none' } }}>
              <AccordionSummary expandIcon={<ExpandMoreIcon />}>
                <Typography fontWeight={600}>{q}</Typography>
              </AccordionSummary>
              <AccordionDetails>
                <Typography variant="body2" color="text.secondary" lineHeight={1.7}>{a}</Typography>
              </AccordionDetails>
            </Accordion>
          ))}
        </Container>
      </Box>

      {/* ── Product family ── */}
      <Box ref={familyRef} sx={{ bgcolor: '#0f1012', borderTop: '1px solid', borderColor: 'divider', py: { xs: 8, md: 10 }, ...reveal(familyVisible) }}>
        <Container maxWidth="lg">
          <Box sx={{ textAlign: 'center', mb: 6 }}>
            <Typography variant="overline" color="text.disabled">The Telegizer family</Typography>
            <Typography variant="h4" fontWeight={500} mt={1} mb={1}>
              One toolkit for{' '}
              <Box component="span" sx={{ color: 'inherit' }}>every community you run</Box>
            </Typography>
            <Typography variant="body1" color="text.secondary" sx={{ maxWidth: 580, mx: 'auto' }}>
              Guildizer is part of a small family of tools built to run online communities
              without the busywork — across both Discord and Telegram.
            </Typography>
          </Box>
          <Grid container spacing={3} justifyContent="center">
            {PRODUCT_FAMILY.map((p, i) => (
              <Grid item xs={12} sm={6} md={4} key={p.name} sx={reveal(familyVisible, i * 90)}>
                <Card sx={{ height: '100%', p: 1, display: 'flex', flexDirection: 'column' }}>
                  <CardContent sx={{ flexGrow: 1 }}>
                    <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1.5 }}>
                      <Box sx={{ color: 'text.secondary', '& svg': { fontSize: 22 } }}>{p.icon}</Box>
                      <Chip label={p.tag} size="small" variant="outlined" sx={{ fontSize: 11, height: 20 }} />
                    </Box>
                    <Typography variant="h6" fontWeight={600} mb={1}>{p.name}</Typography>
                    <Typography variant="body2" color="text.secondary" lineHeight={1.7}>{p.desc}</Typography>
                  </CardContent>
                  <Box sx={{ px: 2, pb: 2 }}>
                    {p.to ? (
                      <Button variant="outlined" size="small" endIcon={<ArrowForward />} onClick={() => navigate(p.to)}>{p.cta}</Button>
                    ) : (
                      <Chip label={p.chip} size="small" sx={{ fontWeight: 500, bgcolor: '#27282d', color: 'text.primary', border: '1px solid #3a3b41' }} />
                    )}
                  </Box>
                </Card>
              </Grid>
            ))}
          </Grid>
        </Container>
      </Box>

      {/* ── Final CTA ── */}
      <Box ref={ctaRef} sx={{ bgcolor: '#131416', borderTop: '1px solid #26272b', py: { xs: 8, md: 10 }, textAlign: 'center', px: 2, position: 'relative', overflow: 'hidden', ...reveal(ctaVisible) }}>
        <Container maxWidth="sm" sx={{ position: 'relative' }}>
          <Typography variant="h4" fontWeight={500}  mb={2}>Stop moderating your server by hand</Typography>
          <Typography variant="body1" sx={{ color: 'text.secondary', mb: 4, lineHeight: 1.7 }}>
            Your first bot is free — no credit card, no setup complexity. Takes 60 seconds.
          </Typography>
          <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2} justifyContent="center">
            <Button variant="contained" size="large" onClick={() => navigate('/register')} endIcon={<ArrowForward />}
              sx={{ bgcolor: 'white', color: '#1a1a6e', py: { xs: 1.25, sm: 1.75 }, px: { xs: 2.5, sm: 4 }, fontWeight: 600, '&:hover': { bgcolor: '#e8f0ff', transform: 'none' } }}>
              Create free account
            </Button>
            <Button variant="outlined" size="large" onClick={() => navigate('/pricing')}
              sx={{ borderColor: 'rgba(255,255,255,0.35)', color: 'white', py: { xs: 1.25, sm: 1.75 }, px: { xs: 2.5, sm: 4 }, '&:hover': { borderColor: 'rgba(255,255,255,0.7)', bgcolor: 'rgba(255,255,255,0.07)' } }}>
              See pricing
            </Button>
          </Stack>
        </Container>
      </Box>

      </Box>

      {/* ── Footer ── */}
      <Box sx={{ bgcolor: '#0f1012', borderTop: '1px solid', borderColor: 'divider', py: 4 }}>
        <Container maxWidth="lg">
          <Grid container alignItems="center" spacing={2}>
            <Grid item xs={12} sm="auto">
              <GuildizerBrand />
              <Typography variant="caption" color="text.disabled" display="block" mt={0.5}>Automate your Discord server</Typography>
            </Grid>
            <Grid item xs={12} sm sx={{ textAlign: { xs: 'left', sm: 'center' } }}>
              <Stack direction="row" spacing={1} flexWrap="wrap" justifyContent={{ xs: 'flex-start', sm: 'center' }}>
                <Button size="small" onClick={() => navigate('/')} sx={{ color: 'text.secondary' }}>Telegram</Button>
                <Button size="small" onClick={() => navigate('/echo')} sx={{ color: 'text.secondary' }}>Echo</Button>
                <Button size="small" onClick={() => navigate('/pricing')} sx={{ color: 'text.secondary' }}>Pricing</Button>
                <Button size="small" href="/blog" sx={{ color: 'text.secondary' }}>Blog</Button>
                <Button size="small" onClick={() => navigate('/login')} sx={{ color: 'text.secondary' }}>Log in</Button>
                <Button size="small" onClick={() => navigate('/register')} sx={{ color: 'text.secondary' }}>Register</Button>
                <Button size="small" onClick={() => navigate('/terms')} sx={{ color: 'text.secondary' }}>Terms</Button>
                <Button size="small" onClick={() => navigate('/privacy')} sx={{ color: 'text.secondary' }}>Privacy</Button>
              </Stack>
            </Grid>
            <Grid item xs={12} sm="auto" sx={{ textAlign: { xs: 'left', sm: 'right' } }}>
              <Typography variant="caption" color="text.disabled">© {new Date().getFullYear()} Guildizer. All rights reserved.</Typography>
            </Grid>
          </Grid>
        </Container>
      </Box>

    </Box>
  );
}
