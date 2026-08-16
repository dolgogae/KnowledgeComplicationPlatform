#!/bin/sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
REPOSITORY_ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
PYTHON=${PYTHON:-python3.12}

cd "$REPOSITORY_ROOT"
PYTHONPATH="$REPOSITORY_ROOT/backend${PYTHONPATH:+:$PYTHONPATH}" \
  exec "$PYTHON" -m app.e2e --json
