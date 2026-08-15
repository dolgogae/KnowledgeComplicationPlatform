# Group Brain MVP 제품 요구사항

## 1. 문제와 제품 약속

개발자 커뮤니티의 실전 지식은 개인 Obsidian Vault에 흩어져 있고, 공개 문서로 옮길 때 출처·시점·상충 의견이 사라지기 쉽습니다. Group Brain은 개인 Vault를 비공개 원본으로 유지하면서 승인된 지식만 공개 지식 모델로 컴파일합니다. 사용자는 “정답처럼 보이는 요약”이 아니라 어느 revision의 어느 문장에 근거했는지, 다른 기여자가 무엇에 동의하지 않는지까지 확인할 수 있어야 합니다.

### 제품 원칙

- **소유권 유지:** 원본 Vault와 수정 권한은 항상 사용자에게 있습니다.
- **명시적 공개:** Group 가입 승인과 Vault 기여 승인은 분리합니다.
- **추적 가능한 지식:** factual claim은 유효한 Evidence와 정확한 provenance가 없으면 공개하지 않습니다.
- **상충 보존:** 모순은 삭제하지 않고 `ConflictSet`으로 탐색·답변에 노출합니다.
- **버전 재현성:** 공개 질의는 하나의 immutable Group Brain version에 고정합니다.
- **즉시 철회:** 삭제 재컴파일을 기다리지 않고 policy deny overlay로 먼저 차단합니다.

## 2. 사용자와 권한

| 역할 | 목표 | 허용되는 핵심 행동 |
| --- | --- | --- |
| 공개 방문자 | 공개 지식을 검증하며 탐색 | Group 목록/상세, Explorer, Evidence snippet, cited Q&A |
| 기여 신청자 | Group에 참여하고 Vault 공개를 신청 | membership 신청, 본인 Vault grant 신청, 상태 확인 |
| 승인된 기여자 | 승인된 Vault의 최신 지식을 공유 | 증분 sync, grant pause/revoke, version 반영 상태 확인 |
| Group Owner | 공개 범위와 운영 상태 관리 | membership/grant 승인·거절·철회, compile 재시도, version history |
| 운영자 | 인프라와 장애 복구 | health/metrics/log 점검, backup/restore; 지식 승인 권한은 없음 |

MVP는 Group Owner와 일반 사용자 외의 다단계 조직 RBAC를 제공하지 않습니다. 공개 방문자는 raw Personal Brain, 전체 원문 note, 비승인 자료에 접근할 수 없습니다.

## 3. 핵심 사용자 여정

### 3.1 로그인과 Personal Brain

1. 사용자는 GitHub OAuth로 로그인합니다. 개발·데모 환경에서는 고정 데모 계정으로 로그인할 수 있습니다.
2. 사용자는 이름이 한 번만 표시되는 Personal API Token을 발급하고 Obsidian 플러그인에 입력합니다.
3. Token은 저장 시 단방향 hash 처리되며 revoke할 수 있습니다.
4. 플러그인은 대상 `VaultSource`를 만들거나 기존 source의 서버 HEAD를 조회합니다.

### 3.2 최초 및 증분 동기화

1. 플러그인은 허용된 Markdown 파일의 정렬된 `path/hash/size` manifest와 SHA-256 digest를 계산합니다.
2. 서버 HEAD와 비교해 add/change/delete를 계산합니다. 서버가 반환한 유일한 동일 content hash가 다른 path로 이동했을 때만 rename으로 분류합니다.
3. sync session을 만들고 필요한 content-addressed blob만 업로드합니다.
4. 모든 blob과 manifest가 검증된 후 commit합니다. commit 성공 전에는 Vault HEAD나 Group Brain이 바뀌지 않습니다.
5. 동일 manifest는 기존 revision과 `created=false`를 반환하며 revision, blob, compile job을 추가하지 않습니다.
6. active contribution grant가 있으면 마지막 commit 후 30초 debounce해 Group당 compile job 하나를 enqueue합니다.

클라이언트는 `.obsidian`, hidden path, 실행 파일, binary attachment를 제외합니다. 서버도 같은 규칙을 재검증합니다. Markdown 파일은 2 MiB, 한 Vault revision의 총량은 100 MiB로 제한합니다. stale base revision은 `409 REBASE_REQUIRED`, 같은 idempotency key의 다른 payload는 `409 IDEMPOTENCY_CONFLICT`입니다. 실패한 session은 재시도할 수 있지만 자동 병합이나 로컬 write-back은 하지 않습니다.

### 3.3 Group 가입과 기여 승인

1. 사용자가 공개 Group에 membership을 신청하면 `PENDING`이 됩니다.
2. Owner 승인 후에만 `ACTIVE` membership이 됩니다.
3. 사용자는 본인이 소유한 Vault source의 contribution grant를 별도로 신청합니다.
4. Owner가 최초 grant를 승인하면 `ACTIVE`가 되고 당시 및 이후 revision이 컴파일 대상이 됩니다.
5. 이후 동일 source의 정상 증분 revision은 재승인 없이 자동 반영됩니다.
6. `PENDING`, `PAUSED`, `REVOKED` grant는 compiler와 모든 공개 retrieval 표면에서 제외됩니다.

Membership 상태는 `PENDING | ACTIVE | REJECTED | REVOKED`, Grant 상태는 `PENDING | ACTIVE | PAUSED | REVOKED`입니다. 공개 visibility가 실제로 바뀔 때만 Group의 `policy_epoch`가 증가합니다.

### 3.4 공개 탐색과 Q&A

공개 사용자는 Topic → Entity → Claim → Evidence 구조의 Explorer에서 Knowledge DNA, Group Brain Health, freshness, confidence와 conflict를 확인합니다. Evidence를 열면 최대 500자의 snippet, Vault alias, path, heading, revision 시각, line/chunk 범위를 봅니다. 전체 private note 다운로드는 지원하지 않습니다.

Q&A는 요청 시작 시 `versionId`와 `policyEpoch`를 고정하고 다음 필드를 반환합니다.

```text
versionId
policyEpoch
answer[{text, citationIds}]
citations[{evidenceId, snippet, vaultAlias, path, heading, revisionAt}]
conflicts[]
confidence
scoreBreakdown
freshness
degradedEngines[]
```

모든 factual paragraph에는 해당 version과 현재 policy에서 허용되는 citation이 있어야 합니다. 근거 quote가 원문에 없거나 citation이 가리키는 Evidence가 후보 문단을 지지하지 않으면 validation에서 폐기합니다. 충돌이 있으면 양쪽 claim과 Evidence가 후보에 강제로 포함됩니다.

### 3.5 철회와 version 전환

Owner 또는 소유자가 권한 범위 안에서 active grant를 pause/revoke하면 visibility 변경 transaction에서 `policy_epoch`를 증가시킵니다. 이후 모든 snippet, candidate, cache, LLM payload에 deny overlay를 즉시 적용합니다. 진행 중 query는 마지막 epoch 검증이 실패하면 결과를 폐기하고 재시도 가능한 policy-change 오류를 반환합니다.

동시에 영향을 받은 미완료 compile은 cancel/supersede되고 새 compile이 enqueue됩니다. 새 version이 준비될 때까지 기존 live version의 허용된 source만 읽을 수 있습니다. 이전 version URL에서 현재 policy상 금지된 내용을 요청하면 `410 Gone`을 반환합니다.

## 4. 기능 요구사항

### 인증과 API Token

- `GET /v1/auth/github/start`, `GET /v1/auth/github/callback`, `POST /v1/auth/demo`
- `POST /v1/personal-tokens`; token secret은 응답 한 번만 노출
- session cookie는 HttpOnly, SameSite, production Secure 속성 사용
- production에서는 demo login을 시작 단계부터 거부

### Vault sync

- `POST /v1/vaults`
- `GET /v1/vaults/{id}/head`
- `POST /v1/vaults/{id}/sync-sessions`
- `PUT /v1/sync-sessions/{id}/files/{sha256}`
- `POST /v1/sync-sessions/{id}/commit`
- content-addressed local object volume의 blob은 SHA-256과 size를 서버에서 검증
- immutable `VaultRevision`과 `VaultFileRevision`; HEAD만 transaction으로 전환

### Group governance

- Group 생성, 공개 목록/상세, version history
- membership 신청/승인/거절/철회
- contribution 신청/승인/pause/revoke
- compile 재시도, 상태·degraded engine 공개
- 모든 승인·철회·재시도에 actor, target, before/after, request ID를 담은 `AuditEvent`

### Knowledge compiler

- parse/chunk → embedding → extraction → dedup → conflict grouping → graph/DNA → MCP artifacts → provenance validation → atomic activation 순서
- `Document`, `Chunk`, `Entity`, `Claim`, `Evidence`, `ConflictSet` canonical model
- 600–900 token chunk, 120-token overlap 기본값과 명시적인 chunker version
- exact/semantic dedup와 independent source cluster
- model ID, prompt/chunker/scoring version, input revision 집합과 artifact checksum 기록

### Retrieval and AI

- PostgreSQL FTS와 pgvector baseline
- 네 개의 고정 MCP adapter 후보를 rank 단위로 결합
- RRF와 명시된 reranking 계산을 결정론적으로 수행
- `LlmProvider`, `EmbeddingProvider` 인터페이스 및 deterministic fake provider
- version-pinned retrieval, paragraph citation validation, final policy epoch check
- MCP 전체 장애 시 baseline cited Q&A; baseline도 실패하면 근거 없는 생성 대신 retrieval error

## 5. 비기능 요구사항

### 정확성 및 일관성

- `READY` version과 artifact는 수정 불가이며 checksum이 후속 compile 뒤에도 동일해야 합니다.
- Compile 상태는 `QUEUED → BUILDING → VALIDATING → READY | READY_DEGRADED | FAILED | SUPERSEDED` 전이만 허용합니다.
- 실패한 compile은 현재 live pointer를 바꾸지 않습니다.
- 동일 입력과 동일 provider/fake 결과는 같은 canonical 산출물과 정렬 순서를 만들어야 합니다.

### 성능 목표

- Linux x86_64, 4 vCPU / 8 GiB RAM / 50 GiB SSD 최소 기준
- non-AI API warm p95 ≤ 500 ms
- warm retrieval p95 ≤ 2 s
- 실제 LLM 포함 Q&A p95 ≤ 20 s
- compile 및 MCP benchmark 동시성 1
- MCP runner 2 CPU / 2 GiB, provider startup 30 s, query 60 s, 전체 benchmark 5 min 제한
- Markdown 500개/25 MiB seed workload에서 OOM 없이 전체 데모 통과

### 가용성과 관측성

- readiness는 DB migration, object volume, baseline index 상태를 반영합니다.
- request/compile/query ID, version ID, policy epoch, engine latency를 구조화 log와 metric에 남깁니다.
- Docker Compose 재시작과 DB/object backup restore 후 live version을 복구할 수 있어야 합니다.

### 접근성 및 UI

- desktop 중심, tablet/mobile 읽기 가능한 반응형 UI
- keyboard navigation, 가시적인 focus, reduced-motion, WCAG AA 대비
- ink black, warm ivory, evidence cyan, conflict orange, active citron palette
- 한국어 본문 typography와 technical metadata용 monospace
- knowledge map은 SVG/Canvas로 구현하며 생성 이미지에 의존하지 않음

## 6. 데이터와 공개 경계

개인 원문은 compiler가 필요로 하는 격리 작업 공간에서만 처리합니다. 공개 API는 canonical 지식과 제한된 Evidence snippet을 반환하며 object volume path, raw blob URL, token, provider secret을 반환하지 않습니다. `VaultSource`에는 사용자가 공개 출처명을 숨길 수 있도록 안정적인 `vaultAlias`를 둡니다. 시스템의 공개 지식은 원본의 복제본이 아니라 revision-pinned derived artifact입니다.

## 7. 제외 범위

- Personal Brain 전용 검색/채팅 화면
- 첨부파일, OCR, Canvas, Excalidraw 처리
- 폴더/노트 ACL, 양방향 sync, mobile plugin/app
- marketplace, 결제, 추천, Knowledge Compatibility
- 조직형 다단계 RBAC, SSO, 학습형 MCP router
- 로컬 LLM/GPU와 답변 streaming

## 8. MVP 인수 기준

- 동일 manifest 재동기화는 revision/blob/job을 만들지 않습니다.
- 단일 파일 수정은 그 파일만 다시 업로드·처리합니다.
- stale base, 부분 업로드, retry가 Vault HEAD를 손상시키지 않습니다.
- `PENDING` source는 compiler, 검색, LLM payload에서 관측되지 않습니다.
- compile 실패 동안 마지막 정상 live version을 유지합니다.
- Java 17/Java 21 모순을 양쪽 Evidence와 함께 보존합니다.
- 복제 Vault를 독립 근거로 중복 계산하지 않습니다.
- 모든 factual answer paragraph에 유효한 citation이 있습니다.
- query 도중 live version이 바뀌어도 최초 version에 고정됩니다.
- query 도중 grant 철회 시 final epoch check에서 결과를 폐기합니다.
- 철회 즉시 snippet/candidate/cache에서 source가 사라집니다.
- MCP 한 개/전체 장애의 degraded 동작이 계약과 일치합니다.
- 공개 사용자는 raw Personal Brain이나 전체 note를 읽을 수 없습니다.
- Compose 재시작과 backup/restore 뒤 live version이 복원됩니다.

고정 demo seed는 Owner `minji`, 승인 기여자 `alice`, 승인 대기 `bob`, 공개 방문자 `guest`, Group `On-Prem DevOps Brain`입니다. 데모는 Alice의 Java 17 주장, Bob의 Java 21 주장, Bob note의 10%→20% 단일 변경, Alice grant 철회와 재컴파일을 순서대로 재현합니다.
