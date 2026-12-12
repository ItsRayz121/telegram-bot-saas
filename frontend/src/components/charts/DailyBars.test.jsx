import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { vi } from 'vitest';
import DailyBars from './DailyBars';

global.IS_REACT_ACT_ENVIRONMENT = true;

const series = Array.from({ length: 30 }, (_, i) => ({ date: `2026-11-${String(i + 1).padStart(2, '0')}`, leaves: i % 3 }));

test('30 days fit the width: no minimum width that forces sideways scrolling', () => {
  const el = document.createElement('div'); document.body.appendChild(el);
  const root = createRoot(el);
  act(() => { root.render(<DailyBars series={series} keys={[{ key: 'leaves', label: 'Leaves', color: '#f00' }]} />); });
  const css = [...document.querySelectorAll('style')].map((n) => n.textContent).join('');
  expect(css).toContain('grid-template-columns');
  expect(css).not.toMatch(/min-width:\s*\d{3,}px/);
  act(() => root.unmount()); el.remove();
});

test('tapping a bar reports its day', () => {
  const onBarClick = vi.fn();
  const el = document.createElement('div'); document.body.appendChild(el);
  const root = createRoot(el);
  act(() => { root.render(<DailyBars series={series.slice(0, 3)} onBarClick={onBarClick} keys={[{ key: 'leaves', label: 'Leaves', color: '#f00' }]} />); });
  const bar = el.querySelector('[aria-label^="Nov 2"]');
  act(() => { bar.click(); });
  expect(onBarClick).toHaveBeenCalledWith('2026-11-02');
  act(() => root.unmount()); el.remove();
});
