from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.db.enums import CompileState, GrantState, MembershipRole, MembershipState


@dataclass(slots=True)
class UserRecord:
    id: uuid.UUID
    login: str
    display_name: str
    created_at: datetime
    github_id: int | None = None
    avatar_url: str | None = None
    is_demo: bool = False


@dataclass(slots=True)
class SessionRecord:
    id: uuid.UUID
    user_id: uuid.UUID
    token_hash: bytes
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None = None


@dataclass(slots=True)
class PersonalTokenRecord:
    id: uuid.UUID
    user_id: uuid.UUID
    name: str
    token_prefix: str
    token_hash: bytes
    created_at: datetime
    expires_at: datetime | None = None
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None


@dataclass(slots=True)
class OAuthStateRecord:
    state_hash: bytes
    return_to: str
    expires_at: datetime


@dataclass(slots=True)
class VaultRecord:
    id: uuid.UUID
    owner_id: uuid.UUID
    alias: str
    created_at: datetime
    head_revision_id: uuid.UUID | None = None


@dataclass(slots=True)
class GroupRecord:
    id: uuid.UUID
    slug: str
    name: str
    description: str
    owner_id: uuid.UUID
    created_at: datetime
    policy_epoch: int = 0
    live_version_id: uuid.UUID | None = None
    is_public: bool = True


@dataclass(slots=True)
class MembershipRecord:
    id: uuid.UUID
    group_id: uuid.UUID
    user_id: uuid.UUID
    role: MembershipRole
    state: MembershipState
    request_message: str
    created_at: datetime
    decided_by_id: uuid.UUID | None = None
    decided_at: datetime | None = None


@dataclass(slots=True)
class GrantRecord:
    id: uuid.UUID
    group_id: uuid.UUID
    vault_id: uuid.UUID
    membership_id: uuid.UUID
    state: GrantState
    request_message: str
    policy_epoch: int
    created_at: datetime
    approved_revision_id: uuid.UUID | None = None
    decided_by_id: uuid.UUID | None = None
    decided_at: datetime | None = None


@dataclass(slots=True)
class VersionRecord:
    id: uuid.UUID
    group_id: uuid.UUID
    sequence: int
    state: CompileState
    policy_epoch: int
    input_checksum: str
    created_at: datetime
    model_ids: dict[str, str] = field(default_factory=dict)
    prompt_version: str = "claims-v1"
    chunker_version: str = "markdown-v1"
    scoring_version: str = "rrf-rerank-v1"
    health_score: float | None = None
    knowledge_dna: dict[str, Any] | None = None
    degraded_engines: list[str] = field(default_factory=list)
    ready_at: datetime | None = None


@dataclass(slots=True)
class CompileJobRecord:
    id: uuid.UUID
    group_id: uuid.UUID
    version_id: uuid.UUID
    state: CompileState
    attempt: int
    available_at: datetime
    created_at: datetime
    deduplication_key: str


@dataclass(slots=True)
class AuditRecord:
    id: uuid.UUID
    actor_user_id: uuid.UUID | None
    group_id: uuid.UUID | None
    action: str
    resource_type: str
    resource_id: uuid.UUID | None
    policy_epoch: int | None
    details: dict[str, Any]
    occurred_at: datetime
