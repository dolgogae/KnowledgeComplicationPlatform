from __future__ import annotations

from typing import Any

from app.schemas.common import ErrorCode


class AccessError(Exception):
    def __init__(
        self,
        status_code: int,
        code: ErrorCode,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


def unauthorized(message: str = "Authentication required") -> AccessError:
    return AccessError(401, ErrorCode.UNAUTHORIZED, message)


def forbidden(message: str = "You are not allowed to perform this operation") -> AccessError:
    return AccessError(403, ErrorCode.FORBIDDEN, message)


def not_found(message: str = "Resource not found") -> AccessError:
    return AccessError(404, ErrorCode.NOT_FOUND, message)


def conflict(message: str) -> AccessError:
    return AccessError(409, ErrorCode.STATE_CONFLICT, message)


def bad_request(message: str) -> AccessError:
    return AccessError(400, ErrorCode.BAD_REQUEST, message)


def unavailable(message: str) -> AccessError:
    return AccessError(503, ErrorCode.SERVICE_UNAVAILABLE, message)
