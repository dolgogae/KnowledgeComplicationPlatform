export const MANIFEST_VERSION = 1 as const;

export interface ManifestEntry {
  path: string;
  sha256: string;
  size: number;
}

export interface ManifestSnapshot {
  version: typeof MANIFEST_VERSION;
  sha256: string;
  files: ManifestEntry[];
  totalBytes: number;
}

export interface StoredSyncState {
  revisionId: string;
  manifest: ManifestSnapshot;
  syncedAt: string;
}

export interface FileDelta {
  path: string;
  previousPath: string | null;
  kind: "add" | "modify" | "delete" | "rename";
  sha256: string | null;
}

export interface VaultRevision {
  id: string;
  vaultId: string;
  parentRevisionId?: string | null;
  manifestSha256: string;
  fileCount: number;
  totalBytes: number;
  createdAt: string;
}

export interface VaultHead {
  vaultId: string;
  revision: VaultRevision | null;
}

export interface SyncSession {
  id: string;
  vaultId: string;
  state: "OPEN" | "COMMITTED" | "ABORTED" | "EXPIRED";
  manifestSha256: string;
  requiredHashes: string[];
  delta: FileDelta[];
  expiresAt: string;
}

export interface SyncCommitResult {
  created: boolean;
  revision: VaultRevision;
  compileQueued: boolean;
}

export type SyncPhase = "scan" | "head" | "session" | "upload" | "commit" | "done";

export interface SyncProgress {
  phase: SyncPhase;
  completed: number;
  total: number;
  message: string;
}

export interface SyncResult extends SyncCommitResult {
  unchanged: boolean;
  delta: FileDelta[];
  manifest: ManifestSnapshot;
}
