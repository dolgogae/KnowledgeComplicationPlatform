import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { resolve } from "node:path";

const runtimeRoot = process.argv[2];
if (!runtimeRoot) {
  throw new Error("usage: verify-mcp-provider-install.mjs <runtime-root>");
}

const expected = [
  {
    name: "MCPVault",
    path: "node_modules/@bitbonsai/mcpvault/dist/server.js",
    sha256: "22e0355aa0cd11a48d193efd87be87d5851b7bff73d53df6dc63e7306aa2d9c8",
  },
  {
    name: "VaultForge",
    path: "node_modules/@blacksmithers/vaultforge/dist/index.js",
    sha256: "657c79af4fb211d1a186c0364cce9d08f284dfabf4edc735c4208172cc2c90ef",
  },
];

for (const provider of expected) {
  const entry = resolve(runtimeRoot, provider.path);
  const content = await readFile(entry);
  const actual = createHash("sha256").update(content).digest("hex");
  if (actual !== provider.sha256) {
    throw new Error(`${provider.name} executable checksum mismatch: ${actual}`);
  }
  process.stdout.write(`${provider.name} executable verified: ${actual}\n`);
}
