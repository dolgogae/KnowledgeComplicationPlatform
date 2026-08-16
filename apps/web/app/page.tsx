"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { GroupCard } from "@/components/group-card";
import { ArrowRight, Nodes, Search, Shield } from "@/components/icons";
import { runtimeApi } from "@/lib/runtime-api";
import type { GroupSummary } from "@/lib/types";

export default function HomePage() {
  const [groups, setGroups] = useState<GroupSummary[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    runtimeApi.listGroups()
      .then((items) => { if (active) setGroups(items); })
      .catch((reason: unknown) => { if (active) setError(reason instanceof Error ? reason.message : "Group 목록을 불러오지 못했습니다."); });
    return () => { active = false; };
  }, []);

  return (
    <main id="main-content">
      <section className="directory-hero">
        <div className="hero-coordinates mono" aria-hidden="true">37.5665° N<br />126.9780° E</div>
        <div className="hero-copy reveal-1">
          <p className="section-label"><span>PUBLIC KNOWLEDGE ATLAS</span><span>공개 지식 지도 / 03</span></p>
          <h1>흩어진 기록이<br /><em>검증 가능한 지식</em>이 됩니다.</h1>
          <p className="hero-lead">개발자의 비공개 Vault는 그대로 지키고, 승인된 근거만 연결합니다. 모든 답에는 문장보다 먼저 출처가 있습니다.</p>
          <div className="hero-actions">
            <Link className="button button-dark" href="/groups/on-prem-devops">지식 지도 탐색 <ArrowRight /></Link>
            <Link className="text-link" href="/personal">내 Vault 연결하기 <span aria-hidden="true">↗</span></Link>
          </div>
        </div>
        <div className="hero-orbit reveal-2" aria-label="지식이 연결되는 과정">
          <svg viewBox="0 0 520 430" role="img" aria-labelledby="orbit-title orbit-desc">
            <title id="orbit-title">지식 연결 구조</title>
            <desc id="orbit-desc">Vault에서 Evidence, Claim, Group Brain으로 이어지는 연결 지도</desc>
            <path className="orbit-path path-a" d="M55 328 C160 370 166 177 275 225 S409 158 467 86" />
            <path className="orbit-path path-b" d="M55 328 C167 302 187 70 302 91 S380 253 462 294" />
            <circle className="orbit-ring" cx="274" cy="220" r="119" />
            <circle className="orbit-ring ring-dash" cx="274" cy="220" r="166" />
            <g className="orbit-node node-vault"><circle cx="55" cy="328" r="31" /><text x="55" y="332">Vault</text></g>
            <g className="orbit-node node-evidence"><circle cx="302" cy="91" r="36" /><text x="302" y="95">Evidence</text></g>
            <g className="orbit-node node-claim"><circle cx="462" cy="294" r="34" /><text x="462" y="298">Claim</text></g>
            <g className="orbit-core"><circle cx="274" cy="220" r="61" /><text x="274" y="213">GROUP</text><text x="274" y="232">BRAIN</text></g>
            <g className="orbit-node node-source"><circle cx="467" cy="86" r="20" /><text x="467" y="90">출처</text></g>
          </svg>
          <div className="orbit-note note-a mono">IMMUTABLE<br />VERSION 024</div>
          <div className="orbit-note note-b mono">CONFIDENCE<br />α / (α + β)</div>
        </div>
        <div className="hero-strip" aria-label="제품 원칙">
          <div><Shield /><span>PRIVATE BY DEFAULT</span><b>원본 소유권 유지</b></div>
          <div><Nodes /><span>PROVENANCE FIRST</span><b>행 단위 근거 추적</b></div>
          <div><Search /><span>CONFLICT AWARE</span><b>모순을 숨기지 않음</b></div>
        </div>
      </section>

      <section className="directory-section" aria-labelledby="directory-title">
        <header className="section-header">
          <div>
          <p className="section-label">LIVE COLLECTION / {String(groups.length).padStart(2, "0")}</p>
            <h2 id="directory-title">열려 있는 Group Brain</h2>
          </div>
          <p>검색 가능한 공개 지식은 모두 승인된 Vault revision과 immutable version에 고정됩니다.</p>
        </header>
        <div className="group-list" aria-live="polite" aria-busy={!groups.length && !error}>
          {!groups.length && !error && <div className="api-state"><span className="state-pulse" /><h3>공개 지도를 불러오는 중</h3><p>승인된 live version을 확인하고 있습니다.</p></div>}
          {error && <div className="api-state api-state-error" role="alert"><h3>지식 지도에 연결하지 못했습니다</h3><p>{error}</p><button className="button button-outline" onClick={() => window.location.reload()}>다시 시도</button></div>}
          {groups.map((group, index) => <GroupCard key={group.slug} group={group} index={index} />)}
        </div>
      </section>

      <section className="manifesto-band">
        <p className="mono">THE GROUP REMEMBERS / THE SOURCE REMAINS</p>
        <blockquote>“합의된 답만 남기는 대신,<br /><em>왜 다른지도 함께 기억합니다.</em>”</blockquote>
        <div className="manifesto-meta"><span>Conflict-preserving by design</span><span>Evidence-level revocation</span><span>Version-pinned retrieval</span></div>
      </section>
    </main>
  );
}
