#!/bin/sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
REPOSITORY_ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
COMPOSE_FILE="$REPOSITORY_ROOT/docker-compose.prod.yml"
ENV_FILE=${KCP_RELEASE_ENV_FILE:-$REPOSITORY_ROOT/.env.production}
BACKUP_DIR=
APPLY=false
CONFIRMATION=
REQUIRED_CONFIRMATION=REPLACE_GROUP_BRAIN_DATA

usage() {
    echo "usage: $0 --backup-dir /absolute/directory [--apply --confirm $REQUIRED_CONFIRMATION]" >&2
    exit 2
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --backup-dir)
            [ "$#" -ge 2 ] || usage
            BACKUP_DIR=$2
            shift 2
            ;;
        --apply)
            APPLY=true
            shift
            ;;
        --confirm)
            [ "$#" -ge 2 ] || usage
            CONFIRMATION=$2
            shift 2
            ;;
        *) usage ;;
    esac
done

[ -n "$BACKUP_DIR" ] || usage
command -v python3 >/dev/null 2>&1 || { echo "python3 is required" >&2; exit 2; }
python3 "$SCRIPT_DIR/validate_release_backup.py" "$BACKUP_DIR"

echo "restore target: Compose project group-brain"
echo "validated backup: $BACKUP_DIR"
echo "replacement scope: PostgreSQL database and /var/lib/group-brain/objects"
if [ "$APPLY" != true ]; then
    echo "dry-run: validation passed; no service or data was changed"
    exit 0
fi
[ "$CONFIRMATION" = "$REQUIRED_CONFIRMATION" ] || {
    echo "refusing restore without exact confirmation token: $REQUIRED_CONFIRMATION" >&2
    exit 2
}

command -v docker >/dev/null 2>&1 || { echo "docker is required" >&2; exit 2; }
[ -f "$ENV_FILE" ] || { echo "release environment file is missing" >&2; exit 2; }
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" config --quiet
POSTGRES_DATABASE=$(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" exec -T db \
    sh -eu -c 'printf %s "$POSTGRES_DB"')
POSTGRES_USERNAME=$(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" exec -T db \
    sh -eu -c 'printf %s "$POSTGRES_USER"')
case "$POSTGRES_DATABASE" in
    ""|*[!A-Za-z0-9_]*) echo "unsafe PostgreSQL database name" >&2; exit 2 ;;
esac
case "$POSTGRES_USERNAME" in
    ""|*[!A-Za-z0-9_]*) echo "unsafe PostgreSQL user name" >&2; exit 2 ;;
esac

RESTART_REQUIRED=false
restart_services() {
    if [ "$RESTART_REQUIRED" = true ]; then
        docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" up -d api worker web caddy || true
    fi
}
trap restart_services EXIT
trap 'exit 130' HUP INT TERM

docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" stop api worker
RESTART_REQUIRED=true
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" exec -T db \
    pg_restore --exit-on-error --single-transaction --clean --if-exists \
    --no-owner --no-privileges --username "$POSTGRES_USERNAME" \
    --dbname "$POSTGRES_DATABASE" < "$BACKUP_DIR/database.dump"
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" run --rm --no-deps --entrypoint python api \
    -m app.ops.object_volume restore /var/lib/group-brain/objects \
    --confirm-path /var/lib/group-brain/objects < "$BACKUP_DIR/objects.tar.gz"
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" up -d --wait api worker web caddy
RESTART_REQUIRED=false
trap - EXIT HUP INT TERM
echo "restore complete; verify /healthz, /metrics, live version, and evidence snippets"
