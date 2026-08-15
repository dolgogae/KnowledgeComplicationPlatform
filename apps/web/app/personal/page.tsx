import type { Metadata } from "next";

import { PersonalDashboard } from "@/components/personal-dashboard";
import { personalBrain } from "@/lib/demo-data";

export const metadata: Metadata = { title: "Personal Brain", description: "비공개 Obsidian Vault 동기화와 공개 기여 관리" };

export default function PersonalPage() {
  return <main id="main-content" className="workspace-page"><PersonalDashboard brain={personalBrain} /></main>;
}
