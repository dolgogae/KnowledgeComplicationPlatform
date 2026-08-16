from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.access.auth_service import AuthService
from app.access.errors import unauthorized
from app.access.governance_service import GovernanceService
from app.access.records import UserRecord
from app.access.sqlalchemy_repository import SqlAlchemyAccessRepository
from app.config import get_settings
from app.db.session import create_engine, create_session_factory
from app.vault_sync.object_store import ContentAddressedObjectStore
from app.vault_sync.repository import VaultRepository
from app.vault_sync.service import VaultSyncService
from app.vault_sync.sqlalchemy_repository import SqlAlchemyVaultRepository


async def get_auth_service(request: Request) -> AsyncIterator[AuthService]:
    injected: AuthService | None = getattr(request.app.state, "auth_service", None)
    if injected is not None:
        yield injected
        return
    async with get_session_factory()() as session:
        yield AuthService(
            SqlAlchemyAccessRepository.from_session(session),
            request.app.state.settings,
            getattr(request.app.state, "github_client", None),
        )


async def get_governance_service(request: Request) -> AsyncIterator[GovernanceService]:
    injected: GovernanceService | None = getattr(request.app.state, "governance_service", None)
    if injected is not None:
        yield injected
        return
    async with get_session_factory()() as session:
        yield GovernanceService(SqlAlchemyAccessRepository.from_session(session))


async def get_current_user(
    request: Request,
    auth: Annotated[AuthService, Depends(get_auth_service)],
    authorization: Annotated[str | None, Header()] = None,
) -> UserRecord:
    if authorization is not None:
        scheme, separator, credential = authorization.partition(" ")
        if not separator or scheme.lower() != "bearer" or not credential:
            raise unauthorized("Authorization must use a Bearer token")
        return await auth.authenticate_bearer(credential)
    cookie = request.cookies.get(auth.settings.session_cookie_name)
    return await auth.authenticate_session(cookie)


async def get_current_session_user(
    request: Request,
    auth: Annotated[AuthService, Depends(get_auth_service)],
) -> UserRecord:
    cookie = request.cookies.get(auth.settings.session_cookie_name)
    return await auth.authenticate_session(cookie)


async def get_current_user_id(
    request: Request,
    auth: Annotated[AuthService, Depends(get_auth_service)],
    authorization: Annotated[str | None, Header()] = None,
) -> uuid.UUID:
    """Stable auth boundary for Vault APIs and dependency overrides in tests."""
    cookie = request.cookies.get(auth.settings.session_cookie_name)
    return await auth.resolve_user_id(authorization, cookie)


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


async def get_vault_sync_service(request: Request) -> AsyncIterator[VaultSyncService]:
    """Resolve an injected runtime service or a request-scoped SQL service.

    Test and demo composition installs a cohesive in-memory service on app state.
    Production deliberately leaves that slot empty so the SQLAlchemy repository
    remains bound to the request transaction instead of a stale global session.
    """

    injected: VaultSyncService | None = getattr(request.app.state, "vault_sync_service", None)
    if injected is not None:
        yield injected
        return

    object_store: ContentAddressedObjectStore = getattr(
        request.app.state, "object_store", get_object_store()
    )
    async with get_session_factory()() as session, session.begin():
        yield VaultSyncService(SqlAlchemyVaultRepository(session), object_store)
