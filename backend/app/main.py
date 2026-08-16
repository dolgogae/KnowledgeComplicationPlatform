from __future__ import annotations

import tempfile
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.access.auth_service import AuthService
from app.access.errors import AccessError
from app.access.github import GithubOAuthClient, HttpGithubOAuthClient
from app.access.governance_service import GovernanceService
from app.access.repository import InMemoryAccessRepository
from app.api.auth import router as auth_router
from app.api.auth import tokens_router
from app.api.demo import router as demo_router
from app.api.groups import router as groups_router
from app.api.knowledge import router as knowledge_router
from app.api.vaults import router as vault_router
from app.config import Settings, get_settings
from app.db.readiness import check_database_readiness
from app.demo_runtime import (
    AccessBackedRetrievalRepository,
    AccessBridgedVaultRepository,
    DemoRuntime,
)
from app.observability import configure_json_logging, install_observability
from app.retrieval.dependencies import create_default_retrieval_service
from app.retrieval.errors import RetrievalError
from app.retrieval.service import RetrievalService
from app.schemas.common import ApiError, ErrorCode, ErrorResponse
from app.vault_sync.errors import VaultSyncError
from app.vault_sync.object_store import ContentAddressedObjectStore
from app.vault_sync.repository import InMemoryVaultRepository, VaultRepository
from app.vault_sync.service import VaultSyncService


class HealthResponse(BaseModel):
    status: str
    service: str
    environment: str


class ReadinessResponse(BaseModel):
    status: str
    service: str
    database: str


def _request_id(request: Request) -> str:
    return getattr(request.state, "request_id", None) or request.headers.get(
        "x-request-id", str(uuid.uuid4())
    )


def create_app(
    *,
    settings: Settings | None = None,
    repository: InMemoryAccessRepository | None = None,
    github: GithubOAuthClient | None = None,
    retrieval_service: RetrievalService | None = None,
    vault_sync_service: VaultSyncService | None = None,
    vault_repository: VaultRepository | None = None,
    object_store: ContentAddressedObjectStore | None = None,
    demo_runtime: DemoRuntime | None = None,
    readiness_check: Callable[[], Awaitable[None]] | None = None,
) -> FastAPI:
    configured = settings or get_settings()
    configure_json_logging(configured.log_level)
    repo = repository or InMemoryAccessRepository()
    use_sql_access = configured.environment.casefold() == "production" and repository is None
    github_client = github
    if github_client is None and configured.github_client_id and configured.github_client_secret:
        github_client = HttpGithubOAuthClient(
            configured.github_client_id,
            configured.github_client_secret,
            configured.github_callback_url,
        )

    application = FastAPI(
        title="Group Brain API",
        version="0.1.0",
        docs_url="/docs",
        redoc_url=None,
    )
    selected_store = object_store
    if selected_store is None:
        root = (
            Path(configured.object_store_path)
            if configured.environment.casefold() == "production"
            else Path(tempfile.mkdtemp(prefix="group-brain-objects-"))
        )
        selected_store = ContentAddressedObjectStore(root)
    application.state.object_store = selected_store
    runtime = demo_runtime
    selected_vault_service = vault_sync_service
    selected_retrieval_service = retrieval_service
    if (
        runtime is None
        and configured.environment.casefold() != "production"
        and selected_vault_service is None
        and vault_repository is None
        and selected_retrieval_service is None
    ):
        bridged_vaults = AccessBridgedVaultRepository(repo)
        bridged_retrieval = AccessBackedRetrievalRepository(repo)
        runtime = DemoRuntime(repo, bridged_vaults, selected_store, bridged_retrieval)
        selected_vault_service = VaultSyncService(bridged_vaults, selected_store)
        selected_retrieval_service = create_default_retrieval_service(
            configured,
            bridged_retrieval,
        )
    if selected_vault_service is None and vault_repository is not None:
        selected_vault_service = VaultSyncService(
            vault_repository,
            selected_store,
        )
    if selected_vault_service is None and configured.environment.casefold() != "production":
        selected_vault_service = VaultSyncService(InMemoryVaultRepository(), selected_store)

    application.state.settings = configured
    application.state.access_repository = None if use_sql_access else repo
    application.state.demo_runtime = runtime
    application.state.github_client = github_client
    application.state.auth_service = (
        None
        if use_sql_access
        else AuthService(
            repo,
            configured,
            github_client,
            demo_persona_hook=None if runtime is None else runtime.sync_demo_personas,
        )
    )
    application.state.governance_service = (
        None if use_sql_access else GovernanceService(repo, runtime)
    )
    application.state.retrieval_service = (
        selected_retrieval_service or create_default_retrieval_service(configured)
    )
    application.state.vault_sync_service = selected_vault_service
    application.router.add_event_handler("shutdown", application.state.retrieval_service.close)
    application.state.readiness_check = readiness_check or (
        lambda: check_database_readiness(configured.database_url)
    )
    install_observability(application, environment=configured.environment)

    @application.exception_handler(AccessError)
    async def access_error_handler(request: Request, exc: AccessError) -> JSONResponse:
        body = ErrorResponse(
            error=ApiError(
                code=exc.code,
                message=exc.message,
                request_id=_request_id(request),
                details=exc.details,
            )
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=body.model_dump(mode="json", by_alias=True),
            headers={"X-Request-ID": body.error.request_id},
        )

    @application.exception_handler(VaultSyncError)
    async def vault_sync_error_handler(request: Request, exc: VaultSyncError) -> JSONResponse:
        request_id = _request_id(request)
        body = ErrorResponse(
            error=ApiError(
                code=exc.code,
                message=exc.message,
                request_id=request_id,
                details=exc.details,
            )
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=body.model_dump(mode="json", by_alias=True),
            headers={"X-Request-ID": request_id},
        )

    @application.exception_handler(RetrievalError)
    async def retrieval_error_handler(request: Request, exc: RetrievalError) -> JSONResponse:
        request_id = _request_id(request)
        body = ErrorResponse(
            error=ApiError(
                code=exc.code,
                message=exc.message,
                request_id=request_id,
                details=exc.details,
            )
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=body.model_dump(mode="json", by_alias=True),
            headers={"X-Request-ID": request_id},
        )

    @application.exception_handler(StarletteHTTPException)
    async def framework_http_error_handler(
        request: Request, exc: StarletteHTTPException
    ) -> Response:
        if exc.status_code not in {
            status.HTTP_404_NOT_FOUND,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        }:
            return await http_exception_handler(request, exc)
        request_id = _request_id(request)
        code = (
            ErrorCode.NOT_FOUND
            if exc.status_code == status.HTTP_404_NOT_FOUND
            else ErrorCode.BAD_REQUEST
        )
        body = ErrorResponse(
            error=ApiError(
                code=code,
                message=str(exc.detail),
                request_id=request_id,
            )
        )
        headers = dict(exc.headers or {})
        headers["X-Request-ID"] = request_id
        return JSONResponse(
            status_code=exc.status_code,
            content=body.model_dump(mode="json", by_alias=True),
            headers=headers,
        )

    @application.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        body = ErrorResponse(
            error=ApiError(
                code=ErrorCode.VALIDATION_ERROR,
                message="Request validation failed",
                request_id=_request_id(request),
                details={"errors": jsonable_encoder(exc.errors())},
            )
        )
        return JSONResponse(
            status_code=422,
            content=body.model_dump(mode="json", by_alias=True),
            headers={"X-Request-ID": body.error.request_id},
        )

    @application.get("/healthz", response_model=HealthResponse, tags=["system"])
    async def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            service="group-brain-api",
            environment=configured.environment,
        )

    @application.get(
        "/readyz",
        response_model=ReadinessResponse,
        responses={503: {"model": ReadinessResponse}},
        tags=["system"],
    )
    async def readiness() -> ReadinessResponse | JSONResponse:
        try:
            await application.state.readiness_check()
        except Exception:
            return JSONResponse(
                status_code=503,
                content={
                    "status": "not_ready",
                    "service": "group-brain-api",
                    "database": "unavailable_or_unmigrated",
                },
            )
        return ReadinessResponse(
            status="ready",
            service="group-brain-api",
            database="ready",
        )

    application.include_router(auth_router, prefix="/v1")
    application.include_router(tokens_router, prefix="/v1")
    application.include_router(groups_router, prefix="/v1")
    application.include_router(vault_router)
    application.include_router(knowledge_router)
    application.include_router(demo_router)
    return application


app = create_app()
