# ADR 0001: FastAPI modular monolith with PostgreSQL coordination

- Status: Accepted
- Date: 2026-08-15
- Owners: A0 Product Architect, A1 Platform/Data

## Context

The MVP spans identity, private Vault ingestion, Group governance, compilation, retrieval, and public Q&A. These domains need clear ownership, but their hardest guarantees cross boundaries: a visibility change must immediately affect retrieval; a sync commit must atomically move a Vault HEAD and schedule work; compile activation must compare policy/input state and move a live pointer in one transaction.

The initial deployment target is a single CPU virtual machine. The team must be able to run, test, back up, and restore the complete product without operating a message broker, search cluster, cache cluster, or remote object store. API latency must remain isolated from long-running compilation and provider processes.

## Decision

Implement the backend as a Python 3.12 FastAPI **modular monolith**. API and worker are separate operating-system processes built from the same application and domain packages. Modules expose application interfaces and own state transitions; they do not call another module's HTTP routes.

Use PostgreSQL + pgvector for transactional records, job queue, advisory locks, FTS, vector baseline, and live pointers. Use a SHA-256-addressed local volume for blobs and immutable artifacts. Use transactional job claiming with leases and per-Group advisory locks. Caddy fronts the Next.js web and FastAPI API.

Long work executes in workers. API handlers may validate, authorize, and enqueue, but do not parse whole Vaults, invoke LLMs, build MCP artifacts, or wait for compilation. Shared contracts are versioned through OpenAPI and domain/event schemas.

The initial module boundaries are:

- identity and sessions/tokens;
- Personal Brain and Vault sync;
- Group governance and policy;
- compiler and canonical knowledge;
- retrieval/providers and cited Q&A;
- audit, usage, and operations.

## Consequences

### Positive

- Cross-domain invariants can use one database transaction and database constraints.
- One deployable codebase reduces operational and local-development cost.
- API and worker separation protects request capacity without premature services.
- PostgreSQL backup/restore covers most mutable state and avoids distributed coordination.
- Modules can later be extracted behind existing application interfaces if measured load requires it.

### Costs and risks

- Poor discipline could collapse modules into shared-table coupling.
- A single PostgreSQL instance is a capacity and availability boundary.
- Local object/artifact storage couples restore and horizontal scaling to shared-volume design.
- PostgreSQL jobs require careful leasing, idempotency, poison-job handling, and observability.
- CPU-heavy worker processes must be explicitly limited so they cannot starve API/database workloads.

## Guardrails

- Domain packages cannot import FastAPI route modules or Next.js/plugin code.
- State transitions live in domain/application services and are protected by database constraints.
- Workers accept IDs/frozen manifests, not arbitrary serialized domain objects.
- Every job type defines idempotency, retry ceiling, lease behavior, and terminal failure state.
- Group compile obtains an advisory lock and rechecks policy/input preconditions at activation.
- Raw blobs and provider workspaces are never served by a generic static-file route.
- Metrics track queue age, lease recovery, advisory-lock wait, compile resource use, and API saturation.

## Alternatives considered

### Independent microservices with NATS or Kafka

Rejected for MVP. They make visibility and activation consistency a distributed transaction/saga problem and add deployment, schema, replay, and observability work before load justifies it.

### Serverless API and managed queues/search/object storage

Rejected for the self-hosted CPU VM target and local provider subprocess requirements. It also fragments reproducible backup/restore and makes deployment provider-specific.

### Single FastAPI process with background tasks

Rejected. Process restarts lose work, long compiles compete with request handling, and execution/lease/resource controls are insufficient.

### Redis queue and OpenSearch

Deferred. PostgreSQL already provides durable queue primitives and the required MVP FTS/vector baseline. Add specialized systems only after profiling identifies a concrete bottleneck and a new ADR defines consistency/restore behavior.

## Revisit criteria

Revisit when measured workload cannot meet SLOs after query/index tuning and worker isolation, when independent scaling materially lowers cost, or when multi-node high availability becomes a product requirement. Extraction must preserve immutable versions, policy-epoch checks, idempotency, and version-pinned retrieval.
