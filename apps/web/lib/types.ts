export type GroupStatus = "정상" | "업데이트 중" | "검토 필요";

export type HealthMetric = {
  label: string;
  value: number;
  hint: string;
};

export type GroupSummary = {
  slug: string;
  name: string;
  eyebrow: string;
  description: string;
  version: string;
  updatedAt: string;
  members: number | null;
  claims: number | null;
  evidence: number | null;
  health: number;
  status: GroupStatus;
  topics: string[];
  accent: "cyan" | "orange" | "citron";
};

export type KnowledgeNode = {
  id: string;
  type: "topic" | "entity" | "claim" | "evidence";
  label: string;
  detail: string;
  x: number;
  y: number;
  confidence?: number;
  conflict?: boolean;
};

export type KnowledgeLink = {
  from: string;
  to: string;
  kind: "contains" | "supports" | "contradicts";
};

export type Citation = {
  id: string;
  evidenceId: string;
  snippet: string;
  vaultAlias: string;
  path: string;
  heading: string;
  lines: string;
  revisionAt: string;
  revision: string;
  chunkId?: string;
  sha256?: string;
};

export type AnswerParagraph = {
  id: string;
  text: string;
  citationIds: string[];
  tone?: "default" | "conflict";
};

export type QueryResult = {
  versionId: string;
  policyEpoch: number;
  question: string;
  answer: AnswerParagraph[];
  citations: Citation[];
  conflicts: QueryConflict[];
  confidence: number;
  freshness: string;
  scoreBreakdown: Array<{ label: string; value: number }>;
  degradedEngines: string[];
};

export type QueryConflict = {
  id: string;
  subject: string;
  predicate: string;
  claims: Array<{
    id: string;
    statement: string;
    confidence: number;
    evidenceIds: string[];
  }>;
};

export type Contribution = {
  id: string;
  kind: "membership" | "contribution";
  contributor: string;
  handle: string;
  vaultAlias: string;
  summary: string;
  files: number;
  size: string;
  requestedAt: string;
  status: "가입 대기" | "기여 대기" | "승인됨" | "일시정지";
  risk: string;
};

export type VersionActivity = {
  version: string;
  status: "READY" | "READY_DEGRADED" | "BUILDING" | "FAILED";
  at: string;
  trigger: string;
  claims: number;
  checksum: string;
};

export type VaultFile = {
  path: string;
  state: "수정" | "추가" | "이동" | "동기화됨";
  size: string;
};

export type PersonalBrain = {
  vaultId?: string;
  vaultAlias: string;
  revision: string;
  lastSync: string;
  totalFiles: number;
  changedFiles: VaultFile[];
  grants: Array<{
    group: string;
    slug: string;
    status: "ACTIVE" | "PENDING" | "PAUSED";
    since: string;
  }>;
};

export type KnowledgeDna = {
  topics: Array<{ label: string; value: number }>;
  entityTypes: Array<{ label: string; value: number }>;
  sourceDiversity: number;
  freshness: number;
  conflictRatio: number;
};

export type GroupDetail = GroupSummary & {
  policyEpoch: number;
  healthMetrics: HealthMetric[];
  dna: KnowledgeDna;
  map: { nodes: KnowledgeNode[]; links: KnowledgeLink[] };
  citations: Citation[];
  sampleQuery: QueryResult;
  conflictPreview?: QueryConflict;
};
