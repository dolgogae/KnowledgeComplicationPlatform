import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.api.vaults import router as vault_router
from app.config import get_settings
from app.schemas.common import ApiError, ErrorResponse
from app.vault_sync.errors import VaultSyncError


class HealthResponse(BaseModel):
    status: str
    service: str
    environment: str


app = FastAPI(
    title="Group Brain API",
    version="0.1.0",
    docs_url="/docs",
    redoc_url=None,
)
app.include_router(vault_router)


@app.exception_handler(VaultSyncError)
async def handle_vault_sync_error(request: Request, error: VaultSyncError) -> JSONResponse:
    request_id = request.headers.get("x-request-id", str(uuid.uuid4()))
    response = ErrorResponse(
        error=ApiError(
            code=error.code,
            message=error.message,
            request_id=request_id,
            details=error.details,
        )
    )
    return JSONResponse(
        status_code=error.status_code,
        content=response.model_dump(mode="json", by_alias=True),
        headers={"X-Request-ID": request_id},
    )


@app.get("/healthz", response_model=HealthResponse, tags=["system"])
async def health() -> HealthResponse:
    settings = get_settings()
    return HealthResponse(status="ok", service="group-brain-api", environment=settings.environment)
