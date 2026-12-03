import React from 'react';

// Profile pictures for the example members in the landing-page stories and the auth scene.
// All original SVG art (no photos of real people, no external requests), drawn in a 40×40 box and
// clipped to a circle by whoever renders them. Real members get illustrated portraits, crypto
// regulars a pixel-art PFP, and the spam accounts the kind of picture spam accounts use.

// ── Illustrated portrait ─────────────────────────────────────────────────────

function Portrait({ bg, skin, hair, shirt, style = 'short', glasses, shades, beard }) {
  const eye = '#2a2220';
  return (
    <>
      <rect width="40" height="40" fill={bg} />
      {style === 'long' && <path d="M10.5 19a9.5 10 0 0 1 19 0v13h-19z" fill={hair} />}
      {style === 'bob' && <path d="M11 19a9 9.5 0 0 1 18 0v6.5h-18z" fill={hair} />}
      <path d="M5 40c0-7.5 6.5-11.5 15-11.5S35 32.5 35 40z" fill={shirt} />
      <rect x="17" y="23" width="6" height="7" rx="2" fill={skin} />
      <rect x="17" y="25.5" width="6" height="2" fill="#000" opacity="0.08" />
      <circle cx="12.6" cy="19" r="1.6" fill={skin} />
      <circle cx="27.4" cy="19" r="1.6" fill={skin} />
      <ellipse cx="20" cy="18" rx="7.4" ry="8.4" fill={skin} />
      {style === 'bun' && <circle cx="20" cy="8.2" r="3.6" fill={hair} />}
      {style === 'curly' ? (
        <g fill={hair}>
          <circle cx="14" cy="13" r="3.2" /><circle cx="18" cy="10.6" r="3.4" /><circle cx="22.4" cy="10.6" r="3.4" />
          <circle cx="26.2" cy="13.2" r="3.1" /><circle cx="12.9" cy="16.4" r="2.2" /><circle cx="27.2" cy="16.6" r="2.1" />
        </g>
      ) : (
        <path
          d={style === 'short'
            ? 'M12.4 17.5c-.4-6 3.2-9.4 7.6-9.4s8 3.4 7.6 9.4c-1.2-2.6-3-4.3-5.6-4.8-1.6 1.3-4.6 2-8 1.6-.8 1-1.3 2-1.6 3.2z'
            : 'M12.3 19c-.6-7 3.2-10.6 7.7-10.6s8.3 3.6 7.7 10.6c-.9-3.4-2.4-5.4-4.6-6.4-2.2 1.6-6 2.4-9 2-.9 1.2-1.4 2.6-1.8 4.4z'}
          fill={hair}
        />
      )}
      {shades ? (
        <g fill="#15161a"><rect x="13.6" y="16.4" width="5.6" height="3.4" rx="1.5" /><rect x="20.8" y="16.4" width="5.6" height="3.4" rx="1.5" /><rect x="18.6" y="17" width="2.8" height="1" /></g>
      ) : (
        <>
          <circle cx="17" cy="18.6" r="0.95" fill={eye} />
          <circle cx="23" cy="18.6" r="0.95" fill={eye} />
        </>
      )}
      {glasses && (
        <g fill="none" stroke="#24262c" strokeWidth="0.9"><rect x="14.4" y="16.6" width="5" height="4" rx="1.4" /><rect x="20.6" y="16.6" width="5" height="4" rx="1.4" /><path d="M19.4 18.2h1.2" /></g>
      )}
      {beard && <path d="M13.2 20.5c.8 4.6 3.6 6.8 6.8 6.8s6-2.2 6.8-6.8c-1.6 1.6-3.8 2.4-6.8 2.4s-5.2-.8-6.8-2.4z" fill={hair} />}
      <path d="M17.6 22.4q2.4 1.7 4.8 0" fill="none" stroke={beard ? '#f5e6dc' : '#8a4a3a'} strokeWidth="0.9" strokeLinecap="round" />
    </>
  );
}

// ── Pixel-art PFP ────────────────────────────────────────────────────────────

// One row per string, one character per pixel; '.' is the background.
function Pixels({ bg, rows, pal }) {
  const size = 40 / rows.length;
  const rects = [];
  rows.forEach((line, y) => {
    let x = 0;
    while (x < line.length) {
      const c = line[x];
      let end = x;
      while (end + 1 < line.length && line[end + 1] === c) end += 1;
      if (c !== '.') rects.push(<rect key={`${x}-${y}`} x={x * size} y={y * size} width={(end - x + 1) * size + 0.05} height={size + 0.05} fill={pal[c]} />);
      x = end + 1;
    }
  });
  return <><rect width="40" height="40" fill={bg} /><g shapeRendering="crispEdges">{rects}</g></>;
}

// A fox in shades and a hoodie: the generic "crypto regular" profile picture.
const FOX = [
  '............',
  '..o......o..',
  '..oo....oo..',
  '..offffffo..',
  '.ffffffffff.',
  '.fsssffsssf.',
  '.fsksffsksf.',
  '.ffffffffff.',
  '.ffffnnffff.',
  '..ffwwwwff..',
  '..hhffffhh..',
  'hhhhhhhhhhhh',
];

// ── Small marks ──────────────────────────────────────────────────────────────

function Mark({ bg, children }) {
  return <><rect width="40" height="40" fill={bg} />{children}</>;
}

function Group({ bg, a, b }) {
  return (
    <Mark bg={bg}>
      <circle cx="15" cy="16" r="5" fill={a} /><path d="M5 33c0-6 4.5-9 10-9s10 3 10 9z" fill={a} />
      <circle cx="26" cy="17.5" r="4.4" fill={b} /><path d="M17.5 33c.4-5.2 4-8 8.5-8s8.5 2.8 8.5 8z" fill={b} />
    </Mark>
  );
}

const ART = {
  // Members
  nik: <Pixels bg="#2f9e8f" rows={FOX} pal={{ o: '#a8461a', f: '#f08a3c', s: '#121317', k: '#7fb8ff', n: '#f4a3b5', w: '#fbeee0', h: '#262a33' }} />,
  sara: <Portrait bg="#c7d7f5" skin="#f1c7a5" hair="#3b2418" shirt="#2f855a" style="long" />,
  mira: <Portrait bg="#f5dcc4" skin="#c98e62" hair="#1c1412" shirt="#c2453f" style="bun" />,
  dan: <Portrait bg="#bfe3d6" skin="#e8b892" hair="#7a4f27" shirt="#3a4a6b" style="short" beard />,
  lena: <Portrait bg="#f7e3a3" skin="#f5d0b5" hair="#d9a54a" shirt="#7c5cd6" style="bob" />,
  tom: <Portrait bg="#cfe0f2" skin="#8d5a3b" hair="#151111" shirt="#e08a2e" style="curly" glasses />,
  maria: <Portrait bg="#e3d6f7" skin="#e6b48c" hair="#5a2e1a" shirt="#1f7a8c" style="long" />,
  // Echo contacts
  sam: <Portrait bg="#e5d4f5" skin="#e2b08a" hair="#2b2b2b" shirt="#4b5563" style="short" glasses />,
  priya: <Portrait bg="#fde2d6" skin="#b47852" hair="#1b1210" shirt="#0f766e" style="long" />,
  ops: <Group bg="#dbeafe" a="#3b6fd8" b="#7aa2ee" />,
  investor: <Group bg="#dcfce7" a="#1f8a5b" b="#62c08f" />,
  // Spam accounts
  lina: <Portrait bg="#e85d9a" skin="#f3c4a8" hair="#f2d27a" shirt="#111" style="long" shades />,
  claim: (
    <Mark bg="#2a2410">
      <circle cx="20" cy="20" r="12.5" fill="#f2b52c" stroke="#b97f0e" strokeWidth="2" />
      <circle cx="20" cy="20" r="8.6" fill="none" stroke="#c98d12" strokeWidth="1" />
      <path d="M22.6 15.6c-.8-.8-1.8-1.2-3-1.2-1.8 0-3 .9-3 2.3 0 3.3 6.4 1.9 6.4 5.4 0 1.5-1.3 2.5-3.3 2.5-1.3 0-2.6-.5-3.4-1.4M20 12.6v14.8" fill="none" stroke="#6b4705" strokeWidth="1.7" strokeLinecap="round" />
    </Mark>
  ),
  wallet: (
    <Mark bg="#1a73e8">
      <path d="M20 9.5l8.5 3.2v6.6c0 5.6-3.6 9.6-8.5 11.2-4.9-1.6-8.5-5.6-8.5-11.2v-6.6z" fill="#fff" />
      <path d="M16.2 20l2.6 2.6 5-5.2" fill="none" stroke="#1a73e8" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </Mark>
  ),
  steam: (
    <Mark bg="#1b2838">
      <path d="M20 9.5l8.5 3.2v6.6c0 5.6-3.6 9.6-8.5 11.2-4.9-1.6-8.5-5.6-8.5-11.2v-6.6z" fill="#66c0f4" />
      <path d="M20 15v6M20 24.2v.4" stroke="#1b2838" strokeWidth="2.2" strokeLinecap="round" />
    </Mark>
  ),
  nitro: (
    <Mark bg="#9b59f5">
      <rect x="11" y="18" width="18" height="12" rx="1.5" fill="#fff" />
      <rect x="10" y="14.5" width="20" height="4.5" rx="1.2" fill="#f1e8ff" />
      <rect x="18.6" y="14.5" width="2.8" height="15.5" fill="#f25a9b" />
      <path d="M20 14.5c-2-4.6-6.4-4.4-5.4-1.6.6 1.4 3 1.6 5.4 1.6 2.4 0 4.8-.2 5.4-1.6 1-2.8-3.4-3-5.4 1.6z" fill="#f25a9b" />
    </Mark>
  ),
  deal: (
    <Mark bg="#d93838">
      <path d="M14 26l12-12" stroke="#fff" strokeWidth="2.4" strokeLinecap="round" />
      <circle cx="15" cy="15.5" r="2.6" fill="none" stroke="#fff" strokeWidth="2.2" />
      <circle cx="25" cy="24.5" r="2.6" fill="none" stroke="#fff" strokeWidth="2.2" />
    </Mark>
  ),
};

// "nik.eth" → nik, "mira_k" → mira, "claim_drop2" → claim, "Sam (Design)" → sam.
export function avatarKey(name) {
  if (!name) return null;
  const key = String(name).toLowerCase().split(/[\s._(]/)[0].replace(/\d+$/, '');
  return ART[key] ? key : null;
}

export function hasAvatar(name) {
  return avatarKey(name) !== null;
}

// The picture for a member name, or null when there is none (the caller then shows an initial).
export function MemberAvatar({ name, size = 28 }) {
  const key = avatarKey(name);
  if (!key) return null;
  return (
    <svg width={size} height={size} viewBox="0 0 40 40" aria-hidden="true" focusable="false" style={{ display: 'block', borderRadius: '50%', flexShrink: 0 }}>
      {ART[key]}
    </svg>
  );
}

// The example group's picture: an isometric block, for "Base builders".
export function GroupAvatar({ size = 32 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 40 40" aria-hidden="true" focusable="false" style={{ display: 'block', borderRadius: '50%', flexShrink: 0 }}>
      <rect width="40" height="40" fill="#2257d6" />
      <path d="M20 9l9.5 5.3L20 19.6l-9.5-5.3z" fill="#ffffff" />
      <path d="M10.5 14.3l9.5 5.3V31l-9.5-5.3z" fill="#c9d8ff" />
      <path d="M29.5 14.3L20 19.6V31l9.5-5.3z" fill="#8eabf5" />
    </svg>
  );
}
