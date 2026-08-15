#!/bin/sh
set -eu

host="${1:-db}"
port="${2:-5432}"
attempts="${DB_WAIT_ATTEMPTS:-60}"

i=1
while [ "$i" -le "$attempts" ]; do
  if python - "$host" "$port" <<'PY'
import socket
import sys

with socket.create_connection((sys.argv[1], int(sys.argv[2])), timeout=1):
    pass
PY
  then
    echo "Database is reachable at ${host}:${port}."
    exit 0
  fi

  echo "Waiting for database at ${host}:${port} (${i}/${attempts})..." >&2
  i=$((i + 1))
  sleep 1
done

echo "Database did not become reachable at ${host}:${port}." >&2
exit 1
