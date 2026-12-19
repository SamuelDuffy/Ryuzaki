"use client";

// ER09 "Sources and derivatives" (Overview): how the case's exhibits depend on each other, and
// the distinct-source counts that follow. A compact graph (inline SVG) and labelled tables show
// the same nodes; hovering or focusing either highlights the other, and every node opens its
// exhibit (Evidence tab) or its comparison report. Each relation states its basis: computed (with
// its method and version) or declared by the examiner. Copied passages are listed but never merge
// sources. The examiner can declare that one exhibit was derived from another, and withdraw it.
import { expectKeys } from "@/lib/api/shape";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, errorText } from "@/lib/api/client";
import { dependenciesApi, type CaseDependencies, type DependencyPayload } from "@/lib/api/dependencies";
import c from "./cases.module.css";
import v from "./caseView.module.css";
import m from "./modules.module.css";
import d from "./dependencies.module.css";
import { DependencyGraph, NodeLink, nodeLabel } from "./DependencyGraph";
import { DeclareForm, NodeTable, SharedTable, plural } from "./DependencyTables";
import type { Workspace } from "./workspace";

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

function Counts({ p }: { p: DependencyPayload }) {
  const [computed, declared] = p.source_counts;
  return (
    <p className={d.summary} data-testid="dependency-counts">
      {plural(computed?.n_exhibits ?? 0, "exhibit")} · <b>{plural(computed?.n_distinct_sources ?? 0, "distinct source")}</b> from computed
      relations
      {declared && declared.n_declarations_used > 0 && (
        <>
          {" "}
          · <b>{plural(declared.n_distinct_sources, "distinct source")}</b> with your {plural(declared.n_declarations_used, "declared link")}
        </>
      )}
    </p>
  );
}

function Notes({ p }: { p: DependencyPayload }) {
  const stale = p.declarations.filter((x) => x.state === "stale");
  return (
    <>
      {stale.length > 0 && (
        <ul className={v.rows} aria-label="Stale declarations">
          {stale.map((x) => (
            <li key={x.declaration_id} className={v.panelNote}>
              Your link {x.derived.file_id} from {x.source.file_id} is not used:{" "}
              {x.stale_reason === "source_deleted" ? "an exhibit was removed" : "an exhibit changed since you declared it"}.
            </li>
          ))}
        </ul>
      )}
      <details className={m.fold}>
        <summary>How sources are counted</summary>
        <ul className={m.rules}>
          <li>Identical bytes are one source. A derivative counts as the exhibit it was made from.</li>
          <li>Copied passages are listed, but never merge sources: a quote does not make two exports one.</li>
          <li>Only recorded relations count. An unrecorded copy or a common origin outside the case is not detected.</li>
          <li>Stored derivatives (approved or pending OCR) count as their image; revoked ones are left out.</li>
        </ul>
      </details>
    </>
  );
}

export function DependenciesPanel({ caseId, reloadKey, go }: { caseId: string; reloadKey: string; go: Workspace["go"] }) {
  const [data, setData] = useState<CaseDependencies | null>(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [active, setActive] = useState<string | null>(null);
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
    return error ? (
      <section className={v.panel} aria-labelledby="dep-h" data-testid="dependencies">
        <h2 id="dep-h">Sources and derivatives</h2>
        <p className={c.err}>{error}</p>
      </section>
    ) : null;

  const link = (id: string) => {
    const x = byId.get(id);
    return x ? <NodeLink n={x} label={nodeLabel(x, p.relations)} go={go} className={m.link} onActive={setActive} /> : id;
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
      const blob = await api.exportCase(caseId, {
        snapshot_id: data.snapshot.snapshot_id,
        items: [{ kind: "dependencies", result_id: data.result.result_id }],
      });
      const sha = (JSON.parse(await blob.text()) as { document_sha256: string }).document_sha256;
      save(`ryuzaki-export-${caseId.slice(0, 8)}-${sha.slice(0, 12)}.json`, blob);
      setNote(`Exported the dependency graph (document ${sha.slice(0, 12)}). Recorded in the case history.`);
    } catch (e) {
      setNote(errorText(e, "The export could not be made."));
    }
  };
  const common = { p, link, active, onActive: setActive };

  return (
    <section className={v.panel} aria-labelledby="dep-h" data-testid="dependencies">
      <div className={v.panelHead}>
        <h2 id="dep-h">Sources and derivatives</h2>
        <button type="button" className={m.link} onClick={() => void exportGraph()}>
          Export graph
        </button>
      </div>
      <Counts p={p} />
      {(p.reuse_status === "partial" || p.reuse_status === "unavailable") && (
        <p className={v.panelNote}>
          {p.reuse_status === "partial" ? "The copied-passage search is partial: some pairs may be missing." : "Copied passages could not be searched."}
        </p>
      )}
      <p className={m.live} role="status" aria-live="polite">
        {note}
      </p>
      <DependencyGraph nodes={p.nodes} relations={p.relations} active={active} onActive={setActive} go={go} />
      <NodeTable {...common} onWithdraw={(id) => void withdraw(id)} />
      <SharedTable {...common} />
      <DeclareForm
        caseId={caseId}
        data={data}
        onDone={(t) => {
          setNote(t);
          reload();
        }}
      />
      <Notes p={p} />
    </section>
  );
}
