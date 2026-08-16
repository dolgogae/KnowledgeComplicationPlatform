import type {
  Contribution,
  GroupDetail,
  GroupSummary,
  PersonalBrain,
  VersionActivity,
} from "./types";

export const groupDirectory: GroupSummary[] = [
  {
    slug: "on-prem-devops",
    name: "On-Prem DevOps Brain",
    eyebrow: "인프라 · 운영 지식",
    description: "현장에서 검증된 온프레미스 배포, JVM 운영, 관측성 기록을 출처와 함께 엮습니다.",
    version: "v24.08.15-07",
    updatedAt: "12분 전",
    members: 18,
    claims: 1248,
    evidence: 3914,
    health: 87,
    status: "정상",
    topics: ["Kubernetes", "Java", "PostgreSQL", "관측성"],
    accent: "cyan",
  },
  {
    slug: "distributed-systems",
    name: "분산 시스템 독서회",
    eyebrow: "논문 · 장애 분석",
    description: "합의 알고리즘과 실제 장애 보고서를 연결해, 이론이 운영에서 어떻게 깨지는지 기록합니다.",
    version: "v24.08.14-12",
    updatedAt: "어제",
    members: 11,
    claims: 846,
    evidence: 2201,
    health: 92,
    status: "정상",
    topics: ["Raft", "Replication", "SRE"],
    accent: "citron",
  },
  {
    slug: "secure-ai-systems",
    name: "Secure AI Systems",
    eyebrow: "AI 보안 · 거버넌스",
    description: "프롬프트 경계, 공급망, 평가 방법론을 실험 기록과 표준 문서로 교차 검증합니다.",
    version: "v24.08.15-02",
    updatedAt: "36분 전",
    members: 9,
    claims: 517,
    evidence: 1089,
    health: 74,
    status: "검토 필요",
    topics: ["Prompt Security", "Evals", "Supply Chain"],
    accent: "orange",
  },
];

const citations = [
  {
    id: "C-01",
    evidenceId: "EV-7A31",
    snippet:
      "운영 클러스터의 표준 런타임은 Java 17 LTS로 고정한다. G1GC를 기본값으로 사용하고, 컨테이너 메모리 제한의 75%를 MaxRAMPercentage로 설정한다. Java 21 전환은 가상 스레드 부하 시험과 APM 호환성 검증이 끝난 뒤 별도 변경 기록으로 승인한다.",
    vaultAlias: "alice/platform-notes",
    path: "Runbooks/JVM/production-runtime.md",
    heading: "배포 런타임 기준",
    lines: "L42–L47",
    revisionAt: "2026-08-15 08:41 KST",
    revision: "rev_01J5A7YK2F",
    sha256: "b7b65a92…9c10",
  },
  {
    id: "C-02",
    evidenceId: "EV-91C4",
    snippet:
      "신규 서비스 템플릿은 Java 21을 기준으로 생성한다. 단, 기존 운영 서비스의 런타임을 일괄 변경하는 정책은 아니다. Virtual Threads 적용 여부는 I/O 프로파일과 모니터링 에이전트의 지원 범위를 확인해 서비스 단위로 결정한다.",
    vaultAlias: "bob/sre-fieldbook",
    path: "Standards/JVM/service-template.md",
    heading: "신규 서비스 기본값",
    lines: "L18–L23",
    revisionAt: "2026-08-15 09:12 KST",
    revision: "rev_01J5A9NW8Q",
    sha256: "8ed0134c…6ab2",
  },
  {
    id: "C-03",
    evidenceId: "EV-2F08",
    snippet:
      "2026년 2분기 JVM 호환성 매트릭스에서 APM agent 4.8은 Java 17을 완전 지원하며 Java 21은 일부 instrumentation을 실험적으로 지원한다. 운영 변경 전 결제 API의 async-profiler 기준선과 trace 누락률을 비교해야 한다.",
    vaultAlias: "minji/ops-council",
    path: "Decisions/ADR-029-jvm-support.md",
    heading: "호환성 판정",
    lines: "L66–L70",
    revisionAt: "2026-08-12 17:04 KST",
    revision: "rev_01J52VCQPA",
    sha256: "fd48c2e1…3a0d",
  },
];

export const primaryGroup: GroupDetail = {
  ...groupDirectory[0],
  policyEpoch: 18,
  healthMetrics: [
    { label: "출처 완결성", value: 98, hint: "1,248개 claim 중 1,223개에 원문 좌표가 있습니다." },
    { label: "추출 커버리지", value: 91, hint: "동기화 문서의 91%가 canonical model에 반영되었습니다." },
    { label: "독립 출처 다양성", value: 76, hint: "복제 문서를 제외한 14개 source cluster입니다." },
    { label: "신선도", value: 84, hint: "활성 근거의 중앙 연령은 19일입니다." },
    { label: "일관성", value: 79, hint: "검토 중인 conflict set이 7개 있습니다." },
  ],
  dna: {
    topics: [
      { label: "Kubernetes", value: 26 },
      { label: "JVM", value: 22 },
      { label: "PostgreSQL", value: 17 },
      { label: "관측성", value: 14 },
      { label: "보안", value: 9 },
      { label: "기타", value: 12 },
    ],
    entityTypes: [
      { label: "기술", value: 41 },
      { label: "운영 절차", value: 28 },
      { label: "시스템", value: 19 },
      { label: "결정", value: 12 },
    ],
    sourceDiversity: 76,
    freshness: 84,
    conflictRatio: 4.8,
  },
  map: {
    nodes: [
      { id: "topic-jvm", type: "topic", label: "JVM 운영", detail: "186 claims", x: 82, y: 215 },
      { id: "entity-java", type: "entity", label: "Java", detail: "기술 · 74 evidence", x: 268, y: 126 },
      { id: "entity-apm", type: "entity", label: "APM Agent", detail: "시스템 · 23 evidence", x: 268, y: 304 },
      { id: "claim-17", type: "claim", label: "운영 표준은 Java 17", detail: "confidence 0.84", x: 505, y: 90, confidence: 84, conflict: true },
      { id: "claim-21", type: "claim", label: "신규 템플릿은 Java 21", detail: "confidence 0.68", x: 505, y: 217, confidence: 68, conflict: true },
      { id: "claim-apm", type: "claim", label: "APM 4.8은 17 완전 지원", detail: "confidence 0.91", x: 505, y: 338, confidence: 91 },
      { id: "evidence-a", type: "evidence", label: "Alice runbook", detail: "L42–L47", x: 758, y: 62 },
      { id: "evidence-b", type: "evidence", label: "Bob standard", detail: "L18–L23", x: 758, y: 202 },
      { id: "evidence-m", type: "evidence", label: "ADR-029", detail: "L66–L70", x: 758, y: 340 },
    ],
    links: [
      { from: "topic-jvm", to: "entity-java", kind: "contains" },
      { from: "topic-jvm", to: "entity-apm", kind: "contains" },
      { from: "entity-java", to: "claim-17", kind: "contains" },
      { from: "entity-java", to: "claim-21", kind: "contains" },
      { from: "entity-apm", to: "claim-apm", kind: "contains" },
      { from: "claim-17", to: "evidence-a", kind: "supports" },
      { from: "claim-21", to: "evidence-b", kind: "supports" },
      { from: "claim-apm", to: "evidence-m", kind: "supports" },
      { from: "claim-17", to: "claim-21", kind: "contradicts" },
    ],
  },
  citations,
  sampleQuery: {
    versionId: "gbv_01J5AB6Y9R",
    policyEpoch: 18,
    question: "운영 환경의 Java 버전 기준은 무엇인가요?",
    answer: [
      {
        id: "A-01",
        text: "현재 운영 클러스터의 승인된 표준 런타임은 Java 17 LTS입니다. APM agent 4.8의 완전 지원 범위와 운영 runbook이 이 기준을 함께 뒷받침합니다.",
        citationIds: ["C-01", "C-03"],
      },
      {
        id: "A-02",
        text: "다만 신규 서비스 템플릿은 Java 21을 기본값으로 제안하고 있어 적용 범위가 충돌합니다. 기존 서비스의 일괄 전환 근거로 해석하면 안 되며, 서비스별 부하 시험과 계측 호환성 검증이 필요합니다.",
        citationIds: ["C-02", "C-03"],
        tone: "conflict",
      },
    ],
    citations,
    conflicts: [
      {
        id: "CS-004",
        subject: "Java runtime",
        predicate: "recommended version",
        claims: [
          { id: "claim-17", statement: "운영 표준은 Java 17 LTS다.", confidence: 0.84, evidenceIds: ["EV-7A31"] },
          { id: "claim-21", statement: "신규 기본값은 Java 21이다.", confidence: 0.68, evidenceIds: ["EV-91C4"] },
        ],
      },
    ],
    confidence: 0.84,
    freshness: "12분 전 live version 기준",
    scoreBreakdown: [
      { label: "semantic", value: 0.92 },
      { label: "lexical", value: 0.78 },
      { label: "graph", value: 0.81 },
      { label: "memory", value: 0.64 },
      { label: "confidence", value: 0.84 },
    ],
    degradedEngines: [],
  },
};

export const personalBrain: PersonalBrain = {
  vaultAlias: "minji/platform-garden",
  revision: "rev_01J5AAT7ND",
  lastSync: "오늘 09:42",
  totalFiles: 428,
  changedFiles: [
    { path: "Runbooks/Kubernetes/node-pressure.md", state: "수정", size: "8.4 KB" },
    { path: "Decisions/ADR-031-backup-window.md", state: "추가", size: "4.1 KB" },
    { path: "Archive/APM → Observability/APM", state: "이동", size: "12 notes" },
  ],
  grants: [
    { group: "On-Prem DevOps Brain", slug: "on-prem-devops", status: "ACTIVE", since: "2026. 04. 11." },
    { group: "Secure AI Systems", slug: "secure-ai-systems", status: "PENDING", since: "오늘" },
  ],
};

export const approvalQueue: Contribution[] = [
  {
    id: "REQ-104",
    kind: "contribution",
    contributor: "Bob Kim",
    handle: "@bob",
    vaultAlias: "bob/sre-fieldbook",
    summary: "JVM 런타임, 장애 회고, SLO 운영 노트",
    files: 118,
    size: "6.8 MB",
    requestedAt: "18분 전",
    status: "기여 대기",
    risk: "Java 21 기준이 기존 claim과 충돌할 수 있습니다.",
  },
  {
    id: "REQ-103",
    kind: "membership",
    contributor: "Joon Park",
    handle: "@joonp",
    vaultAlias: "joon/postgres-lab",
    summary: "PostgreSQL vacuum 실험과 성능 측정",
    files: 74,
    size: "3.2 MB",
    requestedAt: "2시간 전",
    status: "가입 대기",
    risk: "공개 가능한 메타데이터만 사전 검사되었습니다.",
  },
];

export const versionActivity: VersionActivity[] = [
  { version: "v24.08.15-07", status: "READY", at: "09:44", trigger: "alice revision +1", claims: 1248, checksum: "9fc1…01da" },
  { version: "v24.08.15-06", status: "READY_DEGRADED", at: "08:31", trigger: "MCPVault timeout", claims: 1241, checksum: "5e8b…77b0" },
  { version: "v24.08.14-12", status: "READY", at: "어제 22:18", trigger: "bob initial grant", claims: 1224, checksum: "1b49…83ee" },
];
