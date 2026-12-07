"""Scheduled group close (night mode): schedule math, the close/open cycle
against a fake Telegram bot, failure handling, kill switch, image routes.

Run from the repo root:  python -m pytest backend/tests/test_night_mode.py
"""
import asyncio
import io
import os
import threading
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token
from telegram import ChatPermissions

from backend import night_mode as nm
from backend.models import db, User, TelegramGroup, Group, GroupCloseState, GroupMedia
import backend.assistant.hub_models  # noqa: F401
from backend.routes.night_mode import night_mode_bp

CHAT = "-100NIGHT"


# ── Schedule math ─────────────────────────────────────────────────────────────

def _cfg(**kw):
    return nm.config({"night_mode": {"enabled": True, **kw}})


def test_window_inside_one_day():
    c = _cfg(start="09:00", end="17:00")
    assert nm.should_be_closed(c, datetime(2026, 12, 7, 9, 0), "UTC")
    assert nm.should_be_closed(c, datetime(2026, 12, 7, 16, 59), "UTC")
    assert not nm.should_be_closed(c, datetime(2026, 12, 7, 17, 0), "UTC")


def test_window_across_midnight_and_start_days():
    c = _cfg(start="23:00", end="07:00", days=[4])  # Friday nights only
    fri, sat, sun = datetime(2026, 12, 11, 23, 30), datetime(2026, 12, 12, 6, 0), datetime(2026, 12, 13, 1, 0)
    assert nm.should_be_closed(c, fri, "UTC")
    assert nm.should_be_closed(c, sat, "UTC")      # Friday's window runs into Saturday
    assert not nm.should_be_closed(c, sun, "UTC")  # Saturday night isn't selected


def test_timezone_is_applied():
    c = _cfg(start="00:00", end="06:00")
    # 20:00 UTC = 01:30 in Asia/Kolkata (UTC+5:30)
    assert nm.should_be_closed(c, datetime(2026, 12, 7, 20, 0), "Asia/Kolkata")
    assert not nm.should_be_closed(c, datetime(2026, 12, 7, 20, 0), "UTC")


def test_bad_or_empty_schedules_never_close():
    now = datetime(2026, 12, 7, 3, 0)
    assert not nm.should_be_closed(_cfg(start="03:00", end="03:00"), now, "UTC")
    assert not nm.should_be_closed(_cfg(start="nope", end="06:00"), now, "UTC")
    assert not nm.should_be_closed(_cfg(days=[]), now, "UTC")
    assert not nm.should_be_closed(nm.config({"night_mode": {"enabled": False}}), now, "UTC")


def test_render_fills_placeholders_and_tolerates_braces():
    c = _cfg(start="22:00", end="06:30")
    assert nm.render("Closed {close_time}-{open_time} in {group} {oops}", c, "Hub") == \
        "Closed 22:00-06:30 in Hub {oops}"


# ── Close / open cycle against a fake bot ────────────────────────────────────

class FakeBot:
    def __init__(self, perms):
        self.perms = perms
        self.calls = []
        self.fail_set = None
        self._mid = 100

    async def get_chat(self, chat_id):
        if getattr(self, "fail_get", None):
            raise Exception(self.fail_get)
        return NS(permissions=self.perms)

    async def set_chat_permissions(self, chat_id, permissions, use_independent_chat_permissions=False):
        if self.fail_set:
            raise Exception(self.fail_set)
        self.calls.append(("perms", permissions.to_dict()))
        self.perms = permissions

    async def send_message(self, chat_id, text):
        self._mid += 1
        self.calls.append(("text", text))
        return NS(message_id=self._mid)

    async def send_photo(self, chat_id, photo, caption=None):
        self._mid += 1
        self.calls.append(("photo", caption, len(photo)))
        return NS(message_id=self._mid)

    async def delete_message(self, chat_id, message_id):
        self.calls.append(("delete", message_id))


@pytest.fixture()
def loop():
    lp = asyncio.new_event_loop()
    t = threading.Thread(target=lp.run_forever, daemon=True)
    t.start()
    yield lp
    lp.call_soon_threadsafe(lp.stop)
    t.join(timeout=5)


def _app():
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                      JWT_TOKEN_LOCATION=["headers"], TESTING=True, SECRET_KEY="x",
                      SQLALCHEMY_ENGINE_OPTIONS={"connect_args": {"check_same_thread": False}})
    db.init_app(app)
    JWTManager(app)
    app.register_blueprint(night_mode_bp)
    return app


@pytest.fixture()
def env(loop, monkeypatch):
    monkeypatch.delenv("NIGHT_MODE", raising=False)
    app = _app()
    with app.app_context():
        db.create_all()
        owner = User(email="o@x.io", full_name="Owner", auth_provider="email")
        db.session.add(owner)
        db.session.flush()
        db.session.add(TelegramGroup(
            telegram_group_id=CHAT, title="Night Hub", owner_user_id=owner.id, bot_status="active",
            linked_via_bot_type="official", timezone="UTC",
            settings={"night_mode": {"enabled": True, "start": "00:00", "end": "06:00",
                                     "close_message": "Closed until {open_time}",
                                     "open_message": "Open again", "open_delete_after": 600}}))
        db.session.commit()
        original = ChatPermissions(can_send_messages=True, can_send_photos=True, can_send_polls=False,
                                   can_invite_users=True)
        bot = FakeBot(original)
        resolver = lambda key, ref: (bot, loop)
        yield app, bot, resolver, original


def _state():
    return GroupCloseState.query.filter_by(chat_id=CHAT, bot_key="official").first()


def test_full_cycle_restores_exact_permissions_and_tidies_up(env):
    app, bot, resolver, original = env
    night = datetime(2026, 12, 7, 0, 30)
    s = nm.run_tick(now=night, bot_resolver=resolver)
    assert s["closed"] == 1
    st = _state()
    assert st.closed and st.saved_permissions == original.to_dict()
    assert bot.calls[0] == ("perms", ChatPermissions.no_permissions().to_dict())
    assert bot.calls[1] == ("text", "Closed until 06:00")
    close_mid = st.close_message_id

    # Nothing changes while still inside the window.
    bot.calls.clear()
    assert nm.run_tick(now=night + timedelta(hours=2), bot_resolver=resolver)["closed"] == 0
    assert bot.calls == []

    morning = datetime(2026, 12, 7, 6, 1)
    s = nm.run_tick(now=morning, bot_resolver=resolver)
    assert s["opened"] == 1
    st = _state()
    assert not st.closed
    assert bot.calls[0] == ("perms", original.to_dict())           # exactly as before
    assert ("delete", close_mid) in bot.calls                      # default: delete notice on open
    assert bot.calls[-1] == ("text", "Open again")
    assert st.open_delete_at == morning + timedelta(seconds=600)

    bot.calls.clear()
    s = nm.run_tick(now=morning + timedelta(minutes=11), bot_resolver=resolver)
    assert s["deleted"] == 1 and bot.calls == [("delete", st.open_message_id or bot._mid)]
    assert _state().open_message_id is None


def test_image_notice_and_timed_delete(env):
    app, bot, resolver, _ = env
    g = TelegramGroup.query.filter_by(telegram_group_id=CHAT).first()
    db.session.add(GroupMedia(chat_id=CHAT, bot_key="official", purpose="night_mode", data=b"jpegbytes", byte_size=9))
    db.session.commit()
    mid = GroupMedia.query.first().id
    g.settings = {**g.settings, "night_mode": {**g.settings["night_mode"], "image_id": mid, "close_delete_after": 300}}
    db.session.commit()
    night = datetime(2026, 12, 7, 1, 0)
    nm.run_tick(now=night, bot_resolver=resolver)
    assert bot.calls[1] == ("photo", "Closed until 06:00", 9)
    assert _state().close_delete_at == night + timedelta(seconds=300)
    nm.run_tick(now=night + timedelta(minutes=6), bot_resolver=resolver)
    assert bot.calls[-1][0] == "delete" and _state().close_message_id is None


def test_image_from_another_group_is_ignored(env):
    app, bot, resolver, _ = env
    db.session.add(GroupMedia(chat_id="-100OTHER", bot_key="official", purpose="night_mode", data=b"x", byte_size=1))
    db.session.commit()
    g = TelegramGroup.query.filter_by(telegram_group_id=CHAT).first()
    g.settings = {**g.settings, "night_mode": {**g.settings["night_mode"], "image_id": GroupMedia.query.first().id}}
    db.session.commit()
    nm.run_tick(now=datetime(2026, 12, 7, 1, 0), bot_resolver=resolver)
    assert bot.calls[1][0] == "text"


def test_missing_admin_rights_leaves_group_open_with_a_clear_error(env):
    app, bot, resolver, _ = env
    bot.fail_set = "Not enough rights to change chat permissions"
    s = nm.run_tick(now=datetime(2026, 12, 7, 1, 0), bot_resolver=resolver)
    st = _state()
    assert s["failed"] == 1 and not st.closed and st.failures == 1
    assert "Ban users" in st.last_error


def test_turning_it_off_at_night_reopens(env):
    app, bot, resolver, original = env
    nm.run_tick(now=datetime(2026, 12, 7, 1, 0), bot_resolver=resolver)
    g = TelegramGroup.query.filter_by(telegram_group_id=CHAT).first()
    g.settings = {**g.settings, "night_mode": {**g.settings["night_mode"], "enabled": False}}
    db.session.commit()
    nm.run_tick(now=datetime(2026, 12, 7, 1, 1), bot_resolver=resolver)
    assert not _state().closed and ("perms", original.to_dict()) in bot.calls


def test_kill_switch_reopens_and_never_closes(env, monkeypatch):
    app, bot, resolver, original = env
    nm.run_tick(now=datetime(2026, 12, 7, 1, 0), bot_resolver=resolver)
    monkeypatch.setenv("NIGHT_MODE", "off")
    nm.run_tick(now=datetime(2026, 12, 7, 1, 1), bot_resolver=resolver)
    assert not _state().closed
    bot.calls.clear()
    nm.run_tick(now=datetime(2026, 12, 7, 1, 2), bot_resolver=resolver)
    assert bot.calls == []


def test_saved_read_only_permissions_still_reopen(env):
    # If the group was already read-only when we saved it, restoring that would
    # leave it closed forever: open with normal member permissions instead.
    app, bot, resolver, _ = env
    bot.perms = ChatPermissions.no_permissions()
    nm.run_tick(now=datetime(2026, 12, 7, 1, 0), bot_resolver=resolver)
    nm.run_tick(now=datetime(2026, 12, 7, 6, 0), bot_resolver=resolver)
    assert bot.perms.can_send_messages is True


def test_unlinked_group_that_is_closed_still_reopens(env):
    app, bot, resolver, original = env
    nm.run_tick(now=datetime(2026, 12, 7, 1, 0), bot_resolver=resolver)
    TelegramGroup.query.filter_by(telegram_group_id=CHAT).delete()
    db.session.commit()
    nm.run_tick(now=datetime(2026, 12, 7, 1, 1), bot_resolver=resolver)
    assert not _state().closed and ("perms", original.to_dict()) in bot.calls


# ── Image routes ──────────────────────────────────────────────────────────────

def _png():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGBA", (40, 30), (255, 0, 0, 128)).save(buf, format="PNG")
    buf.seek(0)
    return buf


def test_image_routes_are_owner_scoped(env):
    app, *_ = env
    stranger = User(email="s@x.io", full_name="S", auth_provider="email")
    db.session.add(stranger)
    db.session.commit()
    owner = User.query.filter_by(email="o@x.io").first()
    hdr = lambda u: {"Authorization": "Bearer " + create_access_token(identity=str(u.id))}
    c = app.test_client()
    url = f"/api/telegram-groups/{CHAT}/night-mode/image"

    r = c.post(url, headers=hdr(stranger), data={"file": (_png(), "a.png")}, content_type="multipart/form-data")
    assert r.status_code == 404
    r = c.post(url, headers=hdr(owner), data={"file": (_png(), "a.png")}, content_type="multipart/form-data")
    assert r.status_code == 201 and r.get_json()["width"] == 40
    for name in ("b.png", "c.png", "d.png"):
        r2 = c.post(url, headers=hdr(owner), data={"file": (_png(), name)}, content_type="multipart/form-data")
    # The newest 3 are kept (saved settings may still point at an older one), not a pile.
    assert GroupMedia.query.count() == 3
    mid = r2.get_json()["id"]
    assert c.get(f"{url}/{mid}", headers=hdr(owner)).data[:2] == b"\xff\xd8"  # JPEG
    assert c.get(f"{url}/{mid}", headers=hdr(stranger)).status_code == 404
    r = c.post(url, headers=hdr(owner), data={"file": (io.BytesIO(b"not an image"), "x.png")},
               content_type="multipart/form-data")
    assert r.status_code == 400
    st = c.get(f"/api/telegram-groups/{CHAT}/night-mode/status", headers=hdr(owner)).get_json()
    assert st["closed"] is False and st["kill_switch"] is False


def test_decompression_bomb_is_rejected_before_decoding(env, monkeypatch):
    import backend.routes.night_mode as routes
    monkeypatch.setattr(routes, "MAX_PIXELS", 100)  # 40x30 test image = 1200 px
    with pytest.raises(ValueError):
        routes._reencode(_png().getvalue())



# ── Regressions from the cross-check ─────────────────────────────────────────

def test_first_failure_is_recorded_so_the_card_can_show_it(env):
    app, bot, resolver, _ = env
    bot.fail_get = "Chat not found"
    nm.run_tick(now=datetime(2026, 12, 7, 1, 0), bot_resolver=resolver)
    st = _state()
    assert st is not None and not st.closed and st.failures == 1
    assert st.last_error == "The bot is no longer in this group."


def test_custom_linked_group_on_the_groups_page_uses_its_custom_bot(env):
    app, bot, _, _ = env
    g = TelegramGroup.query.filter_by(telegram_group_id=CHAT).first()
    g.linked_via_bot_type = "custom"
    db.session.add(Group(bot_id=77, telegram_group_id=CHAT, settings={}))
    db.session.commit()
    seen = []
    nm.run_tick(now=datetime(2026, 12, 7, 1, 0), bot_resolver=lambda key, ref: (seen.append((key, ref)) or (None, None)))
    assert seen == [("official", 77)]  # settings/state stay on the page's key; bot 77 acts


def test_disabled_group_never_closes_but_is_reopened(env):
    app, bot, resolver, original = env
    nm.run_tick(now=datetime(2026, 12, 7, 1, 0), bot_resolver=resolver)
    g = TelegramGroup.query.filter_by(telegram_group_id=CHAT).first()
    g.is_disabled = True
    db.session.commit()
    nm.run_tick(now=datetime(2026, 12, 7, 1, 1), bot_resolver=resolver)
    assert not _state().closed
    bot.calls.clear()
    nm.run_tick(now=datetime(2026, 12, 7, 1, 2), bot_resolver=resolver)
    assert bot.calls == []


def test_notices_still_waiting_are_deleted_and_new_ones_are_not(env):
    app, bot, resolver, _ = env
    g = TelegramGroup.query.filter_by(telegram_group_id=CHAT).first()
    # Close notice kept 3 h but the group opens after 1 h; opening notice kept 1 day.
    g.settings = {**g.settings, "night_mode": {**g.settings["night_mode"], "start": "00:00", "end": "01:00",
                                               "close_delete_after": 10800, "open_delete_after": 86400}}
    db.session.commit()
    nm.run_tick(now=datetime(2026, 12, 7, 0, 0), bot_resolver=resolver)
    first_close = _state().close_message_id
    nm.run_tick(now=datetime(2026, 12, 7, 1, 0), bot_resolver=resolver)
    first_open = _state().open_message_id
    bot.calls.clear()
    nm.run_tick(now=datetime(2026, 12, 8, 0, 0), bot_resolver=resolver)  # next night
    assert ("delete", first_close) in bot.calls
    new_close = _state().close_message_id
    assert new_close != first_close and ("delete", new_close) not in bot.calls
    bot.calls.clear()
    nm.run_tick(now=datetime(2026, 12, 8, 1, 0), bot_resolver=resolver)  # open; old open notice due too
    assert ("delete", first_open) in bot.calls
    assert ("delete", _state().open_message_id) not in bot.calls


def test_overlapping_tick_is_skipped_not_doubled(env):
    app, bot, resolver, _ = env
    with nm._tick_lock:
        s = nm.run_tick(now=datetime(2026, 12, 7, 1, 0), bot_resolver=resolver)
    assert s.get("skipped") == 1 and bot.calls == []
