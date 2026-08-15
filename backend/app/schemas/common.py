from __future__ import annotations

import re
import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


def to_camel(value: str) -> str:
    first, *rest = value.split("_")
    return first + "".join(part.capitalize() for part in rest)


class ApiModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        from_attributes=True,
        extra="forbid",
    )


class ErrorCode(StrEnum):
    BAD_REQUEST = "BAD_REQUEST"
    UNAUTHORIZED = "UNAUTHORIZED"
    FORBIDDEN = "FORBIDDEN"
    NOT_FOUND = "NOT_FOUND"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
    REBASE_REQUIRED = "REBASE_REQUIRED"
    MISSING_UPLOADS = "MISSING_UPLOADS"
    SESSION_CLOSED = "SESSION_CLOSED"
    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
    STATE_CONFLICT = "STATE_CONFLICT"
    POLICY_EPOCH_CHANGED = "POLICY_EPOCH_CHANGED"
    VERSION_GONE = "VERSION_GONE"
    RETRIEVAL_UNAVAILABLE = "RETRIEVAL_UNAVAILABLE"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"


class ApiError(ApiModel):
    code: ErrorCode
    message: str
    request_id: str
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorResponse(ApiModel):
    error: ApiError


class UserSummary(ApiModel):
    id: uuid.UUID
    login: str
    display_name: str


SHA256_RE = re.compile(r"^[a-f0-9]{64}$")


class Timestamped(ApiModel):
    created_at: datetime
