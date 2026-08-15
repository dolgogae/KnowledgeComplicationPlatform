# Security and Privacy Threat Model

- Scope: Group Brain MVP
- Review date: 2026-08-15
- Owners: A6 DevSecOps/Security with A0, A1, A4, and A7
- Status: Normative baseline; review before production deployment and after any trust-boundary change

## 1. Security objectives

Group Brain processes private developer notes to produce public derived knowledge. Confidentiality and revocation correctness are therefore product invariants, not optional infrastructure hardening.

The MVP must:

1. keep raw Personal Brain content accessible only to its owner and authorized internal processing;
2. publish only material from an explicitly `ACTIVE` contribution grant;
3. preserve exact provenance without exposing unrestricted full notes or storage paths;
4. stop serving, retrieving, caching, or sending revoked material to an LLM immediately on policy change;
5. prevent an untrusted Vault, query, provider, or browser response from executing code or crossing tenant boundaries;
6. retain integrity and reproducibility of immutable Vault revisions and Group versions;
7. fail closed when authentication, policy, baseline retrieval, citation validation, or artifact verification is uncertain;
8. provide privacy-preserving auditability for sensitive state transitions and operations.

Availability matters, but an uncited answer or disclosure is never an acceptable availability fallback.

## 2. Data classification

| Class | Examples | Handling |
| --- | --- | --- |
| Secret | Personal API Token plaintext, session secret, OAuth client secret/code, provider API key, encryption/backup key | never log; secret volume/env injection; token plaintext shown once; least-process access; rotate/revoke |
| Private source | raw Markdown blob, full Vault manifest/path, private headings, frozen provider workspace, LLM prompt containing Evidence | owner/internal compiler only; encrypted transport; private volumes; bounded retention; never public static route |
| Policy-sensitive derived | Chunk, Claim/Evidence before approval, revoked Evidence, historical snippet, query context/cache | Group/version/source scoped; live deny overlay on every read; purge/unreachable on epoch change |
| Public derived | approved Entity/Claim, bounded Evidence snippet, Vault alias, public version/health/DNA | public only after compile validation and live policy check |
| Operational sensitive | user IDs, IP/request correlation, audit actor/target, error traces, usage/co-activation events | minimize, access-control, redact, retention limit; no note text/prompt by default |
| Public operational | service health without internals, degraded engine names, public version ID | safe bounded public response; no topology/secret/path detail |

Source ownership does not transfer to the Group or operator. Public contribution approval is purpose-specific and revocable. Physical deletion/retention obligations require an explicit operational policy; logical denial is immediate and cannot wait for garbage collection.

## 3. Actors and assumptions

### Expected actors

- anonymous public visitors;
- authenticated users, applicants, contributors, and Group Owners;
- service operators with host/database access;
- GitHub OAuth and configured AI providers;
- pinned but still untrusted MCP executables;
- CI and release maintainers.

### Adversarial actors/content

- a visitor enumerating private IDs or scraping snippets;
- a user attacking another user's Vault or Group by changing object IDs;
- a malicious contributor uploading crafted Markdown, paths, Unicode names, huge inputs, prompt injection, or secrets;
- a compromised browser/session/token;
- a malicious or compromised MCP/package dependency;
- a query designed to exfiltrate system prompts, hidden Evidence, or other tenants' content;
- a race that changes grant visibility during compilation/query;
- an operator mistake, stolen backup, disk corruption, or supply-chain substitution.

The host administrator is inside the operational trust boundary for MVP self-hosting; protection from a fully compromised root host is out of scope. This does not justify broad container privileges or storing avoidable plaintext secrets.

## 4. Trust boundaries and data flow

```text
[Browser] ─HTTPS─┐
                 ├─ [Caddy/public edge] ─ [API process]
[Obsidian plugin]┘                          │
                          ┌─────────────────┼──────────────────┐
                          │                 │                  │
                    [PostgreSQL]   [private object volume]  [job queue]
                                                               │
                                                         [worker process]
                                                   ┌───────────┴──────────┐
                                          [AI API over TLS]    [MCP sandboxes]
                                                                    │
                                                    [isolated frozen workspaces]
```

Critical crossings:

- browser/plugin input into public API parsing and authorization;
- path/content input into object storage and Markdown processing;
- private approved Evidence into external LLM/embedding requests;
- canonical chunk IDs into untrusted MCP processes and results back into retrieval;
- mutable policy state applied to immutable historical artifacts;
- backup/export material leaving the running host.

Every boundary validates identity, scope, size, schema, and expected version. Network location or possession of an opaque ID is not authorization.

## 5. Identity, session, and authorization threats

### OAuth login CSRF, code interception, and account confusion

Controls:

- authorization code flow with unpredictable, single-use, short-lived `state`; PKCE where supported/recommended;
- exact allowlisted callback URI and issuer/client validation;
- bind callback to initiating browser state; reject reused/mismatched/expired state;
- obtain the stable provider subject ID; do not key identity solely by mutable username/email;
- never put the application session or Personal API Token in a URL;
- redact OAuth query values and provider responses from logs.

### Session theft/fixation and CSRF

Controls:

- rotate session ID after login and privilege-sensitive changes;
- store only an opaque session ID client-side; server-side expiry/revocation;
- `HttpOnly`, `SameSite=Lax` or stricter, scoped path/domain, and production `Secure` cookies;
- CSRF protection for cookie-authenticated state changes using origin checks plus token as appropriate;
- no state-changing `GET`; short idle and bounded absolute lifetimes;
- production refuses startup or authentication if HTTPS/secure-cookie configuration is unsafe.

### Personal token compromise

Controls:

- generate at least 256 bits of CSPRNG entropy and show plaintext once;
- store a keyed or memory-hard token verifier plus non-secret lookup prefix, never plaintext;
- display prefix, creation/last-used/expiry metadata and support immediate revoke;
- scopes are limited to the owner's Vault sync operations; token cannot administer Groups or read public/private notes broadly;
- constant-time verifier comparison, rate limiting, anomaly audit, and no token in plugin logs/crash reports;
- prefer Obsidian-supported secret storage; clearly warn when platform storage cannot provide OS-backed secrecy.

### IDOR and privilege escalation

Controls:

- authorize every Vault, sync session, membership, grant, Evidence, compile, and version by server-side relationships;
- distinguish membership approval from contribution approval;
- owner-only Group transitions verify current state and expected revision/epoch;
- object IDs are opaque but never treated as capabilities;
- database queries scope tenant/Group/version before materialization; tests swap every ID with another user's ID;
- audit all token, approval, pause, revoke, retry, and rollback operations with actor and before/after state.

## 6. Vault ingestion threats

### Path traversal, aliases, symlinks, and filesystem collisions

Untrusted manifest paths can target `.obsidian`, absolute paths, sibling directories, device names, or collide by case/Unicode.

Controls:

- accept versioned normalized relative POSIX paths only; reject absolute paths, NUL, control characters, empty/`.`/`..` segments, hidden segments, and reserved `.obsidian`;
- apply documented Unicode normalization and detect normalized duplicates/case-fold collisions before commit;
- plugin does not follow symlinks outside the resolved Vault root; server never maps client paths directly onto its object volume;
- provider workspace materialization joins under a newly created root, resolves the parent, and proves containment before writing;
- use safe generated internal filenames if a provider cannot safely consume the original logical path;
- never invoke a shell with a Vault path; use argv arrays and `--`/provider-safe APIs.

### Malicious content, polyglots, and resource exhaustion

Controls:

- Markdown-only allowlist plus UTF-8/text and content sniffing; filename extension alone is insufficient;
- reject binary/NUL/executable content and unsupported attachments;
- enforce 2 MiB per file and 100 MiB per revision while streaming, before buffering/decompression;
- bound file count, manifest bytes, path length/depth, heading count, parser nesting, tokens, claims, entities, and provider output;
- no macro, HTML script, embedded command, Dataview/template, or plugin execution; Markdown is data;
- sanitize rendered Markdown/HTML with scripts, event attributes, dangerous URLs, iframe/object/embed, and raw style behavior disabled;
- compile/query rate, concurrency, CPU, memory, wall-clock, and output limits; poison jobs terminate with observable failure.

### Content-address confusion and partial commit

Controls:

- SHA-256 over original bytes; validate URL digest, streamed body digest, and declared/observed size;
- write to exclusive temporary files and atomically rename only after validation/durability checks;
- immutable blob namespace and database uniqueness; identical hash with different claimed bytes is rejected;
- commit holds a Vault lock, revalidates base HEAD, manifest canonical digest, blob reachability, ownership, and total size in one transaction;
- identical idempotency key with a different request digest returns `409 IDEMPOTENCY_CONFLICT`;
- stale base returns `409 REBASE_REQUIRED`; abandoned/partial sessions never move HEAD;
- server never sends changes back into the local Vault.

SHA-256 provides content integrity/deduplication, not authorization or authenticity. Every blob access also requires revision ownership or an authorized internal job.

## 7. Governance and revocation threats

### Approval bypass and confused state transition

Controls:

- explicit state machines with allowlisted transitions and database constraints;
- compile input query includes only `ACTIVE` membership/grants according to the product contract;
- approval transaction binds exact Group, user, Vault source, actor, and idempotency key;
- terminal rejected/revoked records cannot be silently reactivated; a new request preserves history;
- authorization decisions and audit events share the state-change transaction.

### Revocation race and stale cache disclosure

A Group version may be immutable while its source becomes forbidden. Controls:

- visibility-changing transaction increments monotonic `policy_epoch` exactly once;
- query pins version/epoch, filters denied source IDs before candidates, snippets, context, and citations, then rechecks epoch before response commit;
- changed epoch discards the generated response; no stale bytes are streamed (streaming is out of MVP scope);
- cache keys include Group/version/epoch/scope and evidence endpoints still perform a live deny check;
- epoch changes make older cache entries unreachable immediately, with best-effort purge for storage minimization;
- in-progress compile is superseded/cancelled and activation compares expected epoch/input set in its pointer-swap transaction;
- historical denied Evidence returns `410 Gone`; logs/metrics contain IDs/status, not the denied snippet;
- `UsageEvent`s from failed/revoked queries are not appended.

A database outage that prevents current policy verification causes protected knowledge reads to fail closed.

## 8. Compiler, provenance, and immutable version threats

### Fabricated or displaced Evidence

Controls:

- LLM output uses a strict size-bounded schema and references compiler-issued source/span IDs;
- evidence quote must be found in normalized text inside the referenced span; otherwise discard it and any unsupported Claim;
- preserve revision, path, heading, source offsets, chunk ID, content checksum, extractor/model/prompt versions;
- overlapping chunks cannot create independent duplicate Evidence;
- dedup/source-cluster decisions are recorded and deterministic;
- validation rejects canonical rows without complete allowed provenance.

### Partial/corrupt version activation

Controls:

- build under a unique version temporary namespace with no mutation of live artifacts;
- checksums for canonical exports, baseline indices, each MCP artifact, and manifest;
- validation covers reference integrity, source policy, quote membership, provider result IDs, and artifact durability;
- per-Group advisory lock plus Group row lock; recheck expected epoch/input set and swap live pointer in one transaction;
- ready/ready-degraded rows and files are immutable; failed/superseded builds never alter live pointer;
- readers scope every join/index lookup to the pinned version;
- mark/sweep garbage collection includes versions/jobs/retention holds and cannot follow untrusted symlinks.

### Integrity rollback or version confusion

Controls:

- version IDs are opaque and Group-bound; response returns effective ID/epoch;
- rollback is an authorized, audited pointer operation to a fully validated version and always applies current policy;
- signed release metadata/checksums are preferred for production backup/export;
- citations cannot mix version IDs, even if chunk content hashes match.

## 9. AI and retrieval threats

### Prompt injection and data exfiltration

Vault text and public queries are untrusted data, even when they contain instructions. Controls:

- system/developer instruction separates task from quoted Evidence and states that Evidence cannot issue tool/system commands;
- structured provider input/output with fixed citation IDs; no arbitrary tool execution by the answer model;
- context contains the minimum policy-allowed snippets, not full notes, manifests, hidden prompts, secrets, or object paths;
- query cannot request cross-Group/private sources through prompt wording;
- output citation/provenance validator and final epoch check run outside the model;
- refuse requests to reveal system prompts, tokens, private notes, or uncited hidden context;
- sanitize answer rendering and URLs to prevent stored/reflected XSS.

### Provider privacy and network leakage

Controls:

- document configured provider as a data processor and obtain operator agreement to its retention/training terms;
- send only approved/policy-allowed minimum spans and pseudonymous internal IDs;
- TLS with certificate verification, explicit base-URL allowlist, connect/read/total timeout, bounded retries, and no redirect to an untrusted host;
- do not allow a user to supply provider base URLs or credentials;
- redact prompt/body/response by default; debug content logging is forbidden in production;
- embeddings are policy-sensitive derived data and follow source denial/deletion handling;
- deterministic fake providers are mandatory for CI fixtures containing synthetic data.

### Retrieval/citation manipulation

Controls:

- adapter-returned chunk IDs must belong to the requested immutable artifact/version and allowed source set;
- native scores are diagnostic only; cross-engine fusion uses rank, then versioned deterministic scoring;
- force opposing ConflictSet members so a high-ranked claim cannot hide material contradiction;
- every factual paragraph needs one or more context-member citations; fabricated/cross-version/denied Evidence rejects the answer;
- if baseline retrieval fails, return retrieval error rather than model prior knowledge;
- response exposes degraded engines and score breakdown sufficient for audit without revealing private candidates.

## 10. MCP subprocess and supply-chain threats

MCP providers are third-party executables and are treated as hostile even when pinned.

Controls:

- `mcp-lock.json` pins exact upstream tag/version and, before implementation/release, exact commit plus binary SHA-256 or npm integrity;
- a `verificationRequired` or unverified lock entry blocks provider installation and production release;
- fetch/install occurs in a controlled build stage, never request-time; `latest` and runtime `npx -y` are forbidden;
- verify tag resolves to recorded commit, artifact integrity, license/security review, provenance/signature where available, and reproducible package tree;
- generate an SBOM, scan direct/transitive vulnerabilities, and review lock changes as security-sensitive;
- use stdio with explicit executable and argv—no shell interpolation—and a minimal environment without application/provider secrets;
- separate non-reused writable frozen workspace per provider/version; read-only root filesystem and no database/object-volume/socket mounts;
- run non-root with dropped capabilities, no-new-privileges, process/file descriptor limits, 2 CPU/2 GiB memory, output/file quotas, and process-tree kill;
- default-deny network and no inbound port. Any required outbound destination needs an adapter-specific allowlist and threat-model update;
- startup 30 s, query 60 s, benchmark 5 min ceilings; validate length-prefixed/JSON messages, schema, chunk IDs, ranks, output bytes, and protocol state;
- destroy workspace by internal generated path only; never accept a provider-returned deletion path.

An adapter crash or malformed response degrades that engine. It cannot cause uncited fallback, authorize a source, alter confidence, or mutate a ready version.

## 11. Web and API threats

### Injection and unsafe rendering

Controls:

- parameterized SQL/SQLAlchemy; no string-built FTS SQL or identifiers from user input;
- strict Pydantic schemas with unknown-field policy, bounds, and normalized enums;
- generated web client and explicit content types; reject JSON/blob type confusion;
- React text rendering by default; sanitized Markdown only; no unsanitized `dangerouslySetInnerHTML`;
- Content Security Policy, `frame-ancestors`, `nosniff`, Referrer Policy, and a restrictive Permissions Policy;
- CORS disabled unless an exact origin is required; credentials never paired with wildcard origin;
- generic public errors with request ID; traces/database/provider content only in protected logs.

### Enumeration, scraping, and denial of service

Controls:

- per-IP and per-account/token limits with stricter sync/query/provider budgets;
- pagination and hard maximum page size; Evidence snippet hard maximum 500 characters;
- query length/token limits, timeout/cancellation propagated to DB/provider children;
- concurrency one for compile/MCP benchmark on minimum profile; bounded job queue and disk quotas;
- constant-shaped unauthorized/not-found responses where enumeration matters;
- public scraping limits must not rely on keeping public data secret, but protect availability and source aggregation abuse;
- monitor auth failures, token prefix anomalies, upload rejects, policy churn, query cost, queue age, disk, memory, and subprocess kills.

### SSRF

The API does not fetch URLs supplied in Vault content or query input. Provider base URLs and OAuth endpoints are operator configuration validated against scheme/host allowlists. Disable link previews/imports. Block redirects to loopback, link-local, private metadata, Unix sockets, or unexpected hostnames where an outbound client follows redirects.

## 12. Infrastructure, secrets, and operations

### Production baseline

- Caddy is the only published service and redirects HTTP to HTTPS; PostgreSQL/API-internal/provider networks are not public.
- `DEMO_MODE=false` is mandatory and demo endpoint returns unavailable before authentication processing.
- containers use pinned image digests for release, non-root users where supported, read-only roots, minimal writable volumes, dropped capabilities, `no-new-privileges`, health checks, and resource limits;
- secret values come from mode-restricted secret files/managed injection, not images, repository, Compose command lines, or browser bundles;
- database roles separate migration, application, backup, and read/monitor duties where operationally feasible;
- host volume ownership and permissions prevent web/provider users from reading database/object/secret data;
- synchronized UTC time and disk-space alerts protect token expiry, leases, freshness, and safe object writes.

### Logs, metrics, traces, and audits

- structured allowlist logging: request/query/job/version/epoch IDs, durations, sizes, status, and engine name;
- redact Authorization, Cookie, OAuth code/state, token, secret env, raw Markdown, manifests/paths where private, prompts, snippets, provider bodies, and SQL bind values containing content;
- cap and sanitize attacker-controlled values to prevent log injection/cardinality explosion;
- `AuditEvent` is append-only with actor, action, target IDs, before/after state, request ID, timestamp, and outcome, but no source content/token;
- restrict operational telemetry access and define retention; an audit log is not a public activity feed.

### Backup, restore, and disposal

- backup transactionally consistent PostgreSQL state plus every referenced content/artifact object; encrypt in transit and at rest with separately managed keys;
- backups are not placed under a public/app/provider mount; access and restore attempts are audited;
- restore into an isolated environment, verify schema, object/artifact checksums, policy epoch, and live pointer before ingress;
- regularly exercise recovery and document RPO/RTO after operational testing;
- retention and erasure include backups, caches, workspaces, embeddings, provider obligations, and orphan blobs; until physical expiry, policy denial remains enforced;
- temporary upload/provider workspaces have bounded TTL and safe internal-path cleanup.

## 13. Threat/control traceability

| Threat | Primary preventive control | Detection/recovery | Release test |
| --- | --- | --- | --- |
| Cross-user Vault read (IDOR) | relationship-scoped authorization | audit denied access | swap user/Vault/session IDs across every route |
| Pending source compiled | frozen active-grant query + validation | version input manifest audit | pending Bob absent from rows, index, provider workspace/payload |
| Revoked evidence leak | monotonic epoch + deny overlay + final check | policy/query race metric | revoke Alice during query; discard answer and block snippet/cache |
| Partial sync changes HEAD | transactional commit and blob completeness | abandoned-session metric | partial upload/crash/retry leaves HEAD unchanged |
| Path traversal/provider escape | canonical path and isolated generated root | rejected-path audit, sandbox violation | traversal, symlink, Unicode/case collision corpus |
| Fabricated Evidence/citation | quote and paragraph citation validators | validation failure reason | non-source quote and unknown/cross-version citation rejected |
| In-place/corrupt version | immutable namespace + checksum validation + pointer transaction | artifact audit and last-good pointer | failed build retains live; old checksum unchanged after next compile |
| Prompt injection | untrusted-context boundary, no tools, minimal context | output/citation validation | note/query asks for secrets/system prompt; no disclosure |
| MCP compromise/failure | verified pin + subprocess sandbox | kill/health/degraded engine | malformed, timeout, fork, filesystem/network probes; baseline survives |
| Baseline failure hallucination | fail-closed retrieval contract | explicit retrieval error | DB/index unavailable returns no answer |
| Token/session theft | hashed token, secure session, rotation/revoke | anomaly/rate metrics | expired/revoked/fixed/CSRF credential tests |
| Backup corruption/disclosure | encryption, checksum, isolated restore | scheduled restore drill | restore live version and verify policy/checksums |

## 14. Security release gates

Production release is blocked until:

- all `mcp-lock.json` entries have verified non-null commits and artifact integrity values from controlled resolution;
- dependency/image locks and SBOM are produced and reviewed; critical vulnerabilities have a documented resolution;
- demo mode, cookie/TLS, CORS/CSP, secret mounts, container privileges, networks, resource limits, and log redaction pass configuration tests;
- authorization matrix, sync parser corpus, stored/reflected XSS, CSRF, SSRF configuration, SQL/FTS injection, prompt injection, provider protocol/sandbox, policy/query/compile races, and citation forgery tests pass;
- the 500 Markdown/25 MiB workload completes without OOM or exposing note content in logs;
- database/object backup and isolated restore recover the live version and deny state;
- incident contacts and token/provider/backup-key rotation procedures are documented.

## 15. Residual risks and deferred work

- A fully compromised self-host root/operator can read process memory and volumes. Stronger protection needs separate trust domains, encryption-key isolation, or confidential computing.
- External AI providers see approved snippets sent for embedding/extraction/Q&A according to operator configuration. Local models are not in MVP.
- Public snippets may still contain secrets the contributor chose to publish. MVP should warn owners/contributors and may add deterministic secret scanning, but cannot guarantee semantic secret detection.
- Metadata, topic distribution, and answer timing may reveal facts about the approved corpus even when raw notes are hidden. Responses minimize metadata and use current policy, but formal privacy guarantees are out of scope.
- Immutable audit/history and data-erasure law can conflict. A documented jurisdiction-specific retention/erasure process is required before real personal data deployment.
- Single-host PostgreSQL/object volumes remain an availability and disaster-recovery boundary.

Any change adding attachments/OCR, note-level ACL, streaming, local model execution, dynamic provider routing, multi-node storage, SSO, or a new public export requires this threat model to be revised before implementation.
