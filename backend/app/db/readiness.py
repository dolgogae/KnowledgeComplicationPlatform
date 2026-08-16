from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path

from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import get_settings

ReadinessCheck = Callable[[], Awaitable[None]]

_MIGRATIONS_PATH = Path(__file__).resolve().parents[2] / "migrations"
_LOGGER = logging.getLogger("group_brain.readiness")


def expected_migration_heads(migrations_path: Path = _MIGRATIONS_PATH) -> frozenset[str]:
    """Return the immutable schema heads shipped with this application image."""

    heads = frozenset(ScriptDirectory(str(migrations_path)).get_heads())
    if len(heads) != 1:
        raise RuntimeError(f"expected one Alembic head, found {len(heads)}")
    return heads


async def check_database_readiness(database_url: str) -> None:
    """Fail unless PostgreSQL is reachable and migrated to this image's schema head."""

    engine = create_async_engine(database_url, pool_pre_ping=True)
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
            result = await connection.execute(text("SELECT version_num FROM alembic_version"))
            current_heads = frozenset(result.scalars().all())
        required_heads = expected_migration_heads()
        if current_heads != required_heads:
            raise RuntimeError(
                "database migration head mismatch "
                f"(current={sorted(current_heads)!r}, expected={sorted(required_heads)!r})"
            )
    finally:
        await engine.dispose()


async def configured_readiness_check() -> None:
    await check_database_readiness(get_settings().database_url)


def main() -> int:
    try:
        asyncio.run(configured_readiness_check())
    except Exception:
        _LOGGER.exception("database readiness check failed")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
