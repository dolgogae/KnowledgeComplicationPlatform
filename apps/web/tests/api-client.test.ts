import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { ApiClientError, GroupBrainApiClient } from "../lib/api-client.ts";

function jsonResponse(body: unknown, init: ResponseInit = {}): Response {
  return new Response(JSON.stringify(body), {
    status: init.status ?? 200,
    headers: { "content-type": "application/json", ...init.headers },
  });
}

function openApiOperations(): Set<string> {
  const source = readFileSync(
    new URL("../../../packages/contracts/openapi.yaml", import.meta.url),
    "utf8",
  );
  const operations = new Set<string>();
  let path: string | null = null;
  for (const line of source.split("\n")) {
    const pathMatch = /^  (\/[^:]+):\s*$/.exec(line);
    if (pathMatch) {
      path = pathMatch[1];
      continue;
    }
    const methodMatch = /^    (delete|get|patch|post|put):\s*$/.exec(line);
    if (path && methodMatch) operations.add(`${methodMatch[1].toUpperCase()} /v1${path}`);
  }
  return operations;
}

function contractPathMatches(contractPath: string, actualPath: string): boolean {
  const expression = contractPath
    .split(/(\{[^}]+\})/)
    .map((part) => part.startsWith("{") ? "[^/]+" : part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"))
    .join("");
  return new RegExp(`^${expression}$`).test(actualPath);
}

test("public group directory uses the configured API base and includes cookies", async () => {
  const calls: Array<{ input: RequestInfo | URL; init?: RequestInit }> = [];
  const fetcher: typeof fetch = async (input, init) => {
    calls.push({ input, init });
    return jsonResponse({ items: [], nextCursor: null });
  };
  const client = new GroupBrainApiClient({ baseUrl: "https://brain.example.kr/", fetcher });

  assert.deepEqual(await client.listGroups(500), { items: [], nextCursor: null });
  assert.equal(calls[0].input, "https://brain.example.kr/v1/groups?limit=100");
  assert.equal(calls[0].init?.credentials, "include");
  assert.equal(new Headers(calls[0].init?.headers).get("Accept"), "application/json");
});

test("query stays version-pinned and evidence lookup uses the evidence endpoint", async () => {
  const calls: Array<{ input: RequestInfo | URL; init?: RequestInit }> = [];
  const fetcher: typeof fetch = async (input, init) => {
    calls.push({ input, init });
    return jsonResponse(calls.length === 1 ? {
      versionId: "version-7",
      policyEpoch: 9,
      answer: [],
      citations: [],
      conflicts: [],
      confidence: 0,
      scoreBreakdown: { bm25: 0, semantic: 0, graph: 0, memory: 0, confidence: 0, interference: 0, rrf: 0 },
      freshness: 0,
      degradedEngines: [],
    } : {
      evidenceId: "evidence-1",
      snippet: "근거",
      vaultAlias: "alice/vault",
      path: "runtime.md",
      heading: "기준",
      lineStart: 1,
      lineEnd: 2,
      chunkId: "chunk-1",
      revisionId: "revision-1",
      revisionAt: "2026-08-16T00:00:00Z",
    });
  };
  const client = new GroupBrainApiClient({ baseUrl: "", fetcher });

  await client.queryGroup("on-prem/devops", { question: "Java?", versionId: "version-7" });
  await client.getEvidence("on-prem/devops", "evidence/1", "version-7");

  assert.equal(calls[0].input, "/v1/groups/on-prem%2Fdevops/query");
  assert.equal(calls[0].init?.method, "POST");
  assert.deepEqual(JSON.parse(String(calls[0].init?.body)), { question: "Java?", versionId: "version-7" });
  assert.equal(new Headers(calls[0].init?.headers).get("Content-Type"), "application/json");
  assert.equal(calls[1].input, "/v1/groups/on-prem%2Fdevops/evidence/evidence%2F1?versionId=version-7");
});

test("failed writes surface the backend error instead of returning fixture success", async () => {
  const fetcher: typeof fetch = async () => jsonResponse({
    error: { code: "UNAUTHORIZED", message: "Session required", requestId: "req-401" },
  }, { status: 401 });
  const client = new GroupBrainApiClient({ baseUrl: "", fetcher });

  await assert.rejects(
    () => client.createPersonalToken("Obsidian Desktop"),
    (error: unknown) => {
      assert.ok(error instanceof ApiClientError);
      assert.equal(error.status, 401);
      assert.equal(error.code, "UNAUTHORIZED");
      assert.equal(error.requestId, "req-401");
      return true;
    },
  );
});

test("owner decisions use distinct membership and contribution routes", async () => {
  const paths: string[] = [];
  const fetcher: typeof fetch = async (input) => {
    paths.push(String(input));
    return jsonResponse({});
  };
  const client = new GroupBrainApiClient({ baseUrl: "", fetcher });

  await client.decideMembership("on-prem-devops", "membership-1", "approve");
  await client.decideContribution("on-prem-devops", "grant-1", "revoke");
  await client.requestMembership("on-prem-devops", "가입합니다.");
  await client.requestContribution("on-prem-devops", "vault-1", "기여합니다.");

  assert.deepEqual(paths, [
    "/v1/groups/on-prem-devops/memberships/membership-1/approve",
    "/v1/groups/on-prem-devops/contributions/grant-1/revoke",
    "/v1/groups/on-prem-devops/memberships",
    "/v1/groups/on-prem-devops/contributions",
  ]);
});

test("server-side default uses the internal API origin", async () => {
  const previous = process.env.KCP_INTERNAL_API_BASE_URL;
  process.env.KCP_INTERNAL_API_BASE_URL = "http://api:8000/";
  let requested = "";
  try {
    const client = new GroupBrainApiClient({ fetcher: async (input) => {
      requested = String(input);
      return jsonResponse({ items: [], nextCursor: null });
    } });
    await client.listGroups();
    assert.equal(requested, "http://api:8000/v1/groups?limit=20");
  } finally {
    if (previous === undefined) delete process.env.KCP_INTERNAL_API_BASE_URL;
    else process.env.KCP_INTERNAL_API_BASE_URL = previous;
  }
});

test("GitHub return path rejects protocol-relative redirects", () => {
  const client = new GroupBrainApiClient({ baseUrl: "https://api.example.kr", fetcher: async () => jsonResponse({}) });
  assert.equal(client.githubLoginUrl("/personal"), "https://api.example.kr/v1/auth/github/start?returnTo=%2Fpersonal");
  assert.equal(client.githubLoginUrl("//attacker.example"), "https://api.example.kr/v1/auth/github/start?returnTo=%2F");
});

test("every web API call uses the method declared by OpenAPI", async () => {
  const operations = openApiOperations();
  const calls: Array<{ input: RequestInfo | URL; init?: RequestInit }> = [];
  const client = new GroupBrainApiClient({
    baseUrl: "",
    fetcher: async (input, init) => {
      calls.push({ input, init });
      return jsonResponse({});
    },
  });
  const cases: Array<{
    name: string;
    method: "GET" | "POST";
    contractPath: string;
    invoke: () => Promise<unknown>;
  }> = [
    { name: "listGroups", method: "GET", contractPath: "/v1/groups", invoke: () => client.listGroups() },
    { name: "getGroup", method: "GET", contractPath: "/v1/groups/{slug}", invoke: () => client.getGroup("test-group") },
    { name: "exploreGroup", method: "GET", contractPath: "/v1/groups/{slug}/explorer", invoke: () => client.exploreGroup("test-group") },
    { name: "queryGroup", method: "POST", contractPath: "/v1/groups/{slug}/query", invoke: () => client.queryGroup("test-group", { question: "test" }) },
    { name: "getEvidence", method: "GET", contractPath: "/v1/groups/{slug}/evidence/{evidenceId}", invoke: () => client.getEvidence("test-group", "evidence-1") },
    { name: "loginDemo", method: "POST", contractPath: "/v1/auth/demo", invoke: () => client.loginDemo("minji") },
    { name: "createPersonalToken", method: "POST", contractPath: "/v1/personal-tokens", invoke: () => client.createPersonalToken("test") },
    { name: "createVault", method: "POST", contractPath: "/v1/vaults", invoke: () => client.createVault("test") },
    { name: "getVaultHead", method: "GET", contractPath: "/v1/vaults/{vaultId}/head", invoke: () => client.getVaultHead("vault-1") },
    { name: "listMemberships", method: "GET", contractPath: "/v1/groups/{slug}/memberships", invoke: () => client.listMemberships("test-group") },
    { name: "requestMembership", method: "POST", contractPath: "/v1/groups/{slug}/memberships", invoke: () => client.requestMembership("test-group") },
    { name: "listContributions", method: "GET", contractPath: "/v1/groups/{slug}/contributions", invoke: () => client.listContributions("test-group") },
    { name: "requestContribution", method: "POST", contractPath: "/v1/groups/{slug}/contributions", invoke: () => client.requestContribution("test-group", "vault-1") },
    { name: "listVersions", method: "GET", contractPath: "/v1/groups/{slug}/versions", invoke: () => client.listVersions("test-group") },
    { name: "decideMembership", method: "POST", contractPath: "/v1/groups/{slug}/memberships/{membershipId}/{action}", invoke: () => client.decideMembership("test-group", "membership-1", "approve") },
    { name: "decideContribution", method: "POST", contractPath: "/v1/groups/{slug}/contributions/{grantId}/{action}", invoke: () => client.decideContribution("test-group", "grant-1", "approve") },
  ];
  const publicRequestMethods = Object.getOwnPropertyNames(GroupBrainApiClient.prototype)
    .filter((name) => !["constructor", "githubLoginUrl", "request"].includes(name))
    .sort();
  assert.deepEqual(cases.map(({ name }) => name).sort(), publicRequestMethods);

  for (const item of cases) {
    const callIndex = calls.length;
    await item.invoke();
    assert.equal(calls.length, callIndex + 1, `${item.name} must make one request`);
    const call = calls[callIndex];
    const method = call.init?.method ?? "GET";
    const path = new URL(String(call.input), "http://api.test").pathname;
    assert.ok(operations.has(`${item.method} ${item.contractPath}`), `${item.name} is absent from OpenAPI`);
    assert.equal(method, item.method, `${item.name} uses the wrong HTTP method`);
    assert.ok(contractPathMatches(item.contractPath, path), `${item.name} uses ${path}`);
  }
});
