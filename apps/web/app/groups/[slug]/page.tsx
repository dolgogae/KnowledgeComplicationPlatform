import type { Metadata } from "next";
import { GroupPageClient } from "@/components/group-page-client";

export const metadata: Metadata = {
  title: "On-Prem DevOps Brain",
  description: "출처가 검증된 온프레미스 DevOps 공개 지식 지도",
};

export default async function GroupPage({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  return <GroupPageClient slug={slug} />;
}
