from __future__ import annotations

from typing import Any

from app.schemas.common import ErrorCode


class RetrievalError(Exception):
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


class BaselineUnavailable(RuntimeError):
    pass


def not_found(resource: str) -> RetrievalError:
    return RetrievalError(ErrorCode.NOT_FOUND, f"{resource} was not found.", status_code=404)


def version_gone() -> RetrievalError:
    return RetrievalError(
        ErrorCode.VERSION_GONE,
        "The requested Group Brain version is no longer available.",
        status_code=410,
    )
