import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import CommandManagementTable, { validSeconds, nextRoles } from './CommandManagementTable';

global.IS_REACT_ACT_ENVIRONMENT = true;

const rows = [
  { command: '/xp', scope: 'all_group', topic_ids: [], delete_command: true, delete_reply: true, seconds: 30, enabled: true },
  { command: '/rank', scope: 'specific_topics', topic_ids: [], delete_command: false, delete_reply: true, seconds: 45, enabled: true },
];
const limits = { min_seconds: 1, max_seconds: 86400, can_delete_command: true };
const mounted = [];

function render(ui) {
  const el = document.createElement('div');
  document.body.appendChild(el);
  const root = createRoot(el);
  act(() => { root.render(ui); });
  mounted.push([root, el]);
  return { el, rerender: (u) => act(() => { root.render(u); }) };
}
afterEach(() => { mounted.splice(0).forEach(([r, el]) => { act(() => r.unmount()); el.remove(); }); });

const q = (el, label) => el.querySelector(`[aria-label="${label}"]`);
// React tracks input values itself; set through the native setter so onChange fires.
function pick(select, value) {
  const set = Object.getOwnPropertyDescriptor(window.HTMLSelectElement.prototype, 'value').set;
  act(() => { set.call(select, value); select.dispatchEvent(new Event('change', { bubbles: true })); });
}
const times = (el) => [...el.querySelectorAll('select')].filter((s) => (s.getAttribute('aria-label') || '').endsWith(' after'));
const click = (node) => act(() => { node.click(); });

test('shows the approved columns and one independent row per command', () => {
  const { el } = render(<CommandManagementTable rows={rows} limits={limits} onChange={() => {}} onSave={() => {}} />);
  const heads = [...el.querySelectorAll('th')].map((h) => h.textContent.trim());
  expect(heads).toEqual(['Command', 'Who can access', 'Where', 'Delete command', 'Delete reply', 'Time', 'Status']);
  expect(times(el).map((i) => i.value)).toEqual(['30', '45']);
  // A picker, not a typed number: it offers readable presets.
  expect([...times(el)[0].options].map((o) => o.textContent)).toContain('1m');
});

test('editing one row reports only that command', () => {
  const onChange = vi.fn();
  const { el } = render(<CommandManagementTable rows={rows} limits={limits} onChange={onChange} onSave={() => {}} />);
  pick(times(el)[0], '10');
  expect(onChange).toHaveBeenLastCalledWith('/xp', { seconds: 10, _invalid: false });
  click(q(el, '/rank enabled'));
  expect(onChange).toHaveBeenLastCalledWith('/rank', { enabled: false });
  click(q(el, 'Delete /xp reply'));
  expect(onChange).toHaveBeenLastCalledWith('/xp', { delete_reply: false });
});

test('unsaved changes show a sticky save bar, an edited dot, and Discard', () => {
  const onSave = vi.fn();
  const onDiscard = vi.fn();
  const edited = [{ ...rows[0], _dirty: true }, rows[1]];
  const { el, rerender } = render(<CommandManagementTable rows={edited} limits={limits} dirty onChange={() => {}} onSave={onSave} onDiscard={onDiscard} />);
  expect(el.textContent).toContain('Unsaved changes');
  expect(el.querySelectorAll('[data-testid="row-dirty"]').length).toBe(1);
  click([...el.querySelectorAll('button')].find((b) => b.textContent.trim() === 'Save'));
  expect(onSave).toHaveBeenCalledTimes(1);
  click([...el.querySelectorAll('button')].find((b) => b.textContent.trim() === 'Discard'));
  expect(onDiscard).toHaveBeenCalledTimes(1);
  rerender(<CommandManagementTable rows={rows} limits={limits} dirty={false} onChange={() => {}} onSave={onSave} onDiscard={onDiscard} />);
  expect(el.textContent).not.toContain('Unsaved changes');
});

test('the time picker only offers values inside the limits, and invalid state blocks saving', () => {
  const onChange = vi.fn();
  const tight = { ...limits, min_seconds: 5, max_seconds: 60 };
  const { el, rerender } = render(<CommandManagementTable rows={rows} limits={tight} onChange={onChange} onSave={() => {}} />);
  const values = [...times(el)[0].options].map((o) => Number(o.value));
  expect(Math.min(...values)).toBeGreaterThanOrEqual(5);
  expect(values.filter((v) => v !== 30 && v !== 45).every((v) => v <= 60)).toBe(true);
  rerender(<CommandManagementTable rows={rows} limits={limits} invalid onChange={onChange} onSave={() => {}} />);
  expect([...el.querySelectorAll('button')].find((b) => b.textContent.includes('Save commands')).disabled).toBe(true);
  expect(validSeconds('0', limits)).toBe(false);
  expect(validSeconds('1.5', limits)).toBe(false);
  expect(validSeconds('86400', limits)).toBe(true);
});

test('on a phone each command is one card with no table', () => {
  const orig = window.matchMedia;
  window.matchMedia = (query) => ({
    matches: true, media: query, onchange: null,
    addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {}, dispatchEvent() { return false; },
  });
  try {
    const onChange = vi.fn();
    const { el } = render(<CommandManagementTable rows={rows} limits={limits} onChange={onChange} onSave={() => {}} />);
    expect(el.querySelector('table')).toBeNull();
    expect(el.textContent).toContain('/xp');
    expect(el.textContent).toContain('Who can use it');
    click(q(el, '/rank enabled'));
    expect(onChange).toHaveBeenLastCalledWith('/rank', { enabled: false });
    pick(times(el)[1], '60');
    expect(onChange).toHaveBeenLastCalledWith('/rank', { seconds: 60, _invalid: false });
  } finally {
    window.matchMedia = orig;
  }
});

test('Discord mode: delete-command is disabled with an explanation, access is read-only', () => {
  const { el } = render(
    <CommandManagementTable
      rows={rows} accessMode="fixed" accessLabel={() => '2 channels'}
      limits={{ ...limits, can_delete_command: false, note: 'Discord cannot delete slash commands.' }}
      onChange={() => {}} onSave={() => {}}
    />,
  );
  expect(el.textContent).toContain('Discord cannot delete slash commands.');
  // A one-line hint, not a boxed banner.
  expect([...el.querySelectorAll('.MuiAlert-root')].some((n) => n.textContent.includes('Discord cannot delete'))).toBe(false);
  expect(q(el, 'Delete /xp message').disabled).toBe(true);
  expect(el.textContent.match(/2 channels/g)).toHaveLength(2);
});

test('Discord select mode: every row picks who can run it; opening a destructive command warns; note can be hidden', () => {
  const changes = [];
  const drows = [
    { ...rows[0], command: '/ban', access: 'everyone' },
    { ...rows[1], command: '/rank', scope: 'all_group', access: 'admins' },
  ];
  const { el } = render(
    <CommandManagementTable
      rows={drows} accessMode="select" dangerous={['/ban']} showNote={false}
      limits={{ ...limits, can_delete_command: false, note: 'Discord cannot delete slash commands.' }}
      onChange={(c, p) => changes.push([c, p])} onSave={() => {}}
    />,
  );
  expect(el.textContent).not.toContain('Discord cannot delete slash commands.');
  expect(q(el, 'Who can run /ban')).toBeTruthy();
  expect(q(el, 'Who can run /rank')).toBeTruthy();
  expect(el.textContent).toContain('Any member can run this');
  expect(el.textContent.match(/Any member can run this/g)).toHaveLength(1);   // /rank is not dangerous
});

test('selected-topics rows reveal the topic picker and a warning shows failed cleanups', () => {
  const { el } = render(<CommandManagementTable rows={rows} limits={limits} failures={3} topics={[{ thread_id: 7, name: 'Chat' }]} onChange={() => {}} onSave={() => {}} />);
  expect(el.textContent).toContain('Chat');
  expect(el.textContent).toContain('3 cleanups failed');
});

describe('Who Can Access roles', () => {
  it('maps picks to a role restriction', () => {
    expect(nextRoles(['admins'])).toEqual(['admins']);
    expect(nextRoles(['everyone', 'admins'])).toEqual(['admins']);   // picking a role drops Everyone
    expect(nextRoles(['admins', 'everyone'])).toEqual([]);           // picking Everyone clears roles
    expect(nextRoles(['admins', 'members'])).toEqual([]);            // both = everyone
    expect(nextRoles([])).toEqual([]);
  });
});

test('timer stays usable when nothing is set to delete; picking a time turns on reply deletion', () => {
  const onChange = vi.fn();
  const off = [{ ...rows[0], delete_command: false, delete_reply: false }];
  const { el } = render(<CommandManagementTable rows={off} limits={{ ...limits, can_delete_command: false }} onChange={onChange} onSave={() => {}} />);
  const t = times(el)[0];
  expect(t.disabled).toBe(false);
  pick(t, '60');
  expect(onChange).toHaveBeenLastCalledWith('/xp', { seconds: 60, _invalid: false, delete_reply: true });
});
