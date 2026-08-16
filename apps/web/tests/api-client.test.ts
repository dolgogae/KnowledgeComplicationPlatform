import assert from "node:assert/strict";
import test from "node:test";

import { ApiClientError, GroupBrainApiClient } from "../lib/api-client.ts";

function jsonResponse(body: unknown, init: ResponseInit = {}): Response {
  return new Response(JSON.stringify(body), {
    status: init.status ?? 200,
    headers: { "content-type": "application/json", ...init.headers },
  });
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
