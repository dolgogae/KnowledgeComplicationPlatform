from __future__ import annotations

import uuid

from pydantic import Field

from app.db.enums import CompileState
from app.schemas.common import ApiModel


class DemoSeedView(ApiModel):
    group_id: uuid.UUID
    group_slug: str
    policy_epoch: int = Field(ge=0)
    live_version_id: uuid.UUID
    user_ids: dict[str, uuid.UUID]
    vault_ids: dict[str, uuid.UUID]
    alice_grant_id: uuid.UUID
    bob_membership_id: uuid.UUID
    bob_grant_id: uuid.UUID


class DemoCompileRequest(ApiModel):
    fail: bool = False


class DemoCompileView(ApiModel):
    version_id: uuid.UUID | None = None
    state: CompileState | None = None
    live_version_id: uuid.UUID | None = None
