from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Request, Response, status

from app.api.dependencies import get_current_user_id, get_vault_sync_service
from app.schemas.common import ErrorCode
from app.schemas.vault import (
    SyncCommitResult,
    SyncSessionCreate,
    SyncSessionView,
    VaultCreate,
    VaultHead,
    VaultView,
)
from app.vault_sync.errors import VaultSyncError
from app.vault_sync.manifest import MAX_FILE_BYTES
from app.vault_sync.service import VaultSyncService

router = APIRouter(prefix="/v1", tags=["Vaults"])

CurrentUser = Annotated[uuid.UUID, Depends(get_current_user_id)]
Service = Annotated[VaultSyncService, Depends(get_vault_sync_service)]


@router.post("/vaults", response_model=VaultView, status_code=status.HTTP_201_CREATED)
async def create_vault(command: VaultCreate, user_id: CurrentUser, service: Service) -> VaultView:
    return await service.create_vault(user_id, command)


@router.get("/vaults/{vault_id}/head", response_model=VaultHead)
async def get_vault_head(
    vault_id: uuid.UUID,
    user_id: CurrentUser,
    service: Service,
) -> VaultHead:
    return await service.get_head(user_id, vault_id)


@router.post(
    "/vaults/{vault_id}/sync-sessions",
    response_model=SyncSessionView,
    status_code=status.HTTP_201_CREATED,
)
async def create_sync_session(
    vault_id: uuid.UUID,
    command: SyncSessionCreate,
    user_id: CurrentUser,
    service: Service,
    response: Response,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=200)],
) -> SyncSessionView:
    view, replayed = await service.create_sync_session(
        user_id,
        vault_id,
        command,
        idempotency_key,
    )
    if replayed:
        response.status_code = status.HTTP_200_OK
    return view


@router.put(
    "/sync-sessions/{session_id}/files/{sha256}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def upload_sync_file(
    session_id: uuid.UUID,
    sha256: Annotated[str, Path(pattern="^[a-f0-9]{64}$")],
    request: Request,
    user_id: CurrentUser,
    service: Service,
) -> Response:
    content = bytearray()
    async for chunk in request.stream():
        content.extend(chunk)
        if len(content) > MAX_FILE_BYTES:
            raise VaultSyncError(
                ErrorCode.PAYLOAD_TOO_LARGE,
                "Markdown content exceeds the 2 MiB limit.",
                status_code=413,
            )
    await service.upload_file(user_id, session_id, sha256, bytes(content))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/sync-sessions/{session_id}/commit", response_model=SyncCommitResult)
async def commit_sync_session(
    session_id: uuid.UUID,
    user_id: CurrentUser,
    service: Service,
) -> SyncCommitResult:
    return await service.commit_sync_session(user_id, session_id)
