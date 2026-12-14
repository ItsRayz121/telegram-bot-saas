import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';

vi.mock('../../../services/guildizerApi', () => ({ default: { get: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
vi.mock('../../../context/GuildizerUiPrefsContext', () => ({
  useGuildizerUiPrefs: () => ({ ready: true, isOpen: () => true, toggle: () => {} }),
}));
import guildizerApi from '../../../services/guildizerApi';
import { AiProviderCard } from './AiSubtabs';

global.IS_REACT_ACT_ENVIRONMENT = true;
const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });

function mount(settings) {
  guildizerApi.get.mockImplementation((url) => Promise.resolve({ data: url.endsWith('/ai-settings') ? settings
    : { provider: 'openai', provider_connected: true } }));
  const el = document.createElement('div'); document.body.appendChild(el);
  const root = createRoot(el);
  act(() => { root.render(<MemoryRouter><AiProviderCard guildId="1" /></MemoryRouter>); });
  return { el, root };
}

test('short status, own-key field and model picker; no long paragraph', async () => {
  const { el, root } = mount({ has_own_key: false, key_last4: null, model: 'gpt-4o-mini', models: ['gpt-4o-mini', 'gpt-4o'], byok_enabled: true, platform_configured: true });
  await flush();
  expect(el.textContent).toContain('Platform AI');
  expect(el.textContent).not.toContain('no billing to set up');
  // The key field stays hidden until "Use my key" is pressed.
  expect(el.querySelector('input[aria-label="Your OpenAI API key"]')).toBeNull();
  act(() => { [...el.querySelectorAll('button')].find((b) => b.textContent === 'Use my key').click(); });
  expect(el.querySelector('input[aria-label="Your OpenAI API key"]')).not.toBeNull();
  expect(el.textContent).toContain('gpt-4o-mini');
  act(() => root.unmount()); el.remove();
});

test('saving a key sends it once and shows only the last 4 characters', async () => {
  const { el, root } = mount({ has_own_key: false, model: 'gpt-4o-mini', models: ['gpt-4o-mini'], byok_enabled: true, platform_configured: true });
  await flush();
  guildizerApi.put.mockResolvedValue({ data: { has_own_key: true, key_last4: 'WXYZ', model: 'gpt-4o-mini', models: ['gpt-4o-mini'], byok_enabled: true, platform_configured: true } });
  act(() => { [...el.querySelectorAll('button')].find((b) => b.textContent === 'Use my key').click(); });
  const input = el.querySelector('input[aria-label="Your OpenAI API key"]');
  const set = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
  act(() => { set.call(input, 'sk-own-1234567890abcdefWXYZ'); input.dispatchEvent(new Event('input', { bubbles: true })); });
  const save = [...el.querySelectorAll('button')].find((b) => b.textContent === 'Save key');
  await act(async () => { save.click(); });
  await flush();
  expect(guildizerApi.put).toHaveBeenCalledWith('/api/guilds/1/ai-settings', { api_key: 'sk-own-1234567890abcdefWXYZ' });
  expect(el.textContent).toContain('WXYZ');
  expect(el.textContent).not.toContain('sk-own-1234567890');
  act(() => root.unmount()); el.remove();
});
