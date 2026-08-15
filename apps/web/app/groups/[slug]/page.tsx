import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { GroupExplorer } from "@/components/group-explorer";
import { primaryGroup } from "@/lib/demo-data";

export const metadata: Metadata = {
  title: "On-Prem DevOps Brain",
  description: "출처가 검증된 온프레미스 DevOps 공개 지식 지도",
};

export default async function GroupPage({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  if (slug !== primaryGroup.slug) notFound();

  return <main id="main-content"><GroupExplorer group={primaryGroup} /></main>;
}
