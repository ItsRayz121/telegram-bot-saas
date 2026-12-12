import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { vi } from 'vitest';

let phone = true;
vi.mock('@mui/material/useMediaQuery', () => ({ default: () => phone }));

const { default: ResponsiveTable } = await import('./ResponsiveTable');

global.IS_REACT_ACT_ENVIRONMENT = true;
let root; let el;
function render(ui) {
  el = document.createElement('div');
  document.body.appendChild(el);
  root = createRoot(el);
  act(() => { root.render(ui); });
}
afterEach(() => { act(() => root.unmount()); el.remove(); });

const LONG = 'a_really_long_member_name_that_would_push_the_layout_sideways';
const columns = [
  { key: 'name', label: 'User', primary: true },
  { key: 'xp', label: 'XP' },
  { key: 'level', label: 'Level', render: (r) => `Lv ${r.level}` },
];
const rows = [{ id: 1, name: LONG, xp: 640, level: 7 }];

test('phone: one card per row, every field visible, long title ellipsized', () => {
  phone = true;
  render(<ResponsiveTable columns={columns} rows={rows} rowKey="id" />);
  expect(el.querySelector('table')).toBeNull();
  const title = [...el.querySelectorAll('p,span')].find((n) => n.textContent === LONG);
  expect(title).toBeTruthy();
  expect(getComputedStyle(title).textOverflow).toBe('ellipsis');
  expect(el.textContent).toContain('XP');
  expect(el.textContent).toContain('640');
  expect(el.textContent).toContain('Lv 7');
});

test('desktop: renders a table with headers', () => {
  phone = false;
  render(<ResponsiveTable columns={columns} rows={rows} rowKey="id" />);
  expect(el.querySelector('table')).not.toBeNull();
  expect([...el.querySelectorAll('th')].map((t) => t.textContent)).toEqual(['User', 'XP', 'Level']);
});

test('empty rows show the empty text', () => {
  phone = true;
  render(<ResponsiveTable columns={columns} rows={[]} rowKey="id" empty="No members yet." />);
  expect(el.textContent).toContain('No members yet.');
});
