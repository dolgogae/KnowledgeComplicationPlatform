"use client";

import { FormEvent, useEffect, useState } from "react";

import { Check, Copy, Key, Lock, Shield, Sync, Vault } from "./icons";
import { runtimeApi } from "@/lib/runtime-api";
import type { PersonalBrain } from "@/lib/types";

type SyncState = "idle" | "syncing" | "done";
const VAULT_ID_KEY = "group-brain.vault-id";
const VAULT_ALIAS_KEY = "group-brain.vault-alias";

export function PersonalDashboard({ initialBrain }: { initialBrain: PersonalBrain | null }) {
  const [brain, setBrain] = useState<PersonalBrain | null>(initialBrain);
  const [token, setToken] = useState<string | null>(null);
  const [tokenBusy, setTokenBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const [syncState, setSyncState] = useState<SyncState>("idle");
  const [alias, setAlias] = useState("");
  const [vaultBusy, setVaultBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [contributionSlug, setContributionSlug] = useState("on-prem-devops");
  const [contributionBusy, setContributionBusy] = useState(false);
  const [contributionNotice, setContributionNotice] = useState<string | null>(null);

  useEffect(() => {
    if (initialBrain || runtimeApi.fixtures) return;
    const vaultId = window.localStorage.getItem(VAULT_ID_KEY);
    const storedAlias = window.localStorage.getItem(VAULT_ALIAS_KEY);
    if (!vaultId || !storedAlias) return;
    setVaultBusy(true);
    runtimeApi.getVault(vaultId, storedAlias)
      .then(setBrain)
      .catch((reason: unknown) => setError(reason instanceof Error ? reason.message : "Vault HEAD를 불러오지 못했습니다."))
      .finally(() => setVaultBusy(false));
  }, [initialBrain]);

  const issueToken = async () => {
    setTokenBusy(true);
    setError(null);
    try {
      setToken(await runtimeApi.issuePersonalToken());
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Personal API Token을 발급하지 못했습니다.");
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

  const createVault = async (event: FormEvent) => {
    event.preventDefault();
    const clean = alias.trim();
    if (!clean) return;
    setVaultBusy(true);
    setError(null);
    try {
      const vault = await runtimeApi.createVault(clean);
      window.localStorage.setItem(VAULT_ID_KEY, vault.id);
      window.localStorage.setItem(VAULT_ALIAS_KEY, vault.alias);
      setBrain(await runtimeApi.getVault(vault.id, vault.alias));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Vault source를 만들지 못했습니다.");
    } finally {
      setVaultBusy(false);
    }
  };

  const refreshHead = async () => {
    if (!brain?.vaultId) return;
    setVaultBusy(true);
    setError(null);
    try {
      setBrain(await runtimeApi.getVault(brain.vaultId, brain.vaultAlias));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Vault HEAD를 갱신하지 못했습니다.");
    } finally {
      setVaultBusy(false);
    }
  };

  const sync = async () => {
    if (!runtimeApi.fixtures) return;
    setSyncState("syncing");
    setError(null);
    try {
      const result = await runtimeApi.syncFixtureVault();
      setBrain((current) => current ? { ...current, revision: result.revision, lastSync: "방금" } : current);
      setSyncState("done");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Sync를 완료하지 못했습니다.");
      setSyncState("idle");
    }
  };

  const requestContribution = async (event: FormEvent) => {
    event.preventDefault();
    if (!brain?.vaultId || !contributionSlug.trim()) return;
    setContributionBusy(true);
    setError(null);
    try {
      const contribution = await runtimeApi.requestContribution(contributionSlug.trim(), brain.vaultId);
      setContributionNotice(contribution.state === "PENDING" ? "기여 신청이 PENDING 상태로 등록되었습니다. Owner 승인을 기다립니다." : `기여 상태: ${contribution.state}`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Vault 기여를 신청하지 못했습니다.");
    } finally {
      setContributionBusy(false);
    }
  };

  return (
    <>
      <section className="workspace-heading personal-heading">
        <div>
          <p className="section-label">PRIVATE WORKSPACE</p>
          <h1>Personal Brain</h1>
          <p>Vault 원문은 비공개로 유지됩니다. Group에는 승인한 revision의 근거만 기여됩니다.</p>
        </div>
        <div className="privacy-shield"><Shield /><span><b>PRIVATE</b>Session protected</span></div>
      </section>

      {error && <div className="decision-notice decision-error" role="alert"><Lock /><p>{error}</p><button onClick={() => setError(null)} aria-label="오류 닫기">×</button></div>}

      <section className="personal-grid">
        <article className="vault-console">
          {brain ? <>
            <header>
              <div className="console-icon"><Vault size={24} /></div>
              <div><p className="section-label">CONNECTED VAULT</p><h2>{brain.vaultAlias}</h2></div>
              <span className="connection-state"><i />HEAD 조회됨</span>
            </header>
            <div className="vault-telemetry">
              <div><span>HEAD REVISION</span><strong className="mono">{brain.revision}</strong></div>
              <div><span>LAST SYNC</span><strong>{brain.lastSync}</strong></div>
              <div><span>MARKDOWN</span><strong>{brain.totalFiles}<small> files</small></strong></div>
            </div>
            {brain.changedFiles.length ? <div className="delta-panel">
              <div className="delta-title"><h3>다음 sync 변경 사항</h3><span>{brain.changedFiles.length} DELTAS</span></div>
              <ul>{brain.changedFiles.map((file) => <li key={file.path}><span className={`file-state state-${file.state}`}>{file.state}</span><code>{file.path}</code><small>{file.size}</small></li>)}</ul>
            </div> : <div className="vault-empty"><Check /><p><b>서버 HEAD만 표시합니다.</b> 로컬 변경 manifest는 Obsidian 플러그인 안에서 계산됩니다.</p></div>}
            {runtimeApi.fixtures ? <button className="button button-citron sync-button" onClick={sync} disabled={syncState === "syncing"}>
              {syncState === "syncing" ? <><Sync className="spin" /> 변경 파일 업로드 중…</> : syncState === "done" ? <><Check /> Revision 생성 완료</> : <><Sync /> Fixture Sync now</>}
            </button> : <button className="button button-outline sync-button" onClick={() => void refreshHead()} disabled={vaultBusy}><Sync className={vaultBusy ? "spin" : undefined} />{vaultBusy ? "HEAD 확인 중…" : "서버 HEAD 새로고침"}</button>}
            <p className="sync-footnote"><Lock size={14} /> 실제 파일 업로드와 증분 sync는 Obsidian Desktop 플러그인에서 실행합니다.</p>
          </> : <div className="vault-onboarding">
            <div className="console-icon"><Vault size={24} /></div>
            <p className="section-label">NO VAULT SOURCE</p>
            <h2>첫 Vault source를 등록하세요</h2>
            <p>별칭만 서버에 등록합니다. 파일은 Token을 설정한 Obsidian 플러그인이 직접 동기화합니다.</p>
            <form onSubmit={createVault}>
              <label htmlFor="vault-alias">Vault alias</label>
              <input id="vault-alias" value={alias} onChange={(event) => setAlias(event.target.value)} placeholder="minji/platform-garden" maxLength={80} />
              <button className="button button-citron" disabled={vaultBusy}>{vaultBusy ? "등록 중…" : "Vault source 만들기"}</button>
            </form>
          </div>}
        </article>

        <aside className="token-lab">
          <div className="token-ornament"><Key size={34} /></div>
          <p className="section-label">PERSONAL API TOKEN</p>
          <h2>Obsidian과<br />안전하게 연결하기</h2>
          <p>토큰은 한 번만 표시됩니다. Obsidian Desktop 플러그인의 설정 화면에 붙여넣으세요.</p>
          {!token ? <button className="button button-outline-light" onClick={() => void issueToken()} disabled={tokenBusy}><Key />{tokenBusy ? "발급하는 중…" : "새 토큰 발급"}</button> : <div className="issued-token" role="status">
            <span className="token-warning">지금 복사하세요 · 다시 볼 수 없습니다</span><code>{token}</code>
            <button onClick={() => void copyToken()}>{copied ? <><Check />복사됨</> : <><Copy />복사</>}</button>
          </div>}
          <ol className="token-steps">
            <li><span>1</span><p><b>Community plugin 설치</b><small>Group Brain Sync</small></p></li>
            <li><span>2</span><p><b>Server URL 입력</b><small>{process.env.NEXT_PUBLIC_API_BASE_URL || "현재 origin"}</small></p></li>
            <li><span>3</span><p><b>Token 붙여넣기</b><small>OS secure storage에 저장</small></p></li>
          </ol>
        </aside>
      </section>

      <section className="grants-section">
        <header className="section-header compact"><div><p className="section-label">CONTRIBUTION GRANTS</p><h2>내 지식의 공개 경계</h2></div><p>일시정지하거나 철회하면 해당 근거는 즉시 검색과 답변에서 차단됩니다.</p></header>
        <form className="contribution-request" onSubmit={requestContribution}>
          <div><label htmlFor="contribution-group">기여할 Group slug</label><input id="contribution-group" value={contributionSlug} onChange={(event) => setContributionSlug(event.target.value)} placeholder="on-prem-devops" /></div>
          <button className="button button-dark" disabled={!brain?.vaultId || contributionBusy}>{contributionBusy ? "신청 중…" : "현재 Vault 기여 신청"}</button>
          <small>{brain?.vaultId ? `vaultId ${brain.vaultId}` : "먼저 Vault source를 등록하세요."}</small>
        </form>
        {contributionNotice && <div className="decision-notice" role="status"><Check /><p>{contributionNotice}</p><button onClick={() => setContributionNotice(null)} aria-label="알림 닫기">×</button></div>}
        {brain?.grants.length ? <div className="grant-table" role="table" aria-label="Group 기여 현황">
          <div className="grant-row grant-header" role="row"><span role="columnheader">Group Brain</span><span role="columnheader">권한</span><span role="columnheader">기여 시작</span><span role="columnheader">제어</span></div>
          {brain.grants.map((grant) => <div className="grant-row" role="row" key={grant.slug}><span role="cell"><b>{grant.group}</b><small>/{grant.slug}</small></span><span role="cell"><i className={`grant-status grant-${grant.status.toLowerCase()}`} />{grant.status}</span><span role="cell">{grant.since}</span><span role="cell">{runtimeApi.fixtures ? "Fixture 상태" : "Owner 정책 적용"}</span></div>)}
        </div> : <div className="api-boundary"><Lock /><p><b>내 grant 목록 API가 아직 없습니다.</b> 서버가 현재 사용자의 contribution 목록을 제공할 때까지 공개 상태를 추정하거나 변경 버튼을 만들지 않습니다.</p></div>}
      </section>
    </>
  );
}
