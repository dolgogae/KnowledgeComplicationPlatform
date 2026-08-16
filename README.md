# Group Brain

Group Brain은 개발자 커뮤니티가 각자의 Obsidian Vault를 비공개 **Personal Brain**으로 증분 동기화하고, 명시적으로 승인된 지식만 합쳐 공개·버전형 지식 베이스를 만드는 프로젝트입니다. 원본 Vault의 소유권과 쓰기 권한은 기여자에게 남으며, 공개 표면에는 검증된 Claim, Evidence, Entity, ConflictSet과 정확한 출처만 노출됩니다.

이 저장소는 MVP의 구현 계약을 먼저 고정한 뒤 Next.js, FastAPI, Obsidian 플러그인, PostgreSQL/pgvector를 하나의 모노레포에서 개발합니다. 현재 단계가 문서 기반인 경우 아래 명령은 후속 platform foundation 변경에서 제공됩니다.

## MVP가 보장하는 흐름

1. GitHub OAuth 또는 로컬 데모 계정으로 로그인하고 Personal API Token을 발급합니다.
2. Obsidian Desktop 플러그인이 Markdown manifest를 계산해 최초 전체 업로드와 이후 변경분만 동기화합니다.
3. 사용자가 공개 Group 가입과 Vault 기여를 신청하고 Owner가 각각 승인합니다.
4. 승인된 Vault revision이 들어오면 debounce된 compiler가 immutable Group Brain version을 만듭니다.
5. validation을 통과한 version만 live pointer가 되며, Explorer와 Q&A는 요청 시작 시 고정된 version을 사용합니다.
6. 기여 철회는 `policy_epoch`를 증가시키고 query-time deny overlay를 즉시 적용한 뒤, 남은 자료로 새 version을 컴파일합니다.

## 예정된 로컬 실행 경로

구현 브랜치가 병합된 뒤 공통 진입점은 다음과 같습니다.

```bash
cp .env.example .env
make bootstrap
make check
make test
make demo
```

Docker 개발 환경은 PostgreSQL + pgvector, API, worker, web, Caddy, 그리고 격리된 MCP runner를 실행합니다. 프로덕션은 `DEMO_MODE=false`, HTTPS, secure cookie, secret volume을 필수로 합니다. 실제 OpenAI 키가 없는 개발·CI 환경에서는 deterministic fake provider를 사용합니다.

### 로컬 데모 API 호출

브라우저 주소창은 항상 `GET`을 보내지만 `/v1/auth/demo`, `/v1/demo/seed`,
`/v1/demo/compile`은 모두 `POST` 전용입니다. 주소창에서 이 경로를 직접 열면 `405 Method
Not Allowed`가 맞는 응답입니다. `make demo-stack` 실행 후에는 다음처럼 호출합니다.

```bash
curl --include --silent --show-error \
  --cookie-jar /tmp/group-brain-demo.cookies \
  --header 'Content-Type: application/json' \
  --data '{"username":"minji"}' \
  http://localhost:8080/v1/auth/demo

curl --include --silent --show-error \
  --request POST \
  http://localhost:8080/v1/demo/seed

curl --include --silent --show-error \
  --header 'Content-Type: application/json' \
  --data '{"fail":false}' \
  http://localhost:8080/v1/demo/compile
```

데모 로그인이 비활성화된 프로덕션에서는 올바른 `POST` 요청도 의도대로 `403`을 반환합니다.

## 핵심 원칙

- Group Brain의 `READY` version은 변경하거나 덮어쓰지 않습니다.
- Vault revision, 파일 경로, heading, line/chunk 범위까지 provenance를 보존합니다.
- 상충하는 주장은 삭제하거나 평균내지 않고 양쪽 Evidence와 함께 보존합니다.
- 승인 전 자료와 철회된 자료는 compiler, 검색 후보, snippet, LLM payload에 들어갈 수 없습니다.
- MCP provider 장애 시 PostgreSQL FTS/pgvector baseline으로 강등하되 citation 기준은 낮추지 않습니다.
- 서버는 어떤 경우에도 사용자의 로컬 Vault에 write-back하지 않습니다.

## 문서 지도

- [제품 요구사항](docs/product-requirements.md)
- [시스템 아키텍처](docs/architecture.md)
- [계산식과 결정론 규칙](docs/calculations.md)
- [보안 위협 모델](docs/security-threat-model.md)
- [개발 에이전트 팀과 Git 운영](docs/agent-team.md)
- [ADR 0001: Modular Monolith](docs/adr/0001-modular-monolith.md)
- [ADR 0002: Immutable Group Versions](docs/adr/0002-immutable-group-versions.md)
- [MCP 공급자 잠금](mcp-lock.json)
- [CPU VM 운영 런북](docs/operations-runbook.md)

## 범위와 상태

MVP 기본 언어와 표시 이름은 각각 한국어와 **Group Brain**입니다. Personal Brain 전용 채팅, Markdown 외 첨부파일, 폴더·노트별 ACL, 양방향 sync, 모바일 앱, 결제·marketplace, SSO, 학습형 router, 로컬 LLM/GPU, 답변 streaming은 범위 밖입니다. 라이선스 선택과 원격 저장소 push도 별도 결정 전까지 수행하지 않습니다.
