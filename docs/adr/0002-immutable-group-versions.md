# ADR 0002: Immutable Group Brain versions and atomic live activation

- Status: Accepted
- Date: 2026-08-15
- Owners: A0 Product Architect, A3 Knowledge Compiler, A4 Retrieval

## Context

Group Brain compilation combines multiple changing Vault revisions with nondeterministic external extraction, embeddings, ranking models, and MCP artifacts. Updating a public index in place can expose a mixture of old and new claims, make citations irreproducible, erase conflicts, or leave the only live brain broken after a failed build. A query may also overlap a new compile or an immediate grant revocation.

The product promise requires exact provenance, reproducible historical versions, safe fallback to the last good version, and immediate removal of revoked evidence even before recompilation completes.

## Decision

Every compile creates a new immutable `GroupBrainVersion` with a frozen, sorted input set of active contribution grants and exact Vault revision IDs. It records the policy epoch at build start, provider model IDs, prompt/chunker/scoring versions, canonical checksums, and each MCP/baseline artifact status and checksum.

Compilation writes only into a new version namespace. A version moves through:

```text
QUEUED → BUILDING → VALIDATING → READY | READY_DEGRADED | FAILED | SUPERSEDED
```

Terminal versions never return to an earlier state. `READY` and `READY_DEGRADED` records, canonical rows, and artifacts are never updated or overwritten. Corrections require a new version.

After validation, activation uses a short database transaction protected by a per-Group advisory lock. It rechecks the expected `policy_epoch` and frozen source/revision preconditions, marks the version ready, and swaps `GroupBrain.live_version_id` atomically. If preconditions changed, it marks the candidate `SUPERSEDED`. A failed or superseded build leaves the last ready live pointer intact.

Each query pins the live `versionId` and current `policyEpoch` at start and reads artifacts/canonical rows only from that version. The policy epoch is separate from content versioning: a visibility change increments it immediately and installs a query-time deny overlay. Retrieval, snippets, caches, LLM context, citations, and historical-version reads all apply this live policy. A final epoch check discards a query response if visibility changed during execution.

Historical metadata remains addressable, but evidence forbidden by current policy returns `410 Gone`; immutability is not permission to disclose revoked content.

## Validation gate

Activation requires all of the following:

- every public Claim has valid Evidence and every Evidence has exact source/version/path/span provenance;
- extracted quotes occur in the referenced normalized source span;
- no pending, paused, revoked, or otherwise denied grant contributed rows or provider files;
- canonical foreign keys and conflict memberships are complete;
- FTS/vector baseline references only version-owned chunk IDs;
- each available MCP artifact passes adapter conformance and checksum verification;
- Knowledge DNA, health, confidence, and graph calculations identify their algorithm versions;
- artifact manifests are durable at immutable final paths;
- the build epoch and frozen input set still satisfy activation preconditions.

One or more failed MCP adapters produce `READY_DEGRADED` if the PostgreSQL baseline is valid. Failure of the baseline prevents activation.

## Consequences

### Positive

- Readers observe either the complete previous version or the complete next version.
- Failed builds cannot corrupt the last known-good public brain.
- Citations and evaluation runs can be reproduced against an exact version.
- Rollback is a validated pointer change, subject to current policy, rather than reconstructing overwritten data.
- Model/prompt/chunker changes are auditable and comparable.
- Revocation latency is decoupled from compiler latency.

### Costs and risks

- Storage grows with versions and requires explicit retention/garbage collection policy.
- Schema and queries must always scope canonical/index rows by Group version.
- Building duplicate artifacts costs CPU and disk.
- Current-policy overlays make a historical version intentionally different from unrestricted historical bytes.
- Activation and cleanup need crash-safe ordering between the database and local filesystem.

## Guardrails

- Database permissions/triggers or equivalent constraints reject updates/deletes of ready version content outside an audited retention operation.
- Artifact paths include version identity and content checksum; writers use temporary namespaces and atomic promotion.
- All cache keys include Group, version, and policy epoch.
- Provider processes receive version-specific frozen workspaces and cannot mutate canonical source blobs.
- Garbage collection is mark-and-sweep from all Vault revisions, versions, jobs, audits/retention holds, and live pointers.
- Rollback never decrements policy epoch or bypasses deny overlays.
- API responses always return effective `versionId`, `policyEpoch`, freshness, and degraded engines.

## Alternatives considered

### Mutate a single live knowledge graph/index

Rejected. Partial builds become externally visible, rollback is unsafe, and citations cannot be reproduced.

### Blue/green indices without immutable canonical rows

Rejected. It protects index switching but not Claim/Evidence history, calculation inputs, or reproducible LLM context.

### Wait for recompilation before enforcing revocation

Rejected. It creates a window where explicitly withdrawn private evidence remains searchable and may be sent to an LLM.

### Delete revoked data from every historical version immediately

Rejected as the primary mechanism because it destroys audit/reproducibility and is difficult to make atomic. Current policy deny is immediate; physical erasure follows a separately authorized retention/privacy workflow while all access remains blocked.

## Revisit criteria

Revisit storage retention when observed artifact growth threatens the minimum deployment profile. Any compaction or deletion design must retain checksums/auditability, honor erasure obligations, preserve currently referenced versions, and never weaken the live policy overlay.
