import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { BotStatusDot } from './GuildizerPulse';

global.IS_REACT_ACT_ENVIRONMENT = true;

test('compact dot hides its label in a 1px box, not a full-width one', () => {
  const el = document.createElement('div'); document.body.appendChild(el);
  const root = createRoot(el);
  act(() => { root.render(<BotStatusDot online compact />); });
  const label = [...el.querySelectorAll('span')].filter((s) => s.textContent === 'Bot online').pop();
  const cls = [...label.classList].find((c) => c.startsWith('css-') && c !== 'MuiBox-root');
  const css = [...document.querySelectorAll('style')].map((s) => s.textContent).join('\n')
    .split('}').filter((r) => r.includes(cls)).join('}').replace(/\s/g, '');
  // sx width: 1 means 100%; a full-width absolute label pushed the phone page sideways.
  expect(css).not.toMatch(/width:100%/);
  expect(css).toMatch(/width:1px/);
  expect(css).toMatch(/white-space:nowrap/);
  act(() => root.unmount()); el.remove();
});
