# Group Brain CPU VM operations runbook

This release profile targets one Linux x86_64 host with at least 4 vCPU, 8 GiB RAM, and 50 GiB
SSD. PostgreSQL, the API, worker/MCP runner, and web application are reachable only on the
internal Compose network. Caddy is the sole public entry point on TCP 80/443 and UDP 443.

## First deployment

Install Docker Engine with Compose v2, Git, and Python 3.12. Point the production hostname's A/AAAA
record at the VM and allow inbound 80/443. Clone a reviewed release tag, then create configuration:

```sh
cp .env.production.example .env.production
install -d -m 700 secrets
install -m 600 /secure/provisioning/postgres_password secrets/postgres_password.txt
install -m 600 /secure/provisioning/database_url secrets/database_url.txt
install -m 600 /secure/provisioning/github_client_id secrets/github_client_id.txt
install -m 600 /secure/provisioning/github_client_secret secrets/github_client_secret.txt
install -m 600 /secure/provisioning/openai_api_key secrets/openai_api_key.txt
```

The database URL file must contain the async SQLAlchemy URL using the same password as the
PostgreSQL password file. GitHub files may be empty when OAuth is disabled. The OpenAI key may be
empty only while `KCP_AI_PROVIDER=fake`. Keep `secrets/` root-owned, mode `0700`; keep each file
mode `0600`. Never place secret values in `.env.production`, Compose output, shell arguments, or
the repository.

Review the resolved configuration and start:

```sh
make release-config
make release
curl --fail --silent --show-error https://group-brain.example.com/readyz
curl --fail --silent --show-error https://group-brain.example.com/metrics
```

Compose runs the one-shot `migrate` service before either the API or worker can start. A failed
migration blocks both application processes, and the API and worker health checks verify that the
database is reachable and its `alembic_version` exactly matches the single schema head shipped in
the image. `/healthz` remains process liveness; use `/readyz` for traffic admission.

Production settings reject demo mode, insecure session cookies, and compiler concurrency other
than one even if a later Compose edit attempts to enable them. The worker is also the MCP process
runner and is capped at 2 CPU, 2 GiB memory, and 512 processes. Provider startup, query, and full
benchmark limits are respectively 30 seconds, 60 seconds, and 5 minutes. Every service has a
restart policy, health check, bounded JSON-file logs, and a PID/memory/CPU ceiling.

## Provider installation and fail-closed behavior

The release worker image installs MCPVault 0.15.0 and VaultForge 1.0.3 from their independent npm
lock with lifecycle scripts disabled, then verifies both entry-file SHA-256 values during the
image build. The packages are read-only image content; indexes and frozen writable Vault copies
live in the `provider-workspaces` volume. Never use `npx -y`, `latest`, or a host-global npm install.

obsidian-mcp and Arrowhead are target-built Rust programs. Follow
[`mcp-provider-builds.md`](mcp-provider-builds.md) on the release architecture, attest the manual
license/security review, and update the deployment lock evidence before enabling them. If an
entry is unresolved, has a mismatched checksum, times out, or cannot start, the kernel must leave
it degraded. Do not bypass that state: PostgreSQL FTS/pgvector remains the cited retrieval
baseline. A broken baseline must return a retrieval error instead of an uncited answer.

After any provider change, exercise a query and check `degradedEngines`, container JSON logs, and
the provider health records. Provider workspace content is derived and is not part of backups; it
is rebuilt from immutable Group Brain versions after recovery.

## Logs, metrics, and request tracing

API and worker application logs are newline-delimited JSON. Caddy also writes JSON access logs.
Use the returned `X-Request-ID` to correlate a response with `requestId` in API errors and the
`requestId` field in application logs:

```sh
make release-logs
curl -H 'X-Request-ID: operator-check-1' https://group-brain.example.com/healthz
```

`/metrics` uses the Prometheus text exposition format and reports process identity, request counts,
and duration count/sum by bounded route template. This MVP does not deploy a scraper or durable
metrics service. Restrict `/metrics` at the firewall or Caddy layer if operational metadata must
not be public. Docker rotates each service log after 10 MiB and retains five files; ship logs off
host when longer retention is required.

## Backup

Object blobs are content-addressed and immutable, so a PostgreSQL custom dump followed by an object
archive is recoverable even if a concurrent upload adds an unreferenced blob. Schedule backups to
an encrypted filesystem outside the repository and Docker volume storage. The destination must be
a new, normalized absolute directory:

```sh
./scripts/backup-release.sh --output-dir /srv/group-brain-backups/2026-08-15 --dry-run
make backup BACKUP_DIR=/srv/group-brain-backups/2026-08-15
python3 scripts/validate_release_backup.py /srv/group-brain-backups/2026-08-15
```

The backup contains `database.dump`, `objects.tar.gz`, `metadata.json`, and `SHA256SUMS`, all mode
private under the invoking account's umask. Copy the completed directory off-host and periodically
exercise validation and recovery on a disposable VM. Caddy certificates/config and provider
indexes are derived operational data; secret files must be backed up separately in a secret
manager.

## Restore and recovery drill

Restore replaces the database and object volume. Always take a fresh pre-restore backup and place
the site in maintenance mode first. The default command only validates checksums, PostgreSQL dump
magic, metadata, and safe tar members:

```sh
make restore BACKUP_DIR=/srv/group-brain-backups/2026-08-15
```

Only after reviewing the printed scope, run the destructive phase with the exact confirmation:

```sh
make restore-apply \
  BACKUP_DIR=/srv/group-brain-backups/2026-08-15 \
  CONFIRM=REPLACE_GROUP_BRAIN_DATA
```

The script stops API and worker writes, restores PostgreSQL in one transaction, stages and validates
the object archive before replacing object entries, then restarts services. It never touches the
PostgreSQL, Caddy, or provider volume paths directly on the host. Afterward verify `/healthz`, the
live version ID/checksum, evidence snippets, a cited query, and that revoked sources remain denied.

## Upgrade and rollback

1. Read migrations and release notes; take and validate a backup.
2. Pull or check out the reviewed immutable release tag.
3. Run `make release-config`, then `make release`; the one-shot migration must succeed before the
   API and worker are started.
4. Verify readiness, liveness, metrics, OAuth callback, sync, retrieval, and degraded
   provider reporting.
5. Keep the previous images and backup until the verification window closes.

Application rollback is performed by redeploying the previous reviewed tag. Database rollback is
not automatic: restore the pre-upgrade backup if a migration is incompatible. Never run an older
application against a schema it does not support. Compose stop/down commands must not use `-v`
unless permanent deletion of every named volume has been separately authorized.
