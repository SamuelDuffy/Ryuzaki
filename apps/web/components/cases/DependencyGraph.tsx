"use client";

// ER09: the compact dependency graph (inline SVG) and the node links shared with its table.
// Sources sit on the left, duplicates and derivatives in the middle, comparisons on the right.
// Every node is a real link: an exhibit opens in the Evidence tab, a comparison its report.
import type { ReactNode } from "react";
import type { DeclarationBasis, DependencyNode, DependencyRelation, DerivedKind } from "@/lib/api/dependencies";
import { EMPTY_SCOPE, caseHash, type CaseLocation } from "@/lib/caseScope";
import v from "./caseView.module.css";
import d from "./dependencies.module.css";
import type { Workspace } from "./workspace";

export const DERIVED: Record<DerivedKind, string> = {
  preview: "preview",
  redacted: "redaction",
  text_ocr: "OCR text",
  text_transcript: "transcript",
  copy: "copy",
  other: "other derivative",
};
export const BASIS: Record<DeclarationBasis, string> = {
  acquisition_record: "acquisition record",
  case_documents: "case documents",
  examiner_knowledge: "your knowledge",
  other: "other",
};
const METHOD: Record<string, string> = {
  identical_sha256: "identical bytes",
  derivative_store: "derivative record",
  text_reuse: "text reuse",
  comparison_inputs: "recorded comparison inputs",
};
export const KIND: Record<string, string> = {
  message: "messages",
  record: "records",
  image: "image",
  document: "document",
  video: "video",
  audio: "audio",
  unsupported: "unsupported file",
};
const GRAPH_MAX = 60;
const W = 120;
const H = 22;
const ROW = 30;
const COLS = [44, 230, 416] as const;
const VIEW_W = COLS[2] + W + 4;

export function basisText(r: DependencyRelation): string {
  const b = r.basis;
  if (b.kind === "examiner_declared") {
    const why = b.declared_basis ? BASIS[b.declared_basis] : "basis not recorded";
    return `Declared by you · ${why}${b.audit_seq != null ? ` · trail #${b.audit_seq}` : ""}`;
  }
  return `Computed · ${METHOD[b.method ?? ""] ?? b.method ?? "method"} · version ${b.method_version ?? "not recorded"}`;
}

export function nodeLabel(n: DependencyNode, rels: DependencyRelation[]): string {
  if (n.kind === "analysis") return `Comparison ${(n.analysis_id ?? "").slice(0, 8)}`;
  if (n.kind === "derivative") {
    const r = rels.find((x) => x.from_node === n.node_id && x.kind === "derived_from");
    return `${n.file_id ?? ""} ${r?.derived_kind ? DERIVED[r.derived_kind] : "derivative"}`;
  }
  return n.node_id;
}

/** Where a node opens: a whole image or file opens its detail in the Evidence tab; messages and
 *  records open the exhibit's rows; a comparison opens its report. */
function target(n: DependencyNode): { hash?: CaseLocation; href?: string } {
  if (n.kind === "analysis") return { href: `/report/${encodeURIComponent(n.analysis_id ?? "")}` };
  const fid = n.file_id ?? "";
  const whole = n.artifact_kind === "image" || n.artifact_kind === "unsupported";
  if (n.ref && whole) {
    const key = n.artifact_kind === "image" ? "i" : "w";
    return { hash: { tab: "evidence", scope: EMPTY_SCOPE, params: { x: `${fid}.${n.ref.parse_revision}.${key}` } } };
  }
  return { hash: { tab: "evidence", scope: { ...EMPTY_SCOPE, fileIds: [fid] }, params: {} } };
}

export function NodeLink({
  n,
  label,
  go,
  children,
  className,
  active,
  onActive,
}: {
  n: DependencyNode;
  label: string;
  go: Workspace["go"];
  children?: ReactNode;
  className?: string;
  active?: boolean;
  onActive: (id: string | null) => void;
}) {
  const t = target(n);
  const href = t.href ?? (t.hash ? caseHash(t.hash) : "#");
  return (
    <a
      href={href}
      className={className}
      data-node={n.node_id}
      data-kind={n.kind}
      data-active={active ? "true" : undefined}
      aria-label={children ? `Open ${label}` : undefined}
      onClick={(e) => {
        if (!t.hash) return;
        e.preventDefault();
        go({ tab: t.hash.tab, scope: t.hash.scope, params: t.hash.params }, true);
      }}
      onMouseEnter={() => onActive(n.node_id)}
      onMouseLeave={() => onActive(null)}
      onFocus={() => onActive(n.node_id)}
      onBlur={() => onActive(null)}
    >
      {children ?? label}
    </a>
  );
}

type Pt = { x: number; y: number };

function column(n: DependencyNode): 0 | 1 | 2 {
  if (n.kind === "analysis") return 2;
  return n.sources.length === 1 && n.sources[0] === n.node_id ? 0 : 1;
}

function edgePath(a: Pt, b: Pt): string {
  if (a.x === b.x) {
    // Same column (copied passages between sources): an arc on the left.
    const y1 = a.y + H / 2;
    const y2 = b.y + H / 2;
    const bulge = Math.min(40, 10 + Math.abs(y2 - y1) / 5);
    return `M ${a.x} ${y1} C ${a.x - bulge} ${y1}, ${b.x - bulge} ${y2}, ${b.x} ${y2}`;
  }
  const [l, r] = a.x < b.x ? [a, b] : [b, a];
  const x1 = l.x + W;
  const mid = (x1 + r.x) / 2;
  return `M ${x1} ${l.y + H / 2} C ${mid} ${l.y + H / 2}, ${mid} ${r.y + H / 2}, ${r.x} ${r.y + H / 2}`;
}

/** Sources stack on the left in exhibit order; each derived node and comparison sits level with
 *  the first node it depends on (or the next free row), so lines stay short. */
function layout(nodes: DependencyNode[], relations: DependencyRelation[]) {
  const row = new Map<string, number>();
  const next: [number, number, number] = [0, 0, 0];
  const place = (k: 0 | 1 | 2, list: { n: DependencyNode; want: number }[]) => {
    for (const { n, want } of [...list].sort((a, b) => a.want - b.want)) {
      const r = Math.max(want, next[k]);
      row.set(n.node_id, r);
      next[k] = r + 1;
    }
  };
  const want = (ids: string[]) => Math.min(...ids.map((id) => row.get(id) ?? Infinity), Infinity);
  const col0 = nodes.filter((n) => column(n) === 0);
  place(0, col0.map((n, i) => ({ n, want: i })));
  const col1 = nodes.filter((n) => column(n) === 1);
  place(1, col1.map((n) => ({ n, want: Math.min(want(n.sources), nodes.length) })));
  const inputs = (id: string) => relations.filter((r) => r.kind === "input_to" && r.to_node === id).map((r) => r.from_node);
  const col2 = nodes.filter((n) => column(n) === 2);
  place(2, col2.map((n) => ({ n, want: Math.min(want(inputs(n.node_id)), nodes.length) })));
  const placed = nodes.map((n) => ({ n, p: { x: COLS[column(n)], y: 10 + (row.get(n.node_id) ?? 0) * ROW } }));
  return { placed, nRows: Math.max(...next) };
}

const LEGEND:[string, Record<string, string>][] = [
  ["duplicate or derivative (computed)", {}],
  ["derived from (declared by you)", { "data-basis": "examiner_declared" }],
  ["copied passages (does not merge sources)", { "data-kind": "shares_content" }],
  ["comparison input", { "data-kind": "input_to" }],
];

/** Exhibits with no recorded relation, as one line of links (each opens its exhibit). */
function Loose({
  nodes,
  all,
  go,
  active,
  onActive,
}: {
  nodes: DependencyNode[];
  all?: boolean;
  go: Workspace["go"];
  active: string | null;
  onActive: (id: string | null) => void;
}) {
  if (!nodes.length) return null;
  return (
    <p className={d.loose} data-testid="dependency-unrelated">
      {all ? "No exhibit has a recorded relation" : "No recorded relation"} ({nodes.length}):{" "}
      {nodes.map((n, i) => (
        <span key={n.node_id}>
          {i > 0 && ", "}
          <NodeLink n={n} label={n.node_id} go={go} active={active === n.node_id} onActive={onActive} />
        </span>
      ))}
    </p>
  );
}

export function DependencyGraph({
  nodes,
  relations,
  active,
  onActive,
  go,
}: {
  nodes: DependencyNode[];
  relations: DependencyRelation[];
  active: string | null;
  onActive: (id: string | null) => void;
  go: Workspace["go"];
}) {
  // Full-site review: an exhibit with no relation is listed in one line, not drawn as a box.
  const related = new Set(relations.flatMap((r) => [r.from_node, r.to_node]));
  const loose = nodes.filter((n) => n.kind === "exhibit" && !related.has(n.node_id));
  const drawn = nodes.filter((n) => n.kind !== "exhibit" || related.has(n.node_id));
  const { placed, nRows } = layout(drawn.slice(0, GRAPH_MAX), relations);
  const pos = new Map(placed.map(({ n, p }) => [n.node_id, p]));
  const edges = relations.flatMap((r) => {
    const a = pos.get(r.from_node);
    const b = pos.get(r.to_node);
    return a && b ? [{ r, path: edgePath(a, b) }] : [];
  });
  const height = Math.max(nRows, 1) * ROW + 10;
  if (!drawn.length) return <Loose nodes={loose} all go={go} active={active} onActive={onActive} />;
  return (
    <div className={d.graphWrap}>
      <svg
        className={d.graph}
        viewBox={`0 0 ${VIEW_W} ${height}`}
        role="group"
        aria-label="Dependency graph: sources on the left, duplicates and derivatives in the middle, comparisons on the right"
        data-testid="dependency-graph"
      >
        {edges.map(({ r, path }) => (
          <path
            key={r.relation_id}
            className={d.edge}
            d={path}
            data-kind={r.kind}
            data-basis={r.basis.kind}
            data-active={active && (r.from_node === active || r.to_node === active) ? "true" : undefined}
          />
        ))}
        {placed.map(({ n, p }) => {
          const label = nodeLabel(n, relations);
          return (
            <NodeLink key={n.node_id} n={n} label={label} go={go} className={d.node} active={active === n.node_id} onActive={onActive}>
              <rect x={p.x} y={p.y} width={W} height={H} rx={5} />
              <text x={p.x + 8} y={p.y + 15}>
                {label.length > 17 ? `${label.slice(0, 16)}…` : label}
                {n.kind === "exhibit" && n.artifact_kind && <tspan className={d.sub}> {KIND[n.artifact_kind] ?? n.artifact_kind}</tspan>}
              </text>
            </NodeLink>
          );
        })}
      </svg>
      {drawn.length > GRAPH_MAX && (
        <p className={v.panelNote}>
          The graph shows the first {GRAPH_MAX} related nodes; the table lists all {nodes.length}.
        </p>
      )}
      <Loose nodes={loose} go={go} active={active} onActive={onActive} />
      <ul className={d.legend} aria-label="Line styles">
        {LEGEND.map(([text, attrs]) => (
          <li key={text}>
            <svg viewBox="0 0 28 8" aria-hidden="true">
              <path className={d.edge} d="M 0 4 L 28 4" {...attrs} />
            </svg>
            {text}
          </li>
        ))}
      </ul>
    </div>
  );
}
