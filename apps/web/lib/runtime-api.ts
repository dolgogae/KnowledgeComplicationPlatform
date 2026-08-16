import type { SessionView, VaultView } from "@group-brain/contracts";

import { ApiClientError, GroupBrainApiClient, backendApi, publicApiBaseUrl } from "./api-client";
import {
  presentContribution,
  presentEvidence,
  presentGroupDetail,
  presentGroupSummary,
  presentMembership,
  presentQuery,
  presentVaultHead,
  presentVersion,
} from "./api-presenters";
import { approvalQueue, groupDirectory, personalBrain, primaryGroup, versionActivity } from "./demo-data";
import { demoApi } from "./demo-api";
import { sortGroups } from "./knowledge";
import type { Citation, Contribution, GroupDetail, GroupSummary, PersonalBrain, QueryResult, VersionActivity } from "./types";

export function demoFixturesEnabled(): boolean {
  return process.env.NEXT_PUBLIC_DEMO_FIXTURES === "true";
}

export function demoLoginEnabled(): boolean {
  return demoFixturesEnabled() || process.env.NEXT_PUBLIC_DEMO_LOGIN === "true";
}

export const runtimeApi = {
  fixtures: demoFixturesEnabled(),

  async listGroups(): Promise<GroupSummary[]> {
    if (demoFixturesEnabled()) return sortGroups(groupDirectory);
    const response = await backendApi.listGroups();
    return sortGroups(response.items.map(presentGroupSummary));
  },

  async getGroup(slug: string): Promise<GroupDetail | null> {
    if (demoFixturesEnabled()) return demoApi.getGroup(slug);
    try {
      const group = await backendApi.getGroup(slug);
      const explorer = await backendApi.exploreGroup(slug, group.liveVersion?.id);
      return presentGroupDetail(group, explorer);
    } catch (error) {
      if (error instanceof ApiClientError && error.status === 404) return null;
      throw error;
    }
  },

  async queryGroup(slug: string, question: string, versionId?: string): Promise<QueryResult> {
    if (demoFixturesEnabled()) return demoApi.queryGroup(slug, question);
    return presentQuery(question, await backendApi.queryGroup(slug, { question, versionId }));
  },

  async getEvidence(slug: string, evidenceId: string, versionId?: string, citationId?: string): Promise<Citation> {
    if (demoFixturesEnabled()) {
      const citation = primaryGroup.citations.find((item) => item.evidenceId === evidenceId || item.id === citationId);
      if (!citation) throw new ApiClientError("근거를 찾을 수 없습니다.", 404, "NOT_FOUND");
      return citation;
    }
    return presentEvidence(await backendApi.getEvidence(slug, evidenceId, versionId), citationId);
  },

  async loginDemo(username: "minji" | "alice" | "bob" | "guest"): Promise<SessionView> {
    if (demoFixturesEnabled()) {
      return {
        user: { id: `fixture-${username}`, login: username, displayName: username },
        expiresAt: new Date(Date.now() + 3_600_000).toISOString(),
      };
    }
    return backendApi.loginDemo(username);
  },

  githubLoginUrl(returnTo = "/"): string {
    return new GroupBrainApiClient({ baseUrl: publicApiBaseUrl() }).githubLoginUrl(returnTo);
  },

  async requestMembership(slug: string): Promise<{ state: string }> {
    if (demoFixturesEnabled()) return { state: "PENDING" };
    return backendApi.requestMembership(slug, "웹에서 가입을 신청했습니다.");
  },

  async requestContribution(slug: string, vaultId: string): Promise<{ state: string; policyEpoch: number }> {
    if (demoFixturesEnabled()) return { state: "PENDING", policyEpoch: 18 };
    return backendApi.requestContribution(slug, vaultId, "Personal Brain에서 Vault 기여를 신청했습니다.");
  },

  async issuePersonalToken(): Promise<string> {
    if (demoFixturesEnabled()) return demoApi.issuePersonalToken();
    return (await backendApi.createPersonalToken("Obsidian Desktop")).token;
  },

  async createVault(alias: string): Promise<VaultView> {
    if (demoFixturesEnabled()) {
      return { id: "fixture-vault", alias, headRevisionId: personalBrain.revision, createdAt: new Date().toISOString() };
    }
    return backendApi.createVault(alias);
  },

  async getVault(vaultId: string, alias: string): Promise<PersonalBrain> {
    if (demoFixturesEnabled()) return { ...personalBrain, vaultId };
    return presentVaultHead(alias, vaultId, await backendApi.getVaultHead(vaultId));
  },

  async syncFixtureVault() {
    if (!demoFixturesEnabled()) {
      throw new ApiClientError("Vault sync는 Obsidian 플러그인에서만 실행할 수 있습니다.", 400, "BAD_REQUEST");
    }
    return demoApi.syncVault();
  },

  async getOwnerQueue(slug: string): Promise<{ approvals: Contribution[]; versions: VersionActivity[]; policyEpoch: number }> {
    if (demoFixturesEnabled()) return { approvals: approvalQueue, versions: versionActivity, policyEpoch: 18 };
    const [group, memberships, contributions, versions] = await Promise.all([
      backendApi.getGroup(slug),
      backendApi.listMemberships(slug, "PENDING"),
      backendApi.listContributions(slug, "PENDING"),
      backendApi.listVersions(slug),
    ]);
    return {
      approvals: [...memberships.items.map(presentMembership), ...contributions.items.map(presentContribution)],
      versions: versions.items.map(presentVersion),
      policyEpoch: group.policyEpoch,
    };
  },

  async decideRequest(slug: string, request: Contribution, decision: "approve" | "reject") {
    if (demoFixturesEnabled()) return demoApi.decideRequest(request.id, decision);
    if (request.kind === "membership") {
      const changed = await backendApi.decideMembership(slug, request.id, decision);
      return { id: changed.id, decision, policyEpoch: null };
    }
    const changed = await backendApi.decideContribution(slug, request.id, decision === "approve" ? "approve" : "revoke");
    return { id: changed.id, decision, policyEpoch: changed.policyEpoch };
  },
};
