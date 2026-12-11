"""Read new posts from YouTube, any RSS/Atom feed, X and Twitch, for social alerts.

THIS FILE EXISTS TWICE: backend/social_feeds.py (Telegram) and
discord-board/backend/social_feeds.py (Discord). The two services share no code, so keep
the copies byte-identical; backend/tests/test_social_alerts.py checks that.

resolve(kind, text, ...) turns what the owner typed into (key, name).
fetch(kind, key, ...)    returns the newest posts, newest first.
Both raise FeedError with a sentence for the owner. Nothing here touches a database.

YouTube needs no key (its public feed). X uses the owner's own twitterapi.io key. Twitch
needs TWITCH_CLIENT_ID and TWITCH_CLIENT_SECRET on the server.
"""
import html
import ipaddress
import os
import re
import socket
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urljoin, urlsplit
from xml.etree import ElementTree

import requests
import urllib3

KINDS = ("youtube", "rss", "x", "twitch")
TIMEOUT = 8
MAX_BYTES = 3_000_000
MAX_ITEMS = 20
USER_AGENT = "Mozilla/5.0 (compatible; TelegizerAlerts/1.0)"
_CHANNEL_ID = re.compile(r"UC[A-Za-z0-9_-]{22}")
_X_HANDLE = re.compile(r"^[A-Za-z0-9_]{1,15}$")
_TWITCH_LOGIN = re.compile(r"^[a-z0-9_]{3,25}$")


class FeedError(Exception):
    """str(error) is shown to the owner. fatal = trying again won't help."""

    def __init__(self, message, fatal=False):
        super().__init__(message)
        self.fatal = fatal


@dataclass
class Post:
    id: str
    title: str
    url: str
    published: datetime | None = None     # naive UTC


# ── Fetching an address an owner typed ───────────────────────────────────────

def _public_ip(host, port):
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError):
        raise FeedError("That website couldn't be found.")
    ips = [i[4][0] for i in infos]
    if not ips or not all(ipaddress.ip_address(ip).is_global and not ipaddress.ip_address(ip).is_multicast for ip in ips):
        raise FeedError("That address isn't a public website.", fatal=True)
    return ips[0]


def get_public(url, accept="*/*"):
    """GET a public http(s) page. Returns (final url, body). The address is checked and then
    connected to directly, so a DNS answer that changes in between can't reach our own
    network. Every redirect is checked the same way."""
    for _ in range(4):
        try:
            parts = urlsplit(url)
            host, port = parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)
        except ValueError:
            raise FeedError("That isn't a valid link.", fatal=True)
        if parts.scheme not in ("http", "https") or not host:
            raise FeedError("That isn't a valid link.", fatal=True)
        ip = _public_ip(host, port)
        timeout = urllib3.Timeout(connect=5, read=TIMEOUT)
        if parts.scheme == "https":
            pool = urllib3.HTTPSConnectionPool(ip, port, server_hostname=host, assert_hostname=host,
                                               cert_reqs="CERT_REQUIRED", ca_certs=requests.certs.where(),
                                               timeout=timeout, retries=False)
        else:
            pool = urllib3.HTTPConnectionPool(ip, port, timeout=timeout, retries=False)
        path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=~-._") + (f"?{parts.query}" if parts.query else "")
        try:
            with pool:
                r = pool.urlopen("GET", path, preload_content=False, redirect=False, headers={
                    "Host": parts.netloc.rsplit("@", 1)[-1], "User-Agent": USER_AGENT, "Accept": accept,
                    "Accept-Encoding": "gzip, deflate", "Accept-Language": "en"})
                if r.status in (301, 302, 303, 307, 308) and r.headers.get("Location"):
                    url = urljoin(url, r.headers["Location"])
                    r.release_conn()
                    continue
                if r.status != 200:
                    raise FeedError(f"The website answered with an error ({r.status}).")
                body, deadline = b"", time.monotonic() + 2 * TIMEOUT
                for chunk in r.stream(65536, decode_content=True):
                    body += chunk
                    if len(body) > MAX_BYTES:
                        raise FeedError("That page is too large to be a feed.", fatal=True)
                    if time.monotonic() > deadline:
                        raise FeedError("The website took too long to answer.")
                return url, body
        except urllib3.exceptions.HTTPError:
            raise FeedError("The website didn't answer.")
    raise FeedError("That link redirects too many times.")


# ── RSS / Atom ───────────────────────────────────────────────────────────────

def _local(tag):
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _child(el, *names):
    for name in names:
        for c in el:
            if _local(c.tag) == name and (c.text or "").strip():
                return c.text.strip()
    return ""


def _clean(text, limit=300):
    text = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text or "")).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _when(raw):
    if not raw:
        return None
    try:
        d = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        try:
            d = parsedate_to_datetime(raw)
        except (TypeError, ValueError):
            return None
    return d.astimezone(timezone.utc).replace(tzinfo=None) if d.tzinfo else d


def parse_feed(body, base_url=""):
    """(feed title, posts newest first)."""
    if re.search(rb"<!(DOCTYPE|ENTITY)", body[:4096], re.I) and b"<!ENTITY" in body:
        raise FeedError("That feed can't be read safely.", fatal=True)      # entity expansion bombs
    try:
        root = ElementTree.fromstring(body.lstrip())
    except ElementTree.ParseError:
        raise FeedError("That link isn't an RSS or Atom feed.")
    if _local(root.tag) not in ("rss", "feed", "rdf"):
        raise FeedError("That link isn't an RSS or Atom feed.")
    head = next((c for c in root if _local(c.tag) == "channel"), root)
    posts = []
    for el in root.iter():
        if _local(el.tag) not in ("item", "entry"):
            continue
        link = _child(el, "link")
        for c in el:
            if _local(c.tag) == "link" and c.get("href") and c.get("rel", "alternate") == "alternate":
                link = c.get("href")
                break
        link = urljoin(base_url, link) if link else ""
        uid = _child(el, "guid", "id") or link or _child(el, "title")
        if not uid or len(link) > 600 or not link.startswith(("http://", "https://")):
            continue
        posts.append(Post(uid[:300], _clean(_child(el, "title")) or "New post", link,
                          _when(_child(el, "published", "pubdate", "date", "updated"))))
        if len(posts) >= 200:
            break
    if posts and all(p.published for p in posts):
        posts.sort(key=lambda p: p.published, reverse=True)
    return _clean(_child(head, "title"), 120), posts[:MAX_ITEMS]


_FEED_LINK = re.compile(r"<link\b[^>]*application/(?:rss|atom)\+xml[^>]*>", re.I)


def _find_feed(url):
    """A feed link, or a normal page that announces one. Returns (feed url, title)."""
    final, body = get_public(url)
    try:
        title, _ = parse_feed(body, final)
        return url, title
    except FeedError as not_a_feed:
        tag = _FEED_LINK.search(body[:500_000].decode("utf-8", "replace"))
        href = re.search(r"href\s*=\s*[\"']([^\"']+)", tag.group(0), re.I) if tag else None
        if not href:
            raise FeedError(not_a_feed.args[0] + " Look for an RSS link on the website.", not_a_feed.fatal)
    feed = urljoin(final, html.unescape(href.group(1)))
    final, body = get_public(feed)
    return feed, parse_feed(body, final)[0]


# ── YouTube ──────────────────────────────────────────────────────────────────

def _youtube_feed(channel_id):
    return f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"


def _resolve_youtube(text):
    m = _CHANNEL_ID.search(text)
    if not m or "youtu" in text and "/channel/" not in text and "channel_id=" not in text:
        handle = re.search(r"@[\w.\-·]{3,60}", text)
        if not handle and re.fullmatch(r"[\w.\-]{3,60}", text):
            handle = re.match(r".+", "@" + text)
        named = re.search(r"youtube\.com/(?:c|user)/[\w.\-%]+", text)
        if not handle and not named:
            raise FeedError("Paste the channel's link or its @name.", fatal=True)
        _, page = get_public(f"https://www.youtube.com/{quote(handle.group(0))}" if handle else f"https://www.{named.group(0)}")
        m = re.search(r'"externalId":"(UC[A-Za-z0-9_-]{22})"|youtube\.com/channel/(UC[A-Za-z0-9_-]{22})"',
                      page.decode("utf-8", "replace"))
        if not m:
            raise FeedError("That channel couldn't be found. Try its full link (youtube.com/channel/UC…).")
        channel = m.group(1) or m.group(2)
    else:
        channel = m.group(0)
    final, body = get_public(_youtube_feed(channel))
    return channel, parse_feed(body, final)[0] or channel


# ── X (twitterapi.io, the owner's own key) ───────────────────────────────────

def _fetch_x(handle, key):
    if not key:
        raise FeedError("X alerts need your own twitterapi.io key. Add it in your settings.", fatal=True)
    try:
        r = requests.get("https://api.twitterapi.io/twitter/user/last_tweets", params={"userName": handle},
                         headers={"X-API-Key": key}, timeout=15)
        if r.status_code in (401, 402, 403):
            raise FeedError("Your twitterapi.io key was refused. Check the key and its credits.", fatal=True)
        if r.status_code != 200:
            raise FeedError(f"X data isn't available right now ({r.status_code}).")
        body = r.json() or {}
    except (requests.RequestException, ValueError):
        raise FeedError("X data isn't available right now.")
    posts = []
    for t in body.get("tweets") or (body.get("data") or {}).get("tweets") or []:
        tid = str(t.get("id") or "") if isinstance(t, dict) else ""
        text = str(t.get("text") or "") if tid else ""
        if not tid.isdigit() or t.get("isReply") or t.get("inReplyToId") or t.get("retweeted_tweet") or text.startswith("RT @"):
            continue
        try:
            when = datetime.strptime(str(t.get("createdAt")), "%a %b %d %H:%M:%S %z %Y").astimezone(timezone.utc).replace(tzinfo=None)
        except ValueError:
            when = _when(str(t.get("createdAt") or ""))
        posts.append(Post(tid, _clean(re.sub(r"https?://\S+", "", text), 200) or "New post", f"https://x.com/{handle}/status/{tid}", when))
    posts.sort(key=lambda p: int(p.id), reverse=True)          # a pinned post can come first
    return posts[:MAX_ITEMS]


# ── Twitch ───────────────────────────────────────────────────────────────────
_twitch = {"token": "", "until": 0.0}
_twitch_lock = threading.Lock()


def twitch_ready():
    return bool(os.environ.get("TWITCH_CLIENT_ID", "").strip() and os.environ.get("TWITCH_CLIENT_SECRET", "").strip())


def _twitch_get(path, params):
    if not twitch_ready():
        raise FeedError("Twitch alerts aren't available on this server yet.", fatal=True)
    client = os.environ["TWITCH_CLIENT_ID"].strip()
    try:
        for attempt in (1, 2):
            with _twitch_lock:
                if time.time() > _twitch["until"]:
                    r = requests.post("https://id.twitch.tv/oauth2/token", timeout=TIMEOUT, data={
                        "client_id": client, "client_secret": os.environ["TWITCH_CLIENT_SECRET"].strip(),
                        "grant_type": "client_credentials"})
                    if r.status_code != 200:
                        raise FeedError("Twitch isn't available right now.")
                    d = r.json()
                    _twitch.update(token=d["access_token"], until=time.time() + max(60, int(d.get("expires_in") or 0) - 300))
                token = _twitch["token"]
            r = requests.get(f"https://api.twitch.tv/helix/{path}", params=params, timeout=TIMEOUT,
                             headers={"Client-Id": client, "Authorization": f"Bearer {token}"})
            if r.status_code == 401 and attempt == 1:
                _twitch["until"] = 0.0
                continue
            if r.status_code != 200:
                raise FeedError("Twitch isn't available right now.")
            return r.json().get("data") or []
    except (requests.RequestException, ValueError, KeyError):
        raise FeedError("Twitch isn't available right now.")


# ── Public functions ─────────────────────────────────────────────────────────

def resolve(kind, text, x_key=""):
    """(key, name) for what the owner typed. key is stable and identifies the source."""
    text = (text or "").strip()[:500]
    if not text:
        raise FeedError("Enter a link or a name.", fatal=True)
    if kind == "youtube":
        return _resolve_youtube(text)
    if kind == "rss":
        url = text if re.match(r"https?://", text, re.I) else f"https://{text}"
        feed, title = _find_feed(url)
        return feed[:500], title or urlsplit(feed).hostname
    if kind == "x":
        m = re.search(r"(?:twitter|x)\.com/@?([A-Za-z0-9_]{1,15})(?:[/?#]|$)", text, re.I)
        handle = (m.group(1) if m else text.lstrip("@")).lower()
        if not _X_HANDLE.match(handle):
            raise FeedError("Enter an X handle, like @nasa.", fatal=True)
        _fetch_x(handle, x_key)
        return handle, f"@{handle}"
    if kind == "twitch":
        m = re.search(r"twitch\.tv/([A-Za-z0-9_]+)", text, re.I)
        login = (m.group(1) if m else text.lstrip("@")).lower()
        if not _TWITCH_LOGIN.match(login):
            raise FeedError("Enter a Twitch channel name.", fatal=True)
        found = _twitch_get("users", {"login": login})
        if not found:
            raise FeedError("That Twitch channel doesn't exist.", fatal=True)
        return login, found[0].get("display_name") or login
    raise FeedError("Unknown kind of alert.", fatal=True)


def fetch(kind, key, x_key=""):
    """Newest posts first. For Twitch: the current stream, or nothing when offline."""
    if kind == "youtube":
        final, body = get_public(_youtube_feed(key))
        return parse_feed(body, final)[1]
    if kind == "rss":
        final, body = get_public(key)
        return parse_feed(body, final)[1]
    if kind == "x":
        return _fetch_x(key, x_key)
    if kind == "twitch":
        return [Post(str(s["id"]), _clean(s.get("title")) or "Live now", f"https://www.twitch.tv/{key}", _when(s.get("started_at")))
                for s in _twitch_get("streams", {"user_login": key})]
    raise FeedError("Unknown kind of alert.", fatal=True)


# ── The rules both boards follow (pure; the boards store and post) ───────────

EVERY_MIN = {"youtube": 10, "rss": 15, "x": 30, "twitch": 2}
# After a failed check or post: 5 tries over about 17 hours, then the alert is paused and the
# owner told once. The long waits are on purpose, YouTube's feed can be down for hours.
WAITS_MIN = (15, 60, 240, 720)
MAX_TRIES = len(WAITS_MIN) + 1
MAX_POSTS_PER_CHECK = 3
MAX_AGE_H = 48                  # never announce something older than this
TWITCH_REST_MIN = 60            # a stream that drops and restarts is announced once
SEEN_KEEP = 120
TEMPLATE_MAX = 500
DEFAULT_TEMPLATES = {
    "youtube": "{name} posted a new video: {title}\n{link}",
    "rss": "New from {name}: {title}\n{link}",
    "x": "{name} posted on X:\n{link}",
    "twitch": "{name} is live on Twitch: {title}\n{link}",
}


def enabled():
    return os.environ.get("SOCIAL_ALERTS_ENABLED", "1").strip().lower() not in ("0", "false", "off", "no")


def available_kinds():
    return [k for k in KINDS if k != "twitch" or twitch_ready()]


def pick_new(kind, posts, seen, now, last_posted_at=None):
    """(posts to announce oldest first, ids that are dealt with without announcing).

    seen None = first check: everything there now is the starting point, nothing is announced."""
    if seen is None:
        return [], [p.id for p in posts]
    known = set(seen)
    fresh = [p for p in posts if p.id not in known]
    young = [p for p in fresh if p.published is None or (now - p.published).total_seconds() < MAX_AGE_H * 3600]
    if kind == "twitch" and last_posted_at and (now - last_posted_at).total_seconds() < TWITCH_REST_MIN * 60:
        young = []
    chosen = young[:MAX_POSTS_PER_CHECK]
    picked = {p.id for p in chosen}
    return chosen[::-1], [p.id for p in fresh if p.id not in picked]


def remember(seen, ids):
    """Newest last, oldest dropped."""
    ids = [i for i in dict.fromkeys(ids) if i not in set(seen or [])]
    return ((seen or []) + ids)[-SEEN_KEEP:]


def render(kind, template, name, post):
    values = {"{name}": name or "", "{title}": post.title, "{link}": post.url}
    text = (template or "").strip() or DEFAULT_TEMPLATES[kind]
    return re.sub(r"\{(?:name|title|link)\}", lambda m: values[m.group(0)], text).strip()


def sample_post(kind):
    return Post("test", "An example title", {"youtube": "https://www.youtube.com", "x": "https://x.com",
                                             "twitch": "https://www.twitch.tv"}.get(kind, "https://example.com"))


def fetch_many(sources, workers=8):
    """{(kind, key, x_key): posts or FeedError}, read side by side so one slow site can't hold up the rest."""
    from concurrent.futures import ThreadPoolExecutor

    def one(src):
        try:
            return fetch(*src)
        except FeedError as exc:
            return exc
        except Exception:  # noqa: BLE001 - one odd feed must not stop the others
            return FeedError("That feed couldn't be read.")
    sources = list(dict.fromkeys(sources))
    if not sources:
        return {}
    with ThreadPoolExecutor(max_workers=min(workers, len(sources))) as pool:
        return dict(zip(sources, pool.map(one, sources)))
