"""db_ping: only connections that sat idle are tested, and a dead one is replaced."""
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import QueuePool

from backend import db_ping


@pytest.fixture
def world(monkeypatch, tmp_path):
    clock, pings, dead = [1000.0], [], []
    monkeypatch.setattr(db_ping.time, "monotonic", lambda: clock[0])

    def ping(conn):
        pings.append(id(conn))
        if dead:
            dead.pop()
            raise RuntimeError("server closed the connection")
    monkeypatch.setattr(db_ping, "_ping", ping)
    eng = create_engine(f"sqlite:///{tmp_path}/p.db", poolclass=QueuePool, pool_size=1, max_overflow=0)
    connects = []
    from sqlalchemy import event
    event.listen(eng, "connect", lambda *_: connects.append(1))
    db_ping._attach(eng, 30)

    def use():
        with eng.connect() as c:
            assert c.execute(text("select 7")).scalar() == 7
    return clock, pings, dead, connects, use


def test_busy_connection_is_not_tested(world):
    clock, pings, _dead, _connects, use = world
    for _ in range(5):
        use()
        clock[0] += 29
    assert pings == []


def test_idle_connection_is_tested_once(world):
    clock, pings, _dead, connects, use = world
    use()
    clock[0] += 31
    use()
    use()
    assert len(pings) == 1 and len(connects) == 1


def test_dead_idle_connection_is_replaced_before_the_caller_sees_it(world):
    clock, pings, dead, connects, use = world
    use()
    clock[0] += 31
    dead.append(1)
    use()                                   # works: the pool reconnected
    assert len(pings) == 1 and len(connects) == 2


def test_real_ping_leaves_autocommit_as_it_was():
    class Cur:
        def execute(self, q): log.append((q, conn.autocommit))
        def fetchone(self): return (1,)
        def close(self): pass

    class Conn:
        autocommit, closed = False, 0
        def cursor(self): return Cur()
    log, conn = [], Conn()
    db_ping._ping(conn)
    assert log == [("SELECT 1", True)] and conn.autocommit is False


def test_kill_switch_and_sqlite():
    assert db_ping.idle_seconds({}) == 30 and db_ping.idle_seconds({"DB_PING_IDLE_SECONDS": "0"}) == 0
    assert db_ping.idle_seconds({"DB_PING_IDLE_SECONDS": "x"}) == 30
    assert db_ping.install(create_engine("sqlite://")) is False


def test_discord_copy_is_identical():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]
    assert (root / "backend/db_ping.py").read_text("utf-8") == \
        (root / "discord-board/backend/db_ping.py").read_text("utf-8")
