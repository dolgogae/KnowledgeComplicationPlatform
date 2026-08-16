import type { Metadata } from "next";

import { OwnerWorkbench } from "@/components/owner-workbench";
import { approvalQueue, versionActivity } from "@/lib/demo-data";
import { demoFixturesEnabled } from "@/lib/runtime-api";

export const metadata: Metadata = { title: "Owner 지식 편집실", description: "가입과 Vault 기여 승인, Group Brain version 관리" };

export default function OwnerPage() {
  const initialSnapshot = demoFixturesEnabled() ? { approvals: approvalQueue, versions: versionActivity, policyEpoch: 18 } : null;
  return <main id="main-content" className="workspace-page"><OwnerWorkbench slug="on-prem-devops" initialSnapshot={initialSnapshot} /></main>;
}
