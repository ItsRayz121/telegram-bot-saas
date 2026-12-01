import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const sdkState = { authorize: null, authenticate: null, openExternalLink: null };

vi.mock('@discord/embedded-app-sdk', () => ({
  DiscordSDK: class {
    constructor(clientId) {
      this.clientId = clientId;
      this.guildId = '42';
      this.channelId = '7';
      this.commands = {
        authorize: (...a) => sdkState.authorize(...a),
        authenticate: (...a) => sdkState.authenticate(...a),
        openExternalLink: (...a) => sdkState.openExternalLink(...a),
      };
    }
    ready() { return Promise.resolve(); }
  },
}));

import {
  detectDiscordActivity, startActivity, getActivityBearer, __resetForTests, ActivityError,
  externalTarget,
} from './discordActivity';

describe('externalTarget', () => {
  const here = 'https://1514145107559845949.discordsays.com/guildizer/servers/42';
  it('opens other sites in the browser', () => {
    expect(externalTarget('https://twitterapi.io/x', here)).toBe('https://twitterapi.io/x');
  });
  it('keeps in-app links inside the Activity', () => {
    expect(externalTarget('/guildizer/servers/42?tab=Analytics', here)).toBe(null);
  });
  it('sends new-tab links to our own pages to the real site', () => {
    expect(externalTarget('/terms#x', here, { newTab: true })).toBe('https://telegizer.com/terms#x');
  });
  it('ignores javascript: and junk, passes mailto:', () => {
    expect(externalTarget('javascript:alert(1)', here)).toBe(null);
    expect(externalTarget('mailto:help@telegizer.com', here)).toBe('mailto:help@telegizer.com');
  });
});

describe('detectDiscordActivity', () => {
  it('is true on the discordsays proxy host', () => {
    expect(detectDiscordActivity({ hostname: '1514145107559845949.discordsays.com', search: '' })).toBe(true);
  });
  it('is true with Discord launch params', () => {
    expect(detectDiscordActivity({ hostname: 'localhost', search: '?instance_id=i-1&frame_id=f&platform=desktop' })).toBe(true);
  });
  it('is false on the website', () => {
    expect(detectDiscordActivity({ hostname: 'telegizer.com', search: '?frame_id=x' })).toBe(false);
    expect(detectDiscordActivity({ hostname: 'discordsays.com.evil.com', search: '' })).toBe(false);
  });
  it('ignores launch params on the real site (another app framing it cannot switch modes)', () => {
    expect(detectDiscordActivity({ hostname: 'telegizer.com', search: '?frame_id=x&instance_id=y' })).toBe(false);
  });
  it("ignores other apps' proxy hosts", () => {
    expect(detectDiscordActivity({ hostname: '999.discordsays.com', search: '' })).toBe(false);
  });
});

describe('startActivity', () => {
  let fetchMock;
  beforeEach(() => {
    __resetForTests();
    sdkState.authorize = vi.fn().mockResolvedValue({ code: 'the-code' });
    sdkState.authenticate = vi.fn().mockResolvedValue({});
    fetchMock = vi.fn().mockResolvedValue({
      ok: true, status: 200,
      json: () => Promise.resolve({ session: 'sess-1', access_token: 'at-1', user: { id: '9' } }),
    });
    vi.stubGlobal('fetch', fetchMock);
  });
  afterEach(() => vi.unstubAllGlobals());

  it('swaps the code through the proxy and keeps the session in memory', async () => {
    const ctx = await startActivity();
    expect(ctx).toEqual({ guildId: '42', channelId: '7', user: { id: '9' } });
    expect(sdkState.authorize).toHaveBeenCalledWith(expect.objectContaining({
      response_type: 'code', prompt: 'none', scope: ['identify', 'guilds'],
    }));
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/gapi/auth/activity/token');
    expect(JSON.parse(init.body)).toEqual({ code: 'the-code' });
    expect(sdkState.authenticate).toHaveBeenCalledWith({ access_token: 'at-1' });
    expect(getActivityBearer()).toBe('sess-1');
  });

  it('logs in once for concurrent callers', async () => {
    await Promise.all([startActivity(), startActivity()]);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('reports a switched-off server as disabled, and allows a retry', async () => {
    fetchMock.mockResolvedValueOnce({ ok: false, status: 404, json: () => Promise.resolve({}) });
    await expect(startActivity()).rejects.toMatchObject({ kind: 'disabled' });
    expect(getActivityBearer()).toBe(null);
    await expect(startActivity()).resolves.toMatchObject({ guildId: '42' });
  });

  it('reports a closed consent screen as declined', async () => {
    sdkState.authorize.mockRejectedValueOnce(new Error('closed'));
    const err = await startActivity().catch((e) => e);
    expect(err).toBeInstanceOf(ActivityError);
    expect(err.kind).toBe('declined');
  });

  it('still works when authenticate fails', async () => {
    sdkState.authenticate.mockRejectedValueOnce(new Error('nope'));
    await expect(startActivity()).resolves.toMatchObject({ guildId: '42' });
    expect(getActivityBearer()).toBe('sess-1');
  });
});
