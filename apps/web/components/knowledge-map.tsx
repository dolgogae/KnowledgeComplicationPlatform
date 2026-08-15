"use client";

import { useMemo, useState } from "react";

import type { KnowledgeLink, KnowledgeNode } from "@/lib/types";

const nodeSize: Record<KnowledgeNode["type"], { width: number; height: number }> = {
  topic: { width: 118, height: 60 },
  entity: { width: 134, height: 58 },
  claim: { width: 174, height: 64 },
  evidence: { width: 124, height: 56 },
};

export function KnowledgeMap({ nodes, links }: { nodes: KnowledgeNode[]; links: KnowledgeLink[] }) {
  const [selectedId, setSelectedId] = useState("claim-17");
  const [zoom, setZoom] = useState(1);
  const selected = nodes.find((node) => node.id === selectedId) ?? nodes[0];
  const positions = useMemo(() => new Map(nodes.map((node) => [node.id, node])), [nodes]);

  const select = (node: KnowledgeNode) => setSelectedId(node.id);

  return (
    <div className="knowledge-map-shell">
      <div className="map-toolbar">
        <div className="map-legend" aria-label="노드 범례">
          <span><i className="legend-topic" />Topic</span>
          <span><i className="legend-entity" />Entity</span>
          <span><i className="legend-claim" />Claim</span>
          <span><i className="legend-evidence" />Evidence</span>
        </div>
        <div className="zoom-controls" aria-label="지도 확대/축소">
          <button onClick={() => setZoom((value) => Math.max(0.84, value - 0.08))} aria-label="축소">−</button>
          <span className="mono">{Math.round(zoom * 100)}%</span>
          <button onClick={() => setZoom((value) => Math.min(1.16, value + 0.08))} aria-label="확대">+</button>
        </div>
      </div>
      <div className="map-stage">
        <svg viewBox="0 0 880 430" role="img" aria-labelledby="map-title map-desc" style={{ transform: `scale(${zoom})` }}>
          <title id="map-title">JVM 운영 지식 지도</title>
          <desc id="map-desc">주제에서 엔티티, 주장, 근거로 연결되는 탐색 가능한 그래프입니다.</desc>
          <defs>
            <marker id="arrow-default" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" /></marker>
          </defs>
          <g className="map-grid" aria-hidden="true">
            {Array.from({ length: 9 }).map((_, i) => <line key={`v${i}`} x1={i * 110} x2={i * 110} y1="0" y2="430" />)}
            {Array.from({ length: 5 }).map((_, i) => <line key={`h${i}`} x1="0" x2="880" y1={i * 107.5} y2={i * 107.5} />)}
          </g>
          <g aria-hidden="true">
            {links.map((link, index) => {
              const from = positions.get(link.from);
              const to = positions.get(link.to);
              if (!from || !to) return null;
              return <path key={`${link.from}-${link.to}-${index}`} className={`map-link link-${link.kind}`} d={`M ${from.x} ${from.y} C ${(from.x + to.x) / 2} ${from.y}, ${(from.x + to.x) / 2} ${to.y}, ${to.x} ${to.y}`} />;
            })}
          </g>
          {nodes.map((node) => {
            const size = nodeSize[node.type];
            const active = node.id === selectedId;
            return (
              <g
                key={node.id}
                className={`map-node map-node-${node.type}${active ? " is-selected" : ""}${node.conflict ? " is-conflict" : ""}`}
                role="button"
                tabIndex={0}
                aria-label={`${node.type}, ${node.label}, ${node.detail}`}
                aria-pressed={active}
                onClick={() => select(node)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" || event.key === " ") {
                    event.preventDefault();
                    select(node);
                  }
                }}
              >
                <rect x={node.x - size.width / 2} y={node.y - size.height / 2} width={size.width} height={size.height} rx={node.type === "topic" ? 30 : 4} />
                <text className="node-label" x={node.x} y={node.y - 4}>{node.label}</text>
                <text className="node-detail" x={node.x} y={node.y + 15}>{node.detail}</text>
                {node.conflict && <circle className="conflict-pip" cx={node.x + size.width / 2 - 4} cy={node.y - size.height / 2 + 4} r="6" />}
              </g>
            );
          })}
        </svg>
        <aside className={`map-selection selection-${selected.type}`} aria-live="polite">
          <p className="mono">SELECTED / {selected.type.toUpperCase()}</p>
          <strong>{selected.label}</strong>
          <span>{selected.detail}</span>
          {selected.conflict && <em>Conflict set CS-004에 포함됨</em>}
        </aside>
      </div>
    </div>
  );
}
