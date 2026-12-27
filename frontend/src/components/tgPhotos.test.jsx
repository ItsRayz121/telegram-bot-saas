import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { PersonPic, TgAvatar, TelegramBotIdentity, groupPhotoKey, scopeFromPath } from './tgPhotos';
import { useBotIdentity } from './botIdentity';

const get = vi.hoisted(() => vi.fn());
vi.mock('../services/api', () => ({ default: { get } }));
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
let host;
let root;
beforeEach(() => { host = document.body.appendChild(document.createElement('div')); root = createRoot(host); });
afterEach(async () => { await act(async () => root.unmount()); host.remove(); get.mockReset(); window.history.pushState({}, '', '/'); });
const show = async (ui) => {
  await act(async () => root.render(ui));
  await act(async () => { await new Promise((res) => { setTimeout(res, 120); }); });
};

const Name = () => <p>{useBotIdentity().name || 'ours'}</p>;

describe('Telegram pictures', () => {
  it('reads the group from the address of its page', () => {
    expect(scopeFromPath('/groups/-1007/campaigns')).toBe('official:-1007');
    expect(scopeFromPath('/bot/3/group/9?tab=x')).toBe('bot:3:9');
    expect(scopeFromPath('/guildizer/servers/5')).toBe('');
    expect([groupPhotoKey('/groups/-1007'), groupPhotoKey('/bot/3/group/9'), groupPhotoKey('/x')]).toEqual(['g:-1007', 'lg:3:9', null]);
  });

  it('asks once for everything on the page and keeps the letter when there is no picture', async () => {
    window.history.pushState({}, '', '/groups/-1007');
    get.mockResolvedValue({ data: { photos: { 'u:1': 'data:image/webp;base64,AA', 'u:2': null }, pending: [] } });
    await show(<><TgAvatar photo="u:1">A</TgAvatar><TgAvatar photo="u:1">A</TgAvatar><TgAvatar photo="u:2">B</TgAvatar></>);
    expect(host.querySelectorAll('img')).toHaveLength(2);
    expect(host.textContent).toBe('B');
    expect(get).toHaveBeenCalledTimes(1);
    expect(get.mock.calls[0][1].params).toEqual({ keys: 'u:1,u:2', scope: 'official:-1007' });
  });

  it('shows no picture when a row is about nobody', async () => {
    await show(<><PersonPic id={null} name={undefined} /><PersonPic id={null} name="@zoe" /></>);
    expect(host.textContent).toBe('Z');
  });

  it('asks for nothing outside a Telegram group', async () => {
    window.history.pushState({}, '', '/guildizer/servers/5');
    await show(<TgAvatar photo="u:8">C</TgAvatar>);
    expect(get).not.toHaveBeenCalled();
  });

  it('gives previews the name of a custom bot', async () => {
    window.history.pushState({}, '', '/bot/3/group/9');
    get.mockResolvedValue({ data: { photos: { bot: null }, pending: [], bot_name: 'Gate Bot' } });
    await show(<TelegramBotIdentity><Name /></TelegramBotIdentity>);
    expect(host.textContent).toBe('Gate Bot');
  });
});
