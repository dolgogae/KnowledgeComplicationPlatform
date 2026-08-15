# System Architecture

## Context and boundaries

Group Brain is a CPU-first, self-hostable modular monolith. A Next.js web application and an Obsidian Desktop plugin call a FastAPI HTTP API. API and worker processes share Python domain packages but have independent process lifecycles. PostgreSQL with pgvector is the source of transactional truth, job queue, lexical index, vector index, and advisory-lock coordinator. SHA-256-addressed Markdown blobs and immutable compiler artifacts live on a local object volume.

Redis, NATS, OpenSearch, and a separate object-storage service are deliberately absent from the MVP. Caddy terminates HTTPS and routes public traffic. MCP providers run as isolated stdio child processes against provider-specific writable copies of a frozen, approved Vault snapshot.

```text
Obsidian plugin ─┐
                 ├─ Caddy ─ FastAPI API ─ PostgreSQL + pgvector
Next.js web ─────┘                 │       ├─ transaction/job queue
                                  │       └─ FTS/vector baseline
                                  └─ local SHA-256 object volume
                                           │
                              FastAPI worker/domain modules
                                ├─ compiler + validators
                                ├─ LLM/embedding providers
                                └─ isolated MCP stdio runners (4)
```

The trust boundary is asymmetric: private Vault contents may enter controlled sync and compile paths, but public requests only receive canonical records and bounded evidence snippets allowed by the current policy epoch. No server path writes back to a local user Vault.

## Repository topology

```text
apps/web/                 Next.js App Router, TypeScript, Tailwind, generated client
apps/obsidian-plugin/     Obsidian Desktop plugin, TypeScript, esbuild
backend/                  FastAPI API/worker and shared domain packages
  app/api/                HTTP transport, authentication, request schemas
  app/domain/             state transitions and invariants
  app/compiler/           parsing, extraction, graph and version assembly
  app/retrieval/          FTS/vector/MCP fusion and cited Q&A
  app/providers/          LLM, embedding and MCP boundaries
  migrations/             Alembic migrations
contracts/                OpenAPI and generated/shared contract artifacts
infra/                    Compose, Caddy, operational configuration
docs/                     requirements, ADRs, calculations and runbooks
```

Exact paths may be refined by the platform foundation, but dependency direction must remain transport/infrastructure → application/domain interfaces, never domain → framework handlers.

## Runtime components

### Web

The web app renders the public Group directory, knowledge map, Evidence and conflict views, cited Q&A, Personal Brain sync/grant status, Owner approval queue, and version activity. It consumes a generated OpenAPI client rather than handwritten duplicate DTOs. A request displays `versionId`, freshness, confidence, policy epoch, degraded engines, and citation provenance as first-class UI state.

### Obsidian plugin

The Desktop-only plugin stores a personal token using Obsidian's supported secret storage where available, excludes disallowed paths, hashes Markdown incrementally, and keeps non-secret sync metadata locally. It treats the server HEAD as authoritative, sends idempotency keys, uploads only requested hashes, retries safe operations with bounded backoff, and never accepts server-side file content for local write-back.

### API process

The API authenticates browser sessions or scoped personal tokens, performs ownership/Group authorization, validates sync payloads, creates jobs, serves version-pinned public reads, and records audits. Long-running parsing, provider calls, and artifact builds do not execute in request handlers.

### Worker process

Workers claim PostgreSQL jobs with transactional row locks and use a per-Group PostgreSQL advisory lock to serialize compile/activation. Heartbeats and leases allow crashed jobs to be recovered. Compile concurrency is one per Group and one globally in the default CPU profile. Expensive work happens outside the activation transaction; validation and pointer swap use a short transaction.

### Object volume

Objects are addressed by lowercase SHA-256 hex. Upload writes to a temporary path, validates length and digest, fsyncs as supported, and atomically renames into the content-addressed location. Blob reachability is tracked in PostgreSQL. Garbage collection requires a separate mark/sweep policy and must never delete an object referenced by a Vault revision, Group version, active job, or retention hold.

### PostgreSQL

PostgreSQL owns identity, policy state, immutable revision/version metadata, jobs, canonical knowledge, public indices, audit/usage events, and the live pointer. The `vector` extension supports the semantic baseline; PostgreSQL FTS supports lexical retrieval. Schema migrations are forward Alembic revisions reviewed with their domain contract.

## Domain ownership and core records

| Aggregate | Principal records | Owned invariants |
| --- | --- | --- |
| Identity | `User`, `Session`, `PersonalApiToken` | secret hashing, expiry/revocation, subject binding |
| Personal Brain | `PersonalBrain`, `VaultSource`, `VaultRevision`, `VaultFileRevision`, `SyncSession` | owner-only raw access, immutable revisions, atomic HEAD |
| Governance | `GroupBrain`, `GroupMembership`, `ContributionGrant`, `AuditEvent` | explicit approval, legal transitions, policy epoch |
| Compilation | `GroupBrainVersion`, `CompileJob`, `EngineArtifact` | frozen input set, state machine, immutable READY, atomic live pointer |
| Knowledge | `Document`, `Chunk`, `Entity`, `Claim`, `Evidence`, `ConflictSet` | exact provenance, quote validation, conflict preservation |
| Query | `QueryRun`, `Citation`, `UsageEvent` | version pin, citation validity, append-only feedback |

Canonical identifiers are opaque, stable IDs. Public APIs expose aliases rather than filesystem or storage paths. Timestamps are UTC instants; display localization occurs at the client.

## State machines and invariants

### Governance

```text
Membership: PENDING ──approve──> ACTIVE ──revoke──> REVOKED
            └─reject───────────> REJECTED

Grant:      PENDING ──approve──> ACTIVE ──pause──> PAUSED
            └─reject/revoke────> REVOKED   ├─resume──> ACTIVE
                                           └─revoke──> REVOKED
```

Any terminal-to-active transition requires a new request, not mutation of rejected/revoked history. A visibility-changing transaction updates the grant/membership and increments `GroupBrain.policy_epoch` exactly once. Duplicate idempotent requests return the existing result without another increment.

### Compile

```text
QUEUED → BUILDING → VALIDATING → READY
                         │        or READY_DEGRADED
                         └──────→ FAILED
QUEUED/BUILDING/VALIDATING ─────→ SUPERSEDED
```

`READY`, `READY_DEGRADED`, `FAILED`, and `SUPERSEDED` are terminal. A failed or superseded job never changes the live pointer. Ready version rows and artifacts are immutable. Activation verifies the job's expected policy epoch and input grant/revision set inside the same transaction that changes the live version ID.

## HTTP contracts

All endpoints are rooted at `/v1`, use JSON except blob upload, propagate a request ID, and use structured error codes. Mutations that clients retry accept an idempotency key. The generated OpenAPI document is the contract authority.

### Authentication

- `GET /auth/github/start`
- `GET /auth/github/callback`
- `POST /auth/demo`
- `POST /personal-tokens`

### Vault sync

- `POST /vaults`
- `GET /vaults/{id}/head`
- `POST /vaults/{id}/sync-sessions`
- `PUT /sync-sessions/{id}/files/{sha256}`
- `POST /sync-sessions/{id}/commit`

### Governance and public knowledge

Group create/list/detail, membership and contribution transition endpoints, compile retry, and version history are represented explicitly in OpenAPI. Stable public knowledge endpoints include:

- `GET /groups/{slug}/explorer`
- `GET /groups/{slug}/evidence/{id}`
- `POST /groups/{slug}/query`

Authorization is evaluated against server records; object IDs supplied by a client never establish ownership.

## Incremental sync protocol

### Manifest canonicalization

An entry contains normalized relative POSIX `path`, lowercase SHA-256 `hash`, and byte `size`. Paths are Unicode-normalized according to the contract, contain no empty/`.`/`..` segment, are case-preserving, and are sorted by UTF-8 byte order. The canonical serialization is versioned and hashed with SHA-256. Client and server compute it independently.

The plugin and server both reject `.obsidian`, hidden segments, symlinks escaping the Vault, non-Markdown/binary/executable content, files over 2 MiB, and revisions over 100 MiB. Text decoding is UTF-8 under a documented newline policy; original blob bytes remain the content hash authority.

### Session transaction

1. Client reads HEAD and opens a session with base revision, manifest digest, entries, and idempotency key.
2. Server rejects a stale base with `409 REBASE_REQUIRED`; it does not merge.
3. Server derives required blob hashes. Existing validated content-addressed blobs need no upload.
4. Client uploads missing blobs; server checks URL hash, body hash, declared size, session ownership, and limits.
5. Commit locks the Vault source, rechecks base HEAD and completeness, creates immutable revision/file rows, and swaps HEAD in one transaction.
6. Identical manifest returns the existing revision with `created=false`; no compile job is scheduled.

Rename detection is metadata only: one deleted path and one added path with the same hash form a rename only when that hash is unique in both compared manifests. Ambiguous duplicate hashes become add+delete. A committed revision refers only to durable blobs. Abandoned sessions never affect HEAD and expire asynchronously.

## Compiler pipeline

The compiler freezes all `ACTIVE` grant → Vault revision inputs and the start `policy_epoch` before work begins.

```text
parse/chunk
→ external embedding
→ entity/claim/evidence extraction
→ exact and semantic deduplication
→ conflict grouping
→ graph, activation, Knowledge DNA and health
→ PostgreSQL and MCP artifacts
→ provenance/citation/checksum validation
→ atomic live activation
```

Chunks default to 600–900 tokens with 120-token overlap. Every derived object records Group version, document/source, Vault revision, path, heading, character/line or chunk offsets, and extractor version as applicable. An LLM-supplied quote must be located in normalized source text within the referenced span; otherwise its claim is discarded. Deduplicated mirrors share an independent source cluster so copying a Vault cannot inflate confidence.

Same subject/predicate claims with incompatible normalized objects are retained in one `ConflictSet`. Both supporting and contradicting Evidence remain retrievable. Confidence, activation, reranking, health, and Knowledge DNA use the versioned calculations in [calculations.md](calculations.md).

## Provider boundaries

`LlmProvider` and `EmbeddingProvider` isolate external AI APIs. Configuration supplies base URL, model ID, timeouts, and credentials. The intended default configuration is Responses API with `gpt-5.6-luna` and `text-embedding-3-small`; deployment must treat model identifiers as configuration and record the effective values in every Group version. CI uses deterministic fake implementations and requires no external key.

MCP adapters implement:

```text
capabilities()
build(groupVersion, isolatedWorkspace)
search(artifact, query)
health()
destroy(artifact)
```

All use stdio, pinned artifacts from `mcp-lock.json`, explicit argv/env allowlists, bounded output, startup/query/benchmark timeouts, and process-tree termination. Runtime `npx -y` and `latest` are forbidden. Each provider receives its own writable copy of a frozen, policy-filtered Vault; it cannot see the object store, database, other workspaces, or secrets. Arrowhead and obsidian-mcp run with local semantic models disabled; external embeddings + pgvector are the semantic baseline.

Adapter results normalize to `chunkId, engine, rank, nativeScore, scoreKind, matchedReason, latency`. Native scores from unlike engines are never added directly. One or more failed adapters yield `READY_DEGRADED`; all four may fail while baseline cited Q&A remains available. If baseline retrieval fails, the API returns a retrieval error rather than uncited text.

## Retrieval and Q&A transaction

1. Read live `versionId` and current `policyEpoch` together; persist them on `QueryRun`.
2. Retrieve FTS, vector, and healthy MCP rank lists from artifacts belonging to that exact version.
3. Apply current grant deny overlay before fusion and again before assembling snippets/LLM context.
4. Fuse ranks with RRF, retain 40, normalize signals inside this candidate set, rerank, and force both sides of relevant conflicts.
5. Generate structured paragraphs and citation IDs through `LlmProvider`.
6. Validate every factual paragraph, citation membership, evidence quote, provenance, version, and current policy.
7. Re-read `policy_epoch`. If it differs from the pinned value, discard the response; never leak the stale result.

Caches include Group ID, version ID, policy epoch, principal/public scope, query normalization version, and provider version. A visibility change either evicts affected keys or makes them unreachable through the new epoch. Evidence access always performs a live deny check even for historical versions.

## Atomic activation and reproducibility

A version records sorted input Vault revision IDs, policy epoch, model IDs, prompt/chunker/scoring versions, canonical row checksums, and every engine artifact checksum/status. The worker constructs artifacts under a version-specific temporary namespace. Validation proves referential integrity, provenance coverage, quote membership, index membership, checksum completeness, and policy consistency.

Activation obtains the Group advisory lock and row lock, rejects a changed epoch/input set as superseded, marks the version ready, and changes `live_version_id` in one transaction. Artifact namespace promotion must be atomic or happen before the DB transaction using immutable final paths. Readers never observe a partial version.

## Deployment and operations

Production Compose targets Linux x86_64 with at least 4 vCPU, 8 GiB RAM, and 50 GiB SSD. Caddy is the sole public ingress. PostgreSQL and object/artifact volumes are private. Containers run non-root where supported, use read-only root filesystems and dropped capabilities, and receive only required writable mounts. MCP runners have a 2 CPU/2 GiB ceiling and no inbound network; outbound network is disabled unless a pinned provider demonstrably requires a narrowly allowed destination.

Backups must capture a transactionally consistent PostgreSQL dump and all referenced object/artifact files. Restore verification checks schema version, blob/artifact checksums, and the live version before serving traffic. Structured logs redact tokens, cookies, OAuth codes, Vault content, Evidence text, and prompts by default.

## Expected failure behavior

| Failure | Required behavior |
| --- | --- |
| Partial blob upload / client retry | session remains incomplete; Vault HEAD unchanged |
| API crash during commit | transaction commits completely or rolls back completely |
| Worker crash | lease expires; safe retry uses frozen input and idempotent artifact namespace |
| Compiler validation failure | version `FAILED`; prior live version remains |
| New Vault commit during build | running version may finish only if its frozen policy/input contract is still valid; newer job follows |
| Visibility change during build | job becomes `SUPERSEDED`; deny overlay applies immediately |
| Visibility change during query | final epoch check discards result |
| One MCP provider fails | version/query reports degraded engine; remaining engines and baseline work |
| All MCP providers fail | PostgreSQL baseline cited Q&A remains |
| PostgreSQL baseline fails | retrieval error; no unsupported answer |

## Architectural fitness tests

- Domain state transitions are testable without HTTP/framework objects.
- Generated clients match the checked OpenAPI contract.
- No public route can resolve raw blob storage paths.
- Every public Evidence/Claim joins to an allowed source revision and Group version.
- Ready-version mutation attempts fail at application and database layers.
- Query plans filter Group/version/policy scope before returning candidates.
- Deterministic fake provider snapshots are stable across CI runs.
- Backup/restore, crash recovery, revocation race, and adapter conformance are release gates.
