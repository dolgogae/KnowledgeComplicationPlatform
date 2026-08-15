import { describe, expect, it, vi } from "vitest";

import {
  ApiError,
  GroupBrainApiClient,
  IdempotencyConflictError,
  RebaseRequiredError,
  type HttpResponse,
  type HttpTransport,
} from "./api";
import { runSync } from "./service";
import type { ManifestSnapshot, StoredSyncState } from "./types";

const hash = "a".repeat(64);
const manifest: ManifestSnapshot = {
  version: 1,
  sha256: "b".repeat(64),
  files: [{ path: "note.md", sha256: hash, size: 4 }],
  totalBytes: 4,
};
const revision = {
  id: "revision-1",
  vaultId: "vault-1",
  manifestSha256: manifest.sha256,
  fileCount: 1,
  totalBytes: 4,
  createdAt: "2026-01-01T00:00:00Z",
};

function queueTransport(responses: Array<HttpResponse | Error>): HttpTransport {
  return vi.fn(async () => {
    const response = responses.shift();
    if (response instanceof Error) throw response;
    if (!response) throw new Error("No fake response queued");
    return response;
  });
}

describe("sync API behavior", () => {
  it("short-circuits an identical server HEAD without a new session or upload", async () => {
    const transport = queueTransport([{ status: 200, json: { vaultId: "vault-1", revision } }]);
    const client = new GroupBrainApiClient("https://brain.test", "token", transport);
    const previous: StoredSyncState = {
      revisionId: revision.id,
      manifest,
      syncedAt: "2026-01-01T00:00:00Z",
    };

    const result = await runSync({
      client,
      vaultId: "vault-1",
      scan: { manifest, readByHash: vi.fn() },
      previous,
    });

    expect(result.unchanged).toBe(true);
    expect(result.created).toBe(false);
    expect(transport).toHaveBeenCalledTimes(1);
  });

  it("uploads only the hashes required by the server", async () => {
    const responses: HttpResponse[] = [
      { status: 200, json: { vaultId: "vault-1", revision: null } },
      {
        status: 201,
        json: {
          id: "session-1",
          vaultId: "vault-1",
          state: "OPEN",
          manifestSha256: manifest.sha256,
          requiredHashes: [hash],
          delta: [{ path: "note.md", previousPath: null, kind: "add", sha256: hash }],
          expiresAt: "2026-01-01T01:00:00Z",
        },
      },
      { status: 204 },
      { status: 200, json: { created: true, revision, compileQueued: false } },
    ];
    const transport = queueTransport(responses);
    const readByHash = vi.fn(async () => new TextEncoder().encode("note"));
    const client = new GroupBrainApiClient("https://brain.test/v1", "token", transport);

    const result = await runSync({ client, vaultId: "vault-1", scan: { manifest, readByHash } });

    expect(result.created).toBe(true);
    expect(readByHash).toHaveBeenCalledOnce();
    expect(readByHash).toHaveBeenCalledWith(hash);
    expect(transport).toHaveBeenCalledTimes(4);
    const requests = vi.mocked(transport).mock.calls.map(([request]) => request);
    expect(requests[1].headers["Idempotency-Key"]).toContain(manifest.sha256);
    expect(requests[2].url).toContain(`/files/${hash}`);
  });

  it("retries a transient upload with exponential bounded backoff", async () => {
    const transport = queueTransport([
      { status: 503, json: { error: { code: "SERVICE_UNAVAILABLE", message: "later" } } },
      { status: 204 },
    ]);
    const sleep = vi.fn(async (_milliseconds: number) => undefined);
    const client = new GroupBrainApiClient("https://brain.test", "token", transport, {
      maxAttempts: 3,
      baseDelayMs: 10,
      sleep,
    });

    await client.uploadFile("session-1", hash, new TextEncoder().encode("note"));

    expect(transport).toHaveBeenCalledTimes(2);
    expect(sleep).toHaveBeenCalledWith(10);
  });

  it.each([
    ["REBASE_REQUIRED", RebaseRequiredError],
    ["IDEMPOTENCY_CONFLICT", IdempotencyConflictError],
  ])("surfaces %s without retrying or writing back", async (code, ErrorType) => {
    const transport = queueTransport([
      {
        status: 409,
        json: { error: { code, message: "conflict", requestId: "request-1" } },
      },
    ]);
    const sleep = vi.fn(async (_milliseconds: number) => undefined);
    const client = new GroupBrainApiClient("https://brain.test", "token", transport, { sleep });

    await expect(client.createSyncSession("vault-1", null, manifest, "idempotency-key")).rejects.toBeInstanceOf(
      ErrorType,
    );
    expect(transport).toHaveBeenCalledOnce();
    expect(sleep).not.toHaveBeenCalled();
  });

  it("stops after the configured retry bound", async () => {
    const transport = queueTransport([
      new Error("offline"),
      new Error("offline"),
      new Error("offline"),
    ]);
    const sleep = vi.fn(async (_milliseconds: number) => undefined);
    const client = new GroupBrainApiClient("https://brain.test", "token", transport, {
      maxAttempts: 3,
      baseDelayMs: 5,
      sleep,
    });

    await expect(client.uploadFile("session-1", hash, new Uint8Array())).rejects.toThrow("offline");
    expect(transport).toHaveBeenCalledTimes(3);
    expect(sleep.mock.calls.map(([delay]) => delay)).toEqual([5, 10]);
  });

  it("does not retry non-transient API failures", async () => {
    const transport = queueTransport([{ status: 401, json: { error: { code: "UNAUTHORIZED", message: "bad" } } }]);
    const client = new GroupBrainApiClient("https://brain.test", "token", transport);
    await expect(client.uploadFile("session-1", hash, new Uint8Array())).rejects.toBeInstanceOf(ApiError);
    expect(transport).toHaveBeenCalledOnce();
  });
});
