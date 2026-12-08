import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';

vi.mock('../../services/guildizerApi', () => ({ default: { get: vi.fn(), post: vi.fn() } }));
vi.mock('./GuildizerServers', () => ({ ServerCard: () => null, PermissionsDialog: () => null }));

import { SetupIssues } from './GuildizerBots';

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
afterEach(() => { while (mounted.length) { const [r, e] = mounted.pop(); act(() => r.unmount()); e.remove(); } });

const URL = 'https://discord.com/developers/applications/42/bot';

test('names each switch with its fix, links the Bot page, and re-checks', () => {
  const onCheck = vi.fn();
  const el = render(<SetupIssues onCheck={onCheck} issues={[
    { key: 'members_intent', title: 'Server Members Intent is off', fix: 'Turn it on.', url: URL },
    { key: 'code_grant', title: 'Requires OAuth2 Code Grant is on', fix: 'Turn it off.', url: URL },
  ]} />);
  expect(el.textContent).toContain('Server Members Intent is off');
  expect(el.textContent).toContain('Requires OAuth2 Code Grant is on');
  expect(el.querySelectorAll(`a[href="${URL}"]`)).toHaveLength(2);
  act(() => { [...el.querySelectorAll('button')].find((b) => b.textContent === 'Check again').click(); });
  expect(onCheck).toHaveBeenCalled();
});

test('all good, or not checked yet', () => {
  expect(render(<SetupIssues issues={[]} onCheck={() => {}} />).textContent).toContain('look right');
  expect(render(<SetupIssues issues={null} onCheck={() => {}} />).textContent).toBe('');
});
