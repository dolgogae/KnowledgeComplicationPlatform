from typing import Any

from sqlalchemy.types import UserDefinedType


class Vector(UserDefinedType[Any]):
    """SQLAlchemy type for pgvector without coupling the domain to its Python package."""

    cache_ok = True

    def __init__(self, dimensions: int) -> None:
        self.dimensions = dimensions

    def get_col_spec(self, **_: object) -> str:
        return f"vector({self.dimensions})"
