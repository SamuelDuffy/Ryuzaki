"use client";

// Phase 08: the summary tables of the conversation reconstruction (counts, exports, row-order
// conflicts, the examiner's decisions). One item per row; metadata only.
import type { DecisionBasis, ReconstructionPayload } from "@/lib/api/reconstruction";
import type { MessageRef } from "@/lib/api/types";
import v from "./caseView.module.css";
import m from "./modules.module.css";

export const BASES: [DecisionBasis, string][] = [
  ["examiner_knowledge", "Examiner knowledge"],
  ["acquisition_record", "Acquisition record"],
  ["case_documents", "Case documents"],
  ["other", "Other"],
];
const STALE: Record<string, string> = {
  source_deleted: "Not applied: an exhibit was removed",
  revision_incompatible: "Not applied: an exhibit changed",
};
export const at = (r: MessageRef) => `${r.file_id} row ${r.row_index}`;

const ORDER: Record<string, string> = {
  chronological: "Dated rows in time order",
  not_chronological: "Dated rows out of time order",
  undetermined: "Fewer than two dated rows",
};
const NAMESPACE: Record<string, string> = {
  grounded: "Conversation id read from the export",
  no_conversation_id: "No conversation id in the export",
  format_not_supported: "Format not reconciled yet",
  unavailable: "Can't be read",
};
export function CountsTable({ p }: { p: ReconstructionPayload }) {
  const c = p.counts;
  const rows: [string, number][] = [
    ["Messages observed in the exports (as the Timeline counts them)", c.n_observations],
    ["Records in the reconstructed sequence", c.n_records],
    ["Joined across exports: same message id, every check agrees", c.n_combined],
    ["Conflicts: same message id, a check differs", c.n_conflict],
    ["Decided by you", c.n_examiner],
    ["Possible duplicates: same content, no shared id", c.n_possible_duplicates],
    ["Undated records", c.n_time_unknown],
    ["Records bounded by row order", c.n_time_bounded],
    ["Replies linked to a message in another export", c.n_replies_across],
    ["Reply targets missing from every export", c.n_replies_missing],
    ["Row pairs in a different order in two exports", c.n_order_conflicts],
  ];
  return (
    <table className={m.table} aria-label="Observed and reconstructed counts" data-testid="reconstruction-counts">
      <tbody>
        {rows.map(([k, n]) => (
          <tr key={k}>
            <th scope="row">{k}</th>
            <td className={m.num}>{n.toLocaleString("en-GB")}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function ExhibitsTable({ p }: { p: ReconstructionPayload }) {
  return (
    <table className={m.table} aria-label="Exports in this reconstruction">
      <thead>
        <tr>
          <th scope="col">Exhibit</th>
          <th scope="col">Format</th>
          <th scope="col">Conversation</th>
          <th scope="col" className={m.num}>
            Messages
          </th>
          <th scope="col" className={m.num}>
            With message id
          </th>
          <th scope="col">Row order</th>
        </tr>
      </thead>
      <tbody>
        {p.exhibits.map((e) => (
          <tr key={e.file_id}>
            <th scope="row">
              <span className={v.ex}>{e.file_id}</span>
            </th>
            <td>{e.importer}</td>
            <td>
              {NAMESPACE[e.state]}
              {e.namespace && <span className={`${m.mono} ${m.small}`}> {e.namespace}</span>}
            </td>
            <td className={m.num}>{e.n_messages}</td>
            <td className={m.num}>{e.n_native_ids}</td>
            <td>{ORDER[e.source_order]}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function Decisions({ p, onWithdraw }: { p: ReconstructionPayload; onWithdraw: (id: string) => void }) {
  if (!p.decisions.length) return null;
  return (
    <table className={m.table} aria-label="Your reconstruction decisions">
      <thead>
        <tr>
          <th scope="col">Decision</th>
          <th scope="col">Occurrences</th>
          <th scope="col">Basis</th>
          <th scope="col">State</th>
          <th scope="col">
            <span className={m.srOnly}>Withdraw</span>
          </th>
        </tr>
      </thead>
      <tbody>
        {p.decisions.map((d) => (
          <tr key={d.decision_id}>
            <td>{d.kind === "same_record" ? "Same message" : "Different messages"}</td>
            <td>{d.refs.map(at).join(", ")}</td>
            <td>{BASES.find(([k]) => k === d.basis)?.[1] ?? d.basis}</td>
            <td>{d.state === "active" ? "Applied" : STALE[d.stale_reason ?? ""]}</td>
            <td className={m.right}>
              <button type="button" className={m.link} onClick={() => onWithdraw(d.decision_id)}>
                Withdraw
              </button>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function OrderConflicts({ p, pos }: { p: ReconstructionPayload; pos: Map<string, number> }) {
  if (!p.order_conflicts.length) return null;
  return (
    <table className={m.table} aria-label="Rows in a different order in two exports">
      <thead>
        <tr>
          <th scope="col">Records</th>
          <th scope="col">First in</th>
          <th scope="col">Reversed in</th>
        </tr>
      </thead>
      <tbody>
        {p.order_conflicts.map((o) => (
          <tr key={`${o.record_a}:${o.record_b}:${o.b_first_in}`}>
            <td>
              #{(pos.get(o.record_a) ?? 0) + 1} and #{(pos.get(o.record_b) ?? 0) + 1}
            </td>
            <td>{o.a_first_in}</td>
            <td>{o.b_first_in}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
