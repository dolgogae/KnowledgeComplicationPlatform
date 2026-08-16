"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { GroupExplorer } from "./group-explorer";
import { runtimeApi } from "@/lib/runtime-api";
import type { GroupDetail } from "@/lib/types";

export function GroupPageClient({ slug }: { slug: string }) {
  const [group, setGroup] = useState<GroupDetail | null | undefined>(undefined);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    runtimeApi.getGroup(slug)
      .then((value) => { if (active) setGroup(value); })
      .catch((reason: unknown) => {
        if (active) setError(reason instanceof Error ? reason.message : "Group Brain을 불러오지 못했습니다.");
      });
    return () => { active = false; };
  }, [slug]);

  if (error) {
    return <main id="main-content" className="not-found"><p className="section-label">API CONNECTION FAILED</p><h1>근거 없는 화면으로 대신하지 않습니다.</h1><p>{error}</p><Link className="button button-dark" href="/">공개 지도로 돌아가기</Link></main>;
  }
  if (group === null) {
    return <main id="main-content" className="not-found"><p className="section-label">GROUP NOT FOUND</p><h1>요청한 Group Brain이 없습니다.</h1><Link className="button button-dark" href="/">공개 지도로 돌아가기</Link></main>;
  }
  if (group === undefined) {
    return <main id="main-content" className="not-found" aria-busy="true"><span className="state-pulse" /><p className="section-label">VERSION PINNING</p><h1>지식 지도를 조립하고 있습니다.</h1><p>Group detail과 explorer를 같은 live version에 맞추는 중입니다.</p></main>;
  }
  return <main id="main-content"><GroupExplorer group={group} /></main>;
}
