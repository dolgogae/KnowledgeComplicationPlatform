from __future__ import annotations

import re
import uuid
from datetime import datetime

from pydantic import Field, field_validator

from app.db.enums import CompileState, GrantState, MembershipRole, MembershipState
from app.schemas.common import ApiModel, UserSummary
from app.schemas.vault import VaultView

SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class GroupCreate(ApiModel):
    slug: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)

    @field_validator("slug")
    @classmethod
    def valid_slug(cls, value: str) -> str:
        if not SLUG_RE.fullmatch(value):
            raise ValueError("slug must contain lowercase letters, digits, and single hyphens")
        return value


class KnowledgeTopic(ApiModel):
    name: str
    share: float = Field(ge=0, le=1)


class KnowledgeDna(ApiModel):
    topics: list[KnowledgeTopic] = Field(default_factory=list, max_length=12)
    entity_types: dict[str, float] = Field(default_factory=dict)
    source_diversity: float = Field(default=0, ge=0, le=1)
    freshness: float = Field(default=0, ge=0, le=1)
    conflict_ratio: float = Field(default=0, ge=0, le=1)


class GroupVersionView(ApiModel):
    id: uuid.UUID
    group_id: uuid.UUID
    sequence: int = Field(gt=0)
    state: CompileState
    policy_epoch: int = Field(ge=0)
    input_checksum: str
    model_ids: dict[str, str]
    prompt_version: str
    chunker_version: str
    scoring_version: str
    health_score: float | None = Field(default=None, ge=0, le=1)
    degraded_engines: list[str] = Field(default_factory=list)
    created_at: datetime
    ready_at: datetime | None = None


class GroupSummary(ApiModel):
    id: uuid.UUID
    slug: str
    name: str
    description: str
    policy_epoch: int = Field(ge=0)
    live_version: GroupVersionView | None = None


class GroupDetail(GroupSummary):
    owner: UserSummary
    knowledge_dna: KnowledgeDna = Field(default_factory=KnowledgeDna)


class GroupList(ApiModel):
    items: list[GroupSummary]
    next_cursor: str | None = None


class MembershipRequest(ApiModel):
    message: str = Field(default="", max_length=500)


class MembershipView(ApiModel):
    id: uuid.UUID
    group_id: uuid.UUID
    user: UserSummary
    role: MembershipRole
    state: MembershipState
    created_at: datetime
    decided_at: datetime | None = None


class MembershipList(ApiModel):
    items: list[MembershipView]


class ContributionRequest(ApiModel):
    vault_id: uuid.UUID
    message: str = Field(default="", max_length=500)


class ContributionView(ApiModel):
    id: uuid.UUID
    group_id: uuid.UUID
    vault: VaultView
    state: GrantState
    policy_epoch: int = Field(ge=0)
    created_at: datetime
    decided_at: datetime | None = None


class ContributionList(ApiModel):
    items: list[ContributionView]


class CompileJobView(ApiModel):
    id: uuid.UUID
    group_id: uuid.UUID
    version_id: uuid.UUID
    state: CompileState
    attempt: int = Field(ge=0)
    available_at: datetime
    created_at: datetime


class GroupVersionList(ApiModel):
    items: list[GroupVersionView]
    next_cursor: str | None = None
