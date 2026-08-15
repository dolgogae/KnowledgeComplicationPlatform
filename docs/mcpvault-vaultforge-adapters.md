# MCPVault and VaultForge adapter verification

This document records the evidence and fail-closed boundary for the two npm-backed MCP
providers used by the Group Brain compiler. It is not an instruction to use `npx` at runtime.

## Verified artifacts

Verification was performed on 2026-08-15 against the official npm registry and upstream GitHub
repositories.

| Provider | Exact package | Git evidence | Registry SRI | Executable SHA-256 |
| --- | --- | --- | --- | --- |
| MCPVault | `@bitbonsai/mcpvault@0.15.0` | npm `gitHead` `cceee7cf3e8c6c3969080fc54f0d52c881895f29` | `sha512-5Fc1//j7MI8mWJ/X4oQM+rHw0fdzeYcSM8AZPSevLWO3GNEYMNYpHK4cl12PFDoJSVtBqHg6YbfuFkETZq73Zw==` | `dist/server.js`: `22e0355aa0cd11a48d193efd87be87d5851b7bff73d53df6dc63e7306aa2d9c8` |
| VaultForge | `@blacksmithers/vaultforge@1.0.3` | official `v1.0.3` and npm `gitHead` both resolve to `3aeed5aff09b8fac06e4033df494d98e37d7188f` | `sha512-GRRqvi2w+W1uOTiJpRKG4QJrazXIlqqpcZuU2vZmM9Z4fVvrMj0ZABZoAHS+gBrC6ckARhzx/yfzN7Ld7rzO/w==` | `dist/index.js`: `657c79af4fb211d1a186c0364cce9d08f284dfabf4edc735c4208172cc2c90ef` |

The downloaded tarball SHA-256 values are respectively
`7b4c7d02a8d8a1443292328126251f0bafaac392be2147e734b705159f58af5a` and
`7de787a9dd657b63c48cef55e95db57156148734f6353b708f0f9a177699399a`.
The npm SHA-1 values also matched the registry records. The exact dependency closure and every
transitive integrity value are committed in `providers/npm-runtime/package-lock.json`.
`npm audit --omit=dev` reported zero known vulnerabilities for this exact dependency closure on the
verification date.

MCPVault has no observed `0.15.0` or `v0.15.0` Git tag. Its lock therefore deliberately records a
null tag and the npm package's `gitHead`; it does not invent a release tag. The exact npm artifact
is verified and runnable, while tag-based source-release provenance remains unavailable upstream.

Official sources:

- <https://github.com/bitbonsai/mcpvault>
- <https://registry.npmjs.org/@bitbonsai%2Fmcpvault/0.15.0>
- <https://github.com/blacksmithers/vaultforge/tree/v1.0.3>
- <https://registry.npmjs.org/@blacksmithers%2Fvaultforge/1.0.3>

## Controlled installation

Run `scripts/install-mcp-providers.sh`. It uses `npm ci`, the committed lockfile, exact top-level
versions, `--ignore-scripts`, and no runtime package launcher. It then hashes the installed entry
files and rejects either installation if it differs from `mcp-lock.json`.

Production process descriptors use an absolute Node executable and absolute installed entry file.
`latest`, `npx`, `npx -y`, install hooks, and shell launchers are not part of provider execution.

## Runtime boundary

Both adapters speak native newline-framed MCP over stdio:

1. `initialize` with protocol `2024-11-05`;
2. `notifications/initialized`;
3. `tools/list` conformance check;
4. an exact read/search tool invocation.

MCPVault is launched with `--read-only` and only `search_notes` is called. VaultForge 1.0.3 has no
read-only CLI mode, so it receives only its own writable, disposable copy of the frozen approved
Vault. The adapter invokes `search_reindex` during build and `smart_search` during retrieval. It
never invokes VaultForge write, rename, delete, canvas, batch, or suggestion tools. Search verifies
the complete workspace checksum before and after invocation; unexpected mutation fails the engine.

Every workspace must contain `.group-brain/chunk-manifest.json`:

```json
{
  "manifestVersion": 1,
  "groupVersionId": "00000000-0000-0000-0000-000000000000",
  "files": [
    {
      "path": "runtime.md",
      "chunks": [
        {
          "chunkId": "00000000-0000-0000-0000-000000000001",
          "lineStart": 1,
          "lineEnd": 20
        }
      ]
    }
  ]
}
```

The manifest is version-pinned, bounded, path-safe, and contains no note text. MCPVault's line
number selects the matching chunk span. VaultForge returns file-level BM25 hits without line
positions, so all manifest chunks for that file become same-rank candidates for downstream fusion
and reranking. An unknown path, unsafe path, invalid chunk ID, duplicate chunk ID, or wrong Group
version rejects the entire provider response.

Provider excerpt, snippet, URI, tag, and full-content fields are discarded. The portable result is
limited to `chunkId`, engine-local score and kind, deterministic adapter rank, a path-only match
reason, and latency. Provider output is candidate evidence only; it is never a citation or public
raw-note response by itself.

## Degraded and unsupported cases

- Missing package, checksum mismatch, missing tool, malformed native MCP response, absent manifest,
  cross-version manifest, provider timeout, or artifact mutation fails closed and lets the kernel
  report that engine as degraded.
- VaultForge's file-level results cannot identify the exact best chunk. This adapter intentionally
  favors safe recall and delegates chunk discrimination to Group Brain's version-pinned reranker.
- MCPVault's missing Git release tag is an upstream provenance limitation. The npm artifact remains
  pinned to its registry integrity and `gitHead`; deployments requiring a signed/tagged source
  release must leave MCPVault disabled.
- Both providers receive approved Group-version source copies because their lexical engines require
  Markdown files. The copies remain private compiler artifacts and are never served as public raw
  notes.
