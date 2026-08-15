# Pinned lexical MCP providers

The MVP adapters use only lexical search. They never call a provider semantic or hybrid tool and
never return native note bodies or previews. Native note-level/path-level hits are mapped through
the frozen Vault's `.group-brain/chunk-manifest.json` manifest to canonical Group Brain chunk IDs.

## Verified source identities

Both release refs are annotated tags, so their tag-object IDs and peeled source commits differ.

| Provider | Tag | Tag object | Peeled source commit | Lexical surface |
| --- | --- | --- | --- | --- |
| obsidian-mcp | `v2.3.2` | `a89817009cee7388bdeabf9ef5a8e8fb84726772` | `be70c6cc6ca6d1602973aa25a915a0722c9727bd` | `search_text` using Tantivy BM25 |
| Arrowhead | `v0.11.6` | `afcb15e92819338e6e30f7034918d94c1936886a` | `a42d09ecb453d6c43bfae0c71de54e149fe48d79` | `search_fts` using SQLite FTS5 |

The obsidian adapter forces `OBSIDIAN_EMBEDDINGS=false`, `OBSIDIAN_WATCH=false`,
`OBSIDIAN_TANTIVY=true`, and exposes only `search_text` plus `vault_info`. Arrowhead's MCP FTS
handler requires its daemon, so the adapter owns an isolated `arrowheadd --embedding-model none`
process, waits for the initial index to become idle, and terminates it with the artifact session.

## Controlled build and lock update

Rust 1.88 or newer is required because Arrowhead v0.11.6 declares Rust 1.88. Build into an
absolute, access-controlled cache and write evidence outside the repository:

```sh
./scripts/install-obsidian-arrowhead-providers.sh \
  --cache /var/lib/group-brain/mcp-vendor \
  --output /var/lib/group-brain/mcp-vendor/build-evidence.json
```

The command clones the exact tags, verifies both tag-object and peeled commit IDs, builds with
`cargo build --release --locked`, installs read-only binaries, runs `--version` smoke tests, and
computes SHA-256 checksums. Binary hashes are target/toolchain-specific and are therefore not
pre-filled in the repository.

After a human license/security review, repeat with `--attest-license-security-review`, then apply
the evidence:

```sh
python3.12 scripts/verify_mcp_lock_update.py \
  --evidence /var/lib/group-brain/mcp-vendor/build-evidence.json \
  --lock mcp-lock.json
```

The verifier re-hashes every installed binary and only modifies the `obsidian-mcp` and
`arrowhead` entries. Until this target-specific process completes, both entries remain
`verified=false` and the runtime kernel refuses to launch them.
