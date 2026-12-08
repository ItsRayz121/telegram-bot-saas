import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import StatusChip from './StatusChip';
import EmptyState from './EmptyState';

global.IS_REACT_ACT_ENVIRONMENT = true;
const mounted = [];
function render(ui) {
  const el = document.createElement('div');
  document.body.appendChild(el);
  const root = createRoot(el);
  act(() => { root.render(ui); });
  mounted.push([root, el]);
  return el;
}
afterEach(() => {
  while (mounted.length) {
    const [root, el] = mounted.pop();
    act(() => root.unmount());
    el.remove();
  }
});

describe('StatusChip', () => {
  test.each([
    [true, 'On'], [false, 'Off'], [3, '3 on'], [0, 'Off'], ['Partial', 'Partial'],
  ])('%p -> %s', (status, label) => {
    expect(render(<StatusChip status={status} />).textContent).toBe(label);
  });
  test('renders nothing without a status', () => {
    expect(render(<StatusChip status={null} />).innerHTML).toBe('');
    expect(render(<StatusChip />).innerHTML).toBe('');
  });
});

describe('EmptyState', () => {
  test('shows the line and the action', () => {
    const el = render(<EmptyState text="No workflows yet" action={<button type="button">Create</button>} />);
    expect(el.textContent).toContain('No workflows yet');
    expect(el.querySelector('button').textContent).toBe('Create');
  });
});
