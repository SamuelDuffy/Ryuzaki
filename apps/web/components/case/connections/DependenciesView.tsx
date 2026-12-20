"use client";

// Connections > Sources and derivatives (ER09): how the case's exhibits depend on each other and
// the distinct-source counts that follow. The graph and the labelled table show the same nodes;
// hovering or focusing a graph node, or selecting a table row, highlights the other, and a row
// opens in the inspector with its relations split into computed (method and version) and declared
// by you (examiner assertions, withdrawable). Copied passages are listed but never merge sources.
// Every node opens its exhibit in Evidence, or its comparison report.
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, errorText } from "@/lib/api/client";
import { expectKeys } from "@/lib/api/shape";
import {
  dependenciesApi,
  type CaseDependencies,
  type DeclarationBasis,
  type DependencyNode,
  type DependencyPayload,
  type DependencyRelation,
  type DerivedKind,
} from "@/lib/api/dependencies";
import { useWorkspace } from "@/components/cases/workspace";
import { AvailabilityState, Button, DataTable, Facts, HelpTip, Inspector, InspectorSection, Panel, type Column } from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import { Reading } from "../timeline/states";
import s from "../timeline/timeline.module.css";
import { BASIS, DERIVED, DependencyGraph, KIND, NodeLink, basisText, nodeLabel } from "./DependencyGraph";

const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString("en-GB")} ${n === 1 ? one : many}`;

function save(name: string, blob: Blob) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

/** A declared link that is not one of the route's declarations was declared when the exhibit
 *  was added: a video's `transcode_of` (withdrawn only by replacing that exhibit). */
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

function DeclareForm({ caseId, data, onDone }: { caseId: string; data: CaseDependencies; onDone: (note: string) => void }) {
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
    <details className={s.fold}>
      <summary>Declare a derived-from link</summary>
      <form
        className={s.form}
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <label className={u.field}>
          Derived exhibit
          <select className={u.input} value={derived} onChange={(e) => setDerived(e.target.value)}>
            <option value="">Choose…</option>
            {options("")}
          </select>
        </label>
        <label className={u.field}>
          Derived as
          <select className={u.input} value={kind} onChange={(e) => setKind(e.target.value as DerivedKind)}>
            {(Object.keys(DERIVED) as DerivedKind[]).map((k) => (
              <option key={k} value={k}>
                {DERIVED[k]}
              </option>
            ))}
          </select>
        </label>
        <label className={u.field}>
          From exhibit
          <select className={u.input} value={source} onChange={(e) => setSource(e.target.value)}>
            <option value="">Choose…</option>
            {options(derived)}
          </select>
        </label>
        <label className={u.field}>
          Basis
          <select className={u.input} value={basis} onChange={(e) => setBasis(e.target.value as DeclarationBasis)}>
            {(Object.keys(BASIS) as DeclarationBasis[]).map((k) => (
              <option key={k} value={k}>
                {BASIS[k]}
              </option>
            ))}
          </select>
        </label>
        <Button type="submit" variant="primary" small disabled={busy || !derived || !source}>
          Declare
        </Button>
        {error && (
          <p className={s.alert} role="alert">
            {error}
          </p>
        )}
      </form>
    </details>
  );
}

const VERB: Record<string, string> = { shares_content: "shares passages with", input_to: "is an input to" };

type Share = { id: string; between: string[]; text: ReactNode; basis: string; testid: string };

export default function DependenciesView() {
  const w = useWorkspace();
  const { go } = w;
  const caseId = w.caseData.case_id;
  const reloadKey = `${w.epoch}:${w.caseData.files.length}:${w.manifest?.snapshot.snapshot_id ?? ""}`;
  const [data, setData] = useState<CaseDependencies | null>(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [active, setActive] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [n, setN] = useState(0);
  const reload = useCallback(() => setN((x) => x + 1), []);

  useEffect(() => {
    let live = true;
    dependenciesApi
      .get(caseId)
      .then((x) => {
        if (!live) return;
        setData(expectKeys(x, "result"));
        setError("");
      })
      .catch((e: unknown) => live && setError(errorText(e, "The sources and derivatives could not be read.")));
    return () => {
      live = false;
    };
  }, [caseId, reloadKey, n]);

  const p = data?.result.payload;
  const byId = useMemo(() => new Map((p?.nodes ?? []).map((x) => [x.node_id, x])), [p]);

  if (!data || !p)
    return (
      <div className={s.view}>
        <Panel title="Sources and derivatives" titleId="dep-h" data-testid="dependencies" flush>
          {error ? (
            <AvailabilityState kind="error" title="The sources and derivatives could not be read." action={{ label: "Try again", onClick: reload }} inline>
              {error}
            </AvailabilityState>
          ) : (
            <Reading />
          )}
        </Panel>
      </div>
    );

  const link = (id: string) => {
    const x = byId.get(id);
    return x ? <NodeLink n={x} label={nodeLabel(x, p.relations)} go={go} className={u.link} onActive={setActive} /> : id;
  };
  const withdraw = async (declarationId: string) => {
    try {
      await dependenciesApi.withdraw(caseId, declarationId);
      setNote("Link withdrawn. Recorded in the case history.");
      reload();
    } catch (e) {
      setNote(errorText(e, "The link could not be withdrawn."));
    }
  };
  const exportGraph = async () => {
    try {
      const blob = await api.exportCase(caseId, { snapshot_id: data.snapshot.snapshot_id, items: [{ kind: "dependencies", result_id: data.result.result_id }] });
      const sha = (JSON.parse(await blob.text()) as { document_sha256: string }).document_sha256;
      save(`ryuzaki-export-${caseId.slice(0, 8)}-${sha.slice(0, 12)}.json`, blob);
      setNote(`Exported the dependency graph (document ${sha.slice(0, 12)}). Recorded in the case history.`);
    } catch (e) {
      setNote(errorText(e, "The export could not be made."));
    }
  };

  const items = p.nodes.filter((x) => x.kind !== "analysis");
  const outgoing = (id: string) => p.relations.filter((r) => r.from_node === id && (r.kind === "duplicate_of" || r.kind === "derived_from"));
  const [computed, declared] = p.source_counts;
  const stale = p.declarations.filter((x) => x.state === "stale");

  const nodeCols: Column<DependencyNode>[] = [
    { id: "node", header: "Node", cell: (x) => link(x.node_id), sortValue: (x) => x.node_id, width: "150px" },
    { id: "type", header: "Type", cell: (x) => (x.kind === "derivative" ? "derivative" : (KIND[x.artifact_kind ?? ""] ?? "exhibit")), width: "110px" },
    {
      id: "counts",
      header: "Counts as",
      cell: (x) => (
        <>
          {x.sources.join(", ")}
          {x.sources.join() !== x.sources_computed.join() && <span className={s.muted}> (computed only: {x.sources_computed.join(", ")})</span>}
        </>
      ),
    },
    {
      id: "rel",
      header: "Relation",
      cell: (x) => {
        const rels = outgoing(x.node_id);
        return rels.length ? (
          <span className={s.stack}>
            {rels.map((r) => (
              <span key={r.relation_id}>{relationText(r, link, atIntake(r, p))}</span>
            ))}
          </span>
        ) : (
          <span className={s.muted}>own source</span>
        );
      },
    },
    {
      id: "basis",
      header: "Basis",
      cell: (x) => (
        <span className={s.stack}>
          {outgoing(x.node_id).map((r) => (
            <span key={r.relation_id}>{atIntake(r, p) ? "Declared by you when the video was added" : basisText(r)}</span>
          ))}
        </span>
      ),
    },
  ];

  const shares: Share[] = [
    ...p.relations
      .filter((r) => r.kind === "shares_content")
      .map((r) => ({
        id: r.relation_id,
        between: [r.from_node, r.to_node],
        text: (
          <>
            {link(r.from_node)} and {link(r.to_node)}: {shareText(r)}
          </>
        ),
        basis: basisText(r),
        testid: "shared-row",
      })),
    ...p.analyses.map((x) => ({
      id: x.node_id,
      between: [x.node_id, ...x.questioned, ...x.known],
      text: (
        <>
          {link(x.node_id)}: questioned {x.questioned.join(", ")} · known {x.known.join(", ")} · {plural(x.n_distinct_sources, "distinct source")}
          {x.shared_sources.length > 0 && <b> · both sides depend on {x.shared_sources.join(", ")}</b>}
          {x.missing_inputs.length > 0 && <span className={s.muted}> · no longer in the case: {x.missing_inputs.join(", ")}</span>}
        </>
      ),
      basis: "Recorded · comparison inputs (exhibit labels, not revisions)",
      testid: "analysis-row",
    })),
  ];
  const shareCols: Column<Share>[] = [
    { id: "what", header: "Between and shared", cell: (x) => x.text },
    { id: "basis", header: "Basis", cell: (x) => x.basis, width: "36%" },
  ];

  const sel = open ? (byId.get(open) ?? null) : null;
  const selRels = sel ? p.relations.filter((r) => r.from_node === sel.node_id || r.to_node === sel.node_id) : [];
  const computedRels = selRels.filter((r) => r.basis.kind !== "examiner_declared");
  const declaredRels = selRels.filter((r) => r.basis.kind === "examiner_declared");
  const relLine = (r: DependencyRelation) => (
    <li key={r.relation_id}>
      <span>
        {link(r.from_node)} {VERB[r.kind] ?? relationText(r, () => null, atIntake(r, p))}{" "}
        {link(r.to_node)}
      </span>
      <span className={s.muted}>{atIntake(r, p) ? "Declared by you when the video was added" : basisText(r)}</span>
      {r.basis.kind === "examiner_declared" && r.basis.declaration_id && !atIntake(r, p) && (
        <Button small variant="ghost" onClick={() => void withdraw(r.basis.declaration_id as string)}>
          Withdraw
        </Button>
      )}
    </li>
  );

  return (
    <div className={s.view}>
      <Panel
        title="Sources and derivatives"
        titleId="dep-h"
        data-testid="dependencies"
        flush
        help={
          <HelpTip title="Sources and derivatives">
            Identical bytes are one source; a derivative counts as the exhibit it was made from. Each relation states its basis: computed (method and version) or
            declared by you. Copied passages are listed but never merge sources. Only recorded relations count.
          </HelpTip>
        }
        actions={
          <Button small variant="ghost" icon="external" onClick={() => void exportGraph()}>
            Export graph
          </Button>
        }
      >
        <p className={s.summary} data-testid="dependency-counts">
          {plural(computed?.n_exhibits ?? 0, "exhibit")} · <b>{plural(computed?.n_distinct_sources ?? 0, "distinct source")}</b> from computed relations
          {declared && declared.n_declarations_used > 0 && (
            <>
              {" "}
              · <b>{plural(declared.n_distinct_sources, "distinct source")}</b> with your {plural(declared.n_declarations_used, "declared link")}
            </>
          )}
        </p>
        {(p.reuse_status === "partial" || p.reuse_status === "unavailable") && (
          <AvailabilityState kind="insufficient" title={p.reuse_status === "partial" ? "The copied-passage search is partial" : "Copied passages could not be searched"} inline>
            {p.reuse_status === "partial" ? "Some pairs may be missing." : "No copied-passage relation is shown."}
          </AvailabilityState>
        )}
        {stale.map((x) => (
          <p key={x.declaration_id} className={s.note}>
            Your link {x.derived.file_id} from {x.source.file_id} is not used: {x.stale_reason === "source_deleted" ? "an exhibit was removed" : "an exhibit changed since you declared it"}.
          </p>
        ))}
        <p className={u.srOnly} role="status" aria-live="polite">
          {note}
        </p>
        {note && <p className={s.note}>{note}</p>}
        <DependencyGraph nodes={p.nodes} relations={p.relations} active={active} onActive={setActive} go={go} />
        <DeclareForm
          caseId={caseId}
          data={data}
          onDone={(t) => {
            setNote(t);
            reload();
          }}
        />
        <details className={s.fold}>
          <summary>How sources are counted</summary>
          <ul className={s.rules}>
            <li>Identical bytes are one source. A derivative counts as the exhibit it was made from.</li>
            <li>Copied passages are listed, but never merge sources: a quote does not make two exports one.</li>
            <li>Only recorded relations count. An unrecorded copy or a common origin outside the case is not detected.</li>
            <li>Stored derivatives (approved or pending OCR) count as their image; revoked ones are left out.</li>
          </ul>
        </details>
      </Panel>

      <Panel title="Exhibits and derivatives" titleId="dep-nodes-h" flush meta={`${items.length}`}>
        <DataTable
          caption="Exhibits and derivatives"
          hideCaption
          columns={nodeCols}
          rows={items}
          rowKey={(x) => x.node_id}
          activeKey={open ?? active}
          onActiveChange={(k) => {
            setActive(k);
            setOpen(k);
          }}
          onOpen={(x) => setOpen(x.node_id)}
          rowLabel={(x) => x.node_id}
          rowAttrs={(x) => ({ "data-testid": "dependency-row", "data-node": x.node_id })}
        />
      </Panel>

      {shares.length > 0 && (
        <Panel title="Copied passages and comparison inputs" titleId="dep-shared-h" flush>
          <DataTable
            caption="Copied passages and comparison inputs"
            hideCaption
            columns={shareCols}
            rows={shares}
            rowKey={(x) => x.id}
            activeKey={active && shares.find((x) => x.between.includes(active))?.id}
            rowAttrs={(x) => ({ "data-testid": x.testid })}
          />
        </Panel>
      )}

      {sel && (
        <Inspector
          title={nodeLabel(sel, p.relations)}
          subtitle="Sources and derivatives"
          onClose={() => {
            setOpen(null);
            setActive(null);
          }}
        >
          <InspectorSection title="Node">
            <Facts
              items={[
                ["Type", sel.kind === "derivative" ? "derivative" : (KIND[sel.artifact_kind ?? ""] ?? "exhibit")],
                ["Counts as", sel.sources.join(", ")],
                ["Computed only", sel.sources_computed.join(", ")],
              ]}
            />
            <div className={s.actions}>
              <NodeLink n={sel} label={nodeLabel(sel, p.relations)} go={go} className={u.link} onActive={() => undefined}>
                {sel.kind === "analysis" ? "Open the comparison report" : "Open in Evidence"}
              </NodeLink>
            </div>
          </InspectorSection>
          <InspectorSection title="Computed relations">
            {computedRels.length ? <ul className={s.list}>{computedRels.map(relLine)}</ul> : <p className={s.noteInline}>None recorded.</p>}
          </InspectorSection>
          <InspectorSection title="Declared by you">
            {declaredRels.length ? <ul className={s.list}>{declaredRels.map(relLine)}</ul> : <p className={s.noteInline}>No declared link involves this node.</p>}
          </InspectorSection>
        </Inspector>
      )}
    </div>
  );
}
