from enum import Enum


class MembershipState(str, Enum):
    PENDING = "PENDING"
    ACTIVE = "ACTIVE"
    REJECTED = "REJECTED"
    REVOKED = "REVOKED"


class MembershipRole(str, Enum):
    OWNER = "OWNER"
    MEMBER = "MEMBER"


class GrantState(str, Enum):
    PENDING = "PENDING"
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    REVOKED = "REVOKED"


class CompileState(str, Enum):
    QUEUED = "QUEUED"
    BUILDING = "BUILDING"
    VALIDATING = "VALIDATING"
    READY = "READY"
    READY_DEGRADED = "READY_DEGRADED"
    FAILED = "FAILED"
    SUPERSEDED = "SUPERSEDED"


class SyncSessionState(str, Enum):
    OPEN = "OPEN"
    COMMITTED = "COMMITTED"
    ABORTED = "ABORTED"
    EXPIRED = "EXPIRED"


class EngineArtifactState(str, Enum):
    BUILDING = "BUILDING"
    READY = "READY"
    FAILED = "FAILED"
    DESTROYED = "DESTROYED"


class EvidenceStance(str, Enum):
    SUPPORTS = "SUPPORTS"
    CONTRADICTS = "CONTRADICTS"


class QueryState(str, Enum):
    RUNNING = "RUNNING"
    COMPLETE = "COMPLETE"
    REJECTED = "REJECTED"
    FAILED = "FAILED"
