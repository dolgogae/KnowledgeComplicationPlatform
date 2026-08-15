import {
  MANIFEST_VERSION,
  type FileDelta,
  type ManifestEntry,
  type ManifestSnapshot,
  type SyncProgress,
} from "./types";

export const MAX_FILE_BYTES = 2 * 1024 * 1024;
export const MAX_REVISION_BYTES = 100 * 1024 * 1024;

const encoder = new TextEncoder();
const utf8Decoder = new TextDecoder("utf-8", { fatal: true });

export type ManifestErrorCode =
  | "INVALID_PATH"
  | "DUPLICATE_PATH"
  | "BINARY_FILE"
  | "FILE_TOO_LARGE"
  | "REVISION_TOO_LARGE"
  | "FILE_CHANGED";

export class ManifestError extends Error {
  constructor(
    readonly code: ManifestErrorCode,
    message: string,
    readonly path?: string,
  ) {
    super(message);
    this.name = "ManifestError";
  }
}

export interface LocalMarkdownFile {
  path: string;
  size?: number;
  read(): Promise<Uint8Array>;
}

export interface VaultScan {
  manifest: ManifestSnapshot;
  readByHash(sha256: string): Promise<Uint8Array>;
}

function compareUtf8(left: string, right: string): number {
  const a = encoder.encode(left);
  const b = encoder.encode(right);
  const length = Math.min(a.length, b.length);
  for (let index = 0; index < length; index += 1) {
    const difference = a[index] - b[index];
    if (difference !== 0) return difference;
  }
  return a.length - b.length;
}

export function normalizeVaultPath(path: string): string {
  const normalized = path.replaceAll("\\", "/").normalize("NFC");
  const segments = normalized.split("/");
  if (
    normalized.startsWith("/") ||
    segments.length === 0 ||
    segments.some((segment) => segment === "" || segment === "." || segment === "..")
  ) {
    throw new ManifestError("INVALID_PATH", `Vault path is not a safe relative path: ${path}`, path);
  }
  return normalized;
}

export function isSyncableMarkdownPath(path: string): boolean {
  let normalized: string;
  try {
    normalized = normalizeVaultPath(path);
  } catch {
    return false;
  }

  const segments = normalized.split("/");
  if (segments.some((segment) => segment.startsWith("."))) return false;
  return normalized.toLocaleLowerCase("en-US").endsWith(".md");
}

export function assertMarkdownText(bytes: Uint8Array, path: string): void {
  if (bytes.includes(0)) {
    throw new ManifestError("BINARY_FILE", `${path} contains binary NUL bytes.`, path);
  }
  try {
    utf8Decoder.decode(bytes);
  } catch {
    throw new ManifestError("BINARY_FILE", `${path} is not valid UTF-8 Markdown.`, path);
  }
}

export async function sha256Hex(bytes: Uint8Array): Promise<string> {
  const digest = await globalThis.crypto.subtle.digest("SHA-256", Uint8Array.from(bytes).buffer);
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

export function serializeManifest(entries: readonly ManifestEntry[]): Uint8Array {
  return encoder.encode(
    JSON.stringify({
      version: MANIFEST_VERSION,
      files: entries.map(({ path, sha256, size }) => ({ path, sha256, size })),
    }),
  );
}

export async function createManifest(entries: ManifestEntry[]): Promise<ManifestSnapshot> {
  const files = [...entries].sort((left, right) => compareUtf8(left.path, right.path));
  const totalBytes = files.reduce((total, file) => total + file.size, 0);
  if (totalBytes > MAX_REVISION_BYTES) {
    throw new ManifestError(
      "REVISION_TOO_LARGE",
      `Vault revision is ${totalBytes} bytes; the limit is ${MAX_REVISION_BYTES} bytes.`,
    );
  }
  return {
    version: MANIFEST_VERSION,
    sha256: await sha256Hex(serializeManifest(files)),
    files,
    totalBytes,
  };
}

export async function scanVault(
  localFiles: readonly LocalMarkdownFile[],
  onProgress?: (progress: SyncProgress) => void,
): Promise<VaultScan> {
  const candidates = localFiles
    .filter((file) => isSyncableMarkdownPath(file.path))
    .map((file) => ({ ...file, normalizedPath: normalizeVaultPath(file.path) }))
    .sort((left, right) => compareUtf8(left.normalizedPath, right.normalizedPath));

  const entries: ManifestEntry[] = [];
  const sourceByHash = new Map<string, LocalMarkdownFile>();
  const seenPaths = new Set<string>();
  let totalBytes = 0;

  for (const [index, file] of candidates.entries()) {
    if (seenPaths.has(file.normalizedPath)) {
      throw new ManifestError("DUPLICATE_PATH", `Duplicate normalized path: ${file.normalizedPath}`, file.path);
    }
    seenPaths.add(file.normalizedPath);

    if (file.size !== undefined && file.size > MAX_FILE_BYTES) {
      throw new ManifestError(
        "FILE_TOO_LARGE",
        `${file.normalizedPath} is ${file.size} bytes; the limit is ${MAX_FILE_BYTES} bytes.`,
        file.path,
      );
    }

    const bytes = await file.read();
    if (bytes.byteLength > MAX_FILE_BYTES) {
      throw new ManifestError(
        "FILE_TOO_LARGE",
        `${file.normalizedPath} is ${bytes.byteLength} bytes; the limit is ${MAX_FILE_BYTES} bytes.`,
        file.path,
      );
    }
    assertMarkdownText(bytes, file.normalizedPath);
    totalBytes += bytes.byteLength;
    if (totalBytes > MAX_REVISION_BYTES) {
      throw new ManifestError(
        "REVISION_TOO_LARGE",
        `Vault revision exceeds the ${MAX_REVISION_BYTES} byte limit.`,
      );
    }

    const sha256 = await sha256Hex(bytes);
    entries.push({ path: file.normalizedPath, sha256, size: bytes.byteLength });
    if (!sourceByHash.has(sha256)) sourceByHash.set(sha256, file);
    onProgress?.({
      phase: "scan",
      completed: index + 1,
      total: candidates.length,
      message: `Markdown 검사 중 ${index + 1}/${candidates.length}`,
    });
  }

  const manifest = await createManifest(entries);
  return {
    manifest,
    async readByHash(sha256: string): Promise<Uint8Array> {
      const source = sourceByHash.get(sha256);
      if (!source) throw new ManifestError("FILE_CHANGED", `No local file matches required hash ${sha256}.`);
      const bytes = await source.read();
      if (bytes.byteLength > MAX_FILE_BYTES) {
        throw new ManifestError("FILE_CHANGED", `${source.path} changed after the manifest scan.`, source.path);
      }
      assertMarkdownText(bytes, source.path);
      if ((await sha256Hex(bytes)) !== sha256) {
        throw new ManifestError("FILE_CHANGED", `${source.path} changed after the manifest scan.`, source.path);
      }
      return bytes;
    },
  };
}

function countHashes(entries: readonly ManifestEntry[]): Map<string, number> {
  const counts = new Map<string, number>();
  for (const entry of entries) counts.set(entry.sha256, (counts.get(entry.sha256) ?? 0) + 1);
  return counts;
}

export function diffManifests(
  previous: readonly ManifestEntry[],
  current: readonly ManifestEntry[],
): FileDelta[] {
  const previousByPath = new Map(previous.map((entry) => [entry.path, entry]));
  const currentByPath = new Map(current.map((entry) => [entry.path, entry]));
  const previousHashCount = countHashes(previous);
  const currentHashCount = countHashes(current);
  const removed = new Map(
    previous.filter((entry) => !currentByPath.has(entry.path)).map((entry) => [entry.path, entry]),
  );
  const added = new Map(
    current.filter((entry) => !previousByPath.has(entry.path)).map((entry) => [entry.path, entry]),
  );
  const deltas: FileDelta[] = [];

  for (const entry of current) {
    const old = previousByPath.get(entry.path);
    if (old && old.sha256 !== entry.sha256) {
      deltas.push({ path: entry.path, previousPath: null, kind: "modify", sha256: entry.sha256 });
    }
  }

  for (const [newPath, entry] of [...added]) {
    if (currentHashCount.get(entry.sha256) !== 1 || previousHashCount.get(entry.sha256) !== 1) continue;
    const old = [...removed.values()].find((candidate) => candidate.sha256 === entry.sha256);
    if (!old) continue;
    deltas.push({ path: newPath, previousPath: old.path, kind: "rename", sha256: entry.sha256 });
    added.delete(newPath);
    removed.delete(old.path);
  }

  for (const entry of added.values()) {
    deltas.push({ path: entry.path, previousPath: null, kind: "add", sha256: entry.sha256 });
  }
  for (const entry of removed.values()) {
    deltas.push({ path: entry.path, previousPath: null, kind: "delete", sha256: null });
  }

  return deltas.sort((left, right) => compareUtf8(left.path, right.path) || left.kind.localeCompare(right.kind));
}
