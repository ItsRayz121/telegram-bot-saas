"""Helpers for the blog that don't serve pages: image slots, traffic sources, the wording
check, the page cache and the ready-made drafts in backend/blog_content/.

An image slot is a box in a draft that says which picture belongs there: the prompt to paste
into an image generator, the alt text, the caption and the file name. The editor swaps it for
the real picture. A slot that is still empty never reaches readers (see ``public_html``).
"""
from __future__ import annotations

import html as _html
import json
import logging
import re
import time
from pathlib import Path
from urllib.parse import urlparse

log = logging.getLogger("blog")

# ── Image slots ───────────────────────────────────────────────────────────────

# Goes in front of every prompt so all pictures look like one site (frontend/src/theme.js).
IMAGE_STYLE = (
    "Flat, precise product illustration, 16:9, 1600x900. Dark graphite background #0f1012, panels #18191c "
    "with thin #26272b borders and 12px rounded corners, off-white text #ececee, grey secondary text #a3a5ac, "
    "one blue accent #4a9ff5, small teal details #4fb3a5. Clean sans-serif lettering (IBM Plex Sans). "
    "No gradients, no glow, no neon, no robots, no stock people, no watermark."
)

_BLOCK = r'<div[^>]*class="[^"]*\b(?:img-prompt|editor-note)\b[^"]*"[^>]*>(.*?)</div>'
_BLOCK_RE = re.compile(_BLOCK, re.I | re.S)
_SLOT_COMMENT = re.compile(r"<!--\s*image\s+(\{.*?\})\s*-->", re.S)


def slot_html(img: dict, number: int, total: int) -> str:
    """The box shown in the editor for a picture that is still to be made."""
    e = lambda k: _html.escape(re.sub(r"\s+", " ", str(img.get(k) or "")).strip(), quote=True)
    kind = "cover" if img.get("kind") == "cover" else "inline"
    prompt = f"{_html.escape(IMAGE_STYLE)} {e('prompt')}"
    where = "Cover image" if kind == "cover" else "Image"
    rows = [f"<p><strong>{where} ({number} of {total}). Make it, then swap this box for it.</strong></p>",
            f"<p>Prompt: {prompt}</p>", f"<p>Alt text: {e('alt')}</p>"]
    if img.get("caption"):
        rows.append(f"<p>Caption: {e('caption')}</p>")
    rows.append(f"<p>File name: {e('file')}.webp</p>")
    return (f'<div class="img-prompt" data-kind="{kind}" data-file="{e("file")}" data-alt="{e("alt")}" '
            f'data-caption="{e("caption")}" data-prompt="{prompt}">{"".join(rows)}</div>')


def fill_slots(body: str) -> str:
    """Turn ``<!--image {json}-->`` marks into editor boxes."""
    total = len(_SLOT_COMMENT.findall(body or ""))
    n = iter(range(1, total + 1))
    return _SLOT_COMMENT.sub(lambda m: slot_html(json.loads(m.group(1)), next(n), total), body or "")


def note_html(lines) -> str:
    """A note for the editor only. Readers never see it."""
    return ('<div class="editor-note"><p><strong>Note for you, not shown to readers</strong></p>'
            + "".join(f"<p>{_html.escape(x)}</p>" for x in lines if x) + "</div>")


def public_html(body: str) -> str:
    """The body without empty image slots and editor notes. A picture that was dropped
    inside a slot by hand is kept."""
    def keep(m):
        return "".join(re.findall(r"<figure.*?</figure>|<img[^>]*>", m.group(1), re.I | re.S))
    return _BLOCK_RE.sub(keep, body or "")


def unlink_dead(body: str, live: set) -> str:
    """Links to articles that are not published yet become plain text."""
    def fix(m):
        return m.group(0) if m.group(1).lower() in live else m.group(2)
    return re.sub(r'<a[^>]*href="(?:https?://(?:www\.)?telegizer\.com)?/blog/([a-z0-9-]+)/?(?:#[^"]*)?"[^>]*>(.*?)</a>',
                  fix, body or "", flags=re.I | re.S)


def faq_pairs(body: str) -> list:
    """(question, answer) pairs under a "Frequently asked questions" heading."""
    text = lambda s: re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()
    m = re.search(r"<h2[^>]*>[^<]*(?:frequently asked|\bFAQ)[^<]*</h2>(.*?)(?=<h2|$)", body or "", re.I | re.S)
    if not m:
        return []
    out = []
    for q, a in re.findall(r"<h3[^>]*>(.*?)</h3>(.*?)(?=<h3|$)", m.group(1), re.I | re.S):
        if text(q) and text(a):
            out.append((text(q), text(a)))
    return out


# ── Where a reader came from ──────────────────────────────────────────────────

_SOURCES = (                       # first match wins; matched against the referring host
    ("chatgpt", ("chatgpt.com", "chat.openai.com")), ("perplexity", ("perplexity.ai",)),
    ("claude", ("claude.ai",)), ("gemini", ("gemini.google.com",)), ("copilot", ("copilot.microsoft.com",)),
    ("youtube", ("youtube.com", "youtu.be")), ("bing", ("bing.com",)), ("duckduckgo", ("duckduckgo.com",)),
    ("x", ("x.com", "t.co", "twitter.com")), ("reddit", ("reddit.com",)),
    ("facebook", ("facebook.com", "fb.com")), ("instagram", ("instagram.com",)),
    ("linkedin", ("linkedin.com", "lnkd.in")), ("tiktok", ("tiktok.com",)),
    ("telegram", ("t.me", "telegram.org", "telegram.me")), ("discord", ("discord.com", "discordapp.com")),
    ("other search", ("yahoo.com", "yandex.ru", "yandex.com", "ecosia.org", "baidu.com", "search.brave.com")),
)
SOURCE_NAMES = {name for name, _ in _SOURCES} | {"google", "direct", "other site", "newsletter"}


def _host_source(host: str):
    host = (host or "").lower().removeprefix("www.")
    for name, domains in _SOURCES:
        if any(host == d or host.endswith("." + d) for d in domains):
            return name
    if re.search(r"(^|\.)google\.[a-z.]{2,6}$", host) or host == "com.google.android.googlequicksearchbox":
        return "google"
    return None


def traffic_source(referrer: str, utm: str, own_host: str):
    """The source name, or None for a click from one page of our site to another."""
    utm = (utm or "").strip().lower()[:60]
    if utm:
        hit = _host_source(utm) or (utm if utm in SOURCE_NAMES else None) or {
            "twitter": "x", "ig": "instagram", "fb": "facebook", "yt": "youtube", "email": "newsletter"}.get(utm)
        if hit:
            return hit
    try:
        p = urlparse((referrer or "")[:500])
        host = (p.hostname or "").lower()
    except ValueError:
        host = ""
    if not host:
        return "direct"
    if host.removeprefix("www.") == own_host.removeprefix("www."):
        return None
    return _host_source(host) or "other site"


# ── Wording check ─────────────────────────────────────────────────────────────

_SLOP = ("delve", "seamless", "supercharge", "unlock", "game-changer", "game changer", "revolutioni", "leverage",
         "robust", "tapestry", "testament", "landscape", "elevate", "pivotal", "crucial", "in today's", "look no further",
         "dive in", "deep dive", "cutting-edge", "effortless", "whether you're", "at the end of the day", "it's important to note",
         "not just", "not only", "in conclusion", "furthermore", "moreover", "additionally", "vibrant", "underscore")


def check_article(*, title, meta, keyword, body, min_words=700) -> list:
    """What still needs work before this reads like a person wrote it and ranks for its keyword."""
    text = re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", public_html(_SLOT_COMMENT.sub("", body))))).strip()
    low, kw, out = f"{title} {meta} {text}".lower(), (keyword or "").lower(), []
    words = len(re.findall(r"\w+", text))
    if words < min_words:
        out.append(f"Only {words} words, at least {min_words} are needed.")
    if re.search(r"[\u2013\u2014]| -- ", f"{title} {meta} {text}"):
        out.append("Contains dashes used as punctuation. Use commas, colons or full stops.")
    bad = sorted({w for w in _SLOP if w in low})
    if bad:
        out.append("Stock phrases: " + ", ".join(bad) + ".")
    if "!" in text:
        out.append("Contains exclamation marks.")
    if not 30 <= len(title) <= 65:
        out.append(f"The title has {len(title)} characters, aim for 30 to 65.")
    if not 110 <= len(meta) <= 160:
        out.append(f"The meta description has {len(meta)} characters, aim for 110 to 160.")
    if kw:
        stem = lambda s: set(re.findall(r"[a-z0-9]+", s.lower()))
        if not stem(kw) <= stem(title) | {"a", "the", "in", "to", "for"}:
            out.append(f'The title does not contain the keyword "{keyword}".')
        if not stem(kw) - {"a", "the", "in", "to", "for", "vs"} <= stem(text[:700]):
            out.append(f'The first paragraphs do not mention "{keyword}".')
    if (body or "").lower().count("<h2") < 3:
        out.append("Fewer than three H2 headings.")
    if not faq_pairs(body):
        out.append("No question and answer section.")
    if not re.search(r'href="(?:https://telegizer\.com)?/', body or ""):
        out.append("No link to another page of the site.")
    return out


# ── Page cache ────────────────────────────────────────────────────────────────
# Public pages are read by crawlers all day. One process serves them, so a small in-memory
# copy keeps that away from the database. Any change in the editor clears it.

CACHE_SECONDS = 600
_pages: dict = {}


def cache_get(key):
    hit = _pages.get(key)
    return hit[1] if hit and time.time() - hit[0] < CACHE_SECONDS else None


def cache_put(key, value):
    if len(_pages) >= 300:
        _pages.clear()
    _pages[key] = (time.time(), value)


def cache_clear():
    _pages.clear()


# ── Small JSON values kept between restarts ───────────────────────────────────

def load_state(key, default):
    from .models import PlatformSetting
    row = PlatformSetting.query.filter_by(key=key).first()
    try:
        return json.loads(row.value_json) if row and row.value_json else default
    except ValueError:
        return default


def save_state(key, value):
    from .models import PlatformSetting, db
    row = PlatformSetting.query.filter_by(key=key).first()
    if row is None:
        row = PlatformSetting(key=key, category="blog", is_public=False)
        db.session.add(row)
    row.value_json = json.dumps(value)
    db.session.commit()


# ── Ready-made drafts ─────────────────────────────────────────────────────────

CONTENT_DIR = Path(__file__).with_name("blog_content")
_SEED_KEY = "blog_seeded_slugs"


def read_article(path: Path) -> dict:
    """``<!-- {json} -->`` with the post's fields, then the body."""
    raw = path.read_text(encoding="utf-8").strip()
    m = re.match(r"<!--\s*(\{.*?\n\})\s*-->", raw, re.S)
    meta = json.loads(m.group(1))
    return {**meta, "slug": path.stem, "body": raw[m.end():].strip()}


def import_ready_drafts() -> int:
    """Add each article in blog_content/ once, as a draft. Editing, publishing or deleting it
    afterwards is final: a slug that was imported is never touched again."""
    from .models import BlogPost, db
    from .routes.blog import _apply_post_fields
    done = set(load_state(_SEED_KEY, []))
    new = [p for p in sorted(CONTENT_DIR.glob("*.html")) if p.stem not in done]
    if not new:
        return 0
    taken = {s for (s,) in db.session.query(BlogPost.slug).filter(BlogPost.slug.in_([p.stem for p in new])).all()}
    added = 0
    for path in new:
        if path.stem not in taken:
            a = read_article(path)
            post = BlogPost(slug=a["slug"], title=a["title"], body_html="", status="draft")
            _apply_post_fields(post, {
                "title": a["title"], "body_html": fill_slots(a["body"]), "excerpt": a["excerpt"],
                "category": a["category"], "tags": a["tags"], "focus_keyword": a["keyword"],
                "meta_title": a.get("meta_title", ""), "meta_description": a["meta"]})
            db.session.add(post)
            added += 1
        done.add(path.stem)
    save_state(_SEED_KEY, sorted(done))          # commits the posts too, in one transaction
    return added
