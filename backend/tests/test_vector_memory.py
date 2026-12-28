"""Cold startup must not depend on NumPy. Real vector operations use pgvector."""
import os
import subprocess
import sys
from pathlib import Path

import pytest


def test_non_vector_startup():
    subprocess.run([sys.executable, "-c", """
import sys
from backend import models
from backend.assistant import embeddings
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
column = models.Note.embedding
dialect = postgresql.dialect()
select(column).compile(dialect=dialect)
if embeddings.is_available():
    assert column.type.result_processor(dialect, None)(None) is None
    assert column.type.bind_processor(dialect)(None) is None
assert 'numpy' not in sys.modules
"""], cwd=Path(__file__).resolve().parents[2], check=True,
                   env={**os.environ, "DATABASE_URL": "sqlite://", "DISABLE_BACKGROUND_THREADS": "1"})


def test_vector_roundtrip_and_query_operators():
    vector = pytest.importorskip("pgvector.sqlalchemy")
    from backend.models import Note
    from sqlalchemy import column, select
    from sqlalchemy.dialects import postgresql
    dialect = postgresql.dialect()
    typ = Note.embedding.type
    actual = type(typ)(3)
    native = vector.Vector(3)
    vec = [0.1, -2.5, 3.0]
    assert actual.compile(dialect=dialect) == native.compile(dialect=dialect)
    encoded = actual.bind_processor(dialect)(vec)
    assert encoded == native.bind_processor(dialect)(vec)
    assert actual.literal_processor(dialect)(vec) == native.literal_processor(dialect)(vec)
    assert list(actual.result_processor(dialect, None)(encoded)) == list(native.result_processor(dialect, None)(encoded))
    with pytest.raises(ValueError):
        actual.bind_processor(dialect)([1, 2])
    for method in ("l2_distance", "cosine_distance", "max_inner_product", "l1_distance"):
        def sql(t):
            return str(select(getattr(column("v", t), method)(vec)).compile(
                dialect=dialect, compile_kwargs={"literal_binds": True}))
        assert sql(actual) == sql(native)
