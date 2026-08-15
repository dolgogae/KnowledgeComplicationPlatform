#!/bin/sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
REPOSITORY_ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
COMPOSE_FILE="$REPOSITORY_ROOT/docker-compose.prod.yml"
ENV_FILE=${KCP_RELEASE_ENV_FILE:-$REPOSITORY_ROOT/.env.production}
OUTPUT_DIR=
DRY_RUN=false

usage() {
    echo "usage: $0 --output-dir /absolute/new-directory [--dry-run]" >&2
    exit 2
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --output-dir)
            [ "$#" -ge 2 ] || usage
            OUTPUT_DIR=$2
            shift 2
            ;;
        --dry-run)
            DRY_RUN=true
            shift
            ;;
        *) usage ;;
    esac
done

[ -n "$OUTPUT_DIR" ] || usage
case "$OUTPUT_DIR" in
    /*) ;;
    *) echo "output directory must be absolute" >&2; exit 2 ;;
esac
[ ! -e "$OUTPUT_DIR" ] || { echo "output directory already exists" >&2; exit 2; }
OUTPUT_PARENT=$(dirname -- "$OUTPUT_DIR")
OUTPUT_NAME=$(basename -- "$OUTPUT_DIR")
[ -d "$OUTPUT_PARENT" ] || { echo "output parent does not exist" >&2; exit 2; }
NORMAL_PARENT=$(CDPATH= cd -- "$OUTPUT_PARENT" && pwd -P)
[ "$OUTPUT_DIR" = "$NORMAL_PARENT/$OUTPUT_NAME" ] || {
    echo "output directory must be normalized beneath its real parent" >&2
    exit 2
}
case "$OUTPUT_NAME" in
    ""|.|..) echo "unsafe output directory name" >&2; exit 2 ;;
esac

echo "compose file: $COMPOSE_FILE"
echo "environment file: $ENV_FILE"
echo "new backup directory: $OUTPUT_DIR"
echo "payload: PostgreSQL custom dump, immutable object archive, metadata, SHA-256 manifest"
if [ "$DRY_RUN" = true ]; then
    echo "dry-run: no directory or container state was changed"
    exit 0
fi

command -v docker >/dev/null 2>&1 || { echo "docker is required" >&2; exit 2; }
command -v python3 >/dev/null 2>&1 || { echo "python3 is required" >&2; exit 2; }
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

umask 077
mkdir "$OUTPUT_DIR"
SUCCESS=false
cleanup() {
    if [ "$SUCCESS" != true ]; then
        echo "backup failed; incomplete private directory retained for inspection: $OUTPUT_DIR" >&2
    fi
}
trap cleanup EXIT
trap 'exit 130' HUP INT TERM

docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" exec -T db \
    pg_dump --format=custom --no-owner --no-privileges \
    --username "$POSTGRES_USERNAME" --dbname "$POSTGRES_DATABASE" \
    > "$OUTPUT_DIR/database.dump"
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" run --rm --no-deps --entrypoint python api \
    -m app.ops.object_volume export /var/lib/group-brain/objects \
    > "$OUTPUT_DIR/objects.tar.gz"

CREATED_AT=$(date -u +%Y-%m-%dT%H:%M:%SZ)
printf '%s\n' \
    "{\"schemaVersion\":1,\"createdAt\":\"$CREATED_AT\",\"composeProject\":\"group-brain\",\"postgresDatabase\":\"$POSTGRES_DATABASE\"}" \
    > "$OUTPUT_DIR/metadata.json"
(
    cd "$OUTPUT_DIR"
    sha256sum database.dump objects.tar.gz metadata.json > SHA256SUMS
)
python3 "$SCRIPT_DIR/validate_release_backup.py" "$OUTPUT_DIR"
SUCCESS=true
trap - EXIT HUP INT TERM
echo "backup complete: $OUTPUT_DIR"
