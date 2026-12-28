"""Keep the optional NumPy runtime out of processes that never process vectors."""
from functools import cached_property
from importlib.util import find_spec
import os

from sqlalchemy import type_coerce
from sqlalchemy.types import UserDefinedType

AVAILABLE = find_spec("pgvector") is not None and find_spec("numpy") is not None


class LazyVector(UserDefinedType):
    """Declare the same column, delegating all non-null conversions and operators to pgvector."""
    cache_ok = True

    def __init__(self, dim):
        self.dim = dim

    def get_col_spec(self, **kw):
        return f"VECTOR({self.dim})"

    @cached_property
    def native(self):
        from pgvector.sqlalchemy import Vector
        return Vector(self.dim)

    def bind_processor(self, dialect):
        def process(value):
            return None if value is None else self.native.bind_processor(dialect)(value)
        return process

    def result_processor(self, dialect, coltype):
        def process(value):
            return None if value is None else self.native.result_processor(dialect, coltype)(value)
        return process

    def literal_processor(self, dialect):
        return self.native.literal_processor(dialect)

    class comparator_factory(UserDefinedType.Comparator):
        def _native(self):
            return type_coerce(self.expr, self.type.native)

        def l2_distance(self, other):
            return self._native().l2_distance(other)

        def cosine_distance(self, other):
            return self._native().cosine_distance(other)

        def max_inner_product(self, other):
            return self._native().max_inner_product(other)

        def l1_distance(self, other):
            return self._native().l1_distance(other)


Vector = LazyVector
if AVAILABLE and os.getenv("EAGER_PGVECTOR") == "1":
    try:
        from pgvector.sqlalchemy import Vector
    except ImportError:
        AVAILABLE = False
