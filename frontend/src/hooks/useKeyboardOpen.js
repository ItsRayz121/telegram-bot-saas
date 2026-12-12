import { useEffect, useState } from 'react';

const EDITABLE = 'input:not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit]), textarea, [contenteditable="true"]';

// The on-screen keyboard shrinks the visual viewport; a quarter of the screen is
// a safe line (browser toolbars collapsing move it far less).
export function keyboardLooksOpen({ viewport, layout, editing }) {
  return Boolean(editing) && viewport < layout * 0.75;
}

function editing() {
  const a = document.activeElement;
  return Boolean(a && a.matches && a.matches(EDITABLE));
}

/**
 * True while the phone keyboard is up for a text field. Sticky bars (top nav,
 * server header, bottom nav) hide while it is, so the field being typed in is
 * not squeezed between them; the focused field is scrolled to the middle.
 */
export default function useKeyboardOpen() {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const vv = window.visualViewport;
    if (!vv) return undefined;
    const check = () => {
      const now = keyboardLooksOpen({ viewport: vv.height, layout: window.innerHeight, editing: editing() });
      setOpen(now);
      if (now) {
        const a = document.activeElement;
        // Let the layout settle (bars hiding) before centering the field.
        setTimeout(() => a?.scrollIntoView?.({ block: 'center', behavior: 'smooth' }), 50);
      }
    };
    vv.addEventListener('resize', check);
    document.addEventListener('focusin', check);
    document.addEventListener('focusout', check);
    return () => {
      vv.removeEventListener('resize', check);
      document.removeEventListener('focusin', check);
      document.removeEventListener('focusout', check);
    };
  }, []);
  return open;
}
