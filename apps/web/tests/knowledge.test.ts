import assert from "node:assert/strict";
import test from "node:test";

import { clampPercent, dnaTotal, findCitation, sortGroups, truncateSnippet } from "../lib/knowledge.ts";
import type { Citation, GroupSummary, KnowledgeDna } from "../lib/types.ts";

const citation: Citation = {
  id: "C-01",
  evidenceId: "EV-01",
  snippet: "검증된 근거",
  vaultAlias: "alice/vault",
  path: "note.md",
  heading: "기준",
  lines: "L1–L2",
  revisionAt: "2026-08-15",
  revision: "rev_01",
  sha256: "abc",
};

test("evidence snippet은 요청 길이를 넘기지 않는다", () => {
  assert.equal(truncateSnippet("123456789", 5), "1234…");
  assert.equal(truncateSnippet("짧은 근거", 500), "짧은 근거");
  assert.equal(truncateSnippet("근거", 0), "");
});

test("citation은 정확한 id로만 조회한다", () => {
  assert.equal(findCitation([citation], "C-01"), citation);
  assert.equal(findCitation([citation], "C-02"), undefined);
});

test("directory는 health 우선, 이름 순으로 안정 정렬한다", () => {
  const base: Omit<GroupSummary, "slug" | "name" | "health"> = {
    eyebrow: "test",
    description: "test",
    version: "v1",
    updatedAt: "now",
    members: 1,
    claims: 1,
    evidence: 1,
    status: "정상",
    topics: [],
    accent: "cyan",
  };
  const groups: GroupSummary[] = [
    { ...base, slug: "b", name: "베타", health: 70 },
    { ...base, slug: "a", name: "알파", health: 90 },
  ];
  assert.deepEqual(sortGroups(groups).map((group) => group.slug), ["a", "b"]);
  assert.deepEqual(groups.map((group) => group.slug), ["b", "a"], "입력 배열은 변경하지 않는다");
});

test("DNA topic 비중과 health 표현을 경계 안에 둔다", () => {
  const dna: KnowledgeDna = {
    topics: [{ label: "A", value: 40 }, { label: "B", value: 60 }],
    entityTypes: [],
    sourceDiversity: 80,
    freshness: 90,
    conflictRatio: 2,
  };
  assert.equal(dnaTotal(dna), 100);
  assert.equal(clampPercent(103.7), 100);
  assert.equal(clampPercent(-2), 0);
  assert.equal(clampPercent(74.6), 75);
});
