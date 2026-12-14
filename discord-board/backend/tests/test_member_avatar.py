"""Members list / leaderboard avatars: the avatar hash rides along with message XP.

Run from discord-board/backend:  python -m pytest tests/test_member_avatar.py
"""
import os
import sys
import tempfile

_DB = os.path.join(tempfile.mkdtemp(), "av.db")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_DB}")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import leveling  # noqa: E402
from database import SessionLocal, init_db  # noqa: E402
from models import Guild, Member, User  # noqa: E402

G, U = 7710, 4194304 * 5 + 1      # (U >> 22) % 6 == 5 -> default avatar 5


def test_message_xp_stores_and_refreshes_the_avatar_hash():
    init_db()
    db = SessionLocal()
    if not db.get(User, 1):
        db.add(User(id=1, username="o")); db.flush()
    if not db.get(Guild, G):
        db.add(Guild(id=G, name="g", owner_id=1, plan="free")); db.flush()
    cfg = {"xp_per_message": 10, "xp_cooldown_seconds": 0}
    leveling.award_message_xp(db, G, U, "amy", cfg)                      # no avatar known yet
    m = db.get(Member, {"guild_id": G, "user_id": U})
    assert m.to_dict()["avatar_url"] == "https://cdn.discordapp.com/embed/avatars/5.png"
    leveling.award_message_xp(db, G, U, "amy", cfg, "abc123")
    assert m.to_dict()["avatar_url"] == f"https://cdn.discordapp.com/avatars/{U}/abc123.png?size=64"
    leveling.award_message_xp(db, G, U, "amy", cfg, "a_anim")            # animated avatars stay animated
    assert m.avatar_url().endswith("/a_anim.gif?size=64")
    leveling.award_message_xp(db, G, U, "amy", cfg, None)                # unknown never wipes a known one
    assert m.avatar_hash == "a_anim"
    db.rollback(); db.close(); SessionLocal.remove()
