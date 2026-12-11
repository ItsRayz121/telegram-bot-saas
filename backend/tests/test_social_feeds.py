"""The shared feed reader (social_feeds.py): parsing, safety, and which posts are new.

Run from the repo root:  python -m pytest backend/tests/test_social_feeds.py
"""
import os
import socket
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from backend import social_feeds as sf

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 11, 12, 0)
YT = b"""<?xml version="1.0"?><feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns="http://www.w3.org/2005/Atom">
<title>My Channel</title>
<entry><id>yt:video:old</id><title>Old</title><link rel="alternate" href="https://www.youtube.com/watch?v=old"/><published>2026-12-01T00:00:00+00:00</published></entry>
<entry><id>yt:video:new</id><title>Tom &amp; Jerry &amp;lt;3</title><link rel="alternate" href="https://www.youtube.com/watch?v=new"/><published>2026-12-11T10:00:00+02:00</published></entry></feed>"""
RSS = b"""<rss version="2.0"><channel><title>Blog</title><link>https://b.example</link>
<item><title><![CDATA[<b>Hi</b> there]]></title><link>/one</link><guid>g1</guid><pubDate>Fri, 11 Dec 2026 09:00:00 GMT</pubDate></item>
<item><title>bad</title><link>javascript:alert(1)</link><guid>g2</guid></item></channel></rss>"""


def test_the_two_copies_are_identical():
    a, b = (ROOT / p / "social_feeds.py" for p in ("backend", "discord-board/backend"))
    assert a.read_text(encoding="utf-8") == b.read_text(encoding="utf-8")


def test_reads_youtube_and_rss():
    name, posts = sf.parse_feed(YT)
    assert name == "My Channel" and [p.id for p in posts] == ["yt:video:new", "yt:video:old"]
    assert posts[0].title == "Tom & Jerry <3" and posts[0].published == datetime(2026, 12, 11, 8, 0)
    name, posts = sf.parse_feed(RSS, "https://b.example/feed")
    assert name == "Blog" and [(p.id, p.title, p.url) for p in posts] == [("g1", "Hi there", "https://b.example/one")]


@pytest.mark.parametrize("body", [b"<html><body>hi</body></html>", b"not xml", b"",
                                  b'<!DOCTYPE r [<!ENTITY a "aaaa">]><rss><channel>&a;</channel></rss>'])
def test_refuses_what_is_not_a_feed(body):
    with pytest.raises(sf.FeedError):
        sf.parse_feed(body)


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "192.168.1.1", "::1", "fd12::1", "0.0.0.0", "100.64.0.1"])
def test_never_reaches_private_addresses(monkeypatch, ip):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("93.184.216.34", 80)), (0, 0, 0, "", (ip, 80))])
    monkeypatch.setattr(sf.urllib3, "HTTPConnectionPool", lambda *a, **k: pytest.fail("connected"))
    with pytest.raises(sf.FeedError) as e:
        sf.get_public("http://feed.example/rss")
    assert e.value.fatal


def test_redirects_are_checked_again(monkeypatch):
    class R:
        status, headers = 302, {"Location": "http://inside.example/"}
        def release_conn(self): pass

    class Pool:
        def __init__(self, ip, *a, **k): assert ip == "93.184.216.34"
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def urlopen(self, *a, **k): return R()
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: [
        (0, 0, 0, "", ("10.0.0.1" if host == "inside.example" else "93.184.216.34", 80))])
    monkeypatch.setattr(sf.urllib3, "HTTPConnectionPool", Pool)
    with pytest.raises(sf.FeedError, match="public"):
        sf.get_public("http://outside.example/")


def test_youtube_names_and_links(monkeypatch):
    cid, asked = "UC" + "a" * 22, []

    def page(url, accept="*/*"):
        asked.append(url)
        return url, YT if "feeds/videos.xml" in url else f'<a>{{"externalId":"{cid}"}}</a>'.encode()
    monkeypatch.setattr(sf, "get_public", page)
    for text in ("@mychannel", "mychannel", "https://www.youtube.com/@mychannel/videos", "youtube.com/c/mychannel",
                 f"https://www.youtube.com/channel/{cid}", cid):
        assert sf.resolve("youtube", text) == (cid, "My Channel"), text
    with pytest.raises(sf.FeedError):
        sf.resolve("youtube", "https://youtu.be/abc")


def test_a_website_that_announces_its_feed(monkeypatch):
    pages = {"https://b.example": b'<html><link rel="alternate" type="application/rss+xml" href="/feed.xml"></html>',
             "https://b.example/feed.xml": RSS}
    monkeypatch.setattr(sf, "get_public", lambda url, accept="*/*": (url, pages[url]))
    assert sf.resolve("rss", "b.example") == ("https://b.example/feed.xml", "Blog")


def test_x_keeps_original_posts_only(monkeypatch):
    tweets = [{"id": "5", "text": "pinned", "createdAt": "Fri Dec 11 08:00:00 +0000 2026"},
              {"id": "9", "text": "hello https://t.co/x", "createdAt": "Fri Dec 11 09:00:00 +0000 2026"},
              {"id": "8", "text": "RT @a: b"}, {"id": "7", "text": "re", "isReply": True}]

    class R:
        status_code = 200
        def json(self): return {"data": {"tweets": tweets}}
    monkeypatch.setattr(sf.requests, "get", lambda *a, **k: R())
    assert [(p.id, p.title, p.url) for p in sf.fetch("x", "me", "k")] == [
        ("9", "hello", "https://x.com/me/status/9"), ("5", "pinned", "https://x.com/me/status/5")]
    R.status_code = 402
    with pytest.raises(sf.FeedError) as e:
        sf.fetch("x", "me", "k")
    assert e.value.fatal
    with pytest.raises(sf.FeedError, match="key"):
        sf.fetch("x", "me", "")


def test_twitch_renews_its_token_once(monkeypatch):
    monkeypatch.setenv("TWITCH_CLIENT_ID", "c")
    monkeypatch.setenv("TWITCH_CLIENT_SECRET", "s")
    sf._twitch.update(token="stale", until=9e12)
    logins = []

    class R:
        def __init__(self, code, body): self.status_code, self._b = code, body
        def json(self): return self._b
    monkeypatch.setattr(sf.requests, "post", lambda *a, **k: logins.append(1) or R(200, {"access_token": "new", "expires_in": 3600}))
    monkeypatch.setattr(sf.requests, "get", lambda url, headers, **k: R(401, {}) if "stale" in headers["Authorization"]
                        else R(200, {"data": [{"id": "1", "title": "Hi", "started_at": "2026-12-11T10:00:00Z"}]}))
    assert sf.fetch("twitch", "me")[0].url == "https://www.twitch.tv/me"
    assert logins == [1] and "twitch" in sf.available_kinds()
    monkeypatch.delenv("TWITCH_CLIENT_ID")
    assert "twitch" not in sf.available_kinds()


def P(i, hours=1):
    return sf.Post(str(i), f"t{i}", f"https://e.example/{i}", NOW - timedelta(hours=hours))


def test_what_counts_as_new():
    posts = [P(5, 1), P(4, 2), P(3, 3), P(2, 4), P(1, 100)]
    assert sf.pick_new("rss", posts, None, NOW) == ([], ["5", "4", "3", "2", "1"])       # the starting point
    assert sf.pick_new("rss", posts, [], NOW)[0] == [P(3, 3), P(4, 2), P(5, 1)]          # at most 3, oldest first
    assert sf.pick_new("rss", posts, ["2", "3", "4"], NOW) == ([P(5, 1)], ["1"])         # 1 is too old
    assert sf.pick_new("twitch", [P(9)], [], NOW, NOW - timedelta(minutes=10)) == ([], ["9"])
    assert len(sf.remember([str(i) for i in range(500)], ["x"])) == sf.SEEN_KEEP
    assert sf.remember(["a"], ["b", "a"]) == ["a", "b"]


def test_message_text():
    post = sf.Post("1", "About {link}", "https://e.example")
    assert sf.render("rss", "{name}! {title} {link} {other}", "Me", post) == "Me! About {link} https://e.example {other}"
    assert sf.render("twitch", "", "Me", post).startswith("Me is live on Twitch")


def test_one_bad_source_does_not_stop_the_rest(monkeypatch):
    def fetch(kind, key, x=""):
        if key == "boom":
            raise RuntimeError("x")
        return [P(1)]
    monkeypatch.setattr(sf, "fetch", fetch)
    got = sf.fetch_many([("rss", "boom", ""), ("rss", "ok", ""), ("rss", "ok", "")])
    assert isinstance(got[("rss", "boom", "")], sf.FeedError) and got[("rss", "ok", "")] == [P(1)]
