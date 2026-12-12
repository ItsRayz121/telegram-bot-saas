import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import IssueTip from './IssueTip';

global.IS_REACT_ACT_ENVIRONMENT = true;

let root; let el;
function render(ui) {
  if (!root) {
    el = document.createElement('div');
    document.body.appendChild(el);
    root = createRoot(el);
  }
  act(() => { root.render(ui); });
}
const button = () => document.querySelector('[aria-label^="Issue:"]');

afterEach(() => {
  act(() => root?.unmount());
  el?.remove();
  root = null;
  localStorage.clear();
});

const tip = (signature) => (
  <IssueTip id="gz:roleorder:1" signature={signature} title="Role below 6 roles" fix="Drag Guildizer up.">
    It can’t act on members with higher roles.
  </IssueTip>
);

test('shows a warning button that opens title, details and how to fix', () => {
  render(tip('a,b'));
  expect(button()).not.toBeNull();
  act(() => { button().click(); });
  const text = document.body.textContent;
  expect(text).toContain('Role below 6 roles');
  expect(text).toContain('It can’t act on members with higher roles.');
  expect(text).toContain('Drag Guildizer up.');
});

test('Noted hides it while the condition is unchanged', () => {
  render(tip('a,b'));
  act(() => { button().click(); });
  const noted = [...document.querySelectorAll('button')].find((b) => b.textContent === 'Noted');
  act(() => { noted.click(); });
  expect(button()).toBeNull();
  render(tip('a,b'));
  expect(button()).toBeNull();
});

test('comes back when the condition changes', () => {
  localStorage.setItem('gz:roleorder:1', 'a,b');
  render(tip('a,b,c'));
  expect(button()).not.toBeNull();
});
