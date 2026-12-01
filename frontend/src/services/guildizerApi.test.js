import { describe, it, expect, beforeEach, vi } from 'vitest';
import guildizerApi, { guildListCache, RETRY_DELAYS_MS } from './guildizerApi';

// Answer requests from a script: each entry is a status number or 'network'.
function scripted(answers) {
  const calls = [];
  guildizerApi.defaults.adapter = async (config) => {
    calls.push(config.method);
    const a = answers.shift();
    if (a === 'network') {
      const err = new Error('Network Error');
      err.config = config;
      err.isAxiosError = true;
      throw err;
    }
    const response = { data: { ok: a }, status: a, statusText: '', headers: {}, config };
    if (a >= 400) {
      const err = new Error(`HTTP ${a}`);
      err.config = config;
      err.response = response;
      err.isAxiosError = true;
      throw err;
    }
    return response;
  };
  return calls;
}

describe('guildizerApi retries while the API restarts (deploys)', () => {
  beforeEach(() => {
    RETRY_DELAYS_MS.splice(0, RETRY_DELAYS_MS.length, 1, 1, 1); // fast tests
  });

  it('retries a GET through 502/503 and network errors, then succeeds', async () => {
    const calls = scripted([502, 'network', 503, 200]);
    const res = await guildizerApi.get('/api/guilds');
    expect(res.status).toBe(200);
    expect(calls).toHaveLength(4);
  });

  it('gives up after the retries', async () => {
    const calls = scripted([503, 503, 503, 503, 200]);
    await expect(guildizerApi.get('/api/guilds')).rejects.toMatchObject({ response: { status: 503 } });
    expect(calls).toHaveLength(4);
  });

  it('never retries writes (could apply a change twice)', async () => {
    const calls = scripted([502, 200]);
    await expect(guildizerApi.post('/api/guilds/1/resync')).rejects.toBeTruthy();
    expect(calls).toHaveLength(1);
  });

  it('does not retry real answers like 401/403/404', async () => {
    const calls = scripted([401, 200]);
    await expect(guildizerApi.get('/auth/me')).rejects.toMatchObject({ response: { status: 401 } });
    expect(calls).toHaveLength(1);
  });
});

describe('guildListCache', () => {
  beforeEach(() => { localStorage.clear(); vi.useRealTimers(); });

  it('remembers the last good server list', () => {
    guildListCache.save([{ id: '1', name: 'Pixel Club' }]);
    const got = guildListCache.load();
    expect(got.guilds).toEqual([{ id: '1', name: 'Pixel Club' }]);
    expect(typeof got.savedAt).toBe('number');
  });

  it('is empty when nothing was saved or after clear (logout)', () => {
    expect(guildListCache.load()).toBe(null);
    guildListCache.save([{ id: '1' }]);
    guildListCache.clear();
    expect(guildListCache.load()).toBe(null);
  });

  it('ignores a corrupted entry', () => {
    localStorage.setItem('guildizer_servers_cache', '{not json');
    expect(guildListCache.load()).toBe(null);
  });
});
