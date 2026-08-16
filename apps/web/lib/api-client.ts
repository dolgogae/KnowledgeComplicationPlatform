import type {
  ContributionView,
  ErrorResponse,
  EvidenceSnippet,
  GroupSummary,
  GroupVersionView,
  KnowledgeDna,
  MembershipState,
  MembershipView,
  QueryRequest,
  QueryResponse,
  SessionView,
  VaultRevisionView,
  VaultView,
} from "@group-brain/contracts";

type Fetch = typeof fetch;

export interface GroupDetailResponse extends GroupSummary {
  owner: SessionView["user"];
  knowledgeDna: KnowledgeDna;
}

export interface ExplorerResponse {
  versionId: string;
  policyEpoch: number;
  knowledgeDna: KnowledgeDna;
  health: {
    score: number;
    provenanceCompleteness: number;
    extractionCoverage: number;
    sourceDiversity: number;
    freshness: number;
    consistency: number;
  };
  entities: Array<{ id: string; name: string; type: string }>;
  claims: Array<{
    id: string;
    subject: string;
    predicate: string;
    object: string;
    confidence: number;
    conflictSetId: string | null;
    evidenceIds: string[];
  }>;
}

export interface PersonalTokenCreated {
  id: string;
  name: string;
  token: string;
  tokenPrefix: string;
  createdAt: string;
  expiresAt: string | null;
}

export interface VaultHeadResponse {
  vaultId: string;
  revision: VaultRevisionView | null;
}

export interface ApiClientOptions {
  baseUrl?: string;
  fetcher?: Fetch;
}

function normalizeBaseUrl(baseUrl: string): string {
  const trimmed = baseUrl.trim();
  if (!trimmed || trimmed === "/") return "";
  return trimmed.replace(/\/+$/, "");
}

export function publicApiBaseUrl(): string {
  return normalizeBaseUrl(process.env.NEXT_PUBLIC_API_BASE_URL ?? "");
}

export function serverApiBaseUrl(): string {
  return normalizeBaseUrl(process.env.KCP_INTERNAL_API_BASE_URL ?? "http://localhost:8000");
}

function defaultApiBaseUrl(): string {
  return typeof window === "undefined" ? serverApiBaseUrl() : publicApiBaseUrl();
}

export class ApiClientError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;

  constructor(message: string, status: number, code = "HTTP_ERROR", requestId: string | null = null) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }
}

async function errorFromResponse(response: Response): Promise<ApiClientError> {
  let payload: ErrorResponse | null = null;
  try {
    payload = (await response.json()) as ErrorResponse;
  } catch {
    // Non-JSON proxy and gateway errors still retain their HTTP status.
  }
  const error = payload?.error;
  return new ApiClientError(
    error?.message ?? `Group Brain API 요청에 실패했습니다. (HTTP ${response.status})`,
    response.status,
    error?.code,
    error?.requestId ?? response.headers.get("x-request-id"),
  );
}

export class GroupBrainApiClient {
  private readonly baseUrl: string;
  private readonly fetcher: Fetch;

  constructor(options: ApiClientOptions = {}) {
    this.baseUrl = normalizeBaseUrl(options.baseUrl ?? defaultApiBaseUrl());
    this.fetcher = options.fetcher ?? fetch;
  }

  githubLoginUrl(returnTo = "/"): string {
    const safeReturnTo = returnTo.startsWith("/") && !returnTo.startsWith("//") ? returnTo : "/";
    return `${this.baseUrl}/v1/auth/github/start?returnTo=${encodeURIComponent(safeReturnTo)}`;
  }

  private async request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const headers = new Headers(init.headers);
    headers.set("Accept", "application/json");
    if (init.body !== undefined && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    const response = await this.fetcher(`${this.baseUrl}${path}`, {
      ...init,
      headers,
      credentials: "include",
    });
    if (!response.ok) throw await errorFromResponse(response);
    if (response.status === 204) return undefined as T;
    return (await response.json()) as T;
  }

  listGroups(limit = 20): Promise<{ items: GroupSummary[]; nextCursor: string | null }> {
    return this.request(`/v1/groups?limit=${Math.max(1, Math.min(100, Math.trunc(limit)))}`);
  }

  getGroup(slug: string): Promise<GroupDetailResponse> {
    return this.request(`/v1/groups/${encodeURIComponent(slug)}`);
  }

  exploreGroup(slug: string, versionId?: string): Promise<ExplorerResponse> {
    const query = versionId ? `?versionId=${encodeURIComponent(versionId)}` : "";
    return this.request(`/v1/groups/${encodeURIComponent(slug)}/explorer${query}`);
  }

  queryGroup(slug: string, command: QueryRequest): Promise<QueryResponse> {
    return this.request(`/v1/groups/${encodeURIComponent(slug)}/query`, {
      method: "POST",
      body: JSON.stringify(command),
    });
  }

  getEvidence(slug: string, evidenceId: string, versionId?: string): Promise<EvidenceSnippet> {
    const query = versionId ? `?versionId=${encodeURIComponent(versionId)}` : "";
    return this.request(
      `/v1/groups/${encodeURIComponent(slug)}/evidence/${encodeURIComponent(evidenceId)}${query}`,
    );
  }

  loginDemo(username: "minji" | "alice" | "bob" | "guest"): Promise<SessionView> {
    return this.request("/v1/auth/demo", { method: "POST", body: JSON.stringify({ username }) });
  }

  createPersonalToken(name: string): Promise<PersonalTokenCreated> {
    return this.request("/v1/personal-tokens", {
      method: "POST",
      body: JSON.stringify({ name, expiresAt: null }),
    });
  }

  createVault(alias: string): Promise<VaultView> {
    return this.request("/v1/vaults", { method: "POST", body: JSON.stringify({ alias }) });
  }

  getVaultHead(vaultId: string): Promise<VaultHeadResponse> {
    return this.request(`/v1/vaults/${encodeURIComponent(vaultId)}/head`);
  }

  listMemberships(slug: string, state?: MembershipState): Promise<{ items: MembershipView[] }> {
    const query = state ? `?state=${state}` : "";
    return this.request(`/v1/groups/${encodeURIComponent(slug)}/memberships${query}`);
  }

  requestMembership(slug: string, message = ""): Promise<MembershipView> {
    return this.request(`/v1/groups/${encodeURIComponent(slug)}/memberships`, {
      method: "POST",
      body: JSON.stringify({ message }),
    });
  }

  listContributions(slug: string, state?: ContributionView["state"]): Promise<{ items: ContributionView[] }> {
    const query = state ? `?state=${state}` : "";
    return this.request(`/v1/groups/${encodeURIComponent(slug)}/contributions${query}`);
  }

  requestContribution(slug: string, vaultId: string, message = ""): Promise<ContributionView> {
    return this.request(`/v1/groups/${encodeURIComponent(slug)}/contributions`, {
      method: "POST",
      body: JSON.stringify({ vaultId, message }),
    });
  }

  listVersions(slug: string): Promise<{ items: GroupVersionView[]; nextCursor: string | null }> {
    return this.request(`/v1/groups/${encodeURIComponent(slug)}/versions`);
  }

  decideMembership(slug: string, id: string, action: "approve" | "reject" | "revoke"): Promise<MembershipView> {
    return this.request(
      `/v1/groups/${encodeURIComponent(slug)}/memberships/${encodeURIComponent(id)}/${action}`,
      { method: "POST" },
    );
  }

  decideContribution(slug: string, id: string, action: "approve" | "pause" | "revoke"): Promise<ContributionView> {
    return this.request(
      `/v1/groups/${encodeURIComponent(slug)}/contributions/${encodeURIComponent(id)}/${action}`,
      { method: "POST" },
    );
  }
}

export const backendApi = new GroupBrainApiClient();
