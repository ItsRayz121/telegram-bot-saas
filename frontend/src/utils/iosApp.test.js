import { afterEach, describe, expect, it } from 'vitest';
import { markIosHomeScreenApp } from './iosApp';

describe('the iPhone home-screen class', () => {
  afterEach(() => { delete navigator.standalone; document.documentElement.className = ''; });
  const run = (v) => {
    if (v !== undefined) Object.defineProperty(navigator, 'standalone', { value: v, configurable: true });
    markIosHomeScreenApp();
    return document.documentElement.classList.contains('ios-app');
  };
  it('is set in the installed iPhone app', () => expect(run(true)).toBe(true));
  it('is not set in Safari on iPhone', () => expect(run(false)).toBe(false));
  it('is not set on Android or desktop, which have no such flag', () => expect(run(undefined)).toBe(false));
});
