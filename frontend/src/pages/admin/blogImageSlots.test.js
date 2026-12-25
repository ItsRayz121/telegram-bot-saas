import { describe, it, expect } from 'vitest';
import { listSlots, fillSlot, withoutSlots } from './blogImageSlots';

const slot = (kind, n) => `<div class="img-prompt" data-kind="${kind}" data-file="pic-${n}" data-alt="Alt &quot;${n}&quot;" `
  + `data-caption="Cap ${n}" data-prompt="Draw ${n}"><p>Prompt: Draw ${n}</p></div>`;
const body = `<div class="editor-note"><p>Check facts</p></div>${slot('cover', 1)}<p>Hi</p>${slot('inline', 2)}<p>Bye</p>`;

describe('blog image slots', () => {
  it('reads what each slot needs', () => {
    expect(listSlots(body)).toMatchObject([
      { index: 0, cover: true, alt: 'Alt "1"' }, { index: 1, cover: false, file: 'pic-2', prompt: 'Draw 2' }]);
  });

  it('swaps a slot for the picture with its alt text and caption', () => {
    const out = fillSlot(body, 1, { url: '/blog/media/7/pic-2.webp', width: 1600, height: 900 });
    expect(out).toContain('<p>Hi</p><figure><img src="/blog/media/7/pic-2.webp" alt="Alt &quot;2&quot;" width="1600" height="900" loading="lazy"><figcaption>Cap 2</figcaption></figure><p>Bye</p>');
    expect(listSlots(out)).toHaveLength(1);
  });

  it('takes the cover slot out of the text', () => {
    expect(listSlots(fillSlot(body, 0, { url: '/x' })).map((s) => s.cover)).toEqual([false]);
    expect(fillSlot(body, 0, { url: '/x' })).not.toContain('<img');
  });

  it('hides empty slots and notes but keeps a picture pasted into a slot', () => {
    expect(withoutSlots(body)).toBe('<p>Hi</p><p>Bye</p>');
    expect(withoutSlots('<div class="img-prompt"><p>x</p><p><img src="/a.webp"></p></div>')).toBe('<img src="/a.webp">');
  });
});
