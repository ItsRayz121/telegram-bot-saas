"""Live support chat: user sends, admin sees and replies, user receives.

Run from the repo root:  python -m pytest backend/tests/test_support_chat.py
"""
import base64
import os
from datetime import datetime, timedelta

os.environ.setdefault("SECRET_KEY", "test-secret")
# Throwaway test values, built here so secret scanners don't flag a literal.
os.environ.setdefault("JWT_SECRET_KEY", "test-" + "j" * 40)
os.environ.setdefault("ENCRYPTION_KEY", base64.urlsafe_b64encode(b"t" * 32).decode())
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token

from backend.models import db, User, SupportSession
import backend.assistant.hub_models  # noqa: F401
from backend.routes import chat as chat_mod
from backend.routes.chat import support_bp


@pytest.fixture()
def env(monkeypatch):
    monkeypatch.setattr(chat_mod, "create_notification", lambda *a, **k: None)
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                      JWT_TOKEN_LOCATION=["headers"], TESTING=True, SECRET_KEY="x")
    db.init_app(app)
    JWTManager(app)
    app.register_blueprint(support_bp)
    with app.app_context():
        db.create_all()
        user = User(email="u@x.io", full_name="User", auth_provider="email")
        admin = User(email="admin@x.io", full_name="Admin", auth_provider="email", admin_role="support")
        db.session.add_all([user, admin])
        db.session.commit()
        hu = {"Authorization": f"Bearer {create_access_token(identity=str(user.id))}"}
        ha = {"Authorization": f"Bearer {create_access_token(identity=str(admin.id))}"}
        yield app.test_client(), hu, ha
        db.session.remove()
        db.drop_all()


def test_round_trip(env):
    c, hu, ha = env
    r = c.post("/api/support/chat", json={"message": "Help please", "product": "guildizer"}, headers=hu)
    assert r.status_code == 201, r.get_json()
    cid = r.get_json()["conversation"]["id"]

    r = c.get("/api/admin/support/conversations", query_string={"status": "open"}, headers=ha)
    assert r.status_code == 200, r.get_json()
    assert [x["id"] for x in r.get_json()["conversations"]] == [cid]

    r = c.post(f"/api/admin/support/conversations/{cid}/reply", json={"message": "On it"}, headers=ha)
    assert r.status_code == 201, r.get_json()

    r = c.get("/api/support/chat/poll", query_string={"since": 0}, headers=hu)
    bodies = [m["body"] for m in r.get_json()["messages"]]
    assert bodies == ["Help please", "On it"]
    assert r.get_json()["conversation"]["status"] == "open"


def test_admin_close_is_stamped_when_it_happened(env):
    """The closing line must show when the team closed the chat, not the time of the
    last message (which made it look as if the chat shut right after the user wrote)."""
    c, hu, ha = env
    cid = c.post("/api/support/chat", json={"message": "Hi"}, headers=hu).get_json()["conversation"]["id"]
    sess = SupportSession.query.filter_by(conversation_id=cid).first()
    # The user's message is an hour old when the team closes the chat.
    from backend.models import SupportConversation, SupportMessage
    conv = SupportConversation.query.get(cid)
    old = datetime.utcnow() - timedelta(hours=1)
    conv.last_message_at = old
    SupportMessage.query.filter_by(conversation_id=cid).update({"created_at": old})
    db.session.commit()

    r = c.post(f"/api/admin/support/conversations/{cid}/status", json={"status": "closed"}, headers=ha)
    assert r.status_code == 200
    db.session.refresh(sess)
    assert sess.close_reason == "admin"
    assert (datetime.utcnow() - sess.ended_at).total_seconds() < 60


def test_user_can_write_again_after_close(env):
    c, hu, ha = env
    cid = c.post("/api/support/chat", json={"message": "Hi"}, headers=hu).get_json()["conversation"]["id"]
    c.post(f"/api/admin/support/conversations/{cid}/status", json={"status": "closed"}, headers=ha)
    r = c.post("/api/support/chat", json={"message": "One more thing"}, headers=hu)
    assert r.status_code == 201
    assert r.get_json()["conversation"]["status"] == "open"
    assert SupportSession.query.filter_by(conversation_id=cid).count() == 2
