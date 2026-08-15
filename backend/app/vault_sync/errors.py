from __future__ import annotations

from typing import Any

from app.schemas.common import ErrorCode


class VaultSyncError(Exception):
    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        status_code: int,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


def not_found(resource: str) -> VaultSyncError:
    return VaultSyncError(
        ErrorCode.NOT_FOUND,
        f"{resource} was not found.",
        status_code=404,
    )
