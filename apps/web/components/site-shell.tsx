"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { Nodes } from "./icons";

const links = [
  { href: "/", label: "공개 지도" },
  { href: "/personal", label: "Personal Brain" },
  { href: "/owner", label: "Owner Lab" },
];

export function SiteHeader() {
  const pathname = usePathname();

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
      <div className="session-chip" aria-label="현재 로그인 사용자">
        <span className="presence-dot" />
        <span className="session-name">minji</span>
        <span className="session-role">OWNER</span>
      </div>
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
