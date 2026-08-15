import type { Metadata } from "next";

import { OwnerWorkbench } from "@/components/owner-workbench";
import { approvalQueue, versionActivity } from "@/lib/demo-data";

export const metadata: Metadata = { title: "Owner 지식 편집실", description: "가입과 Vault 기여 승인, Group Brain version 관리" };

export default function OwnerPage() {
  return <main id="main-content" className="workspace-page"><OwnerWorkbench initialApprovals={approvalQueue} versions={versionActivity} /></main>;
}
