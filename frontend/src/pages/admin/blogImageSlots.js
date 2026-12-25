// Image slots: boxes in a draft that say which picture belongs there (made by backend/blog_tools.py).
// They are swapped for the real picture here, and never shown to readers while they are empty.

const parse = (html) => new DOMParser().parseFromString(`<body>${html || ''}</body>`, 'text/html');

export function listSlots(html) {
  return [...parse(html).querySelectorAll('div.img-prompt')].map((el, index) => ({
    index,
    cover: el.dataset.kind === 'cover',
    file: el.dataset.file || '',
    alt: el.dataset.alt || '',
    caption: el.dataset.caption || '',
    prompt: el.dataset.prompt || '',
  }));
}

/** Put the uploaded picture where slot `index` was. A cover goes to the post's cover field instead. */
export function fillSlot(html, index, media) {
  const doc = parse(html);
  const el = doc.querySelectorAll('div.img-prompt')[index];
  if (!el) return html;
  if (el.dataset.kind === 'cover') {
    el.remove();
  } else {
    const fig = doc.createElement('figure');
    const img = doc.createElement('img');
    img.setAttribute('src', media.url);
    img.setAttribute('alt', el.dataset.alt || '');
    if (media.width) { img.setAttribute('width', media.width); img.setAttribute('height', media.height); }
    img.setAttribute('loading', 'lazy');
    fig.append(img);
    if (el.dataset.caption) {
      const cap = doc.createElement('figcaption');
      cap.textContent = el.dataset.caption;
      fig.append(cap);
    }
    el.replaceWith(fig);
  }
  return doc.body.innerHTML;
}

/** What readers will see: no empty slots, no notes to the editor. */
export function withoutSlots(html) {
  const doc = parse(html);
  doc.querySelectorAll('div.img-prompt, div.editor-note').forEach((el) => {
    el.replaceWith(...el.querySelectorAll('figure, img:not(figure img)'));
  });
  return doc.body.innerHTML;
}
