"""Blog: ready-made drafts, image slots, reader statistics, crawler pages and the weekly draft.

Run from the repo root:  python -m pytest backend/tests/test_blog.py
"""
import json
import os
import re
from datetime import date, datetime

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("DISABLE_BACKGROUND_THREADS", "1")

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token
from sqlalchemy.pool import StaticPool

from backend import blog_autodraft, blog_tools
from backend.models import BlogPost, User, UserNotification, db
from backend.routes.blog import blog_bp
import backend.assistant.hub_models  # noqa: F401

ARTICLES = sorted(blog_tools.CONTENT_DIR.glob("*.html"))
SLUGS = {p.stem for p in ARTICLES}


@pytest.fixture()
def env():
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                      JWT_TOKEN_LOCATION=["headers"], TESTING=True, SECRET_KEY="x",
                      SQLALCHEMY_ENGINE_OPTIONS={"connect_args": {"check_same_thread": False}, "poolclass": StaticPool})
    db.init_app(app)
    JWTManager(app)
    app.register_blueprint(blog_bp)
    blog_tools.cache_clear()
    with app.app_context():
        db.create_all()
        boss = User(email="boss@x.io", full_name="Boss", auth_provider="email", admin_role="super_admin")
        db.session.add(boss)
        db.session.commit()
        head = {"Authorization": f"Bearer {create_access_token(identity=str(boss.id))}"}
        yield app, app.test_client(), head
        db.session.remove()
    blog_tools.cache_clear()


def _publish(slug):
    p = BlogPost.query.filter_by(slug=slug).one()
    p.status, p.published_at = "published", datetime(2026, 12, 1)
    db.session.commit()
    blog_tools.cache_clear()
    return p


# ── The articles themselves ───────────────────────────────────────────────────

@pytest.mark.parametrize("path", ARTICLES, ids=lambda p: p.stem)
def test_article_is_ready(path):
    a = blog_tools.read_article(path)
    assert blog_tools.check_article(title=a["title"], meta=a["meta"], keyword=a["keyword"], body=a["body"]) == []
    slots = [json.loads(m) for m in re.findall(r"<!--image (.*?)-->", a["body"])]
    assert sum(s["kind"] == "cover" for s in slots) == 1 and len(slots) >= 2
    assert all(s["alt"] and len(s["alt"]) <= 125 and s["prompt"] and re.fullmatch(r"[a-z0-9-]+", s["file"]) for s in slots)
    assert set(re.findall(r'href="/blog/([a-z0-9-]+)', a["body"])) <= SLUGS - {path.stem}
    assert len(a["excerpt"]) <= 320 and len(path.stem) <= 60


def test_articles_do_not_compete():
    kws = [blog_tools.read_article(p)["keyword"].lower() for p in ARTICLES]
    assert len(set(kws)) == len(kws) >= 20


# ── Drafts, slots and what readers see ────────────────────────────────────────

def test_drafts_are_added_once(env):
    assert blog_tools.import_ready_drafts() == len(ARTICLES)
    assert {p.status for p in BlogPost.query} == {"draft"}
    BlogPost.query.filter_by(slug="telegram-raid").delete()
    BlogPost.query.filter_by(slug="telegram-topics").one().title = "Mine"
    db.session.commit()
    assert blog_tools.import_ready_drafts() == 0          # deleted stays deleted, edited stays edited
    assert not BlogPost.query.filter_by(slug="telegram-raid").count()
    assert BlogPost.query.filter_by(slug="telegram-topics").one().title == "Mine"


def test_slots_stay_in_the_editor_and_out_of_the_page(env):
    _, c, head = env
    blog_tools.import_ready_drafts()
    assert c.get("/blog/telegram-raid").status_code == 404                       # still a draft
    p = _publish("telegram-raid")
    _publish("telegram-topics")
    posts = {x["slug"]: x for x in c.get("/api/admin/blog/posts", headers=head).get_json()["posts"]}
    assert posts["telegram-raid"]["images_left"] == 2
    assert 'data-prompt="Flat, precise' in p.body_html and 'data-file="telegram-raid"' in p.body_html
    r = c.get("/blog/telegram-raid")
    page = r.get_data(as_text=True)
    assert r.status_code == 200
    assert "script-src 'self'" in r.headers["Content-Security-Policy"]
    assert "img-prompt" not in page and "Flat, precise" not in page and "File name:" not in page
    assert 'href="/blog/telegram-captcha-bot"' not in page                      # not published: plain text
    assert "/blog/telegram-captcha-bot" not in page
    graph = [json.loads(x) for x in re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)]
    kinds = {n["@type"]: n for g in graph for n in g.get("@graph", [g])}
    assert {"BlogPosting", "BreadcrumbList", "FAQPage"} <= set(kinds)
    assert len(kinds["FAQPage"]["mainEntity"]) == 4
    again = c.get("/blog/enable-slow-mode-telegram-group")
    assert again.status_code == 404
    _publish("enable-slow-mode-telegram-group")
    assert 'href="/blog/telegram-raid"' in c.get("/blog/enable-slow-mode-telegram-group").get_data(as_text=True)


def test_public_html_keeps_a_picture_dropped_into_a_slot():
    box = blog_tools.slot_html({"kind": "inline", "file": "a", "alt": 'x "y"', "prompt": "p"}, 1, 1)
    assert blog_tools.public_html(f"<p>a</p>{box}<p>b</p>") == "<p>a</p><p>b</p>"
    assert blog_tools.public_html(box.replace("</div>", '<img src="/i.webp"></div>')) == '<img src="/i.webp">'


def test_upload_uses_the_given_name_and_alt(env):
    import io
    from PIL import Image
    _, c, head = env
    buf = io.BytesIO()
    Image.new("RGB", (32, 18), "#0f1012").save(buf, "PNG")
    r = c.post("/api/admin/blog/media", headers=head, content_type="multipart/form-data", data={
        "file": (io.BytesIO(buf.getvalue()), "ChatGPT Image 12.png"), "name": "telegram-raid", "alt": "A raid"})
    d = r.get_json()
    assert r.status_code in (200, 201), d
    assert re.fullmatch(r"/blog/media/\d+/telegram-raid\.(webp|png)", d["url"]) and d["alt_text"] == "A raid" and d["width"] == 32
    img = c.get(d["url"])
    assert img.status_code == 200 and "max-age" in img.headers["Cache-Control"]


# ── Pages for crawlers ────────────────────────────────────────────────────────

def test_crawler_pages(env):
    _, c, _ = env
    blog_tools.import_ready_drafts()
    _publish("telegram-raid")
    sm = c.get("/blog-sitemap.xml").get_data(as_text=True)
    assert "/blog/telegram-raid</loc>" in sm and "telegram-topics" not in sm
    llms = c.get("/llms.txt")
    assert llms.status_code == 200 and "/blog/telegram-raid)" in llms.get_data(as_text=True)
    assert "telegram-raid" in c.get("/blog/feed.xml").get_data(as_text=True)
    for path, code in (("/blog", 200), ("/blog/category/Telegram", 200), ("/blog/category/Nope", 404),
                       ("/blog/tag/raid", 200), ("/blog/tag/nope", 404), ("/blog/search?q=raid", 200),
                       ("/blog/app.js", 200), ("/blog/indexnow.txt", 200), ("/blog/nope", 404)):
        assert c.get(path).status_code == code, path


def test_pages_are_cached_until_something_changes(env):
    _, c, head = env
    blog_tools.import_ready_drafts()
    p = _publish("telegram-raid")
    c.get("/blog/telegram-raid")
    db.session.execute(db.text("UPDATE blog_posts SET title='Changed behind the cache'"))
    db.session.commit()
    assert "Changed behind" not in c.get("/blog/telegram-raid").get_data(as_text=True)
    assert c.put(f"/api/admin/blog/posts/{p.id}", headers=head, json={"title": "Edited by hand"}).status_code == 200
    assert "Edited by hand" in c.get("/blog/telegram-raid").get_data(as_text=True)


# ── Readers ───────────────────────────────────────────────────────────────────

def test_visits_are_counted_by_source(env):
    _, c, head = env
    blog_tools.import_ready_drafts()
    p = _publish("telegram-raid")
    before, ua = p.updated_at, {"User-Agent": "Mozilla/5.0"}

    def hit(headers=ua, **d):
        assert c.post("/blog/hit", data=json.dumps(d), headers=headers).status_code == 204
    hit(s="telegram-raid", r="https://www.google.de/")
    hit(s="telegram-raid", r="https://www.google.com/")
    hit(s="telegram-raid", r="https://chatgpt.com/")
    hit(s="telegram-raid", r="", u="youtube")
    hit(s="telegram-raid", r="https://telegizer.com/blog")          # from one of our pages: a view, not a source
    hit(s="telegram-raid", c=1, r="https://www.google.com/")
    hit(s="not-there", r="https://www.google.com/")
    hit(headers={"User-Agent": "Googlebot/2.1"}, s="telegram-raid", r="")
    c.post("/blog/hit", data="[1]", headers=ua)
    db.session.expire_all()
    p = BlogPost.query.filter_by(slug="telegram-raid").one()
    assert p.views == 5 and p.updated_at == before
    d = c.get("/api/admin/blog/insights?days=7", headers=head).get_json()
    assert {s["source"]: (s["visits"], s["clicks"]) for s in d["sources"]} == {
        "google": (2, 1), "chatgpt": (1, 0), "youtube": (1, 0)}
    assert d["posts"][0]["title"] == p.title and d["posts"][0]["top_source"] == "google" and d["visits"] == 4
    assert c.get("/api/admin/blog/insights").status_code == 401


@pytest.mark.parametrize("ref,utm,want", [
    ("https://t.co/x", "", "x"), ("https://m.youtube.com/watch", "", "youtube"), ("android-app://org.telegram.messenger", "", "other site"),
    ("https://news.example/", "", "other site"), ("", "ig", "instagram"), ("https://notgoogle.com", "", "other site"),
    ("http://[bad", "", "direct"), ("https://www.telegizer.com/x", "", None)])
def test_traffic_source(ref, utm, want):
    assert blog_tools.traffic_source(ref, utm, "telegizer.com") == want


# ── Weekly draft ──────────────────────────────────────────────────────────────

BRIEF = {"topic": "Telegram group backup", "keyword": "telegram group backup", "why": "Asked often.",
         "questions": ["Can I?"], "facts": [{"fact": "Export exists in Telegram Desktop", "url": "https://telegram.org/blog/export"}]}


def _answer():
    head = {"title": "Telegram Group Backup: What You Can Save", "slug": "telegram-group-backup",
            "meta": "What a Telegram group backup can hold, how to export a chat on the desktop and what cannot be saved, with steps for owners.",
            "excerpt": "Saving a group.", "category": "Telegram", "tags": ["telegram"],
            "images": [{"kind": "cover", "file": "cover", "alt": "Cover", "caption": "", "prompt": "A box"},
                       {"kind": "inline", "file": "two", "alt": "Second", "caption": "Cap", "prompt": "A list"}]}
    body = ('<div class="answer"><p>A Telegram group backup is an export.</p></div><h2>One</h2><p>' + "word " * 720 +
            '</p><p>[[IMAGE 2]]</p><h2>Two</h2><p><a href="/pricing">Plans</a> <a href="https://evil.example/">bad</a> '
            '<a href="/blog/nope">gone</a><script>alert(1)</script></p>'
            '<h2>Frequently asked questions</h2><h3>Can I?</h3><p>Yes.</p>')
    return json.dumps(head) + "\n<<<BODY\n" + body + "\nBODY>>>"


@pytest.fixture()
def ai(monkeypatch):
    calls = []

    def fake(provider, key, model, system, prompt, search):
        calls.append(search)
        return (json.dumps(BRIEF) if search else _answer()), 10, 10, 0.01
    monkeypatch.setattr(blog_autodraft, "_providers", lambda: [("openrouter", "k", "m")])
    monkeypatch.setattr(blog_autodraft, "_call", fake)
    monkeypatch.setattr(blog_autodraft, "_youtube_titles", lambda: [])
    from backend.assistant import ai_key_resolver
    monkeypatch.setattr(ai_key_resolver, "_get_redis", lambda: None)
    # run in the same thread
    monkeypatch.setattr(blog_autodraft, "_launch", lambda app, topic, state: blog_autodraft._run(app, topic, state))
    return calls


def test_weekly_draft_is_saved_once_a_week(env, ai):
    app, c, head = env
    monday = date(2026, 12, 28)
    assert blog_autodraft.weekly(app, monday) is True
    p = BlogPost.query.one()
    assert (p.status, p.slug, p.focus_keyword) == ("draft", "telegram-group-backup", "telegram group backup")
    assert "editor-note" in p.body_html and p.body_html.count('class="img-prompt"') == 2
    assert 'href="/pricing"' in p.body_html
    assert "evil.example" not in p.body_html and "/blog/nope" not in p.body_html
    assert "<script" not in p.body_html and "[[IMAGE" not in p.body_html
    assert ai == [True, False]                                                  # one research call, one article
    assert UserNotification.query.one().title == "New blog draft"
    assert blog_autodraft.weekly(app, date(2026, 12, 29)) is False              # done for this week
    assert blog_autodraft.weekly(app, date(2027, 1, 7)) is False                # Thursday
    assert blog_autodraft.weekly(app, date(2027, 1, 4)) is True
    assert BlogPost.query.count() == 2
    assert c.get("/api/admin/blog/insights", headers=head).get_json()["autodraft"]["result"] == "ok"


def test_weekly_draft_stops_after_three_failures(env, ai, monkeypatch):
    app, _, _ = env
    monkeypatch.setattr(blog_autodraft, "_call", lambda *a: ("no json here", 1, 1, 0))
    days = [date(2026, 12, 28), date(2026, 12, 29), date(2026, 12, 30), date(2026, 12, 30)]
    assert [blog_autodraft.weekly(app, d) for d in days] == [True, True, True, False]
    assert not BlogPost.query.count() and not blog_autodraft._lock.locked()
    assert blog_autodraft.status()["error"] == "The AI answer could not be read."
    assert [n.title for n in UserNotification.query] == ["No blog draft this week"]


def test_draft_respects_the_daily_ai_budget(env, ai, monkeypatch):
    from backend.assistant import ai_key_resolver as k

    def full():
        raise k.PlatformCostLimitError("x")
    monkeypatch.setattr(k, "_check_platform_cost_circuit", full)
    app, _, _ = env
    blog_autodraft.weekly(app, date(2026, 12, 28))
    assert ai == [] and blog_autodraft.status()["error"] == "Today's AI budget is used up."


def test_switch_and_manual_draft(env, ai, monkeypatch):
    app, c, head = env
    monkeypatch.setenv("BLOG_AUTODRAFT_ENABLED", "0")
    assert blog_autodraft.weekly(app, date(2026, 12, 28)) is False
    codes = [c.post("/api/admin/blog/autodraft", headers=head, json={"topic": "backups"}).status_code for _ in range(6)]
    assert codes == [202] * 5 + [409]
    assert c.post("/api/admin/blog/autodraft", json={}).status_code == 401
