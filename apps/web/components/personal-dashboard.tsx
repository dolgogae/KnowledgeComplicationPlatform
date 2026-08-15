"use client";

import { useState } from "react";

import { Check, Copy, Key, Lock, Shield, Sync, Vault } from "./icons";
import { demoApi } from "@/lib/demo-api";
import type { PersonalBrain } from "@/lib/types";

type SyncState = "idle" | "syncing" | "done";

export function PersonalDashboard({ brain }: { brain: PersonalBrain }) {
  const [token, setToken] = useState<string | null>(null);
  const [tokenBusy, setTokenBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const [syncState, setSyncState] = useState<SyncState>("idle");
  const [revision, setRevision] = useState(brain.revision);
  const [grantStates, setGrantStates] = useState(() => Object.fromEntries(brain.grants.map((grant) => [grant.slug, grant.status])));

  const issueToken = async () => {
    setTokenBusy(true);
    try {
      setToken(await demoApi.issuePersonalToken());
    } finally {
      setTokenBusy(false);
    }
  };

  const copyToken = async () => {
    if (!token) return;
    await navigator.clipboard?.writeText(token);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  };

  const sync = async () => {
    setSyncState("syncing");
    try {
      const result = await demoApi.syncVault();
      setRevision(result.revision);
      setSyncState("done");
    } catch {
      setSyncState("idle");
    }
  };

  return (
    <>
      <section className="workspace-heading personal-heading">
        <div>
          <p className="section-label">PRIVATE WORKSPACE / MINJI</p>
          <h1>Personal Brain</h1>
          <p>Vault 원문은 비공개로 유지됩니다. Group에는 승인한 revision의 근거만 기여됩니다.</p>
        </div>
        <div className="privacy-shield"><Shield /><span><b>PRIVATE</b>Owner: minji</span></div>
      </section>

      <section className="personal-grid">
        <article className="vault-console">
          <header>
            <div className="console-icon"><Vault size={24} /></div>
            <div><p className="section-label">CONNECTED VAULT</p><h2>{brain.vaultAlias}</h2></div>
            <span className="connection-state"><i />연결됨</span>
          </header>
          <div className="vault-telemetry">
            <div><span>HEAD REVISION</span><strong className="mono">{revision}</strong></div>
            <div><span>LAST SYNC</span><strong>{syncState === "done" ? "방금" : brain.lastSync}</strong></div>
            <div><span>MARKDOWN</span><strong>{brain.totalFiles}<small> files</small></strong></div>
          </div>
          <div className="delta-panel">
            <div className="delta-title"><h3>다음 sync 변경 사항</h3><span>3 DELTAS / 12.5 KB</span></div>
            <ul>
              {brain.changedFiles.map((file) => (
                <li key={file.path}><span className={`file-state state-${file.state}`}>{file.state}</span><code>{file.path}</code><small>{file.size}</small></li>
              ))}
            </ul>
          </div>
          <button className="button button-citron sync-button" onClick={sync} disabled={syncState === "syncing"}>
            {syncState === "syncing" ? <><Sync className="spin" /> 변경 파일 업로드 중…</> : syncState === "done" ? <><Check /> Revision 생성 완료</> : <><Sync /> 변경 3개 Sync now</>}
          </button>
          <p className="sync-footnote"><Lock size={14} /> 전체 428개가 아니라 변경된 Markdown만 업로드합니다. 서버는 Vault에 쓰지 않습니다.</p>
        </article>

        <aside className="token-lab">
          <div className="token-ornament"><Key size={34} /></div>
          <p className="section-label">PERSONAL API TOKEN</p>
          <h2>Obsidian과<br />안전하게 연결하기</h2>
          <p>토큰은 한 번만 표시됩니다. Obsidian Desktop 플러그인의 설정 화면에 붙여넣으세요.</p>
          {!token ? (
            <button className="button button-outline-light" onClick={issueToken} disabled={tokenBusy}><Key />{tokenBusy ? "발급하는 중…" : "새 토큰 발급"}</button>
          ) : (
            <div className="issued-token" role="status">
              <span className="token-warning">지금 복사하세요 · 다시 볼 수 없습니다</span>
              <code>{token}</code>
              <button onClick={copyToken}>{copied ? <><Check />복사됨</> : <><Copy />복사</>}</button>
            </div>
          )}
          <ol className="token-steps">
            <li><span>1</span><p><b>Community plugin 설치</b><small>Group Brain Sync</small></p></li>
            <li><span>2</span><p><b>Server URL 입력</b><small>https://brain.example.kr</small></p></li>
            <li><span>3</span><p><b>Token 붙여넣기</b><small>OS secure storage에 저장</small></p></li>
          </ol>
        </aside>
      </section>

      <section className="grants-section">
        <header className="section-header compact">
          <div><p className="section-label">CONTRIBUTION GRANTS</p><h2>내 지식의 공개 경계</h2></div>
          <p>일시정지하거나 철회하면 해당 근거는 즉시 검색과 답변에서 차단됩니다.</p>
        </header>
        <div className="grant-table" role="table" aria-label="Group 기여 현황">
          <div className="grant-row grant-header" role="row"><span role="columnheader">Group Brain</span><span role="columnheader">권한</span><span role="columnheader">기여 시작</span><span role="columnheader">제어</span></div>
          {brain.grants.map((grant) => {
            const status = grantStates[grant.slug];
            return (
              <div className="grant-row" role="row" key={grant.slug}>
                <span role="cell"><b>{grant.group}</b><small>/{grant.slug}</small></span>
                <span role="cell"><i className={`grant-status grant-${status.toLowerCase()}`} />{status}</span>
                <span role="cell">{grant.since}</span>
                <span role="cell">
                  {status === "ACTIVE" ? <button onClick={() => setGrantStates((current) => ({ ...current, [grant.slug]: "PAUSED" }))}>일시정지</button> : status === "PAUSED" ? <button onClick={() => setGrantStates((current) => ({ ...current, [grant.slug]: "ACTIVE" }))}>다시 기여</button> : <span>Owner 승인 대기</span>}
                </span>
              </div>
            );
          })}
        </div>
      </section>
    </>
  );
}
