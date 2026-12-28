"""List responses must stay complete without materializing vectors or document bodies."""
from datetime import datetime
from inspect import unwrap
from types import SimpleNamespace

from flask import Flask
from sqlalchemy import event


def test_compact_lists(monkeypatch):
    from backend.models import db, Note, WorkspaceKnowledgeDocument as Document
    from backend.routes import knowledge_workspace as knowledge, notes

    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite://"
    db.init_app(app)
    user = SimpleNamespace(id=7)
    monkeypatch.setattr(knowledge, "_me", lambda: user)
    monkeypatch.setattr(notes, "_current_user", lambda: user)
    monkeypatch.setattr(notes, "group_scope", lambda uid: ({"group"}, set()))
    with app.test_request_context():
        Document.__table__.create(db.engine)
        Note.__table__.create(db.engine)
        for i, chunks in enumerate([None, [], ["a", "b"], ["private"]]):
            db.session.add(Document(user_id=7 if i < 3 else 8, filename=str(i), file_type="txt",
                                    content_text="abc🌳" * 100, chunks=chunks, tags=["x"],
                                    created_at=datetime(2026, 1, i + 1)))
        db.session.add_all([Note(user_id=8, content="hidden"),
                            Note(user_id=8, group_id="group", content="shared"),
                            Note(user_id=7, content="personal")])
        db.session.commit()
        expected = [d.to_dict() for d in Document.query.filter_by(user_id=7)
                    .order_by(Document.created_at.desc())]
        db.session.remove()
        statements = []
        event.listen(db.engine, "before_cursor_execute",
                     lambda conn, cursor, sql, *args: statements.append(sql.lower()))
        assert unwrap(knowledge.list_docs)().get_json()["documents"] == expected
        result = unwrap(notes.list_notes)().get_json()["notes"]
        assert sorted(n["content"] for n in result) == ["personal", "shared"]
        assert len(statements) == 2
        assert all("embedding" not in sql for sql in statements)
        assert "substr(" in statements[0] and "json_array_length(" in statements[0]
