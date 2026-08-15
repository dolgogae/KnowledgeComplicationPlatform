from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Protocol, cast

from fastapi import Cookie, Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import get_settings
from app.db.session import create_engine, create_session_factory
from app.schemas.common import ErrorCode
from app.vault_sync.errors import VaultSyncError
from app.vault_sync.object_store import ContentAddressedObjectStore
from app.vault_sync.repository import VaultRepository
from app.vault_sync.service import VaultSyncService
from app.vault_sync.sqlalchemy_repository import SqlAlchemyVaultRepository


class AuthService(Protocol):
    async def resolve_user_id(
        self,
        authorization: str | None,
        session_cookie: str | None,
    ) -> uuid.UUID: ...


async def get_current_user_id(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    session_cookie: Annotated[str | None, Cookie(alias="gb_session")] = None,
) -> uuid.UUID:
    """Shared auth seam implemented by group-access and overrideable in isolated tests."""

    auth_service = cast(AuthService | None, getattr(request.app.state, "auth_service", None))
    if auth_service is None:
        raise VaultSyncError(
            ErrorCode.UNAUTHORIZED,
            "Authentication is required.",
            status_code=401,
        )
    user_id = await auth_service.resolve_user_id(authorization, session_cookie)
    if not isinstance(user_id, uuid.UUID):
        raise RuntimeError("AuthService.resolve_user_id must return a UUID")
    return user_id


@lru_cache
def get_session_factory() -> async_sessionmaker[AsyncSession]:
    return create_session_factory(create_engine())


async def get_database_session() -> AsyncIterator[AsyncSession]:
    async with get_session_factory()() as session, session.begin():
        yield session


def get_vault_repository(
    session: Annotated[AsyncSession, Depends(get_database_session)],
) -> VaultRepository:
    return SqlAlchemyVaultRepository(session)


@lru_cache
def get_object_store() -> ContentAddressedObjectStore:
    return ContentAddressedObjectStore(Path(get_settings().object_store_path))


def get_vault_sync_service(
    repository: Annotated[VaultRepository, Depends(get_vault_repository)],
    object_store: Annotated[ContentAddressedObjectStore, Depends(get_object_store)],
) -> VaultSyncService:
    return VaultSyncService(repository, object_store)
