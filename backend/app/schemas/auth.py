from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import Field

from app.schemas.common import ApiModel, UserSummary


class DemoLoginRequest(ApiModel):
    username: Literal["minji", "alice", "bob", "guest"]


class SessionView(ApiModel):
    user: UserSummary
    expires_at: datetime


class PersonalTokenCreate(ApiModel):
    name: str = Field(min_length=1, max_length=80)
    expires_at: datetime | None = None


class PersonalTokenCreated(ApiModel):
    id: uuid.UUID
    name: str
    token: str
    token_prefix: str
    created_at: datetime
    expires_at: datetime | None = None
