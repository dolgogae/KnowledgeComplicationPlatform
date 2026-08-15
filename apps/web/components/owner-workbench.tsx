"use client";

import { useState } from "react";

import { Alert, ArrowRight, Check, Clock, Close, Nodes, Shield } from "./icons";
import { demoApi } from "@/lib/demo-api";
import type { Contribution, VersionActivity } from "@/lib/types";

export function OwnerWorkbench({ initialApprovals, versions }: { initialApprovals: Contribution[]; versions: VersionActivity[] }) {
  const [approvals, setApprovals] = useState(initialApprovals);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const decide = async (id: string, decision: "approve" | "reject") => {
    setBusyId(id);
    try {
      const result = await demoApi.decideRequest(id, decision);
      setApprovals((items) => items.filter((item) => item.id !== id));
      setNotice(decision === "approve" ? `승인했습니다. policy epoch ${result.policyEpoch}에서 새 compile이 시작됩니다.` : "요청을 거절했습니다. 공개 범위는 바뀌지 않았습니다.");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <>
      <section className="workspace-heading owner-heading">
        <div>
          <p className="section-label">OWNER WORKBENCH / ON-PREM DEVOPS</p>
          <h1>지식 편집실</h1>
          <p>사람과 Vault의 공개 경계를 승인하고, immutable version의 생성 과정을 감시합니다.</p>
        </div>
        <div className="owner-epoch"><span>POLICY EPOCH</span><strong>18</strong><small>visibility checksum 71ae…c082</small></div>
      </section>

      <section className="owner-snapshot">
        <div><span className="snapshot-icon cyan"><Nodes /></span><p><b>18</b><small>ACTIVE MEMBERS</small></p><em>+2 this month</em></div>
        <div><span className="snapshot-icon citron"><Check /></span><p><b>14</b><small>ACTIVE VAULTS</small></p><em>3,914 evidence</em></div>
        <div><span className="snapshot-icon orange"><Alert /></span><p><b>{approvals.length}</b><small>REVIEW QUEUE</small></p><em>oldest 2h</em></div>
        <div><span className="snapshot-icon cyan"><Clock /></span><p><b>12m</b><small>LAST COMPILE</small></p><em>ready in 01:42</em></div>
      </section>

      {notice && <div className="decision-notice" role="status"><Check /><p>{notice}</p><button onClick={() => setNotice(null)} aria-label="알림 닫기"><Close /></button></div>}

      <section className="review-section">
        <header className="section-header compact">
          <div><p className="section-label">APPROVAL QUEUE / {String(approvals.length).padStart(2, "0")}</p><h2>공개 경계를 검토합니다</h2></div>
          <p>최초 Vault 기여만 Owner 승인이 필요합니다. 이후 revision은 정책 범위 안에서 자동 컴파일됩니다.</p>
        </header>
        <div className="approval-stack">
          {approvals.length === 0 && <div className="empty-queue"><Check /><h3>검토할 요청이 없습니다</h3><p>모든 공개 경계가 정리되었습니다.</p></div>}
          {approvals.map((request, index) => (
            <article className="approval-card" key={request.id}>
              <div className="approval-number mono">{String(index + 1).padStart(2, "0")}</div>
              <div className="approval-person"><span className="avatar-stamp">{request.contributor.slice(0, 1)}</span><div><h3>{request.contributor}</h3><p>{request.handle} · {request.requestedAt}</p></div></div>
              <div className="approval-vault"><span className="request-kind">{request.status}</span><h4>{request.vaultAlias}</h4><p>{request.summary}</p><div><span>{request.files} Markdown</span><span>{request.size}</span><span>binary 0</span></div></div>
              <div className="risk-note"><Alert size={16} /><p>{request.risk}</p></div>
              <div className="approval-actions">
                <button className="button button-dark" onClick={() => decide(request.id, "approve")} disabled={busyId === request.id}><Check />{busyId === request.id ? "처리 중…" : "승인"}</button>
                <button className="button button-quiet" onClick={() => decide(request.id, "reject")} disabled={busyId === request.id}><Close />거절</button>
              </div>
            </article>
          ))}
        </div>
      </section>

      <section className="version-section">
        <header className="section-header compact inverse">
          <div><p className="section-label">IMMUTABLE VERSION LOG</p><h2>Brain compile 활동</h2></div>
          <button className="button button-outline-light">전체 version history <ArrowRight /></button>
        </header>
        <div className="compile-pipeline" aria-label="컴파일 단계">
          {["PARSE", "EMBED", "EXTRACT", "DEDUP", "GRAPH", "MCP ×4", "VALIDATE", "ACTIVATE"].map((step, index) => <span key={step} className={index < 8 ? "complete" : ""}><i>{index + 1}</i>{step}</span>)}
        </div>
        <div className="version-log">
          {versions.map((version, index) => (
            <article key={version.version} className={index === 0 ? "is-live" : ""}>
              <div className="timeline-mark"><i /></div>
              <div><span className={`compile-status status-${version.status.toLowerCase()}`}>{version.status}</span><h3>{version.version}{index === 0 && <em>LIVE</em>}</h3><p>{version.trigger}</p></div>
              <dl><div><dt>At</dt><dd>{version.at}</dd></div><div><dt>Claims</dt><dd>{version.claims}</dd></div><div><dt>Checksum</dt><dd>{version.checksum}</dd></div></dl>
              <button aria-label={`${version.version} 상세 보기`}><ArrowRight /></button>
            </article>
          ))}
        </div>
        <div className="version-policy"><Shield /><p><b>성공 후에만 live pointer가 이동합니다.</b> 실패하거나 superseded된 version은 현재 공개 지식에 영향을 주지 않습니다.</p></div>
      </section>
    </>
  );
}
