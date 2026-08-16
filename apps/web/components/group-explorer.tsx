"use client";

import { FormEvent, useCallback, useState } from "react";

import { CitationDrawer } from "./citation-drawer";
import { KnowledgeMap } from "./knowledge-map";
import { Alert, ArrowRight, Check, Clock, Search, Spark } from "./icons";
import { findCitation, formatCount } from "@/lib/knowledge";
import { runtimeApi } from "@/lib/runtime-api";
import type { Citation, GroupDetail, QueryResult } from "@/lib/types";

export function GroupExplorer({ group }: { group: GroupDetail }) {
  const [citation, setCitation] = useState<Citation | null>(null);
  const [question, setQuestion] = useState(group.sampleQuery.question);
  const [result, setResult] = useState<QueryResult>(group.sampleQuery);
  const [querying, setQuerying] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [membershipState, setMembershipState] = useState<"idle" | "busy" | "PENDING">("idle");

  const closeCitation = useCallback(() => setCitation(null), []);
  const openCitation = async (id: string) => {
    const known = findCitation(result.citations, id) ?? group.citations.find((item) => item.id === id || item.evidenceId === id);
    if (known) setCitation(known);
    const evidenceId = known?.evidenceId ?? id;
    try {
      setCitation(await runtimeApi.getEvidence(group.slug, evidenceId, result.versionId, known?.id ?? id));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "근거 snippet을 불러오지 못했습니다.");
    }
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const clean = question.trim();
    if (!clean || querying) return;
    setQuerying(true);
    setError(null);
    try {
      setResult(await runtimeApi.queryGroup(group.slug, clean, result.versionId));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "질문에 대한 근거를 찾지 못했습니다.");
    } finally {
      setQuerying(false);
    }
  };

  const conflict = result.conflicts[0] ?? group.conflictPreview;

  const requestMembership = async () => {
    if (membershipState !== "idle") return;
    setMembershipState("busy");
    setError(null);
    try {
      const membership = await runtimeApi.requestMembership(group.slug);
      setMembershipState(membership.state === "PENDING" ? "PENDING" : "idle");
    } catch (reason) {
      setMembershipState("idle");
      setError(reason instanceof Error ? reason.message : "가입 신청을 만들지 못했습니다.");
    }
  };

  return (
    <>
      <section className="group-masthead">
        <div className="group-title-block">
          <p className="section-label"><span>PUBLIC GROUP BRAIN</span><span>LIVE / {group.status}</span></p>
          <div className="group-title-line">
            <h1>{group.name}</h1>
            <span className="live-seal"><i />LIVE</span>
          </div>
          <p>{group.description}</p>
          <div className="topic-row">{group.topics.map((topic) => <span key={topic}>{topic}</span>)}</div>
          <button className="group-join-action" onClick={() => void requestMembership()} disabled={membershipState !== "idle"}>
            {membershipState === "busy" ? "가입 신청 중…" : membershipState === "PENDING" ? "가입 승인 대기" : "이 Group에 가입 신청"}
          </button>
        </div>
        <div className="version-plate">
          <span className="plate-label mono">PINNED LIVE VERSION</span>
          <strong>{group.version}</strong>
          <dl>
            <div><dt>versionId</dt><dd>{group.sampleQuery.versionId}</dd></div>
            <div><dt>policy epoch</dt><dd>{group.policyEpoch}</dd></div>
            <div><dt>compiled</dt><dd>{group.updatedAt}</dd></div>
          </dl>
        </div>
      </section>

      <nav className="section-jump" aria-label="Group Brain 섹션">
        <a href="#map">01 지식 지도</a>
        <a href="#dna">02 DNA & Health</a>
        <a href="#conflicts">03 충돌</a>
        <a href="#ask">04 출처 기반 Q&A</a>
      </nav>

      <section id="map" className="explorer-section">
        <header className="section-header compact">
          <div><p className="section-label">01 / KNOWLEDGE MAP</p><h2>지식의 연결을 따라가세요</h2></div>
          <p>선택한 claim의 confidence와 연결된 evidence를 version 안에서 탐색합니다.</p>
        </header>
        <KnowledgeMap nodes={group.map.nodes} links={group.map.links} />
      </section>

      <section id="dna" className="intelligence-section">
        <div className="dna-panel">
          <header><p className="section-label">02 / KNOWLEDGE DNA</p><h2>이 Brain은 무엇을 기억하나</h2></header>
          <div className="dna-body">
            <div className="dna-rings" style={{ "--conflict": `${group.dna.conflictRatio * 3.6}deg` } as React.CSSProperties}>
              <div><strong>12</strong><span>TOPICS</span></div>
            </div>
            <ol className="topic-distribution">
              {group.dna.topics.map((topic, index) => (
                <li key={topic.label}>
                  <span className="mono">{String(index + 1).padStart(2, "0")}</span>
                  <b>{topic.label}</b>
                  <i><span style={{ width: `${topic.value}%` }} /></i>
                  <em>{topic.value}%</em>
                </li>
              ))}
            </ol>
          </div>
          <div className="dna-footer">
            <div><span>출처 다양성</span><strong>{group.dna.sourceDiversity}%</strong></div>
            <div><span>Freshness</span><strong>{group.dna.freshness}%</strong></div>
            <div><span>Conflict ratio</span><strong>{group.dna.conflictRatio}%</strong></div>
          </div>
        </div>
        <div className="health-panel">
          <header>
            <div><p className="section-label">GROUP BRAIN HEALTH</p><h2>근거의 체력</h2></div>
            <div className="health-score"><strong>{group.health}</strong><span>/ 100</span></div>
          </header>
          <div className="health-metrics">
            {group.healthMetrics.map((metric) => (
              <div className="health-metric" key={metric.label}>
                <div><b>{metric.label}</b><strong>{metric.value}</strong></div>
                <div className="metric-track"><span style={{ width: `${metric.value}%` }} /></div>
                <p>{metric.hint}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      <section id="conflicts" className="conflict-section">
        <header className="section-header compact inverse">
          <div><p className="section-label">03 / CONFLICT SET {conflict?.id ?? "NONE"}</p><h2>모순을 지우지 않고 나란히 둡니다</h2></div>
          <p>같은 subject와 predicate에 대해 호환되지 않는 object를 감지했습니다.</p>
        </header>
        {conflict ? <>
          <div className="conflict-axis"><span>{conflict.subject}</span><i>≠</i><span>{conflict.predicate}</span></div>
          <div className="conflict-split">
            {conflict.claims.slice(0, 2).map((claim, index) => (
              <article key={claim.id}>
                <div className="argument-mark">{index === 0 ? "A" : "B"}</div>
                <p className="claim-type mono">PRESERVED CLAIM · CONFIDENCE {claim.confidence.toFixed(2)}</p>
                <h3>{claim.statement}</h3>
                <p>동일한 subject와 predicate에 연결된 독립 근거를 함께 보존합니다.</p>
                {claim.evidenceIds[0] && <button className="evidence-button" onClick={() => void openCitation(claim.evidenceIds[0])}><span>[E-{index + 1}]</span> 정확한 evidence snippet 보기 <ArrowRight /></button>}
              </article>
            ))}
          </div>
          <div className="conflict-verdict"><Alert /><p><strong>해석 경계</strong> Group Brain은 한쪽 주장을 숨기지 않습니다. 질문 범위에 따라 상충하는 근거를 함께 제시합니다.</p></div>
        </> : <div className="conflict-empty"><Check /><p>현재 explorer version에서 보존 중인 conflict set이 없습니다.</p></div>}
      </section>

      <section id="ask" className="qa-section">
        <header className="qa-heading">
          <div><p className="section-label">04 / CITED Q&A</p><h2>근거에 묶인 답을 물어보세요</h2></div>
          <div className="qa-pinned"><Check /><span><b>Version pinned</b>{result.versionId}</span></div>
        </header>
        <form className="question-form" onSubmit={submit}>
          <label htmlFor="group-question">질문</label>
          <input id="group-question" value={question} onChange={(event) => setQuestion(event.target.value)} placeholder="예: 운영 환경의 Java 버전 기준은?" />
          <button className="button button-citron" type="submit" disabled={querying}>{querying ? "근거를 탐색하는 중…" : <><Search /> 근거에서 답 찾기</>}</button>
        </form>
        {error && <div className="query-error" role="alert"><Alert /><p><b>요청을 완료하지 못했습니다.</b>{error}</p></div>}
        <div className="qa-meta-rail" aria-label="답변 메타데이터">
          <div><span>CONFIDENCE</span><strong>{Math.round(result.confidence * 100)}%</strong></div>
          <div><span>FRESHNESS</span><strong>{result.freshness}</strong></div>
          <div><span>POLICY EPOCH</span><strong>{result.policyEpoch}</strong></div>
          <div><span>ENGINES</span><strong>{result.degradedEngines.length ? `${result.degradedEngines.length} degraded` : "5 / 5 healthy"}</strong></div>
        </div>
        <article className={`answer-sheet${querying ? " is-loading" : ""}`} aria-live="polite" aria-busy={querying}>
          <div className="answer-margin"><Spark /><span className="mono">SYNTHESIS<br />{group.version}</span></div>
          <div className="answer-content">
            <p className="answer-question">Q. {result.question}</p>
            {!result.answer.length && <div className="answer-empty"><p>질문을 보내면 이 version에 고정된 cited answer가 여기에 표시됩니다.</p></div>}
            {result.answer.map((paragraph) => (
              <div className={`answer-paragraph${paragraph.tone === "conflict" ? " answer-conflict" : ""}`} key={paragraph.id}>
                <p>{paragraph.text}</p>
                <div className="inline-citations" aria-label="문단 근거">
                  {paragraph.citationIds.map((id) => <button key={id} onClick={() => void openCitation(id)} aria-label={`${id} 근거 보기`}>[{id}]</button>)}
                </div>
              </div>
            ))}
            <div className="answer-note"><Clock size={16} /> 이 답은 질문을 시작한 시점의 <b>{result.versionId}</b>에 고정되어 있습니다.</div>
          </div>
          <aside className="score-breakdown">
            <p className="mono">SCORE SIGNALS</p>
            {result.scoreBreakdown.map((score) => <div key={score.label}><span>{score.label}</span><i><b style={{ width: `${score.value * 100}%` }} /></i><strong>{score.value.toFixed(2)}</strong></div>)}
          </aside>
        </article>
        <div className="citation-index">
          <header><h3>이 답에 사용된 근거</h3><span>{result.citations.length} evidence snippets</span></header>
          <div>
            {result.citations.map((item) => (
              <button key={item.id} onClick={() => void openCitation(item.id)}>
                <span className="citation-number">{item.id}</span>
                <span><b>{item.heading}</b><small>{item.vaultAlias} / {item.lines}</small></span>
                <ArrowRight />
              </button>
            ))}
          </div>
        </div>
      </section>

      <section className="group-stat-footer">
        <div><span>CLAIMS</span><strong>{formatCount(group.claims)}</strong></div>
        <div><span>EVIDENCE</span><strong>{formatCount(group.evidence)}</strong></div>
        <div><span>CONTRIBUTORS</span><strong>{formatCount(group.members)}</strong></div>
        <p className="mono">COMPILED WITH PROMPT v3.2 / CHUNKER v2.1 / SCORING v1.4</p>
      </section>
      <CitationDrawer citation={citation} onClose={closeCitation} />
    </>
  );
}
