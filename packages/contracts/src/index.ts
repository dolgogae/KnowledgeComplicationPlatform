export type UUID = string;
export type ISODateTime = string;
export type Sha256 = string;

export type MembershipState = "PENDING" | "ACTIVE" | "REJECTED" | "REVOKED";
export type MembershipRole = "OWNER" | "MEMBER";
export type GrantState = "PENDING" | "ACTIVE" | "PAUSED" | "REVOKED";
export type CompileState =
  | "QUEUED"
  | "BUILDING"
  | "VALIDATING"
  | "READY"
  | "READY_DEGRADED"
  | "FAILED"
  | "SUPERSEDED";
export type SyncSessionState = "OPEN" | "COMMITTED" | "ABORTED" | "EXPIRED";
export type FileDeltaKind = "add" | "modify" | "delete" | "rename";
export type EvidenceStance = "SUPPORTS" | "CONTRADICTS";

export interface UserSummary {
  id: UUID;
  login: string;
  displayName: string;
}

export interface SessionView {
  user: UserSummary;
  expiresAt: ISODateTime;
}

export interface VaultView {
  id: UUID;
  alias: string;
  headRevisionId: UUID | null;
  createdAt: ISODateTime;
}

export interface FileManifestEntry {
  path: string;
  sha256: Sha256;
  size: number;
}

export interface VaultRevisionView {
  id: UUID;
  vaultId: UUID;
  parentRevisionId: UUID | null;
  manifestSha256: Sha256;
  fileCount: number;
  totalBytes: number;
  createdAt: ISODateTime;
}

export interface SyncSessionView {
  id: UUID;
  vaultId: UUID;
  state: SyncSessionState;
  manifestSha256: Sha256;
  requiredHashes: Sha256[];
  delta: Array<{
    path: string;
    previousPath: string | null;
    kind: FileDeltaKind;
    sha256: Sha256 | null;
  }>;
  expiresAt: ISODateTime;
}

export interface GroupVersionView {
  id: UUID;
  groupId: UUID;
  sequence: number;
  state: CompileState;
  policyEpoch: number;
  inputChecksum: Sha256;
  modelIds: Record<string, string>;
  promptVersion: string;
  chunkerVersion: string;
  scoringVersion: string;
  healthScore: number | null;
  degradedEngines: string[];
  createdAt: ISODateTime;
  readyAt: ISODateTime | null;
}

export interface GroupSummary {
  id: UUID;
  slug: string;
  name: string;
  description: string;
  policyEpoch: number;
  liveVersion: GroupVersionView | null;
}

export interface MembershipView {
  id: UUID;
  groupId: UUID;
  user: UserSummary;
  role: MembershipRole;
  state: MembershipState;
  createdAt: ISODateTime;
  decidedAt: ISODateTime | null;
}

export interface ContributionView {
  id: UUID;
  groupId: UUID;
  vault: VaultView;
  state: GrantState;
  policyEpoch: number;
  createdAt: ISODateTime;
  decidedAt: ISODateTime | null;
}

export interface KnowledgeDna {
  topics: Array<{ name: string; share: number }>;
  entityTypes: Record<string, number>;
  sourceDiversity: number;
  freshness: number;
  conflictRatio: number;
}

export interface EvidenceSnippet {
  evidenceId: UUID;
  snippet: string;
  vaultAlias: string;
  path: string;
  heading: string | null;
  lineStart: number;
  lineEnd: number;
  chunkId: UUID;
  revisionId: UUID;
  revisionAt: ISODateTime;
}

export interface ExplorerClaim {
  id: UUID;
  subject: string;
  predicate: string;
  object: string;
  confidence: number;
  conflictSetId: UUID | null;
  evidenceIds: UUID[];
}

export interface QueryRequest {
  question: string;
  versionId?: UUID | null;
}

export interface QueryResponse {
  versionId: UUID;
  policyEpoch: number;
  answer: Array<{ text: string; citationIds: UUID[] }>;
  citations: Array<EvidenceSnippet & { id: UUID }>;
  conflicts: Array<{
    conflictSetId: UUID;
    subject: string;
    predicate: string;
    claims: ExplorerClaim[];
  }>;
  confidence: number;
  scoreBreakdown: {
    bm25: number;
    semantic: number;
    graph: number;
    memory: number;
    confidence: number;
    interference: number;
    rrf: number;
  };
  freshness: number;
  degradedEngines: string[];
}

export type ApiErrorCode =
  | "BAD_REQUEST"
  | "UNAUTHORIZED"
  | "FORBIDDEN"
  | "NOT_FOUND"
  | "VALIDATION_ERROR"
  | "IDEMPOTENCY_CONFLICT"
  | "REBASE_REQUIRED"
  | "MISSING_UPLOADS"
  | "SESSION_CLOSED"
  | "PAYLOAD_TOO_LARGE"
  | "STATE_CONFLICT"
  | "POLICY_EPOCH_CHANGED"
  | "VERSION_GONE"
  | "RETRIEVAL_UNAVAILABLE"
  | "SERVICE_UNAVAILABLE";

export interface ErrorResponse {
  error: {
    code: ApiErrorCode;
    message: string;
    requestId: string;
    details?: Record<string, unknown>;
  };
}
