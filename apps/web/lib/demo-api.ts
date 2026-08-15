import { approvalQueue, groupDirectory, personalBrain, primaryGroup, versionActivity } from "./demo-data";
import { sortGroups } from "./knowledge";
import type { GroupDetail, QueryResult } from "./types";

const latency = (milliseconds = 180) => new Promise((resolve) => setTimeout(resolve, milliseconds));

export const demoApi = {
  async listGroups() {
    await latency(30);
    return sortGroups(groupDirectory);
  },

  async getGroup(slug: string): Promise<GroupDetail | null> {
    await latency(30);
    return slug === primaryGroup.slug ? primaryGroup : null;
  },

  async queryGroup(slug: string, question: string): Promise<QueryResult> {
    await latency(520);
    if (slug !== primaryGroup.slug) throw new Error("지원하지 않는 데모 Group입니다.");
    return { ...primaryGroup.sampleQuery, question };
  },

  async getPersonalBrain() {
    await latency(30);
    return personalBrain;
  },

  async issuePersonalToken() {
    await latency(380);
    return "gbp_demo_7kM4vY2Qp9XnR8cL";
  },

  async syncVault() {
    await latency(720);
    return { uploaded: 2, moved: 1, revision: "rev_01J5AC20QB", compileQueued: true };
  },

  async getOwnerQueue() {
    await latency(30);
    return { approvals: approvalQueue, versions: versionActivity };
  },

  async decideRequest(id: string, decision: "approve" | "reject") {
    await latency(360);
    return { id, decision, policyEpoch: decision === "approve" ? 19 : 18 };
  },
};
