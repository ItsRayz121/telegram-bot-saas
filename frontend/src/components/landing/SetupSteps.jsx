import React, { useEffect, useRef, useState } from 'react';
import { Box, Typography, Button, Container, useMediaQuery } from '@mui/material';
import { ArrowForward, Verified, Check } from '@mui/icons-material';
import { useNavigate } from 'react-router-dom';
import Reveal, { useInView } from './Reveal';
import { PALETTE, FONT_MONO } from '../../theme';

// Setup in four steps along a centre line: each step's screen sits in a square frame on one side, and
// when the row reaches the middle of the window its screen grows a little and its verb lights up on
// the other side. Tablet: frame and label face to face, always lit. Phone: one step per screen, swiped.

const mono = { fontFamily: FONT_MONO, fontVariantNumeric: 'tabular-nums', letterSpacing: 0 };
const EASE = 'cubic-bezier(.23,1,.32,1)';
const TOKEN = '7311408752:AAH-k2fQ…';

// ── The four screens ─────────────────────────────────────────────────────────

function Bubble({ me, children }) {
  return (
    <Box sx={{ alignSelf: me ? 'flex-end' : 'flex-start', maxWidth: '86%', px: 1.25, py: 0.75, borderRadius: me ? '10px 10px 3px 10px' : '10px 10px 10px 3px', bgcolor: me ? '#2b5278' : PALETTE.bg3, fontSize: 12, lineHeight: 1.4, overflowWrap: 'anywhere' }}>
      {children}
    </Box>
  );
}

function Window({ title, sub, children, avatar }) {
  return (
    <Box sx={{ position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column', borderRadius: '12px', overflow: 'hidden', bgcolor: PALETTE.bg2, border: `1px solid ${PALETTE.border2}`, boxShadow: '0 18px 40px -18px rgba(0,0,0,.6)' }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, px: 1.5, height: 44, flex: 'none', borderBottom: `1px solid ${PALETTE.border1}`, bgcolor: PALETTE.bg1 }}>
        {avatar}
        <Box sx={{ minWidth: 0 }}>
          <Typography noWrap sx={{ fontSize: 12.5, fontWeight: 500, lineHeight: 1.2, display: 'flex', alignItems: 'center', gap: 0.5 }}>{title}</Typography>
          {sub && <Typography sx={{ ...mono, fontSize: 10.5, color: 'text.disabled' }}>{sub}</Typography>}
        </Box>
      </Box>
      <Box sx={{ flex: 1, minHeight: 0, p: 1.5, display: 'flex', flexDirection: 'column', gap: 0.75 }}>{children}</Box>
    </Box>
  );
}

function Toggle({ on }) {
  return (
    <Box sx={{ width: 26, height: 15, borderRadius: 999, bgcolor: on ? PALETTE.blue : PALETTE.bg4, position: 'relative', flex: 'none' }}>
      <Box sx={{ position: 'absolute', top: 2, left: on ? 13 : 2, width: 11, height: 11, borderRadius: '50%', bgcolor: on ? '#0f1012' : PALETTE.text3 }} />
    </Box>
  );
}

function SceneBotFather() {
  return (
    <Window
      title={<>BotFather <Verified sx={{ fontSize: 13, color: PALETTE.blue }} /></>}
      sub="bot"
      avatar={<Box sx={{ width: 26, height: 26, borderRadius: '50%', bgcolor: PALETTE.blue, color: '#0f1012', display: 'grid', placeItems: 'center', fontSize: 11, fontWeight: 700 }}>BF</Box>}
    >
      <Box sx={{ flex: 1 }} />
      <Bubble me><Box component="span" sx={{ ...mono, fontSize: 11.5 }}>/newbot</Box></Bubble>
      <Bubble>Alright, a new bot. How are we going to call it?</Bubble>
      <Bubble me>Base Guard</Bubble>
      <Bubble>Done! Use this token to access the HTTP API: <Box component="span" sx={{ ...mono, fontSize: 11, color: PALETTE.blueLt }}>{TOKEN}</Box></Bubble>
    </Window>
  );
}

function SceneToken() {
  return (
    <Window title="Connect a bot" sub="Telegizer · Bots" avatar={<Box component="img" src="/icons/icon.svg" alt="" width={24} height={24} sx={{ width: 24, height: 24, borderRadius: '6px' }} />}>
      <Typography sx={{ fontSize: 11.5, color: 'text.secondary', mt: 0.5 }}>Bot token</Typography>
      <Box sx={{ ...mono, fontSize: 11.5, px: 1.25, py: 1, borderRadius: '8px', border: `1px solid ${PALETTE.blue}`, bgcolor: PALETTE.bg1, color: 'text.primary', overflow: 'hidden', whiteSpace: 'nowrap', textOverflow: 'ellipsis' }}>{TOKEN}</Box>
      <Typography sx={{ fontSize: 10.5, color: 'text.disabled' }}>Stored encrypted. Never shown again.</Typography>
      <Box sx={{ mt: 0.75, alignSelf: 'flex-start', px: 1.5, py: 0.6, borderRadius: '7px', bgcolor: PALETTE.text1, color: '#111214', fontSize: 12, fontWeight: 500 }}>Connect bot</Box>
      <Box sx={{ flex: 1 }} />
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, px: 1, py: 0.75, borderRadius: '8px', bgcolor: 'rgba(76,195,138,0.1)' }}>
        <Box sx={{ width: 6, height: 6, borderRadius: '50%', bgcolor: PALETTE.green, flex: 'none' }} />
        <Typography sx={{ ...mono, fontSize: 11, color: PALETTE.green }}>connected as @base_guard_bot</Typography>
      </Box>
    </Window>
  );
}

function SceneAdmin() {
  const rights = [['Delete messages', true], ['Ban users', true], ['Pin messages', true], ['Invite users via link', true], ['Add new admins', false]];
  return (
    <Window title="Admin rights" sub="Base Guard · Base builders" avatar={<Box sx={{ width: 26, height: 26, borderRadius: '50%', bgcolor: '#c98a2b', color: '#1a1206', display: 'grid', placeItems: 'center', fontSize: 10.5, fontWeight: 700 }}>BG</Box>}>
      {rights.map(([r, on]) => (
        <Box key={r} sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1, py: 0.6, borderBottom: `1px solid ${PALETTE.border1}` }}>
          <Typography sx={{ fontSize: 12, color: on ? 'text.primary' : 'text.disabled' }}>{r}</Typography>
          <Toggle on={on} />
        </Box>
      ))}
      <Box sx={{ flex: 1 }} />
      <Box sx={{ alignSelf: 'stretch', textAlign: 'center', py: 0.75, borderRadius: '8px', bgcolor: PALETTE.blue, color: '#0f1012', fontSize: 12, fontWeight: 500 }}>Save</Box>
    </Window>
  );
}

function SceneModules() {
  const mods = [['AutoMod', true, 'Free'], ['Join check', true, 'Free'], ['Scheduled posts', true, 'Free'], ['Member levels', true, 'Free'], ['AI answers', false, 'Pro']];
  return (
    <Window title="Base builders" sub="12,847 members · 1 bot" avatar={<Box sx={{ width: 26, height: 26, borderRadius: '50%', bgcolor: PALETTE.bg4, display: 'grid', placeItems: 'center', fontSize: 11, fontWeight: 600 }}>B</Box>}>
      {mods.map(([m, on, plan]) => (
        <Box key={m} sx={{ display: 'flex', alignItems: 'center', gap: 1, py: 0.6, borderBottom: `1px solid ${PALETTE.border1}` }}>
          <Typography sx={{ fontSize: 12, flex: 1 }}>{m}</Typography>
          {plan === 'Pro' && <Typography sx={{ ...mono, fontSize: 10.5, color: PALETTE.blueLt }}>Pro</Typography>}
          <Toggle on={on} />
        </Box>
      ))}
      <Box sx={{ flex: 1 }} />
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }}>
        <Check sx={{ fontSize: 14, color: PALETTE.green }} />
        <Typography sx={{ ...mono, fontSize: 11, color: 'text.secondary' }}>saved · on duty now</Typography>
      </Box>
    </Window>
  );
}

const STEPS = [
  { verb: 'Create', text: 'Message @BotFather in Telegram, send /newbot and copy the token it gives you.', Scene: SceneBotFather },
  { verb: 'Paste', text: 'Paste the token into Telegizer. The bot connects right away, no code.', Scene: SceneToken },
  { verb: 'Promote', text: 'Add the bot to your group as an admin. The group shows up in your dashboard.', Scene: SceneAdmin },
  { verb: 'Switch on', text: 'Turn on what you need: AutoMod, the join check, posts, levels.', Scene: SceneModules },
];

// ── One row ──────────────────────────────────────────────────────────────────

function Plus({ sx }) {
  return (
    <Box aria-hidden="true" sx={{
      position: 'absolute', width: 10, height: 10, color: PALETTE.border2, ...sx,
      '&::before, &::after': { content: '""', position: 'absolute', bgcolor: 'currentColor' },
      '&::before': { left: '50%', top: 0, bottom: 0, width: '1px' },
      '&::after': { top: '50%', left: 0, right: 0, height: '1px' },
    }} />
  );
}

function StepRow({ step, i }) {
  const right = i % 2 === 1;
  const [seenRef, seen] = useInView({ threshold: 0.45 });
  const rowRef = useRef(null);
  const [active, setActive] = useState(false);
  useEffect(() => {
    const el = rowRef.current;
    if (!el || typeof IntersectionObserver === 'undefined') return undefined;
    // Lit while the row crosses the middle band of the window.
    const io = new IntersectionObserver(([e]) => { setActive(e.isIntersecting); }, { rootMargin: '-43% 0px -43% 0px' });
    io.observe(el);
    return () => io.disconnect();
  }, []);
  const { Scene } = step;
  return (
    <Box
      ref={(el) => { rowRef.current = el; seenRef.current = el; }}
      component="li"
      data-step={i}
      sx={{
        position: 'relative', display: 'grid', alignItems: 'center',
        gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr', md: 'repeat(12, minmax(1px, 1fr))' }, columnGap: { md: '20px' },
        // Tablet: a blue line joins the frame and its label.
        '&::after': { content: { xs: 'none', sm: '""', md: 'none' }, position: 'absolute', left: 32, right: 32, top: '50%', height: '1px', bgcolor: PALETTE.blue, opacity: 0.5, zIndex: 0 },
        flex: { xs: '0 0 100%', sm: 'initial' }, scrollSnapAlign: 'start', px: { xs: 0.5, sm: 0 },
      }}
    >
      {/* Frame */}
      <Box sx={{
        position: 'relative', aspectRatio: '1', zIndex: 1, overflow: 'hidden',
        gridColumn: { xs: '1', sm: right ? '2' : '1', md: right ? '8 / 12' : '2 / 6' }, gridRow: { sm: 1 },
        ml: { sm: right ? '8px' : '32px', md: 0 }, mr: { sm: right ? '32px' : '8px', md: 0 },
        bgcolor: PALETTE.bg0,
        '&::before': {
          content: '""', position: 'absolute', inset: '2%',
          backgroundImage: `linear-gradient(${PALETTE.border1} 1px, transparent 1px), linear-gradient(90deg, ${PALETTE.border1} 1px, transparent 1px)`,
          backgroundSize: '48px 48px', opacity: 0.7,
        },
      }}>
        <Plus sx={{ left: 'calc(2% - 5px)', top: 'calc(2% - 5px)' }} />
        <Plus sx={{ right: 'calc(2% - 5px)', top: 'calc(2% - 5px)' }} />
        <Plus sx={{ left: 'calc(2% - 5px)', bottom: 'calc(2% - 5px)' }} />
        <Plus sx={{ right: 'calc(2% - 5px)', bottom: 'calc(2% - 5px)' }} />
        <Box aria-hidden="true" sx={{
          position: 'absolute', left: '11.65%', top: '11.65%', width: '76.7%', height: '76.7%',
          transform: { xs: 'none', md: active ? 'scale(1)' : 'scale(.906542)' }, transition: `transform .8s ${EASE}`,
          opacity: seen ? 1 : 0, translate: seen ? '0 0' : '0 12px', transitionProperty: 'transform, opacity, translate', transitionDuration: '.8s, .4s, .6s',
          '@media (prefers-reduced-motion: reduce)': { transform: 'none', opacity: 1, translate: '0 0', transition: 'none' },
        }}>
          <Scene />
        </Box>
      </Box>
      {/* Label */}
      <Box sx={{
        position: { xs: 'relative', md: 'absolute' }, zIndex: 1, top: { md: '50%' }, transform: { md: 'translateY(-50%)' },
        width: { md: 'calc(50% - 43px)' }, left: { md: right ? '32px' : 'auto' }, right: { md: right ? 'auto' : '41px' },
        gridColumn: { xs: '1', sm: right ? '1' : '2' }, gridRow: { sm: 1 },
        mt: { xs: '11px', sm: 0 }, ml: { sm: right ? '32px' : '8px', md: 0 }, mr: { sm: right ? '8px' : '32px', md: 0 },
        display: 'flex', flexDirection: { xs: 'column', md: 'row' }, alignItems: { xs: 'flex-start', md: 'center' }, columnGap: '20px', rowGap: 0.5,
        bgcolor: PALETTE.text1, color: '#111214', p: { xs: '12px 16px', md: '16px 24px' },
        opacity: { xs: 1, md: active ? 1 : 0 }, transition: 'opacity .1s',
        '@media (prefers-reduced-motion: reduce)': { opacity: 1 },
      }}>
        <Typography component="h3" sx={{ minWidth: { md: 160 }, fontSize: { xs: 20, md: 24 }, lineHeight: 1.1, fontWeight: 600, letterSpacing: '-0.02em', color: 'inherit', display: 'flex', alignItems: 'baseline', gap: 1 }}>
          <Box component="span" sx={{ ...mono, fontSize: 12, fontWeight: 400, color: '#55575e' }}>0{i + 1}</Box>{step.verb}
        </Typography>
        <Typography sx={{ flex: 1, fontSize: 15, lineHeight: 1.35, color: 'rgba(17,18,20,.72)' }}>{step.text}</Typography>
        <Box sx={{ display: { xs: 'none', md: 'block' }, width: 8, height: 8, bgcolor: PALETTE.blue, flex: 'none' }} />
      </Box>
    </Box>
  );
}

export default function SetupSteps() {
  const navigate = useNavigate();
  const listRef = useRef(null);
  // Only phones scroll the steps sideways, so only there does the list take keyboard focus.
  const isPhone = useMediaQuery((theme) => theme.breakpoints.down('sm'));
  const [slide, setSlide] = useState(0);

  // Phone: the dashes follow the swipe.
  const onScroll = () => {
    const el = listRef.current;
    if (!el || el.scrollWidth <= el.clientWidth) return;
    setSlide(Math.round(el.scrollLeft / el.clientWidth));
  };
  const goTo = (n) => {
    const el = listRef.current;
    if (el) el.scrollTo({ left: n * el.clientWidth, behavior: 'smooth' });
  };

  return (
    <Box component="section" id="setup" sx={{ borderTop: `1px solid ${PALETTE.border1}`, bgcolor: PALETTE.bg1 }}>
      <Container maxWidth="lg" sx={{ px: { xs: 2.5, sm: 4 }, borderLeft: { lg: `1px solid ${PALETTE.border1}` }, borderRight: { lg: `1px solid ${PALETTE.border1}` } }}>
        {/* Head: title left, the plan in words right */}
        <Reveal sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: '2fr 1fr' }, borderBottom: `1px solid ${PALETTE.border1}` }}>
          <Box sx={{ pt: { xs: 8, md: 12 }, pb: { xs: 2.5, md: 4 }, pr: { md: 4 }, display: 'flex', flexDirection: 'column', justifyContent: 'flex-end' }}>
            <Typography sx={{ ...mono, fontSize: 13, color: 'text.disabled', mb: 2 }}>setup</Typography>
            <Typography component="h2" sx={{ fontSize: { xs: '1.875rem', md: '3rem' }, fontWeight: 500, lineHeight: 1.05, letterSpacing: '-0.03em', maxWidth: 560 }}>
              Running in about<br />five minutes
            </Typography>
          </Box>
          <Box sx={{ borderLeft: { md: `1px solid ${PALETTE.border1}` }, pt: { md: 20 }, pb: { xs: 4, md: 4 }, pl: { md: 4 }, display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 2.5 }}>
            <Typography color="text.secondary" sx={{ fontSize: '1rem', lineHeight: 1.6 }}>
              No code and no servers. Make a free account in 30 seconds, then four steps between Telegram and your dashboard.
            </Typography>
            <Button variant="contained" size="large" onClick={() => navigate('/register')} endIcon={<ArrowForward />}>Create a free account</Button>
          </Box>
        </Reveal>

        {/* The steps */}
        <Box
          ref={listRef}
          component="ol"
          onScroll={onScroll}
          aria-label="Four setup steps"
          tabIndex={isPhone ? 0 : -1}
          sx={{
            '&:focus-visible': { outline: `2px solid ${PALETTE.blue}`, outlineOffset: -2 },
            listStyle: 'none', m: 0, position: 'relative',
            p: { xs: '24px 0 8px', sm: '96px 0 48px', md: '120px 0' },
            display: 'flex', flexDirection: { xs: 'row', sm: 'column' }, rowGap: { sm: '48px', md: '64px' },
            overflowX: { xs: 'auto', sm: 'visible' }, overflowY: { sm: 'hidden' }, scrollSnapType: { xs: 'x mandatory', sm: 'none' },
            scrollbarWidth: 'none', '&::-webkit-scrollbar': { display: 'none' }, overscrollBehaviorX: 'contain',
            '&::before': { content: { xs: 'none', md: '""' }, position: 'absolute', left: 'calc(50% - 0.5px)', top: 0, bottom: 0, width: '1px', bgcolor: PALETTE.border2 },
          }}
        >
          {STEPS.map((s, i) => <StepRow key={s.verb} step={s} i={i} />)}
        </Box>
        <Box sx={{ display: { xs: 'flex', sm: 'none' }, gap: 0.5, alignItems: 'center', height: 48, borderTop: `1px solid ${PALETTE.border1}` }}>
          {STEPS.map((s, i) => (
            <Box
              key={s.verb}
              component="button"
              type="button"
              aria-label={`Step ${i + 1}: ${s.verb}`}
              aria-disabled={i === slide ? 'true' : undefined}
              onClick={() => goTo(i)}
              sx={{
                position: 'relative', width: 24, height: 3, p: 0, border: 0, cursor: 'pointer', bgcolor: i === slide ? PALETTE.text1 : PALETTE.border2, transition: 'background-color .3s',
                '&::after': { content: '""', position: 'absolute', inset: '-20px -4px' },
              }}
            />
          ))}
        </Box>
      </Container>
    </Box>
  );
}
