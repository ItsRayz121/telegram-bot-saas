import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import MoveGroupsCard from './MoveGroupsCard';
import { customBots } from '../services/api';

vi.mock('../services/api', () => ({ customBots: { moveToOfficial: vi.fn() } }));
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

const move = (states, extra = {}) => ({
  enabled: true, add_url: 'https://t.me/telegizer_bot?startgroup=setup', official_username: 'telegizer_bot',
  groups: states.map((state, i) => ({ telegram_group_id: String(i), title: `Group ${i}`, state })),
  all_moved: states.every((s) => s === 'moved'), ...extra,
});

let host;
let root;
const show = (m, onMoved) => act(async () => root.render(
  <MemoryRouter><MoveGroupsCard botId={5} botUsername="acme_bot" move={m} onMoved={onMoved} /></MemoryRouter>,
));
const moveLink = () => host.querySelector('a[href^="https://t.me/"]');
const comeBack = () => act(async () => { window.dispatchEvent(new Event('focus')); });

describe('MoveGroupsCard', () => {
  beforeEach(() => {
    customBots.moveToOfficial.mockReset();
    host = document.body.appendChild(document.createElement('div'));
    root = createRoot(host);
  });
  afterEach(async () => { await act(async () => root.unmount()); host.remove(); });

  it('opens Telegram and records the request in one tap, then checks again on return', async () => {
    const onMoved = vi.fn();
    customBots.moveToOfficial
      .mockResolvedValueOnce({ data: move(['add_bot']) })
      .mockResolvedValueOnce({ data: move(['moved']) });
    await show(move(['add_bot']), onMoved);
    await comeBack();
    expect(customBots.moveToOfficial).not.toHaveBeenCalled();
    expect(moveLink().textContent).toBe('Move to @telegizer_bot');
    moveLink().addEventListener('click', (e) => e.preventDefault());
    await act(async () => { moveLink().click(); });
    expect(onMoved).not.toHaveBeenCalled();
    await comeBack();
    expect(customBots.moveToOfficial).toHaveBeenCalledTimes(2);
    expect(onMoved).toHaveBeenCalled();
    expect(moveLink()).toBeNull();
  });

  it('says what to do when the account cannot be matched', async () => {
    await show(move(['needs_telegram']));
    expect(host.querySelector('a[href="/settings"]').textContent).toBe('Connect Telegram in Settings');
  });

  it('is hidden when moving is switched off', async () => {
    await show(move(['add_bot'], { enabled: false }));
    expect(host.textContent).toBe('');
  });
});
