import type {
  ContributionView as ApiContribution,
  EvidenceSnippet,
  GroupSummary as ApiGroupSummary,
  GroupVersionView,
  MembershipView,
  QueryResponse,
} from "@group-brain/contracts";

import type { ExplorerResponse, GroupDetailResponse, VaultHeadResponse } from "./api-client";
import type {
  Citation,
  Contribution,
  GroupDetail,
  GroupSummary,
  KnowledgeLink,
  KnowledgeNode,
  PersonalBrain,
  QueryConflict,
  QueryResult,
  VersionActivity,
} from "./types";

const accents: GroupSummary["accent"][] = ["cyan", "citron", "orange"];

function percent(value: number | null | undefined): number {
  if (value === null || value === undefined) return 0;
  return Math.round(Math.max(0, Math.min(1, value)) * 100);
}

function shortDate(value: string | null | undefined): string {
  if (!value) return "아직 없음";
  return new Intl.DateTimeFormat("ko-KR", { dateStyle: "medium", timeStyle: "short" }).format(new Date(value));
}

function accentFor(slug: string): GroupSummary["accent"] {
  const hash = [...slug].reduce((sum, character) => sum + character.codePointAt(0)!, 0);
  return accents[hash % accents.length];
}

function statusFor(group: ApiGroupSummary): GroupSummary["status"] {
  if (!group.liveVersion) return "업데이트 중";
  if (group.liveVersion.state === "READY") return "정상";
  if (["QUEUED", "BUILDING", "VALIDATING"].includes(group.liveVersion.state)) return "업데이트 중";
  return "검토 필요";
}

export function presentGroupSummary(group: ApiGroupSummary): GroupSummary {
  return {
    slug: group.slug,
    name: group.name,
    eyebrow: "PUBLIC KNOWLEDGE GROUP",
    description: group.description,
    version: group.liveVersion ? `v${String(group.liveVersion.sequence).padStart(3, "0")}` : "컴파일 대기",
    updatedAt: shortDate(group.liveVersion?.readyAt ?? group.liveVersion?.createdAt),
    members: null,
    claims: null,
    evidence: null,
    health: percent(group.liveVersion?.healthScore),
    status: statusFor(group),
    topics: [],
    accent: accentFor(group.slug),
  };
}

function presentMap(explorer: ExplorerResponse): { nodes: KnowledgeNode[]; links: KnowledgeLink[] } {
  const nodes: KnowledgeNode[] = [];
  const links: KnowledgeLink[] = [];
  const topicId = "topic-live";
  const topic = explorer.knowledgeDna.topics[0]?.name ?? "Group knowledge";
  nodes.push({ id: topicId, type: "topic", label: topic, detail: `${explorer.claims.length} claims`, x: 80, y: 215 });

  const entities = explorer.entities.slice(0, 4);
  entities.forEach((entity, index) => {
    nodes.push({ id: entity.id, type: "entity", label: entity.name, detail: entity.type, x: 270, y: 75 + index * 95 });
    links.push({ from: topicId, to: entity.id, kind: "contains" });
  });

  const claims = explorer.claims.slice(0, 6);
  const evidenceIds = [...new Set(claims.flatMap((claim) => claim.evidenceIds))].slice(0, 6);
  claims.forEach((claim, index) => {
    nodes.push({
      id: claim.id,
      type: "claim",
      label: `${claim.subject} ${claim.predicate} ${claim.object}`,
      detail: `confidence ${claim.confidence.toFixed(2)}`,
      x: 510,
      y: 55 + index * 65,
      confidence: percent(claim.confidence),
      conflict: Boolean(claim.conflictSetId),
    });
    const owner = entities.find((entity) => entity.name === claim.subject) ?? entities[index % Math.max(entities.length, 1)];
    if (owner) links.push({ from: owner.id, to: claim.id, kind: "contains" });
    claim.evidenceIds.forEach((evidenceId) => {
      if (evidenceIds.includes(evidenceId)) links.push({ from: claim.id, to: evidenceId, kind: "supports" });
    });
  });
  evidenceIds.forEach((evidenceId, index) => {
    nodes.push({ id: evidenceId, type: "evidence", label: `Evidence ${index + 1}`, detail: evidenceId.slice(0, 8), x: 780, y: 55 + index * 65 });
  });
  const conflicts = new Map<string, string[]>();
  claims.forEach((claim) => {
    if (claim.conflictSetId) conflicts.set(claim.conflictSetId, [...(conflicts.get(claim.conflictSetId) ?? []), claim.id]);
  });
  conflicts.forEach((claimIds) => {
    for (let index = 1; index < claimIds.length; index += 1) {
      links.push({ from: claimIds[0], to: claimIds[index], kind: "contradicts" });
    }
  });
  return { nodes, links };
}

function presentConflictPreview(explorer: ExplorerResponse): QueryConflict | undefined {
  const bySet = new Map<string, ExplorerResponse["claims"]>();
  explorer.claims.forEach((claim) => {
    if (!claim.conflictSetId) return;
    bySet.set(claim.conflictSetId, [...(bySet.get(claim.conflictSetId) ?? []), claim]);
  });
  const first = [...bySet.entries()].find(([, claims]) => claims.length > 1);
  if (!first) return undefined;
  const [id, claims] = first;
  return {
    id,
    subject: claims[0].subject,
    predicate: claims[0].predicate,
    claims: claims.map((claim) => ({
      id: claim.id,
      statement: `${claim.subject} ${claim.predicate} ${claim.object}`,
      confidence: claim.confidence,
      evidenceIds: claim.evidenceIds,
    })),
  };
}

export function presentGroupDetail(group: GroupDetailResponse, explorer: ExplorerResponse): GroupDetail {
  const summary = presentGroupSummary(group);
  const evidenceCount = new Set(explorer.claims.flatMap((claim) => claim.evidenceIds)).size;
  const dnaTopics = explorer.knowledgeDna.topics.map((topic) => ({ label: topic.name, value: percent(topic.share) }));
  const entityTypes = Object.entries(explorer.knowledgeDna.entityTypes).map(([label, value]) => ({ label, value: percent(value) }));
  const versionId = explorer.versionId;
  return {
    ...summary,
    claims: explorer.claims.length,
    evidence: evidenceCount,
    health: percent(explorer.health.score),
    topics: dnaTopics.slice(0, 4).map((topic) => topic.label),
    policyEpoch: explorer.policyEpoch,
    healthMetrics: [
      { label: "출처 완결성", value: percent(explorer.health.provenanceCompleteness), hint: "claim이 정확한 원문 좌표를 유지하는 비율입니다." },
      { label: "추출 커버리지", value: percent(explorer.health.extractionCoverage), hint: "동기화 문서가 canonical model에 반영된 비율입니다." },
      { label: "독립 출처 다양성", value: percent(explorer.health.sourceDiversity), hint: "복제 source cluster를 하나로 계산합니다." },
      { label: "신선도", value: percent(explorer.health.freshness), hint: "현재 live version에 포함된 근거의 신선도입니다." },
      { label: "일관성", value: percent(explorer.health.consistency), hint: "상충 claim을 보존해 계산한 일관성입니다." },
    ],
    dna: {
      topics: dnaTopics,
      entityTypes,
      sourceDiversity: percent(explorer.knowledgeDna.sourceDiversity),
      freshness: percent(explorer.knowledgeDna.freshness),
      conflictRatio: Math.round(explorer.knowledgeDna.conflictRatio * 1000) / 10,
    },
    map: presentMap(explorer),
    citations: [],
    sampleQuery: {
      versionId,
      policyEpoch: explorer.policyEpoch,
      question: "이 Group Brain에서 확인할 운영 기준은 무엇인가요?",
      answer: [],
      citations: [],
      conflicts: [],
      confidence: 0,
      freshness: `${percent(explorer.health.freshness)}%`,
      scoreBreakdown: [],
      degradedEngines: group.liveVersion?.degradedEngines ?? [],
    },
    conflictPreview: presentConflictPreview(explorer),
  };
}

export function presentEvidence(evidence: EvidenceSnippet, citationId = evidence.evidenceId): Citation {
  return {
    id: citationId,
    evidenceId: evidence.evidenceId,
    snippet: evidence.snippet.slice(0, 500),
    vaultAlias: evidence.vaultAlias,
    path: evidence.path,
    heading: evidence.heading ?? "제목 없음",
    lines: `L${evidence.lineStart}–L${evidence.lineEnd}`,
    revisionAt: shortDate(evidence.revisionAt),
    revision: evidence.revisionId,
    chunkId: evidence.chunkId,
  };
}

export function presentQuery(question: string, response: QueryResponse): QueryResult {
  return {
    versionId: response.versionId,
    policyEpoch: response.policyEpoch,
    question,
    answer: response.answer.map((paragraph, index) => ({
      id: `A-${String(index + 1).padStart(2, "0")}`,
      text: paragraph.text,
      citationIds: paragraph.citationIds,
      tone: response.conflicts.length && index === response.answer.length - 1 ? "conflict" : "default",
    })),
    citations: response.citations.map((citation) => presentEvidence(citation, citation.id)),
    conflicts: response.conflicts.map((conflict) => ({
      id: conflict.conflictSetId,
      subject: conflict.subject,
      predicate: conflict.predicate,
      claims: conflict.claims.map((claim) => ({
        id: claim.id,
        statement: `${claim.subject} ${claim.predicate} ${claim.object}`,
        confidence: claim.confidence,
        evidenceIds: claim.evidenceIds,
      })),
    })),
    confidence: response.confidence,
    freshness: `${percent(response.freshness)}%`,
    scoreBreakdown: Object.entries(response.scoreBreakdown).map(([label, value]) => ({ label, value })),
    degradedEngines: response.degradedEngines,
  };
}

export function presentVaultHead(vaultAlias: string, vaultId: string, head: VaultHeadResponse): PersonalBrain {
  return {
    vaultId,
    vaultAlias,
    revision: head.revision?.id ?? "아직 revision 없음",
    lastSync: shortDate(head.revision?.createdAt),
    totalFiles: head.revision?.fileCount ?? 0,
    changedFiles: [],
    grants: [],
  };
}

export function presentMembership(item: MembershipView): Contribution {
  return {
    id: item.id,
    kind: "membership",
    contributor: item.user.displayName,
    handle: `@${item.user.login}`,
    vaultAlias: "가입 신청",
    summary: "Group Brain 멤버십 가입 요청",
    files: 0,
    size: "—",
    requestedAt: shortDate(item.createdAt),
    status: item.state === "PENDING" ? "가입 대기" : item.state === "ACTIVE" ? "승인됨" : "일시정지",
    risk: "가입 승인 후 별도의 Vault 기여 승인이 필요합니다.",
  };
}

export function presentContribution(item: ApiContribution): Contribution {
  return {
    id: item.id,
    kind: "contribution",
    contributor: item.vault.alias.split("/")[0] || "Contributor",
    handle: "",
    vaultAlias: item.vault.alias,
    summary: "Vault의 최초 공개 기여 요청",
    files: 0,
    size: "—",
    requestedAt: shortDate(item.createdAt),
    status: item.state === "PENDING" ? "기여 대기" : item.state === "ACTIVE" ? "승인됨" : "일시정지",
    risk: "서버는 승인 시점의 immutable Vault revision만 컴파일합니다.",
  };
}

export function presentVersion(item: GroupVersionView): VersionActivity {
  return {
    version: `v${String(item.sequence).padStart(3, "0")}`,
    status: item.state === "READY" || item.state === "READY_DEGRADED" || item.state === "BUILDING" || item.state === "FAILED" ? item.state : "BUILDING",
    at: shortDate(item.readyAt ?? item.createdAt),
    trigger: `policy epoch ${item.policyEpoch} · ${item.degradedEngines.length ? `${item.degradedEngines.length} degraded` : "all engines healthy"}`,
    claims: 0,
    checksum: item.inputChecksum,
  };
}
