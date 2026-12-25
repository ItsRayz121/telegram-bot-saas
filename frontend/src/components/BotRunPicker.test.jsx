import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import BotRunPicker from './BotRunPicker';
import { customBots } from '../services/api';

vi.mock('../services/api', () => ({ customBots: { chooseRunning: vi.fn(() => Promise.resolve({ data: { failed: [] } })) } }));
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

const bot = (id, groups, status = 'active', pause_reason = null) => ({
  id, bot_username: `b${id}_bot`, linked_groups_count: groups, status, pause_reason,
});
let host;
let root;
const saved = vi.fn();
const show = (bots, limit) => act(async () => root.render(<BotRunPicker bots={bots} limit={limit} onSaved={saved} />));
const boxes = () => [...host.querySelectorAll('input[type=checkbox]')];
const button = (t) => [...host.querySelectorAll('button')].find((b) => b.textContent === t);

describe('BotRunPicker', () => {
  beforeEach(() => { vi.clearAllMocks(); host = document.body.appendChild(document.createElement('div')); root = createRoot(host); });
  afterEach(async () => { await act(async () => root.unmount()); host.remove(); });

  it('stays hidden when the plan covers every bot, or covers none', async () => {
    await show([bot(1, 1), bot(2, 1), bot(3, 0, 'paused', 'moved'), bot(4, 0, 'inactive')], 2);
    expect(host.textContent).toBe('');
    await show([bot(1, 1)], 0);
    expect(host.textContent).toBe('');
  });

  it('suggests the busiest bots, never allows more than the plan, and saves the choice', async () => {
    await show([bot(1, 1), bot(2, 9), bot(3, 5)], 2);
    expect(boxes().map((b) => b.checked)).toEqual([false, true, true]);
    expect(boxes()[0].disabled).toBe(true);
    expect(host.textContent).toContain('@b1_bot will stop moderating its groups');
    await act(async () => boxes()[2].click());
    await act(async () => boxes()[0].click());
    await act(async () => button('Save choice').click());
    expect(customBots.chooseRunning).toHaveBeenCalledWith([2, 1]);
    expect(saved).toHaveBeenCalled();
  });

  it('lets the owner swap later', async () => {
    await show([bot(1, 1), bot(2, 9, 'paused', 'plan_limit')], 1);
    expect(boxes()).toHaveLength(0);
    await act(async () => button('Choose which bots run').click());
    expect(button('Save choice').disabled).toBe(true);
    await act(async () => boxes()[0].click());
    await act(async () => boxes()[1].click());
    await act(async () => button('Save choice').click());
    expect(customBots.chooseRunning).toHaveBeenCalledWith([2]);
  });
});
