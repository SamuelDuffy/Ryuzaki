"use client";

// ER09: the labelled tables under the dependency graph (one node or relation per row, in sync with
// the graph through `active`) and the form that declares a derived-from link.
import { useState, type ReactNode } from "react";
import { errorText } from "@/lib/api/client";
import {
  dependenciesApi,
  type CaseDependencies,
  type DeclarationBasis,
  type DependencyPayload,
  type DependencyRelation,
  type DerivedKind,
} from "@/lib/api/dependencies";
import c from "./cases.module.css";
import v from "./caseView.module.css";
import m from "./modules.module.css";
import d from "./dependencies.module.css";
import { BASIS, DERIVED, KIND, basisText } from "./DependencyGraph";

const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString("en-GB")} ${n === 1 ? one : many}`;
export { plural };

type Common = {
  p: DependencyPayload;
  link: (id: string) => ReactNode;
  active: string | null;
  onActive: (id: string | null) => void;
};
const rowActive = (active: string | null, ids: string[]) => (active && ids.includes(active) ? "true" : undefined);

/** A declared link that is not one of the route's declarations was declared when the exhibit
 *  was added: a video's `transcode_of` (it is withdrawn only by replacing that exhibit). */
const atIntake = (r: DependencyRelation, p: DependencyPayload) =>
  r.basis.kind === "examiner_declared" && !p.declarations.some((x) => x.declaration_id === r.basis.declaration_id);

function relationText(r: DependencyRelation, link: (id: string) => ReactNode, intake: boolean): ReactNode {
  const named = r.derived_kind ? DERIVED[r.derived_kind] : "derived";
  const derived = intake ? "transcode" : named;
  const what = r.kind === "duplicate_of" ? "identical bytes to " : `${derived} of `;
  return (
    <>
      {what}
      {link(r.to_node)}
    </>
  );
}

export function NodeTable({ p, link, active, onActive, onWithdraw }: Common & { onWithdraw: (id: string) => void }) {
  const items = p.nodes.filter((x) => x.kind !== "analysis");
  const outgoing = (id: string) => p.relations.filter((r) => r.from_node === id && (r.kind === "duplicate_of" || r.kind === "derived_from"));
  return (
    <div className={m.tableWrap}>
      <table className={m.table} aria-label="Exhibits and derivatives">
        <thead>
          <tr>
            <th scope="col">Node</th>
            <th scope="col">Type</th>
            <th scope="col">Counts as</th>
            <th scope="col">Relation</th>
            <th scope="col">Basis</th>
          </tr>
        </thead>
        <tbody>
          {items.map((x) => {
            const rels = outgoing(x.node_id);
            const differs = x.sources.join() !== x.sources_computed.join();
            return (
              <tr
                key={x.node_id}
                className={d.row}
                data-testid="dependency-row"
                data-node={x.node_id}
                data-active={rowActive(active, [x.node_id, ...rels.map((r) => r.to_node)])}
                onMouseEnter={() => onActive(x.node_id)}
                onMouseLeave={() => onActive(null)}
              >
                <th scope="row">{link(x.node_id)}</th>
                <td>{x.kind === "derivative" ? "derivative" : (KIND[x.artifact_kind ?? ""] ?? "exhibit")}</td>
                <td>
                  {x.sources.join(", ")}
                  {differs && <span className={v.panelNote}> (computed only: {x.sources_computed.join(", ")})</span>}
                </td>
                <td>
                  {rels.length ? (
                    <span className={d.stack}>
                      {rels.map((r) => (
                        <span key={r.relation_id}>{relationText(r, link, atIntake(r, p))}</span>
                      ))}
                    </span>
                  ) : (
                    <span className={v.panelNote}>own source</span>
                  )}
                </td>
                <td>
                  <span className={d.stack}>
                    {rels.map((r) => {
                      const id = r.basis.declaration_id;
                      return (
                        <span key={r.relation_id}>
                          {atIntake(r, p) ? "Declared by you when the video was added" : basisText(r)}
                          {r.basis.kind === "examiner_declared" && id && !atIntake(r, p) && (
                            <>
                              {" "}
                              <button type="button" className={m.link} onClick={() => onWithdraw(id)}>
                                Withdraw
                              </button>
                            </>
                          )}
                        </span>
                      );
                    })}
                  </span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function shareText(r: DependencyRelation): string {
  const ct = r.content;
  if (!ct) return "";
  const parts = [
    ct.n_exact ? `${ct.n_exact} exact` : "",
    ct.n_normalized ? `${ct.n_normalized} normalized` : "",
    ct.n_near_copy ? `${ct.n_near_copy} near ${ct.n_near_copy === 1 ? "copy" : "copies"}` : "",
  ].filter(Boolean);
  return `${plural(ct.n_pairs, "copied passage")} (${parts.join(", ")})${ct.partial_recall ? " · search partial" : ""}`;
}

export function SharedTable({ p, link, active }: Common) {
  const shares = p.relations.filter((r) => r.kind === "shares_content");
  if (!shares.length && !p.analyses.length) return null;
  return (
    <div className={m.tableWrap}>
      <table className={m.table} aria-label="Copied passages and comparison inputs">
        <thead>
          <tr>
            <th scope="col">Between</th>
            <th scope="col">Shared</th>
            <th scope="col">Basis</th>
          </tr>
        </thead>
        <tbody>
          {shares.map((r) => (
            <tr key={r.relation_id} className={d.row} data-testid="shared-row" data-active={rowActive(active, [r.from_node, r.to_node])}>
              <th scope="row">
                {link(r.from_node)} and {link(r.to_node)}
              </th>
              <td>{shareText(r)}</td>
              <td>{basisText(r)}</td>
            </tr>
          ))}
          {p.analyses.map((x) => (
            <tr key={x.node_id} className={d.row} data-testid="analysis-row" data-active={rowActive(active, [x.node_id, ...x.questioned, ...x.known])}>
              <th scope="row">{link(x.node_id)}</th>
              <td>
                Questioned {x.questioned.join(", ")} · known {x.known.join(", ")} · {plural(x.n_distinct_sources, "distinct source")}
                {x.shared_sources.length > 0 && <b> · both sides depend on {x.shared_sources.join(", ")}</b>}
                {x.missing_inputs.length > 0 && <span className={v.panelNote}> · no longer in the case: {x.missing_inputs.join(", ")}</span>}
              </td>
              <td>Recorded · comparison inputs (exhibit labels, not revisions)</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function DeclareForm({ caseId, data, onDone }: { caseId: string; data: CaseDependencies; onDone: (note: string) => void }) {
  const exhibits = data.result.payload.nodes.filter((n) => n.kind === "exhibit");
  const [derived, setDerived] = useState("");
  const [source, setSource] = useState("");
  const [kind, setKind] = useState<DerivedKind>("preview");
  const [basis, setBasis] = useState<DeclarationBasis>("acquisition_record");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const ref = (id: string) => exhibits.find((n) => n.node_id === id)?.ref;
  const submit = async () => {
    const a = ref(derived);
    const b = ref(source);
    if (!a || !b) return;
    setBusy(true);
    setError("");
    try {
      await dependenciesApi.declare(caseId, { derived: a, source: b, derived_kind: kind, basis });
      setDerived("");
      setSource("");
      onDone(`Declared ${derived} derived from ${source}. Recorded in the case history.`);
    } catch (e) {
      setError(errorText(e, "The link could not be declared."));
    } finally {
      setBusy(false);
    }
  };
  const options = (skip: string) =>
    exhibits
      .filter((n) => n.node_id !== skip)
      .map((n) => (
        <option key={n.node_id} value={n.node_id}>
          {n.node_id}
        </option>
      ));
  return (
    <details className={m.fold}>
      <summary>Declare a derived-from link</summary>
      <form
        className={d.declare}
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <label className={m.field}>
          Derived exhibit
          <select value={derived} onChange={(e) => setDerived(e.target.value)}>
            <option value="">Choose…</option>
            {options("")}
          </select>
        </label>
        <label className={m.field}>
          Derived as
          <select value={kind} onChange={(e) => setKind(e.target.value as DerivedKind)}>
            {(Object.keys(DERIVED) as DerivedKind[]).map((k) => (
              <option key={k} value={k}>
                {DERIVED[k]}
              </option>
            ))}
          </select>
        </label>
        <label className={m.field}>
          From exhibit
          <select value={source} onChange={(e) => setSource(e.target.value)}>
            <option value="">Choose…</option>
            {options(derived)}
          </select>
        </label>
        <label className={m.field}>
          Basis
          <select value={basis} onChange={(e) => setBasis(e.target.value as DeclarationBasis)}>
            {(Object.keys(BASIS) as DeclarationBasis[]).map((k) => (
              <option key={k} value={k}>
                {BASIS[k]}
              </option>
            ))}
          </select>
        </label>
        <button type="submit" className={c.ghost} disabled={busy || !derived || !source}>
          Declare
        </button>
      </form>
      {error && (
        <p className={c.err} role="alert">
          {error}
        </p>
      )}
    </details>
  );
}
