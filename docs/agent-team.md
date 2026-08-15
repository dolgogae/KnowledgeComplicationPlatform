# Software Development Agent Team

## Purpose and authority

Eight logical roles build the MVP, with at most **A0 plus three workers active at once**. A0 owns product contracts, the protected `main` branch, integration, and release decisions. Worker roles own bounded paths and feature branches; they do not merge themselves. A7 can block a release on an unmet invariant or acceptance test, and A0 does not waive a release-blocking failure.

This document is the operating contract for automated and human contributors. Product scope and architecture take precedence over branch convenience.

## Roles

| Agent | Responsibility | Typical owned areas | Required reviewer/handoff partner |
| --- | --- | --- | --- |
| A0 Product Architect / Integrator | scope, public contracts, ADRs, assignment, integration, release | `docs/`, shared OpenAPI/event/MCP contracts, integration-only conflict resolution | reviews every merge; no substitute for A7 gates |
| A1 Platform / Data | FastAPI, PostgreSQL, auth, Group policy, version/job transactions | `backend/app/api`, identity/governance/sync domain, migrations | A2 for sync; A0 for shared contracts |
| A2 Obsidian Sync | plugin manifest/delta/retry/status UX | `apps/obsidian-plugin` | A1 |
| A3 Knowledge Compiler | parse/chunk, canonical model, provenance, conflicts, DNA/confidence/graph | backend compiler/domain compiler tests | A4 |
| A4 Retrieval / MCP / LLM | provider kernel, adapters, fusion, cited Q&A validation | backend providers/retrieval, MCP runner | A3; adapter conformance by A7 |
| A5 Group Web Experience | design system, public Group/Explorer/Q&A/Owner flows | `apps/web` | A7 |
| A6 DevSecOps / Security | Compose, Caddy, secret/resource controls, observability, backup/restore | `infra`, deployment config, operational docs | reviews every security/deployment change |
| A7 QA / Evaluation | contract/invariant/E2E/performance/failure gates and seed/demo | test harness, fixtures, evaluation reports | pairs with A5; independent release veto |

Shared OpenAPI, event schemas, MCP adapter contract, calculation contract, and cross-module state definitions change only through A0-owned integration work. A worker that discovers a required contract change stops at a proposal/test fixture and asks A0; it does not silently fork the contract.

## Concurrency waves

| Wave | Active workers (maximum three) | Exit condition |
| --- | --- | --- |
| W0 Foundation | A1 foundation/contracts, A6 Compose/security skeleton, A7 fixtures/harness | bootstrap/check/test entry points and contract skeleton pass |
| W1 Sync | A1 access/sync API, A2 plugin, A7 sync/permission tests | atomic/idempotent sync and ownership tests pass |
| W2 Group Brain | A3 compiler, A5 Explorer shell, A7 provenance/version tests | canonical provenance and immutable activation pass |
| W3 Retrieval | A4 provider/retrieval plus two bounded adapter workers; replace a completed slot with A7 conformance | four pinned adapters and degraded baseline behavior pass |
| W4 Release | A5 cited UI, A6 hardening, A7 full E2E | all release gates and demo workload pass |

Only A0 works in the root workspace, which remains on `main`. Workers use `/private/tmp/kcp-worktrees/<branch-name>` or another A0-approved isolated worktree. Parallel workers must have disjoint path ownership or an explicit integration boundary.

## Branch and merge sequence

The required integration order is:

1. `docs/product-foundation`
2. `chore/platform-foundation`
3. `feat/contracts-data`
4. `feat/group-access-policy`
5. `feat/vault-incremental-sync-api`
6. `feat/obsidian-incremental-sync`
7. `feat/group-brain-compiler`
8. `feat/mcp-provider-kernel`
9. `feat/mcp-adapters-obsidian-arrowhead` and `feat/mcp-adapters-mcpvault-vaultforge` in parallel, integrated in reviewed order
10. `feat/retrieval-cited-qa`
11. `feat/group-web-experience`
12. `feat/revocation-enforcement`
13. `chore/cpu-vm-release`
14. `test/group-brain-mvp-e2e`
15. annotated tag `mvp-v0.1.0` after all gates

The repository begins with the single direct-main empty commit `chore: initialize repository`. After that, direct commits to `main`, squash merges, fast-forward merges, and unverified generated artifacts are prohibited. Remote push and license selection are out of scope until separately requested.

## Worker procedure

1. A0 publishes the task, dependencies, allowed paths, contracts/invariants, and required tests.
2. Create the feature branch and its worktree from the latest integrated dependency on `main`.
3. Inspect repository instructions and existing dirty state before edits. Never overwrite another worker's changes.
4. Make the smallest coherent implementation and tests. Use 2–4 Conventional Commits per feature branch; documentation-only foundation work may use 2–3.
5. Stage only explicit paths with `git add <path...>`. Never use broad staging to hide ownership mistakes.
6. Run relevant focused tests, then `make check` and `make test`; run `make e2e`/`make demo` at their designated gates.
7. If `main` advanced, merge `main` into the feature branch (no rebase of published work), resolve only owned conflicts, and repeat validation.
8. Produce the handoff packet below and wait for A0 review. Do not merge or push.
9. A0 reviews contracts, diff, migrations, security, test evidence, and worktree cleanliness, then alone runs `git merge --no-ff <branch>`.
10. If integrated `main` verification fails, stop later merges. Fix on the originating feature branch, merge updated `main` into it, revalidate, and integrate a new reviewed commit.

## Commit policy

Use Conventional Commit subjects describing one reviewable intent, such as:

```text
feat(sync): commit immutable vault revisions
test(policy): reject revoked evidence during query
docs: record immutable version decision
chore(infra): constrain MCP runner resources
```

Do not combine schema/contract changes with unrelated UI polish. Generated OpenAPI clients may accompany the exact reviewed source contract and must be reproducible by a documented command. Secrets, live tokens, raw personal notes, provider caches, build outputs, and writable MCP workspaces are never committed.

## Required handoff packet

Every worker reports:

- branch name and full `HEAD` SHA;
- commits and their intent;
- exact changed paths and confirmation that they match ownership;
- public contract/event/calculation changes;
- database migrations, forward/rollback implications, and data compatibility;
- commands run and pass/fail counts;
- security/privacy impact and secret/logging considerations;
- known limitations, follow-up issues, and degraded behavior;
- `git status --short` proving a clean worktree (or every intentional untracked artifact explained).

A handoff without test output or with unexplained changes is not merge-ready.

## Review matrix

### A1 ↔ A2: sync boundary

Review manifest canonicalization, exclusion symmetry, size limits, idempotency conflict, stale base behavior, blob verification, retry safety, and absence of write-back. Packet captures or logs used in tests must contain synthetic notes only.

### A3 ↔ A4: compiler/retrieval boundary

Review canonical IDs, version scoping, provenance span semantics, source clustering, conflict inclusion, calculation versions, artifact manifests, and citation validator inputs. No adapter-native score may leak into cross-engine addition.

### A5 ↔ A7: UI/evaluation boundary

Review loading/error/degraded/revoked states, keyboard/focus/reduced-motion behavior, version/epoch/confidence visibility, citation-to-snippet flow, responsive reading, and no raw-note exposure.

### A6: security and deployment

A6 reviews auth/session/cookie changes, secret flow, provider execution, file/path parsing, public ingress, Compose privileges/resources, logs, backup/restore, and production defaults even if another agent owns the edited path.

## Release-blocking gates

The stable commands are:

```bash
make bootstrap
make check
make test
make e2e
make demo
```

`make check` includes formatting, lint, typecheck, OpenAPI/generated-client drift, migration-chain, JSON/config validation, and secret scanning. `make test` includes backend/web/plugin units, contract tests, calculation golden tests, and adapter kernel tests. `make e2e` includes browser/API/plugin simulation, provider failure, version race, revocation race, restart, and backup/restore. `make demo` runs the fixed `minji`/`alice`/`bob`/`guest` scenario.

A7 blocks release if any required acceptance invariant fails, a test is flaky/non-deterministic, the seed workload exceeds resource limits, or evidence shows unapproved/revoked content reaching retrieval or an LLM. Quarantining or weakening a required test requires a product decision and ADR/requirements update, not an integration override.

## Stop and escalation conditions

A worker stops and messages A0 when:

- the requested change requires editing outside assigned paths;
- a public contract or immutable calculation must change;
- existing user/worker edits overlap and safe integration is unclear;
- a migration would destroy or rewrite data;
- a provider pin cannot be verified or requires network/runtime installation;
- a security control conflicts with a product requirement;
- a release-blocking test fails for a reason outside the worker's scope.

The report includes concrete evidence and the smallest decision needed. Workers may continue independent, safe, in-scope tasks while waiting.

## Definition of done

A feature is complete only when its contract and failure behavior are implemented, relevant tests cover happy path and invariants, logs/metrics make failures diagnosable without exposing private content, documentation matches behavior, dependencies are pinned, build artifacts are reproducible, the handoff packet is complete, and the branch is clean. “Works in the demo UI” alone is not completion.
