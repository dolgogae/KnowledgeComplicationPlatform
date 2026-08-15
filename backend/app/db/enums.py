from enum import StrEnum


class MembershipState(StrEnum):
    PENDING = "PENDING"
    ACTIVE = "ACTIVE"
    REJECTED = "REJECTED"
    REVOKED = "REVOKED"


class MembershipRole(StrEnum):
    OWNER = "OWNER"
    MEMBER = "MEMBER"


class GrantState(StrEnum):
    PENDING = "PENDING"
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    REVOKED = "REVOKED"


class CompileState(StrEnum):
    QUEUED = "QUEUED"
    BUILDING = "BUILDING"
    VALIDATING = "VALIDATING"
    READY = "READY"
    READY_DEGRADED = "READY_DEGRADED"
    FAILED = "FAILED"
    SUPERSEDED = "SUPERSEDED"


class SyncSessionState(StrEnum):
    OPEN = "OPEN"
    COMMITTED = "COMMITTED"
    ABORTED = "ABORTED"
    EXPIRED = "EXPIRED"


class EngineArtifactState(StrEnum):
    BUILDING = "BUILDING"
    READY = "READY"
    FAILED = "FAILED"
    DESTROYED = "DESTROYED"


class EvidenceStance(StrEnum):
    SUPPORTS = "SUPPORTS"
    CONTRADICTS = "CONTRADICTS"


class QueryState(StrEnum):
    RUNNING = "RUNNING"
    COMPLETE = "COMPLETE"
    REJECTED = "REJECTED"
    FAILED = "FAILED"
