---
version: alpha
name: Telegizer home
description: The public home page of Telegizer, a Telegram group bot. Calm graphite, one sky-blue accent, and the product shown at work in drawn Telegram chats rather than described.
colors:
  bg0: "#0f1012"      # page ground
  bg1: "#131416"      # header, footer, cards at rest
  bg2: "#18191c"      # cards, hover fill
  bg3: "#1f2024"      # raised: chat bubbles, active rows, menus
  bg4: "#27282d"      # tooltips, chosen-tab hover edge
  blue: "#4a9ff5"     # accent
  blueLt: "#8cc2f7"   # accent on dark text runs (eyebrows, "Pro")
  red: "#eb5257"      # the strike through removed spam
  removed: "#f26d71"  # the "removed · reason" service line
  green: "#4cc38a"    # "on duty" dots, saved ticks
  text1: "#ececee"
  text2: "#a3a5ac"
  text3: "#909299"
  border1: "#26272b"
  border2: "#323338"
  closing: "#0a0b0c"  # the closing band, the one place darker than bg0
typography:
  display:
    fontFamily: IBM Plex Sans
    fontSize: 56px        # hero, 1728; 36px at 390
    fontWeight: 500
    lineHeight: 1.05
    letterSpacing: -0.03em
  title:
    fontFamily: IBM Plex Sans
    fontSize: 40px        # section titles; setup 48px; questions 80px
    fontWeight: 500
    lineHeight: 1.1
    letterSpacing: -0.03em
  lede:
    fontFamily: IBM Plex Sans
    fontSize: 19px
    fontWeight: 400
    lineHeight: 1.6
  label:
    fontFamily: IBM Plex Mono
    fontSize: 12-13px
    fontWeight: 400
    lineHeight: 1.5
rounded:
  button: 8px
  tab: 16px
  icon-tile: 11px
  card: 24px
  badge: 999px
spacing:
  container: 1200px
  gutter-phone: 20px
  gutter-tablet: 32px
  section: 96-112px
motion:
  reveal:
    duration: 700ms
    timingFunction: cubic-bezier(.22,1,.36,1)
  hover:
    duration: 200-250ms
    timingFunction: ease
  tool-tour:
    duration: 7000ms
    timingFunction: linear
components:
  button-primary:
    backgroundColor: "{colors.text1}"
    textColor: "#111214"
    typography: "{typography.lede}"
    rounded: "{rounded.button}"
---

# Telegizer home

## Overview
The page follows one evening of a Telegram group whose admin is away. The hero plays a raid being
struck out; "On duty" lets the visitor pick a tool and watch it work in a drawn chat; the morning
report shows what the admin finds when they come back; setup shows the four real Telegram screens it
takes; then prices, questions, the two sister products and a closing line. It speaks to group admins
who have been burned by spam and want proof, so the product is shown doing the job in Telegram's own
shapes (bubbles, service lines, BotFather, the admin-rights screen) instead of being described.

## Colors
Graphite in five surface steps (bg0 to bg4), separated by hairlines (border1, border2) rather than
shadows. One accent, the client's sky blue #4a9ff5: it marks selection (the chosen tool, the tour's
progress line, the setup connector), key figures and the "Most popular" badge. It is never a button
fill: primary buttons are off-white (text1) with near-black text. Red is kept for one meaning, spam
being removed (the strike line and the "removed ·" service line). Green only says "running".

## Typography
IBM Plex Sans for everything read, IBM Plex Mono for what the machine says: eyebrows, timestamps,
member counts, plan footnotes, service lines. Headlines are weight 500 with tight tracking (about
-0.03em), measured at 56px in the hero (36px on a phone) and 40px for section titles. The questions
title runs at 80px and sticks beside its list. The last two words of every headline and lede are tied
with a no-break space, so no line ends on a lone word; ledes use `text-wrap: pretty`.

## Layout
A 1200px container with 20px gutters on phones and 32px from tablet up. Sections breathe 96–112px
apart and are divided by one hairline. The setup steps alternate along a centre line on desktop, face
their label on tablet, and become a swiped row on phones. The tool tabs are a 320px column on desktop
and a sideways snap strip on phones.

## Elevation & Depth
Mostly flat: depth comes from surface steps. Two exceptions: the Pro plan card (inverted to text1,
with a soft long shadow) and the closing band (darker than the page, with one blurred blue glow
behind the sentence, never on it).

## Shapes
Buttons 8px, every one of them. Tool tabs 16px with 11px icon tiles inside. Cards and the chat panels
24px. Only badges are pills. Chat bubbles keep Telegram's own rounding.

## Motion & Micro-interaction
Sections rise 24px and fade in over 700ms on cubic-bezier(.22,1,.36,1), once (watched in the browser).
The tool tour runs on a 7s CSS clock per tool: it advances only while the panel is on screen, and it
pauses on hover, on keyboard focus (until play is pressed) and on its pause button. In the AutoMod
scene the spam message is struck at 1.5s and folds at 2.7s, then the service line appears (frames
checked). Setup screens scale from .906 to 1 as they reach the middle of the screen. Hovers change
colour or edge over 200–250ms. Nothing loops. With reduced motion, everything is shown at once and
the tour does not run.

## Voice & Content Strategy
Short, plain sentences in an admin's words: raid, scam link, join check, promote, token. Telegram's
own labels are copied exactly (for example "Invite users via link"). Every number on the page is
real or marked "Illustrative story, example names and numbers". Live platform figures show only when
the API answers; there are no invented testimonials and no countdowns.

## Components
- Primary button: off-white, near-black text, 8px, 46px high in the hero; it carries `data-main-action`.
- Secondary button: transparent with a border1 edge, same shape.
- Tool tab: chosen = bg1 fill and border2 edge, blue progress line; hover = bg2 fill.
- Plan card: bg1 with a border1 edge; the Pro card is inverted, carries the blue badge, and comes
  first on phones.
- Question row: an h3 wrapping its button, a 34px square toggle that turns 45° when open; the first
  is open.
- Phone header: Log in and the page links sit behind one Menu button (an ARIA menu button).

## Do's and Don'ts
- Do show a feature by playing it in a drawn Telegram chat before describing it.
- Do keep blue for selection and figures, and red only for removed spam.
- Don't fill buttons with blue, and don't give buttons pill corners.
- Don't add glows, gradients or shadows to cards; use a surface step instead.
- Don't add numbers or quotes that aren't real; mark examples as examples.
- Don't read localStorage or change styles on the first render: the page is prerendered and must
  hydrate as built.
