import type {
  ManifestSnapshot,
  SyncCommitResult,
  SyncSession,
  VaultHead,
  VaultRevision,
} from "./types";

export interface HttpRequest {
  method: "GET" | "POST" | "PUT";
  url: string;
  headers: Record<string, string>;
  body?: string | ArrayBuffer;
}

export interface HttpResponse {
  status: number;
  json?: unknown;
  text?: string;
}

export type HttpTransport = (request: HttpRequest) => Promise<HttpResponse>;
export type Sleep = (milliseconds: number) => Promise<void>;

export interface RetryOptions {
  maxAttempts?: number;
  baseDelayMs?: number;
  sleep?: Sleep;
}

const defaultSleep: Sleep = (milliseconds) =>
  new Promise((resolve) => globalThis.setTimeout(resolve, milliseconds));

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly requestId?: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export class RebaseRequiredError extends ApiError {
  constructor(message: string, requestId?: string) {
    super(409, "REBASE_REQUIRED", message, requestId);
    this.name = "RebaseRequiredError";
  }
}

export class IdempotencyConflictError extends ApiError {
  constructor(message: string, requestId?: string) {
    super(409, "IDEMPOTENCY_CONFLICT", message, requestId);
    this.name = "IdempotencyConflictError";
  }
}

function apiRoot(baseUrl: string): string {
  const normalized = baseUrl.trim().replace(/\/+$/, "");
  return normalized.endsWith("/v1") ? normalized : `${normalized}/v1`;
}

function errorFrom(response: HttpResponse): ApiError {
  const body = response.json as
    | { error?: { code?: string; message?: string; requestId?: string } }
    | undefined;
  const code = body?.error?.code ?? "HTTP_ERROR";
  const message = body?.error?.message ?? response.text ?? `HTTP ${response.status}`;
  const requestId = body?.error?.requestId;
  if (response.status === 409 && code === "REBASE_REQUIRED") {
    return new RebaseRequiredError(message, requestId);
  }
  if (response.status === 409 && code === "IDEMPOTENCY_CONFLICT") {
    return new IdempotencyConflictError(message, requestId);
  }
  return new ApiError(response.status, code, message, requestId);
}

function isTransient(error: unknown): boolean {
  if (!(error instanceof ApiError)) return true;
  return error.status === 408 || error.status === 425 || error.status === 429 || error.status >= 500;
}

export async function withRetry<T>(operation: () => Promise<T>, options: RetryOptions = {}): Promise<T> {
  const maxAttempts = options.maxAttempts ?? 3;
  const baseDelayMs = options.baseDelayMs ?? 250;
  const sleep = options.sleep ?? defaultSleep;
  let lastError: unknown;

  for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
    try {
      return await operation();
    } catch (error) {
      lastError = error;
      if (attempt === maxAttempts || !isTransient(error)) throw error;
      await sleep(baseDelayMs * 2 ** (attempt - 1));
    }
  }
  throw lastError;
}

export class GroupBrainApiClient {
  private readonly root: string;

  constructor(
    baseUrl: string,
    private readonly token: string,
    private readonly transport: HttpTransport,
    private readonly retryOptions: RetryOptions = {},
  ) {
    this.root = apiRoot(baseUrl);
  }

  async createVault(alias: string): Promise<{ id: string; alias: string; createdAt: string }> {
    return this.jsonRequest("POST", "/vaults", { alias }, false);
  }

  async getHead(vaultId: string): Promise<VaultHead> {
    return this.jsonRequest("GET", `/vaults/${encodeURIComponent(vaultId)}/head`, undefined, true);
  }

  async createSyncSession(
    vaultId: string,
    baseRevisionId: string | null,
    manifest: ManifestSnapshot,
    idempotencyKey: string,
  ): Promise<SyncSession> {
    return this.jsonRequest(
      "POST",
      `/vaults/${encodeURIComponent(vaultId)}/sync-sessions`,
      {
        baseRevisionId,
        manifestSha256: manifest.sha256,
        files: manifest.files,
      },
      true,
      { "Idempotency-Key": idempotencyKey },
    );
  }

  async uploadFile(sessionId: string, sha256: string, bytes: Uint8Array): Promise<void> {
    await withRetry(async () => {
      const response = await this.transport({
        method: "PUT",
        url: `${this.root}/sync-sessions/${encodeURIComponent(sessionId)}/files/${sha256}`,
        headers: {
          Authorization: `Bearer ${this.token}`,
          "Content-Type": "text/markdown; charset=utf-8",
        },
        body: Uint8Array.from(bytes).buffer,
      });
      if (response.status < 200 || response.status >= 300) throw errorFrom(response);
    }, this.retryOptions);
  }

  async commitSyncSession(sessionId: string): Promise<SyncCommitResult> {
    return this.jsonRequest(
      "POST",
      `/sync-sessions/${encodeURIComponent(sessionId)}/commit`,
      undefined,
      true,
    );
  }

  private async jsonRequest<T>(
    method: "GET" | "POST",
    path: string,
    body: unknown,
    retry: boolean,
    extraHeaders: Record<string, string> = {},
  ): Promise<T> {
    const execute = async (): Promise<T> => {
      const response = await this.transport({
        method,
        url: `${this.root}${path}`,
        headers: {
          Authorization: `Bearer ${this.token}`,
          Accept: "application/json",
          ...(body === undefined ? {} : { "Content-Type": "application/json" }),
          ...extraHeaders,
        },
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      });
      if (response.status < 200 || response.status >= 300) throw errorFrom(response);
      return response.json as T;
    };
    return retry ? withRetry(execute, this.retryOptions) : execute();
  }
}

export function syncIdempotencyKey(
  vaultId: string,
  baseRevisionId: string | null,
  manifestSha256: string,
): string {
  return `gb-sync-v1:${vaultId}:${baseRevisionId ?? "initial"}:${manifestSha256}`;
}

export function unchangedCommit(revision: VaultRevision): SyncCommitResult {
  return { created: false, revision, compileQueued: false };
}
