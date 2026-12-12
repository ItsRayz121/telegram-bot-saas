import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { vi } from 'vitest';

vi.mock('../../services/guildizerApi', () => ({ default: { get: vi.fn() } }));
vi.mock('../../context/GuildizerUiPrefsContext', () => ({
  useGuildizerUiPrefs: () => ({ ready: true, isOpen: () => false, toggle: () => {} }),
}));
vi.mock('react-router-dom', () => ({ useSearchParams: () => [new URLSearchParams(), () => {}] }));
const { default: guildizerApi } = await import('../../services/guildizerApi');
const { default: InsightsStrip, DigestPreview } = await import('./InsightsStrip');

global.IS_REACT_ACT_ENVIRONMENT = true;
const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });
async function mount(ui) {
  const el = document.createElement('div'); document.body.appendChild(el);
  const root = createRoot(el);
  act(() => { root.render(ui); });
  await flush();
  return { el, done: () => { act(() => root.unmount()); el.remove(); } };
}

test('lists and notes sit behind info icons, not as lines of text', async () => {
  guildizerApi.get.mockResolvedValue({ data: {
    total: 243, ai_events: 0, rule_events: 243, series: [],
    by_category: [{ category: 'slow_mode', count: 83 }], most_actioned_members: [{ username: 'satoshithe2nd_', count: 20 }],
    note: 'Counts cover every tracked member.',
  } });
  const { el, done } = await mount(<InsightsStrip guildId="1" kind="audit" />);
  expect(el.textContent).not.toContain('slow_mode: 83');
  expect(el.textContent).not.toContain('Counts cover every tracked member.');
  expect(el.querySelector('[aria-label="Info: By type"]')).not.toBeNull();
  expect(el.querySelector('[aria-label="Info: Most actioned"]')).not.toBeNull();
  done();
});

test('AI summary offers a model change', async () => {
  guildizerApi.get.mockResolvedValue({ data: {
    requests: 2, tokens_in: 165, tokens_out: 148, moderation_decisions: 0, moderation_removals: 0, moderation_no_action: 0,
    by_model: [{ model: 'gpt-4o-mini', requests: 2 }], series: [],
  } });
  const onChangeModel = vi.fn();
  const { el, done } = await mount(<InsightsStrip guildId="1" kind="ai" onChangeModel={onChangeModel} />);
  expect(el.textContent).toContain('gpt-4o-mini');
  const btn = [...el.querySelectorAll('button')].find((b) => b.textContent === 'Change model');
  act(() => { btn.click(); });
  expect(onChangeModel).toHaveBeenCalled();
  done();
});

test('digest preview loads only on request', async () => {
  guildizerApi.get.mockClear();
  guildizerApi.get.mockResolvedValue({ data: { text: 'Daily digest', enabled: true } });
  const { el, done } = await mount(<DigestPreview guildId="1" />);
  expect(guildizerApi.get).not.toHaveBeenCalled();
  const btn = [...el.querySelectorAll('button')].find((b) => b.textContent === 'Preview digest');
  await act(async () => { btn.click(); });
  await flush();
  expect(guildizerApi.get).toHaveBeenCalled();
  expect(el.textContent).toContain('Daily digest');
  done();
});
