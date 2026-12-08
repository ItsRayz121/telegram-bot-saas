import React, { useEffect, useState } from 'react';
import { MethodButton } from './AuthFields';
import { auth } from '../../services/api';
import { guildizerSigninUrl } from '../../services/guildizerApi';
import { isTelegramMiniApp } from '../../utils/telegram';

// Discord's logo mark, for the "Continue with Discord" button (Discord's brand
// guidelines allow it on sign-in buttons).
export function DiscordMark({ size = 18 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path
        fill="currentColor"
        d="M20.32 4.37a19.8 19.8 0 0 0-4.89-1.52.07.07 0 0 0-.08.04c-.21.38-.44.87-.61 1.25a18.3 18.3 0 0 0-5.49 0 12.6 12.6 0 0 0-.62-1.25.08.08 0 0 0-.08-.04 19.7 19.7 0 0 0-4.88 1.52.07.07 0 0 0-.03.03C.53 9.05-.32 13.58.1 18.06a.08.08 0 0 0 .03.06 19.9 19.9 0 0 0 5.99 3.03.08.08 0 0 0 .08-.03c.46-.63.87-1.3 1.23-1.99a.08.08 0 0 0-.04-.1 13.1 13.1 0 0 1-1.87-.9.08.08 0 0 1 0-.13l.37-.29a.07.07 0 0 1 .08-.01c3.93 1.79 8.18 1.79 12.06 0a.07.07 0 0 1 .08 0l.37.3a.08.08 0 0 1 0 .13c-.6.35-1.22.65-1.87.89a.08.08 0 0 0-.04.11c.36.7.77 1.36 1.22 1.99a.08.08 0 0 0 .09.03 19.8 19.8 0 0 0 6-3.03.08.08 0 0 0 .03-.06c.5-5.18-.84-9.67-3.55-13.66a.06.06 0 0 0-.03-.03ZM8.02 15.33c-1.18 0-2.16-1.09-2.16-2.42s.96-2.42 2.16-2.42c1.21 0 2.18 1.1 2.16 2.42 0 1.33-.96 2.42-2.16 2.42Zm7.97 0c-1.18 0-2.15-1.09-2.15-2.42s.95-2.42 2.15-2.42c1.21 0 2.18 1.1 2.16 2.42 0 1.33-.95 2.42-2.16 2.42Z"
      />
    </svg>
  );
}

let configPromise = null;
function getDiscordConfig() {
  if (!configPromise) {
    configPromise = auth.discordConfig()
      .then((r) => r.data || { enabled: false })
      .catch(() => { configPromise = null; return { enabled: false }; });
  }
  return configPromise;
}

// null while checking, then true/false. Off inside the Telegram Mini App and when
// the Guildizer API isn't configured on this build.
export function useDiscordSignInAvailable() {
  const [ok, setOk] = useState(() => (isTelegramMiniApp() || !guildizerSigninUrl() ? false : null));
  useEffect(() => {
    if (ok === false) return undefined;
    let alive = true;
    getDiscordConfig().then((c) => { if (alive) setOk(!!c.enabled); });
    return () => { alive = false; };
  }, [ok]);
  return ok;
}

export function startDiscordSignIn(refCode = '') {
  try {
    if (refCode) sessionStorage.setItem('discord_signin_ref', refCode);
    else sessionStorage.removeItem('discord_signin_ref');
  } catch { /* storage blocked: the referral is just not credited */ }
  window.location.href = guildizerSigninUrl();
}

export default function DiscordButton({ available, refCode = '', label = 'Continue with Discord' }) {
  if (!available) return null;
  return (
    <MethodButton icon={<DiscordMark />} onClick={() => startDiscordSignIn(refCode)}>
      {label}
    </MethodButton>
  );
}
