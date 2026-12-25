import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import axios from 'axios';
import api from './api';
import guildizerApi from './guildizerApi';
import { secondsLeft } from './authRefresh';

const jwt = (seconds, id = 1) =>
  `h.${btoa(JSON.stringify({ sub: String(id), exp: Math.floor(Date.now() / 1000) + seconds }))}.s`;
const ok = (config, data = {}) => ({ data, status: 200, statusText: '', headers: {}, config });
const refuse = (config) => Object.assign(new Error('401'), {
  config, isAxiosError: true, response: { status: 401, data: {}, headers: {}, config },
});

describe('the Discord pages keep the login fresh', () => {
  let post;
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] });
    // Each test starts long after the last one, so a failed renewal there does not pause this one.
    vi.setSystemTime(Date.now() + 10 * 60 * 1000);
    localStorage.clear();
    post = vi.spyOn(axios, 'post');
  });
  afterEach(() => { post.mockRestore(); vi.useRealTimers(); });

  it('reads the time left from the token', () => {
    expect(Math.round(secondsLeft(jwt(100)))).toBeGreaterThan(97);
    expect(secondsLeft('nonsense')).toBeNull();
  });

  it('renews an expired token once for several requests, saves it and sends the new one', async () => {
    const next = jwt(86400);
    localStorage.setItem('token', jwt(-60));
    post.mockResolvedValue({ data: { token: next } });
    const sent = [];
    guildizerApi.defaults.adapter = async (c) => { sent.push(c.headers['X-Telegizer-Token']); return ok(c); };
    await Promise.all([guildizerApi.get('/auth/me'), guildizerApi.get('/api/custom-bots')]);
    expect(post).toHaveBeenCalledTimes(1);
    expect(sent).toEqual([next, next]);
    expect(localStorage.getItem('token')).toBe(next);
  });

  it('leaves a valid token alone', async () => {
    localStorage.setItem('token', jwt(3600));
    guildizerApi.defaults.adapter = async (c) => ok(c);
    await guildizerApi.get('/auth/me');
    expect(post).not.toHaveBeenCalled();
  });

  it('renews and tries once more when a token that looks valid is refused', async () => {
    const next = jwt(86400, 2);
    localStorage.setItem('token', jwt(3600));
    post.mockResolvedValue({ data: { token: next } });
    let n = 0;
    guildizerApi.defaults.adapter = async (c) => { n += 1; if (c.headers['X-Telegizer-Token'] !== next) throw refuse(c); return ok(c); };
    expect((await guildizerApi.get('/auth/me')).status).toBe(200);
    expect(n).toBe(2);
  });

  it('a failed renewal does not loop, throw something new or sign out', async () => {
    const old = jwt(-60);
    localStorage.setItem('token', old);
    post.mockRejectedValue(new Error('down'));
    guildizerApi.defaults.adapter = async (c) => { throw refuse(c); };
    await expect(guildizerApi.get('/auth/me')).rejects.toMatchObject({ response: { status: 401 } });
    await expect(guildizerApi.get('/auth/me')).rejects.toMatchObject({ response: { status: 401 } });
    expect(post).toHaveBeenCalledTimes(1);
    expect(localStorage.getItem('token')).toBe(old);
  });

  it('a renewal by the Telegizer client updates the copy the Discord pages send', async () => {
    const next = jwt(86400);
    localStorage.setItem('token', jwt(-60));
    post.mockResolvedValue({ data: { token: next } });
    let n = 0;
    api.defaults.adapter = async (c) => { n += 1; if (n === 1) throw refuse(c); return ok(c); };
    await api.get('/api/bots');
    expect(localStorage.getItem('token')).toBe(next);
  });
});
