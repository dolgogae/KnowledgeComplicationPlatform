#!/bin/sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
REPOSITORY_ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
RUNTIME_ROOT=${1:-"$REPOSITORY_ROOT/providers/npm-runtime"}

if [ ! -f "$RUNTIME_ROOT/package.json" ] || [ ! -f "$RUNTIME_ROOT/package-lock.json" ]; then
  echo >&2 "provider runtime must contain the reviewed package.json and package-lock.json"
  exit 2
fi

node -e 'const major=Number(process.versions.node.split(".")[0]); process.exit(major >= 22 ? 0 : 1)' || {
  echo >&2 "Node.js 22+ is required by the pinned VaultForge runtime"
  exit 2
}

npm ci \
  --prefix "$RUNTIME_ROOT" \
  --ignore-scripts \
  --no-audit \
  --no-fund

node "$SCRIPT_DIR/verify-mcp-provider-install.mjs" "$RUNTIME_ROOT"
