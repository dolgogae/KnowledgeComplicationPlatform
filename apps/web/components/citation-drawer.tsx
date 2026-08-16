"use client";

import { useEffect, useRef } from "react";

import { Close, ExternalLink, Lock } from "./icons";
import { truncateSnippet } from "@/lib/knowledge";
import type { Citation } from "@/lib/types";

export function CitationDrawer({ citation, onClose }: { citation: Citation | null; onClose: () => void }) {
  const closeRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!citation) return;
    const previous = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      previous?.focus();
    };
  }, [citation, onClose]);

  if (!citation) return null;

  return (
    <div className="drawer-layer" role="presentation">
      <button className="drawer-scrim" aria-label="근거 패널 닫기" onClick={onClose} />
      <aside className="citation-drawer" role="dialog" aria-modal="true" aria-labelledby="citation-title">
        <header className="drawer-header">
          <div>
            <p className="section-label">EXACT EVIDENCE / {citation.id}</p>
            <h2 id="citation-title">근거 원문</h2>
          </div>
          <button ref={closeRef} className="icon-button" onClick={onClose} aria-label="근거 패널 닫기"><Close /></button>
        </header>
        <div className="evidence-stamp"><span>VERIFIED</span><small>원문 대조 완료</small></div>
        <blockquote className="evidence-quote">“{truncateSnippet(citation.snippet)}”</blockquote>
        <dl className="provenance-list">
          <div><dt>Vault alias</dt><dd>{citation.vaultAlias}</dd></div>
          <div><dt>문서 경로</dt><dd>{citation.path}</dd></div>
          <div><dt>Heading</dt><dd>{citation.heading}</dd></div>
          <div><dt>Lines</dt><dd>{citation.lines}</dd></div>
          <div><dt>Revision at</dt><dd>{citation.revisionAt}</dd></div>
          <div><dt>Revision ID</dt><dd>{citation.revision}</dd></div>
          {citation.chunkId && <div><dt>Chunk ID</dt><dd>{citation.chunkId}</dd></div>}
          {citation.sha256 && <div><dt>SHA-256</dt><dd>{citation.sha256}</dd></div>}
        </dl>
        <div className="privacy-note"><Lock size={16} /><p>공개 승인을 받은 snippet만 표시합니다. 전체 Personal Brain note에는 접근할 수 없습니다.</p></div>
        <div className="button button-outline drawer-action" aria-label="Evidence record is displayed in this panel"><ExternalLink /> Evidence record · {citation.evidenceId}</div>
      </aside>
    </div>
  );
}
