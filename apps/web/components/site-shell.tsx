"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";

import { Nodes } from "./icons";
import { demoLoginEnabled, runtimeApi } from "@/lib/runtime-api";

const links = [
  { href: "/", label: "공개 지도" },
  { href: "/personal", label: "Personal Brain" },
  { href: "/owner", label: "Owner Lab" },
];

export function SiteHeader() {
  const pathname = usePathname();
  const [sessionName, setSessionName] = useState(runtimeApi.fixtures ? "minji" : null);
  const [loginBusy, setLoginBusy] = useState<string | null>(null);
  const [loginError, setLoginError] = useState<string | null>(null);

  const demoLogin = async (username: "minji" | "alice" | "bob" | "guest") => {
    setLoginBusy(username);
    setLoginError(null);
    try {
      const session = await runtimeApi.loginDemo(username);
      setSessionName(session.user.login);
    } catch (reason) {
      setLoginError(reason instanceof Error ? reason.message : "로그인하지 못했습니다.");
    } finally {
      setLoginBusy(null);
    }
  };

  return (
    <header className="site-header">
      <Link className="wordmark" href="/" aria-label="Group Brain 홈">
        <span className="wordmark-mark"><Nodes size={17} /></span>
        <span>Group Brain</span>
        <span className="wordmark-beta">MVP</span>
      </Link>
      <nav className="main-nav" aria-label="주요 메뉴">
        {links.map((link) => {
          const active = link.href === "/" ? pathname === "/" : pathname.startsWith(link.href);
          return <Link key={link.href} href={link.href} aria-current={active ? "page" : undefined}>{link.label}</Link>;
        })}
      </nav>
      <details className="auth-menu">
        <summary className="session-chip" aria-label={sessionName ? `현재 로그인 사용자 ${sessionName}` : "로그인 메뉴"}>
          <span className={sessionName ? "presence-dot" : "presence-dot is-offline"} />
          <span className="session-name">{sessionName ?? "로그인"}</span>
          <span className="session-role">{sessionName ? "SESSION" : "GITHUB / DEMO"}</span>
        </summary>
        <div className="auth-panel">
          <p className="mono">IDENTITY GATE</p>
          <a className="button button-dark" href={runtimeApi.githubLoginUrl(pathname)}>GitHub로 로그인</a>
          {demoLoginEnabled() && <><span>또는 데모 역할 선택</span><div className="demo-identities">
            {(["minji", "alice", "bob", "guest"] as const).map((username) => <button key={username} disabled={Boolean(loginBusy)} onClick={() => void demoLogin(username)}>{loginBusy === username ? "…" : username}</button>)}
          </div></>}
          {loginError && <p className="auth-error" role="alert">{loginError}</p>}
          {!sessionName && <small>현재 세션 조회 endpoint가 없어 새로고침 후에는 로그인 상태를 추정하지 않습니다.</small>}
        </div>
      </details>
    </header>
  );
}

export function SiteFooter() {
  return (
    <footer className="site-footer">
      <p>Group Brain / 공개 지식의 출처를 끝까지 보존합니다.</p>
      <p className="mono">SYSTEM 0.1.0 · SEOUL · POLICY SAFE</p>
    </footer>
  );
}
