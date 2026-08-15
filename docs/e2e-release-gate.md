# MVP E2E release gate

`scripts/demo-e2e.sh` runs the fixed `minji`, `alice`, `bob`, and `guest` scenario entirely with
deterministic fake extraction, embedding, and answer providers. It never needs an OpenAI key or a
real MCP binary. `make e2e` runs the release-gate tests, while `make demo` prints the same scenario
as a JSON handoff suitable for CI artifacts.

The gate covers Personal API token creation, plugin-shaped manifest/upload/commit calls,
idempotent unchanged sync, one-file incremental sync, Group approvals, immutable activation,
conflict-preserving cited Q&A, PostgreSQL-baseline behavior when one or all MCP providers fail,
query-time revocation, evidence denial, and Bob-only recompilation. It also generates the
500-Markdown/25-MiB workload under pytest's temporary directory; no generated seed data belongs in
the repository.

Playwright is intentionally not added because the workspace has no Playwright dependency. The
release evidence instead consists of HTTP/API E2E plus the existing Next.js production build.
Browser E2E can be added after a pinned browser/runtime dependency is approved.

Backup/restore scripts are feature-detected. If the release branch supplies a supported
`backup.sh`/`restore.sh` pair, the harness invokes only `--dry-run`; it never creates or restores a
real backup. Until those scripts are merged, the report records `not-available` without pretending
that a recovery drill passed.
