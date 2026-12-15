import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Box, Typography, Button, Container } from '@mui/material';
import {
  StrikethroughS, HowToRegOutlined, QuestionAnswerOutlined, ScheduleOutlined, EmojiEventsOutlined,
  Check, Pause, PlayArrow, ArrowForward,
} from '@mui/icons-material';
import { useNavigate } from 'react-router-dom';
import { Row } from '../story/StoryHero';
import { GroupAvatar } from '../story/Avatars';
import { TELEGIZER_STORY } from '../story/stories';
import Reveal, { tie } from './Reveal';
import { PALETTE, FONT_MONO } from '../../theme';

// "On duty": five tools, each acting out its job in the same Telegram group as the hero.
// Tabs advance by themselves (a sky-blue line fills under the chosen one) only while the section is on
// screen, and pause under the mouse, on keyboard focus or with the pause button. Reduced motion: no
// autoplay, each chat drawn complete.

const mono = { fontFamily: FONT_MONO, fontVariantNumeric: 'tabular-nums', letterSpacing: 0 };
const DUR = 7000; // ms per tool
const EASE = 'cubic-bezier(.22,1,.36,1)';
const PLAY = 'var(--od-play, running)';
const SPAM_LINK = 'Claim 5,000 $BASE free, today only: t.me/+x9Kq…';

// at: ms when the row arrives · strike: ms when it is struck out · fold: ms when it folds away.
const TOOLS = [
  {
    key: 'automod', icon: StrikethroughS, name: 'AutoMod', plan: 'Free', small: 'removes spam in under a second',
    title: 'Spam is struck out before anyone clicks',
    text: 'Scam links, adult media and fake support forwards are deleted the moment they land, and the sender is dealt with.',
    ticks: ['Links, banned words, adult media and forwards', 'Warn, mute or ban, on rules you set', 'Raid mode holds mass joins for a check'],
    rows: [
      { at: 200, row: { type: 'msg', id: 'a', name: 'nik.eth', text: 'gm, is the snapshot still tomorrow?' } },
      { at: 1100, strike: 1500, fold: 2700, reason: 'link spam · banned', row: { type: 'msg', id: 's', name: 'claim_drop', text: SPAM_LINK } },
      { at: 3000, row: { type: 'service', text: 'Removed · scam link · 0.4 s', tone: 'red' } },
      { at: 3900, row: { type: 'msg', id: 'b', name: 'mira_k', text: 'that was fast' } },
    ],
  },
  {
    key: 'verify', icon: HowToRegOutlined, name: 'Join check', plan: 'Free', small: 'one tap to prove they’re human',
    title: 'Real people get in. Raid bots wait at the door.',
    text: 'New members confirm they are human with one tap, then get your welcome and the rules.',
    ticks: ['One-tap check for every new member', 'A welcome message with your rules', 'XP and levels as they take part'],
    rows: [
      { at: 200, row: { type: 'service', text: 'lena joined via invite link “twitter-bio”' } },
      { at: 900, row: { type: 'card', card: 'verify', who: 'Lena' } },
      { at: 2400, row: { type: 'service', text: 'lena verified in 4 s', tone: 'green' } },
      { at: 3100, row: { type: 'bot', text: 'Welcome, Lena. The rules are pinned. Say hi to earn your first 10 XP.', tag: 'welcome' } },
    ],
  },
  {
    key: 'ai', icon: QuestionAnswerOutlined, name: 'AI answers', plan: 'Pro', small: 'replies from your own FAQ',
    title: 'Questions get answered from your own docs',
    text: 'Upload your docs or FAQ once. The bot answers members in the chat and says where the answer came from.',
    ticks: ['Answers from the docs and FAQ you upload', 'Marked as AI, so members know', 'Works in every group you connect'],
    rows: [
      { at: 200, row: { type: 'msg', id: 'q1', name: 'nik.eth', text: 'anyone know when the snapshot is?' } },
      { at: 1300, row: { type: 'bot', text: 'Snapshot is Dec 2 at 14:00 UTC. The full steps are in the pinned FAQ.', tag: 'AI · from your docs' } },
      { at: 2800, row: { type: 'msg', id: 'q2', name: 'dan_ol', text: 'and which wallets count?' } },
      { at: 3800, row: { type: 'bot', text: 'Any wallet that held $BASE at the snapshot. Exchange wallets don’t count, see FAQ 4.', tag: 'AI · from your docs' } },
    ],
  },
  {
    key: 'posts', icon: ScheduleOutlined, name: 'Scheduled posts', plan: 'Free', small: 'on time, in any timezone',
    title: 'Posts go out on time, even while you sleep',
    text: 'Write the post once and pick the time. Daily updates, weekly recaps and polls go out in the group’s own timezone.',
    ticks: ['One post or a repeating schedule', 'A timezone for each group', 'Polls and pinned posts too'],
    rows: [
      { at: 200, row: { type: 'msg', id: 'p1', name: 'sara', role: 'admin', text: 'AMA reminder is set for tomorrow morning, I’ll be asleep' } },
      { at: 1200, row: { type: 'service', text: 'Tuesday, 09:00' } },
      { at: 2000, row: { type: 'bot', text: 'GM builders. Weekly AMA today at 17:00 UTC. Drop your questions in the thread below.', tag: 'scheduled · 09:00 Europe/Berlin' } },
      { at: 3400, row: { type: 'msg', id: 'p2', name: 'nik.eth', text: 'will be there' } },
    ],
  },
  {
    key: 'quests', icon: EmojiEventsOutlined, name: 'Campaigns', plan: 'Pro', small: 'proof checked, XP paid',
    title: 'Tasks checked and rewarded without you',
    text: 'Run repost drives, AMAs and engagement tasks. Members send proof, the bot checks it and pays out XP.',
    ticks: ['Repost drives, AMAs and tasks', 'Proof and wallets checked automatically', 'A weekly leaderboard'],
    rows: [
      { at: 200, row: { type: 'card', card: 'campaign', title: 'Repost the launch on X', reward: '+50 XP', done: 38, total: 100, ends: 'ends in 2 days' } },
      { at: 1700, row: { type: 'card', card: 'proof', who: 'mira_k', link: 'x.com/mira_k/status/18…', wallet: '0x7a3…91c' } },
      { at: 3200, row: { type: 'service', text: 'proof checked · wallet saved · mira_k +50 XP', tone: 'green' } },
      { at: 3900, row: { type: 'service', text: 'mira_k reached level 5 · Regular role' } },
    ],
  },
];

const MORE = [
  ['Member levels and XP', false], ['Invite link tracking', false], ['Auto replies', false], ['Custom commands', false],
  ['Growth analytics', true], ['Webhooks', true],
];

function prefersReduced() {
  return typeof window !== 'undefined' && !!window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

// The Telegram chat a tool acts in. `animate` runs the arrivals; otherwise the chat is drawn complete
// (build-time render, reduced motion, before the section comes near the screen).
function ToolChat({ tool, animate }) {
  const s = (ms) => `${ms / 1000}s`;
  return (
    <Box aria-hidden="true" sx={{ borderRadius: '14px', border: `1px solid ${PALETTE.border1}`, bgcolor: PALETTE.bg2, overflow: 'hidden', mt: '20px', mb: '18px' }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25, px: 2, height: 52, borderBottom: `1px solid ${PALETTE.border1}`, bgcolor: PALETTE.bg1 }}>
        <GroupAvatar size={30} />
        <Box sx={{ minWidth: 0, flex: 1 }}>
          <Typography noWrap sx={{ fontSize: 13.5, fontWeight: 500, lineHeight: 1.2 }}>Base builders</Typography>
          <Typography sx={{ ...mono, fontSize: 11.5, color: 'text.disabled' }}>12,847 members</Typography>
        </Box>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }}>
          <Box sx={{ width: 6, height: 6, borderRadius: '50%', bgcolor: PALETTE.green }} />
          <Typography sx={{ ...mono, fontSize: 11.5, color: 'text.secondary', display: { xs: 'none', sm: 'block' } }}>Telegizer on duty</Typography>
        </Box>
      </Box>
      <Box sx={{
        height: { xs: 300, sm: 312 }, display: 'flex', flexDirection: 'column', justifyContent: 'flex-end',
        px: { xs: 1.5, sm: 2.25 }, pb: 2, overflow: 'hidden',
        maskImage: 'linear-gradient(to bottom, transparent 0, #000 40px)', WebkitMaskImage: 'linear-gradient(to bottom, transparent 0, #000 40px)',
        '@keyframes odIn': { from: { gridTemplateRows: '0fr', opacity: 0, transform: 'translateY(8px)' }, to: { gridTemplateRows: '1fr', opacity: 1, transform: 'none' } },
        '@keyframes odStrike': { from: { transform: 'scaleX(0)' }, to: { transform: 'scaleX(1)' } },
        '@keyframes odFade': { from: { opacity: 0 }, to: { opacity: 1 } },
        '@keyframes odFold': { from: { gridTemplateRows: '1fr', opacity: 1 }, to: { gridTemplateRows: '0fr', opacity: 0 } },
      }}>
        {tool.rows.map((r, i) => {
          if (!animate && r.fold) return null; // drawn complete: the struck message has already folded away
          return (
            <Box key={i} sx={{
              display: 'grid', gridTemplateRows: '1fr',
              ...(animate ? {
                animation: r.fold ? `odIn .32s ${EASE} ${s(r.at)} both, odFold .45s ${EASE} ${s(r.fold)} forwards` : `odIn .32s ${EASE} ${s(r.at)} both`,
                animationPlayState: PLAY,
                '& .st-strike': { animation: `odStrike .3s ease-out ${s(r.strike || 0)} both`, animationPlayState: PLAY },
                '& .st-removed': { animation: `odFade .3s ease-out ${s(r.strike || 0)} both`, animationPlayState: PLAY },
                '& .st-bar': { animation: `odStrike .9s ${EASE} ${s(r.at + 200)} both`, animationPlayState: PLAY, transformOrigin: 'left center' },
              } : {}),
            }}>
              <Box sx={{ minHeight: 0, overflow: 'hidden', pt: 1.5 }}>
                <Row row={r.row} removed={r.reason} story={TELEGIZER_STORY} />
              </Box>
            </Box>
          );
        })}
      </Box>
    </Box>
  );
}

export default function OnDuty() {
  const navigate = useNavigate();
  const [idx, setIdx] = useState(0);
  const [runId, setRunId] = useState(0);
  const [mounted, setMounted] = useState(false);
  const [reduced, setReduced] = useState(false);
  const [armed, setArmed] = useState(false); // near the screen: arrivals may run
  const [visible, setVisible] = useState(false);
  const [hover, setHover] = useState(false);
  const [keyFocus, setKeyFocus] = useState(false);
  const [userPaused, setUserPaused] = useState(false);
  const gridRef = useRef(null);
  const stripRef = useRef(null);
  const tabRefs = useRef([]);

  useEffect(() => { setMounted(true); setReduced(prefersReduced()); }, []);

  useEffect(() => {
    const el = gridRef.current;
    if (!el || typeof IntersectionObserver === 'undefined') return undefined;
    const near = new IntersectionObserver(([e]) => { if (e.isIntersecting) { setArmed(true); near.disconnect(); } }, { rootMargin: '300px 0px' });
    const seen = new IntersectionObserver(([e]) => setVisible(e.isIntersecting), { threshold: 0.15 });
    near.observe(el); seen.observe(el);
    const onVis = () => { if (document.hidden) setVisible(false); };
    document.addEventListener('visibilitychange', onVis);
    return () => { near.disconnect(); seen.disconnect(); document.removeEventListener('visibilitychange', onVis); };
  }, []);

  // On the strip (phone), keep the chosen tool in view without moving the page.
  useEffect(() => {
    const strip = stripRef.current; const tab = tabRefs.current[idx];
    if (!strip || !tab || strip.scrollWidth <= strip.clientWidth) return;
    strip.scrollTo({ left: tab.offsetLeft - strip.offsetLeft - 20, behavior: prefersReduced() ? 'auto' : 'smooth' });
  }, [idx]);

  const animate = mounted && armed && !reduced;
  const paused = userPaused || keyFocus;
  const playing = animate && visible && !hover && !paused;

  const choose = useCallback((i, focus) => {
    const n = (i + TOOLS.length) % TOOLS.length;
    setIdx(n);
    setRunId((r) => r + 1);
    if (focus) tabRefs.current[n]?.focus();
  }, []);

  const onKey = (e) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowRight') { e.preventDefault(); choose(idx + 1, true); }
    else if (e.key === 'ArrowUp' || e.key === 'ArrowLeft') { e.preventDefault(); choose(idx - 1, true); }
    else if (e.key === 'Home') { e.preventDefault(); choose(0, true); }
    else if (e.key === 'End') { e.preventDefault(); choose(TOOLS.length - 1, true); }
  };

  const tool = TOOLS[idx];

  return (
    <Box component="section" id="features" sx={{ borderTop: `1px solid ${PALETTE.border1}`, py: { xs: 10, md: '100px' } }}>
      <Container maxWidth="lg" sx={{ px: { xs: 2.5, sm: 4 } }}>
        <Reveal sx={{ maxWidth: 620, mx: 'auto', textAlign: 'center' }}>
          <Typography sx={{ ...mono, fontSize: 13, color: 'text.disabled' }}>on duty while you’re away</Typography>
          <Typography component="h2" sx={{ mt: 1.5, fontSize: { xs: '1.875rem', md: '2.5rem' }, fontWeight: 500, lineHeight: 1.1, letterSpacing: '-0.03em', textWrap: 'balance' }}>
            Five jobs it does in your chat, so you don’t have to
          </Typography>
          <Typography color="text.secondary" sx={{ mt: 1.75, fontSize: '1rem', lineHeight: 1.6 }}>
            Pick one to watch it work in a Telegram group. Free on every plan unless it says Pro.
          </Typography>
        </Reveal>

        <Reveal delay={0.1}>
          <Box
            ref={gridRef}
            onPointerEnter={(e) => { if (e.pointerType === 'mouse') setHover(true); }}
            onPointerLeave={() => setHover(false)}
            onFocus={(e) => { if (e.target.matches?.(':focus-visible') && !e.target.dataset.tourControl) setKeyFocus(true); }}
            
            sx={{
              display: 'grid', gridTemplateColumns: { xs: '1fr', md: '320px 1fr' }, gap: { xs: 3, md: '44px' }, alignItems: 'start', mt: { xs: 5, md: '52px' },
              '--od-play': playing ? 'running' : 'paused',
            }}
          >
            {/* Tool list */}
            <Box ref={stripRef} role="tablist" aria-label="Telegizer tools" aria-orientation="vertical" onKeyDown={onKey} sx={{
              display: 'flex', flexDirection: { xs: 'row', md: 'column' }, gap: '10px',
              // Phone and tablet: the tools become a sideways strip (ref-268, phone).
              overflowX: { xs: 'auto', md: 'visible' }, scrollSnapType: { xs: 'x mandatory', md: 'none' }, overscrollBehaviorX: 'contain',
              mx: { xs: -2.5, sm: -4, md: 0 }, px: { xs: 2.5, sm: 4, md: 0 }, scrollPaddingInline: { xs: '20px', sm: '32px' },
              scrollbarWidth: 'none', '&::-webkit-scrollbar': { display: 'none' },
            }}>
              {TOOLS.map((t, i) => {
                const on = i === idx;
                const Icon = t.icon;
                return (
                  <Box
                    key={t.key}
                    component="button"
                    type="button"
                    role="tab"
                    id={`od-tab-${t.key}`}
                    aria-selected={on}
                    aria-controls={`od-panel-${t.key}`}
                    tabIndex={on ? 0 : -1}
                    ref={(el) => { tabRefs.current[i] = el; }}
                    onClick={() => choose(i)}
                    sx={{
                      position: 'relative', display: 'flex', alignItems: 'center', gap: '14px', height: 72, p: '14px 16px', width: { xs: 'auto', md: '100%' },
                      flex: { xs: '0 0 auto', md: 'initial' }, scrollSnapAlign: 'start',
                      borderWidth: 1, borderStyle: 'solid', borderColor: { xs: on ? PALETTE.border2 : PALETTE.border1, md: on ? PALETTE.border2 : 'transparent' }, borderRadius: '16px', textAlign: 'left', cursor: 'pointer',
                      bgcolor: on ? PALETTE.bg1 : 'transparent', color: 'text.primary', font: 'inherit', userSelect: 'none', WebkitTapHighlightColor: 'transparent',
                      transition: 'background-color .25s, border-color .25s',
                      '@media (hover: hover)': { '&:hover': { bgcolor: PALETTE.bg2, borderColor: on ? PALETTE.bg4 : PALETTE.border1 } },
                      '&:focus-visible': { outline: `2px solid ${PALETTE.blue}`, outlineOffset: 2 },
                    }}
                  >
                    <Box sx={{ flex: 'none', display: 'grid', placeItems: 'center', width: 42, height: 42, borderRadius: '11px', bgcolor: on ? PALETTE.bg3 : PALETTE.bg2, color: on ? PALETTE.blueLt : 'text.secondary', transition: 'background-color .25s, color .25s' }}>
                      <Icon sx={{ fontSize: 22 }} />
                    </Box>
                    <Box sx={{ minWidth: 0, flex: 1 }}>
                      <Typography component="span" sx={{ display: 'flex', alignItems: 'center', gap: 1, fontSize: 14, fontWeight: 600, lineHeight: '21px' }}>
                        {t.name}
                        {t.plan === 'Pro' && <Box component="span" sx={{ ...mono, fontSize: 11, color: PALETTE.blueLt, fontWeight: 400 }}>Pro</Box>}
                      </Typography>
                      <Typography component="span" noWrap sx={{ display: 'block', mt: '1px', fontSize: 11.5, lineHeight: '17px', color: 'text.secondary' }}>{t.small}</Typography>
                    </Box>
                    {/* The clock: one CSS animation over the tool's time, paused with the section. */}
                    {on && !reduced && (
                      <Box
                        key={`line-${runId}`}
                        aria-hidden="true"
                        onAnimationEnd={() => choose(idx + 1)}
                        sx={{
                          position: 'absolute', left: 16, right: 16, bottom: 8, height: '2.5px', borderRadius: 999, bgcolor: PALETTE.blue, transformOrigin: 'left',
                          animation: animate ? `odClock ${DUR}ms linear both` : 'none', transform: animate ? undefined : 'scaleX(0)',
                          animationPlayState: playing ? 'running' : 'paused',
                          '@keyframes odClock': { from: { transform: 'scaleX(0)' }, to: { transform: 'scaleX(1)' } },
                        }}
                      />
                    )}
                  </Box>
                );
              })}
            </Box>

            {/* Panels: one grid cell, cross-fading */}
            <Box sx={{ display: 'grid', minWidth: 0 }}>
              {TOOLS.map((t, i) => {
                const on = i === idx;
                return (
                  <Box
                    key={t.key}
                    role="tabpanel"
                    id={`od-panel-${t.key}`}
                    aria-labelledby={`od-tab-${t.key}`}
                    sx={{
                      gridArea: '1 / 1', minWidth: 0, p: { xs: '20px', sm: '34px' }, bgcolor: PALETTE.bg1, borderRadius: '22px', border: `1px solid ${PALETTE.border1}`,
                      opacity: on ? 1 : 0, visibility: on ? 'visible' : 'hidden', zIndex: on ? 1 : 0, transition: 'opacity .43s ease, visibility .43s',
                    }}
                  >
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: '10px', mb: 2 }}>
                      <Typography component="span" sx={{ ...mono, px: '11px', py: '4px', borderRadius: '6px', bgcolor: PALETTE.blue, color: '#0f1012', fontSize: 11, fontWeight: 500, lineHeight: '16px' }}>{t.name}</Typography>
                      <Typography component="span" sx={{ ...mono, px: '10px', py: '4px', borderRadius: '6px', fontSize: 11, lineHeight: '16px', color: t.plan === 'Pro' ? PALETTE.blueLt : 'text.secondary', border: `1px solid ${t.plan === 'Pro' ? 'rgba(140,194,247,0.4)' : PALETTE.border2}` }}>
                        {t.plan === 'Pro' ? 'Pro plan' : 'Free plan'}
                      </Typography>
                      <Box sx={{ flex: 1 }} />
                      {!reduced && on && (
                        <Box
                          component="button"
                          type="button"
                          data-tour-control="1"
                          onClick={() => { if (paused) { setKeyFocus(false); setUserPaused(false); } else setUserPaused(true); }}
                          aria-label={paused ? 'Play the tour of tools' : 'Pause the tour of tools'}
                          sx={{
                            position: 'relative', width: 30, height: 30, display: 'grid', placeItems: 'center', borderRadius: '8px', cursor: 'pointer',
                            border: `1px solid ${PALETTE.border2}`, bgcolor: 'transparent', color: 'text.secondary', userSelect: 'none',
                            '&::after': { content: '""', position: 'absolute', inset: -7 },
                            '@media (hover: hover)': { '&:hover': { color: 'text.primary' } },
                            '&:focus-visible': { outline: `2px solid ${PALETTE.blue}`, outlineOffset: 2 },
                          }}
                        >
                          {paused ? <PlayArrow sx={{ fontSize: 17 }} /> : <Pause sx={{ fontSize: 17 }} />}
                        </Box>
                      )}
                    </Box>
                    <Typography component="h3" sx={{ fontSize: 20, lineHeight: '30px', fontWeight: 500, letterSpacing: '-0.02em', textWrap: 'balance' }}>{tie(t.title)}</Typography>
                    <Typography sx={{ mt: 1, fontSize: 14, lineHeight: '22px', color: 'text.secondary', maxWidth: 560 }}>{tie(t.text)}</Typography>
                    {on ? <ToolChat key={`chat-${runId}`} tool={t} animate={animate} /> : <Box sx={{ height: { xs: 354, sm: 366 }, mt: '20px', mb: '18px' }} />}
                    <Box component="ul" sx={{ listStyle: 'none', p: 0, m: 0, display: 'flex', flexDirection: 'column', gap: 1 }}>
                      {t.ticks.map((x) => (
                        <Box component="li" key={x} sx={{ display: 'flex', alignItems: 'flex-start', gap: 1, fontSize: 13.5, lineHeight: '20px' }}>
                          <Check sx={{ fontSize: 16, mt: '2px', color: 'text.secondary' }} />{x}
                        </Box>
                      ))}
                    </Box>
                    <Box sx={{ display: 'flex', justifyContent: 'flex-end', mt: '22px', pt: '18px', borderTop: `1px solid ${PALETTE.border1}` }}>
                      <Button variant="contained" onClick={() => navigate('/register')} endIcon={<ArrowForward />} sx={{ whiteSpace: 'nowrap' }}>
                        {t.plan === 'Pro' ? 'Try it free for 14 days' : 'Turn it on, free'}
                      </Button>
                    </Box>
                  </Box>
                );
              })}
            </Box>
          </Box>
        </Reveal>

        {/* The rest of the toolbox: named, not staged */}
        <Reveal delay={0.1}>
          <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '20px', mt: '40px', p: { xs: '20px', sm: '22px 26px' }, bgcolor: PALETTE.bg1, border: `1px solid ${PALETTE.border1}`, borderRadius: '16px' }}>
            <Box>
              <Typography sx={{ fontSize: 14, fontWeight: 600, lineHeight: '20px' }}>Also in the toolbox</Typography>
              <Typography sx={{ mt: '2px', fontSize: 12.5, lineHeight: '18px', color: 'text.secondary' }}>Set up from the same dashboard</Typography>
            </Box>
            <Box component="ul" sx={{ listStyle: 'none', p: 0, m: 0, display: 'flex', flexWrap: 'wrap', gap: 1 }}>
              {MORE.map(([name, pro]) => (
                <Box component="li" key={name} sx={{ display: 'flex', alignItems: 'center', gap: '6px', px: '11px', py: '5px', bgcolor: PALETTE.bg2, border: `1px solid ${PALETTE.border2}`, borderRadius: '7px', fontSize: 12.5, lineHeight: '18px', color: 'text.secondary' }}>
                  <Box sx={{ width: 6, height: 6, borderRadius: '50%', bgcolor: pro ? PALETTE.blueLt : PALETTE.text3 }} />
                  {name}{pro && <Box component="span" sx={{ ...mono, fontSize: 11, color: PALETTE.blueLt }}>Pro</Box>}
                </Box>
              ))}
            </Box>
          </Box>
        </Reveal>
      </Container>
    </Box>
  );
}
