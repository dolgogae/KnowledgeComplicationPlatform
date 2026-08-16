import Link from "next/link";

import { ArrowUpRight } from "./icons";
import { formatCount } from "@/lib/knowledge";
import type { GroupSummary } from "@/lib/types";

export function GroupCard({ group, index }: { group: GroupSummary; index: number }) {
  return (
    <article className={`group-card accent-${group.accent}`}>
      <div className="card-index mono">{String(index + 1).padStart(2, "0")}</div>
      <div className="group-card-body">
        <div className="card-kicker">
          <span>{group.eyebrow}</span>
          <span className={`status-label status-${group.status.replace(" ", "-")}`}><i />{group.status}</span>
        </div>
        <h2><Link href={`/groups/${group.slug}`}>{group.name}</Link></h2>
        <p>{group.description}</p>
        <div className="topic-row" aria-label="주요 주제">
          {group.topics.map((topic) => <span key={topic}>{topic}</span>)}
        </div>
      </div>
      <div className="group-card-stats">
          <div><strong>{group.health}</strong><span>HEALTH</span></div>
        <dl>
          <div><dt>Claims</dt><dd>{formatCount(group.claims)}</dd></div>
          <div><dt>Evidence</dt><dd>{formatCount(group.evidence)}</dd></div>
          <div><dt>Contributors</dt><dd>{formatCount(group.members)}</dd></div>
        </dl>
        <div className="card-version mono"><span>{group.version}</span><span>{group.updatedAt}</span></div>
        <Link className="round-link" href={`/groups/${group.slug}`} aria-label={`${group.name} 열기`}><ArrowUpRight /></Link>
      </div>
    </article>
  );
}
