from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from fastapi.responses import RedirectResponse

from app.access.auth_service import AuthService
from app.access.records import UserRecord
from app.api.dependencies import get_auth_service, get_current_session_user
from app.schemas.auth import (
    DemoLoginRequest,
    PersonalTokenCreate,
    PersonalTokenCreated,
    SessionView,
)
from app.schemas.common import UserSummary

router = APIRouter(prefix="/auth", tags=["Auth"])


def _set_session_cookie(
    response: Response, service: AuthService, raw: str, expires_at: datetime
) -> None:
    response.set_cookie(
        key=service.settings.session_cookie_name,
        value=raw,
        httponly=True,
        secure=service.settings.session_cookie_secure,
        samesite="lax",
        max_age=service.settings.session_ttl_seconds,
        expires=expires_at,
        path="/",
    )


@router.get("/github/start", status_code=status.HTTP_302_FOUND)
async def start_github_auth(
    service: Annotated[AuthService, Depends(get_auth_service)],
    return_to: Annotated[str, Query(alias="returnTo")] = "/",
) -> RedirectResponse:
    location = await service.start_github(return_to)
    return RedirectResponse(location, status_code=status.HTTP_302_FOUND)


@router.get("/github/callback", status_code=status.HTTP_302_FOUND)
async def finish_github_auth(
    code: str,
    state: str,
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> RedirectResponse:
    _, raw, expires_at, return_to = await service.finish_github(code, state)
    location = f"{service.settings.web_base_url.rstrip('/')}{return_to}"
    response = RedirectResponse(location, status_code=status.HTTP_302_FOUND)
    _set_session_cookie(response, service, raw, expires_at)
    return response


@router.post("/demo", response_model=SessionView)
async def create_demo_session(
    payload: DemoLoginRequest,
    response: Response,
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> SessionView:
    user, raw, expires_at = await service.demo_login(payload.username)
    _set_session_cookie(response, service, raw, expires_at)
    return SessionView(
        user=UserSummary(id=user.id, login=user.login, display_name=user.display_name),
        expires_at=expires_at,
    )


tokens_router = APIRouter(tags=["Auth"])


@tokens_router.post(
    "/personal-tokens",
    response_model=PersonalTokenCreated,
    status_code=status.HTTP_201_CREATED,
)
async def create_personal_token(
    payload: PersonalTokenCreate,
    service: Annotated[AuthService, Depends(get_auth_service)],
    user: Annotated[UserRecord, Depends(get_current_session_user)],
) -> PersonalTokenCreated:
    token, raw = await service.create_personal_token(user, payload.name, payload.expires_at)
    return PersonalTokenCreated(
        id=token.id,
        name=token.name,
        token=raw,
        token_prefix=token.token_prefix,
        created_at=token.created_at,
        expires_at=token.expires_at,
    )
