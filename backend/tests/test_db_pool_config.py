"""DB connection cap. Postgres gets a small pool, because Supabase's Session pooler
allows 15 clients for the whole project. SQLite is left alone."""
import os

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

from backend.config import Config, db_engine_options  # noqa: E402

PG = "postgresql+psycopg2://u:p@host:5432/db"


def test_postgres_defaults_stay_under_session_pooler_cap():
    opts = db_engine_options(PG, {})
    assert (opts["pool_size"], opts["max_overflow"], opts["pool_timeout"]) == (4, 3, 15)
    # Two overlapping instances at full use still fit in the 15-client pooler.
    assert 2 * (opts["pool_size"] + opts["max_overflow"]) <= 15
    # db_ping tests idle connections instead of pre-ping; its kill switch restores pre-ping.
    assert opts["pool_pre_ping"] is False and opts["pool_recycle"] == 1800
    old = db_engine_options(PG, {"DB_PING_IDLE_SECONDS": "0"})
    assert old["pool_pre_ping"] is True and old["pool_recycle"] == 300


def test_env_overrides_are_the_kill_switch():
    opts = db_engine_options(PG, {"DB_POOL_SIZE": "5", "DB_MAX_OVERFLOW": "10", "DB_POOL_TIMEOUT": "30"})
    assert (opts["pool_size"], opts["max_overflow"], opts["pool_timeout"]) == (5, 10, 30)


def test_bad_values_fall_back_to_safe_numbers():
    opts = db_engine_options(PG, {"DB_POOL_SIZE": "lots", "DB_MAX_OVERFLOW": "-4", "DB_POOL_TIMEOUT": "0"})
    assert (opts["pool_size"], opts["max_overflow"], opts["pool_timeout"]) == (4, 0, 1)
    assert db_engine_options(PG, {"DB_POOL_SIZE": "0"})["pool_size"] == 1


def test_plain_postgres_schemes_are_capped_too():
    assert db_engine_options("postgresql://u:p@h/db", {})["pool_size"] == 4
    assert db_engine_options("postgres://u:p@h/db", {})["pool_size"] == 4


def test_sqlite_untouched():
    opts = db_engine_options("sqlite://", {})
    assert opts == {"pool_pre_ping": True, "pool_recycle": 300}
    # The test process itself runs on SQLite, so Config must carry no pool options.
    assert "pool_size" not in Config.SQLALCHEMY_ENGINE_OPTIONS


def test_migration_process_uses_a_smaller_pool():
    src = open(os.path.join(os.path.dirname(__file__), "..", "migrate.py"), encoding="utf-8").read()
    head = src.split("from .app import create_app")[0]
    assert 'os.environ.setdefault("DB_POOL_SIZE", "1")' in head
    assert 'os.environ.setdefault("DB_MAX_OVERFLOW", "2")' in head
