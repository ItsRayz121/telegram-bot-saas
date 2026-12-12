import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import useKeyboardOpen, { keyboardLooksOpen } from './useKeyboardOpen';

global.IS_REACT_ACT_ENVIRONMENT = true;

test('keyboard counts as open when a text field is focused and the visible area shrank', () => {
  expect(keyboardLooksOpen({ viewport: 400, layout: 800, editing: true })).toBe(true);
  expect(keyboardLooksOpen({ viewport: 780, layout: 800, editing: true })).toBe(false);
  expect(keyboardLooksOpen({ viewport: 400, layout: 800, editing: false })).toBe(false);
});

test('hook reports open after focusing an input on a shrunk viewport', () => {
  const listeners = {};
  window.visualViewport = { height: 800, addEventListener: (t, f) => { listeners[t] = f; }, removeEventListener: () => {} };
  Object.defineProperty(window, 'innerHeight', { value: 800, configurable: true });
  let seen = null;
  function Probe() { seen = useKeyboardOpen(); return <input aria-label="x" />; }
  const el = document.createElement('div'); document.body.appendChild(el);
  const root = createRoot(el);
  act(() => { root.render(<Probe />); });
  expect(seen).toBe(false);
  act(() => { el.querySelector('input').focus(); window.visualViewport.height = 420; listeners.resize(); });
  expect(seen).toBe(true);
  act(() => { el.querySelector('input').blur(); window.visualViewport.height = 800; listeners.resize(); });
  expect(seen).toBe(false);
  act(() => root.unmount()); el.remove();
});
