"use client";

// The capped one-hop view around the focus account: the neighbours the API ranked into the graph
// (at most 50; the omitted count is shown), placed around the focus in canonical order (exhibit,
// label, ref) so a filter change doesn't reshuffle them. Each observed edge is its own line: the
// pattern names the type (solid direct, dash-dot recipient, dashed reply, dotted co-posting) and the arrow the
// direction; the same is in words in the table, which is the keyboard path. A click selects the
// neighbour's edge, synchronised with the table.
import type { CaseCommunicationsResponse, CommunicationEdge } from "@/lib/api/types";
import s from "../timeline/timeline.module.css";

const W = 560;
const H = 380;
const CX = W / 2;
const CY = H / 2;
const R = 140;
export const DASH: Record<string, string | undefined> = { direct: undefined, recipient: "10 3 2 3", reply: "7 4", co_post: "2 4" };
export const TYPE: Record<string, string> = { direct: "Direct", recipient: "Recipient", reply: "Reply", co_post: "Co-posting" };
export const DIR: Record<string, string> = { outgoing: "focus → account", incoming: "account → focus", undirected: "both posted" };

function selectedText(n: number, sel: CommunicationEdge | null): string {
  if (n === 0) return "No neighbours under these filters.";
  if (!sel) return `${n} neighbour${n === 1 ? "" : "s"} shown, ranked by directed count, then shared conversations, then most recent`;
  const what = sel.count_unit.replace(/_/g, " ");
  return `Selected: ${TYPE[sel.edge_type]}, ${DIR[sel.direction]}, ${sel.neighbor.label} (${sel.neighbor.file_id}), ${sel.count} ${what}${sel.count === 1 ? "" : "s"}`;
}

const short = (x: string, n = 16) => (x.length > n ? `${x.slice(0, n - 1)}…` : x);

export function EgoView({
  data,
  selected,
  onSelect,
}: {
  data: CaseCommunicationsResponse;
  selected: string | null;
  onSelect: (edge: CommunicationEdge) => void;
}) {
  const p = data.result.payload;
  const nodes = [...p.graph].sort(
    (a, b) =>
      a.neighbor.file_id.localeCompare(b.neighbor.file_id, undefined, { numeric: true }) ||
      a.neighbor.label.localeCompare(b.neighbor.label) ||
      a.neighbor.account.account_ref.localeCompare(b.neighbor.account.account_ref),
  );
  const n = nodes.length;
  const sel = p.graph.flatMap((g) => g.edges).find((x) => x.edge_id === selected) ?? null;

  if (n === 0)
    return (
      <div className={s.ego}>
        <p className={`${s.note}`} data-testid="ego-selected">
          No neighbours of {p.focus.label} under these filters.
        </p>
      </div>
    );
  return (
    <div className={s.ego}>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className={s.egoSvg}
        role="img"
        aria-label={`One-hop view of ${p.focus.label}: ${n} neighbour${n === 1 ? "" : "s"} shown${
          p.n_neighbors_omitted ? `, ${p.n_neighbors_omitted} omitted` : ""
        }. The relationships table lists the same edges.`}
      >
        <defs>
          <marker id="ego-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M0,0 L10,5 L0,10 z" fill="currentColor" />
          </marker>
        </defs>
        {nodes.map((g, i) => {
          const a = -Math.PI / 2 + (2 * Math.PI * i) / Math.max(1, n);
          const nx = CX + R * Math.cos(a);
          const ny = CY + R * Math.sin(a);
          const len = Math.hypot(nx - CX, ny - CY) || 1;
          const ux = (nx - CX) / len;
          const uy = (ny - CY) / len;
          const right = Math.cos(a) >= 0;
          const isSelNode = !!sel && g.edges.some((x) => x.edge_id === sel.edge_id);
          return (
            <g key={g.neighbor.account.account_ref} data-neighbor={g.neighbor.label}>
              {g.edges.map((x, k) => {
                const off = (k - (g.edges.length - 1) / 2) * 5;
                const ox = -uy * off;
                const oy = ux * off;
                const x1 = CX + ux * 14 + ox;
                const y1 = CY + uy * 14 + oy;
                const x2 = nx - ux * 10 + ox;
                const y2 = ny - uy * 10 + oy;
                const on = x.edge_id === selected;
                return (
                  <line
                    key={x.edge_id}
                    x1={x1}
                    y1={y1}
                    x2={x2}
                    y2={y2}
                    className={on ? `${s.egoEdge} ${s.egoEdgeSel}` : s.egoEdge}
                    strokeDasharray={DASH[x.edge_type]}
                    markerEnd={x.direction === "outgoing" ? "url(#ego-arrow)" : undefined}
                    markerStart={x.direction === "incoming" ? "url(#ego-arrow)" : undefined}
                    onClick={() => onSelect(x)}
                  >
                    <title>{`${TYPE[x.edge_type]}, ${DIR[x.direction]}: ${x.count}`}</title>
                  </line>
                );
              })}
              <circle
                cx={nx}
                cy={ny}
                r={7}
                className={isSelNode ? `${s.egoDot} ${s.egoDotSel}` : s.egoDot}
                onClick={() => g.edges[0] && onSelect(g.edges[0])}
              />
              <text
                x={nx + (right ? 11 : -11)}
                y={ny + 4}
                textAnchor={right ? "start" : "end"}
                className={s.egoLabel}
                onClick={() => g.edges[0] && onSelect(g.edges[0])}
              >
                {short(g.neighbor.label)} <tspan className={s.egoEx}>{g.neighbor.file_id}</tspan>
              </text>
            </g>
          );
        })}
        <circle cx={CX} cy={CY} r={11} className={s.egoFocus} />
        <text x={CX} y={CY + 28} textAnchor="middle" className={s.egoFocusLabel}>
          {short(p.focus.label, 22)}
        </text>
      </svg>
      <div className={s.legend} aria-hidden>
        <span>
          <svg width="26" height="8">
            <line x1="0" y1="4" x2="26" y2="4" className={s.egoEdge} />
          </svg>
          direct
        </span>
        <span>
          <svg width="26" height="8">
            <line x1="0" y1="4" x2="26" y2="4" className={s.egoEdge} strokeDasharray={DASH.recipient} />
          </svg>
          recipient
        </span>
        <span>
          <svg width="26" height="8">
            <line x1="0" y1="4" x2="26" y2="4" className={s.egoEdge} strokeDasharray={DASH.reply} />
          </svg>
          reply
        </span>
        <span>
          <svg width="26" height="8">
            <line x1="0" y1="4" x2="26" y2="4" className={s.egoEdge} strokeDasharray={DASH.co_post} />
          </svg>
          co-posting
        </span>
        <span>arrow: direction of the message, recipient listing or reply</span>
      </div>
      <p className={s.noteInline} aria-live="polite" data-testid="ego-selected">
        {selectedText(n, sel)}
        {p.n_neighbors_omitted > 0 && ` · ${p.n_neighbors_omitted} more not drawn (all are in the table)`}
      </p>
    </div>
  );
}

/** The line pattern of an edge type, as in the diagram. */
export function TypeSwatch({ t }: { t: string }) {
  return (
    <svg width="22" height="8" aria-hidden className={s.swatch}>
      <line x1="0" y1="4" x2="22" y2="4" className={s.egoEdge} strokeDasharray={DASH[t]} />
    </svg>
  );
}
