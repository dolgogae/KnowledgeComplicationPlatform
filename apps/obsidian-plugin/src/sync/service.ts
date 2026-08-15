import { syncIdempotencyKey, unchangedCommit, type GroupBrainApiClient } from "./api";
import { diffManifests, type VaultScan } from "./manifest";
import type { StoredSyncState, SyncProgress, SyncResult } from "./types";

export interface RunSyncOptions {
  client: GroupBrainApiClient;
  vaultId: string;
  scan: VaultScan;
  previous?: StoredSyncState;
  onProgress?: (progress: SyncProgress) => void;
}

export async function runSync({
  client,
  vaultId,
  scan,
  previous,
  onProgress,
}: RunSyncOptions): Promise<SyncResult> {
  onProgress?.({ phase: "head", completed: 0, total: 1, message: "서버 HEAD 확인 중" });
  const head = await client.getHead(vaultId);
  onProgress?.({ phase: "head", completed: 1, total: 1, message: "서버 HEAD 확인 완료" });

  const previousFiles =
    previous && previous.revisionId === head.revision?.id ? previous.manifest.files : [];
  const localDelta = diffManifests(previousFiles, scan.manifest.files);

  if (head.revision?.manifestSha256 === scan.manifest.sha256) {
    const result = unchangedCommit(head.revision);
    onProgress?.({ phase: "done", completed: 1, total: 1, message: "이미 최신 상태입니다" });
    return { ...result, unchanged: true, delta: localDelta, manifest: scan.manifest };
  }

  onProgress?.({ phase: "session", completed: 0, total: 1, message: "동기화 세션 생성 중" });
  const session = await client.createSyncSession(
    vaultId,
    head.revision?.id ?? null,
    scan.manifest,
    syncIdempotencyKey(vaultId, head.revision?.id ?? null, scan.manifest.sha256),
  );
  onProgress?.({ phase: "session", completed: 1, total: 1, message: "동기화 세션 준비 완료" });

  const requiredHashes = [...new Set(session.requiredHashes)];
  for (const [index, sha256] of requiredHashes.entries()) {
    onProgress?.({
      phase: "upload",
      completed: index,
      total: requiredHashes.length,
      message: `변경 파일 업로드 중 ${index}/${requiredHashes.length}`,
    });
    await client.uploadFile(session.id, sha256, await scan.readByHash(sha256));
    onProgress?.({
      phase: "upload",
      completed: index + 1,
      total: requiredHashes.length,
      message: `변경 파일 업로드 중 ${index + 1}/${requiredHashes.length}`,
    });
  }

  onProgress?.({ phase: "commit", completed: 0, total: 1, message: "새 revision 확정 중" });
  const committed = await client.commitSyncSession(session.id);
  onProgress?.({ phase: "done", completed: 1, total: 1, message: "동기화 완료" });
  return {
    ...committed,
    unchanged: !committed.created,
    delta: session.delta.length > 0 ? session.delta : localDelta,
    manifest: scan.manifest,
  };
}
