from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import Header, Request

from app.access.auth_service import AuthService
from app.access.errors import unauthorized
from app.access.governance_service import GovernanceService
from app.access.records import UserRecord


def get_auth_service(request: Request) -> AuthService:
    return request.app.state.auth_service  # type: ignore[no-any-return]


def get_governance_service(request: Request) -> GovernanceService:
    return request.app.state.governance_service  # type: ignore[no-any-return]


async def get_current_user(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
) -> UserRecord:
    auth = get_auth_service(request)
    if authorization is not None:
        scheme, separator, credential = authorization.partition(" ")
        if not separator or scheme.lower() != "bearer" or not credential:
            raise unauthorized("Authorization must use a Bearer token")
        return await auth.authenticate_bearer(credential)
    cookie = request.cookies.get(auth.settings.session_cookie_name)
    return await auth.authenticate_session(cookie)


async def get_current_session_user(request: Request) -> UserRecord:
    auth = get_auth_service(request)
    cookie = request.cookies.get(auth.settings.session_cookie_name)
    return await auth.authenticate_session(cookie)


async def get_current_user_id(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
) -> uuid.UUID:
    """Stable auth boundary for Vault APIs and dependency overrides in tests."""
    auth = get_auth_service(request)
    cookie = request.cookies.get(auth.settings.session_cookie_name)
    return await auth.resolve_user_id(authorization, cookie)
