import type { Citation, GroupSummary, KnowledgeDna } from "./types";

export function clampPercent(value: number): number {
  return Math.max(0, Math.min(100, Math.round(value)));
}

export function truncateSnippet(text: string, maxLength = 500): string {
  if (maxLength < 1) return "";
  if (text.length <= maxLength) return text;
  if (maxLength === 1) return "…";
  return `${text.slice(0, maxLength - 1).trimEnd()}…`;
}

export function findCitation(citations: Citation[], id: string): Citation | undefined {
  return citations.find((citation) => citation.id === id);
}

export function sortGroups(groups: GroupSummary[]): GroupSummary[] {
  return [...groups].sort((a, b) => b.health - a.health || a.name.localeCompare(b.name, "ko"));
}

export function dnaTotal(dna: KnowledgeDna): number {
  return dna.topics.reduce((sum, topic) => sum + topic.value, 0);
}

export function formatCount(value: number | null): string {
  if (value === null) return "—";
  return new Intl.NumberFormat("ko-KR").format(value);
}
