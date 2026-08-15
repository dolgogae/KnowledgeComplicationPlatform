import { describe, expect, it } from "vitest";

import {
  MAX_FILE_BYTES,
  MAX_REVISION_BYTES,
  ManifestError,
  diffManifests,
  isSyncableMarkdownPath,
  scanVault,
} from "./manifest";
import type { LocalMarkdownFile } from "./manifest";
import type { ManifestEntry } from "./types";

const text = (value: string): Uint8Array => new TextEncoder().encode(value);
const localFile = (path: string, value: string | Uint8Array): LocalMarkdownFile => {
  const bytes = typeof value === "string" ? text(value) : value;
  return { path, size: bytes.byteLength, read: async () => bytes };
};
const entry = (path: string, sha256: string, size = 1): ManifestEntry => ({ path, sha256, size });

describe("manifest scanning", () => {
  it("produces the same sorted manifest regardless of input order", async () => {
    const first = await scanVault([localFile("z.md", "z"), localFile("a.md", "a")]);
    const second = await scanVault([localFile("a.md", "a"), localFile("z.md", "z")]);

    expect(first.manifest).toEqual(second.manifest);
    expect(first.manifest.files.map((file) => file.path)).toEqual(["a.md", "z.md"]);
    expect(diffManifests(first.manifest.files, second.manifest.files)).toEqual([]);
  });

  it("detects only a one-file modification", () => {
    const before = [entry("a.md", "a".repeat(64)), entry("b.md", "b".repeat(64))];
    const after = [entry("a.md", "a".repeat(64)), entry("b.md", "c".repeat(64), 2)];

    expect(diffManifests(before, after)).toEqual([
      { path: "b.md", previousPath: null, kind: "modify", sha256: "c".repeat(64) },
    ]);
  });

  it("recognizes a unique-hash path move as a rename", () => {
    const hash = "a".repeat(64);
    expect(diffManifests([entry("old.md", hash)], [entry("folder/new.md", hash)])).toEqual([
      { path: "folder/new.md", previousPath: "old.md", kind: "rename", sha256: hash },
    ]);
  });

  it("treats an ambiguous duplicate-hash move as add and delete", () => {
    const hash = "a".repeat(64);
    expect(
      diffManifests(
        [entry("old-a.md", hash), entry("old-b.md", hash)],
        [entry("old-b.md", hash), entry("new.md", hash)],
      ),
    ).toEqual([
      { path: "new.md", previousPath: null, kind: "add", sha256: hash },
      { path: "old-a.md", previousPath: null, kind: "delete", sha256: null },
    ]);
  });

  it("excludes hidden paths, Obsidian config, and non-Markdown files", async () => {
    expect(isSyncableMarkdownPath("notes/visible.md")).toBe(true);
    expect(isSyncableMarkdownPath(".obsidian/plugins/readme.md")).toBe(false);
    expect(isSyncableMarkdownPath("notes/.private/secret.md")).toBe(false);
    expect(isSyncableMarkdownPath("image.png")).toBe(false);
    expect(isSyncableMarkdownPath("script.sh")).toBe(false);

    const scan = await scanVault([
      localFile("notes/visible.md", "visible"),
      localFile("notes/.private/secret.md", "secret"),
      localFile("binary.png", new Uint8Array([0, 1])),
    ]);
    expect(scan.manifest.files.map((file) => file.path)).toEqual(["notes/visible.md"]);
  });

  it("rejects per-file, revision, and disguised binary limit violations", async () => {
    const oversized = { path: "large.md", size: MAX_FILE_BYTES + 1, read: async () => text("unused") };
    await expect(scanVault([oversized])).rejects.toMatchObject({ code: "FILE_TOO_LARGE" });

    const half = new Uint8Array(MAX_FILE_BYTES).fill(97);
    const many = Array.from({ length: Math.floor(MAX_REVISION_BYTES / MAX_FILE_BYTES) + 1 }, (_, index) =>
      localFile(`${index}.md`, half),
    );
    await expect(scanVault(many)).rejects.toMatchObject({
      code: "REVISION_TOO_LARGE",
    });

    await expect(
      scanVault([localFile("binary.md", new Uint8Array([65, 0, 66]))]),
    ).rejects.toMatchObject({ code: "BINARY_FILE" });
  });
});
