"use client";

// ER02: the virtual opposing expert, in the Overview tab below Hypotheses. "Review case" runs
// fixed rules (no model) over what the case records now: the hypothesis matrices, the kept
// comparisons, the import coverage, the activity view with the declared coverage in the scope,
// the case-wide reuse search, and the style-change scan pinned in the URL if any. Each objection
// is one row: what it says, its grounds (the record it read, the method limitation, the cited
// exhibits, each opening in the Evidence tab), the test that could resolve it, the examiner's
// decision and reason. A decision carries the revision decided on, so another tab's decision is
// not overwritten. Nothing here is a finding about the evidence.
import { expectKeys } from "@/lib/api/shape";
import { useCallback, useEffect, useState } from "react";
import { errorText } from "@/lib/api/client";
import type { ArtifactRef } from "@/lib/api/artifacts";
import { artifactParam } from "@/lib/api/artifacts";
import type { MessageRef } from "@/lib/api/types";
import { objectionsApi, type ObjectionOut, type ObjectionsResponse } from "@/lib/api/objections";
import type { CaseLocation } from "@/lib/caseScope";
import { messageParam } from "@/lib/evidenceView";
import e from "./evidence.module.css";
import h from "./hypotheses.module.css";
import m from "./modules.module.css";
import v from "./caseView.module.css";
import { refLabel } from "./HypothesesPanel";
import { sentCoverage, type Workspace } from "./workspace";

const STATE: Record<string, string> = { proposed: "Open", accepted: "Accepted", edited: "Edited", dismissed: "Dismissed" };
const BASIS: Record<string, string> = {
  hypothesis_matrix: "Hypotheses",
  comparison: "Comparison",
  import_coverage: "Import coverage",
  activity_heatmap: "Activity view",
  text_reuse: "Reuse search",
  style_change_scan: "Style-change scan",
};
const REF_STATUS: Record<string, string> = {
  source_deleted: "exhibit deleted",
  revision_incompatible: "exhibit changed",
  source_unavailable: "exhibit unreadable",
  locator_unsupported: "not readable here",
  locator_out_of_range: "no longer found",
  ref_other_case: "another case",
};

type Action = "accept" | "edit" | "dismiss";
type Form = { action: Action; reason: string; statement: string; test: string };

function Grounds({ o, go }: { o: ObjectionOut; go: Workspace["go"] }) {
  const ob = o.objection;
  const b = ob.basis;
  const refs: ArtifactRef[] = o.review.exhibits ?? ob.exhibits;
  const open = (r: ArtifactRef) => {
    const l = r.locator;
    const merge =
      l.kind === "message"
        ? messageParam({ case_id: r.case_id, file_id: r.file_id, file_sha256: r.file_sha256, parse_revision: r.parse_revision, row_index: l.row_index } as MessageRef)
        : { x: artifactParam(r) };
    go({ tab: "evidence", merge }, true);
  };
  return (
    <div className={h.text}>
      <div className={m.small}>
        {BASIS[b.feature] ?? b.feature}
        {b.entry_id ? ` · ${b.entry_id}` : ""} · {b.code.replace(/_/g, " ")}
      </div>
      {ob.limitation && <div>Limitation: {ob.limitation.statement}</div>}
      {refs.length > 0 && (
        <ul className={h.sources} aria-label={`${ob.objection_id} exhibits`}>
          {refs.map((r, i) => {
            const st = o.exhibits[i]?.status;
            return (
              <li key={`${r.file_id}-${i}`}>
                <button type="button" className={m.link} onClick={() => open(r)}>
                  {refLabel(r)}
                </button>
                {st && st !== "ok" && <span className={m.warnNote}> ({REF_STATUS[st] ?? st})</span>}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

function Row({ o, caseId, go, onSaved }: { o: ObjectionOut; caseId: string; go: Workspace["go"]; onSaved: (x: ObjectionOut) => void }) {
  const ob = o.objection;
  const [form, setForm] = useState<Form | null>(null);
  const [error, setError] = useState("");
  const statement = o.review.statement ?? ob.statement;
  const test = o.review.proposed_test ?? ob.proposed_test;

  const save = async () => {
    if (!form || !form.reason.trim()) return;
    setError("");
    try {
      const edit = form.action === "edit";
      const out = await objectionsApi.decide(caseId, ob.objection_id, {
        base_revision: o.revision,
        action: form.action,
        reason: form.reason.trim(),
        statement: edit && form.statement.trim() !== ob.statement ? form.statement.trim() : null,
        proposed_test: edit && form.test.trim() !== ob.proposed_test ? form.test.trim() : null,
      });
      setForm(null);
      onSaved(out);
    } catch (err) {
      setError(errorText(err, "The decision could not be saved."));
    }
  };

  const start = (action: Action) => setForm({ action, reason: "", statement, test });
  return (
    <tr data-objection={ob.objection_id} data-rule={ob.rule} data-state={o.review.state} data-current={o.current}>
      <td className={h.text}>
        {form?.action === "edit" ? (
          <textarea className={h.input} aria-label="Objection statement" value={form.statement} rows={4} onChange={(x) => setForm({ ...form, statement: x.target.value })} />
        ) : (
          statement
        )}
        {!o.current && <div className={m.warnNote}>No longer proposed: its grounds are not recorded now.</div>}
        {o.changed_since_decision && <div className={m.warnNote}>Changed since your decision.</div>}
      </td>
      <td>
        <Grounds o={o} go={go} />
      </td>
      <td className={h.text}>
        {form?.action === "edit" ? (
          <textarea className={h.input} aria-label="Proposed test" value={form.test} rows={4} onChange={(x) => setForm({ ...form, test: x.target.value })} />
        ) : (
          test
        )}
      </td>
      <td>
        <span className={h.role}>{STATE[o.review.state] ?? o.review.state}</span>
        {!form && (
          <div className={m.headTools}>
            <button type="button" className={m.link} onClick={() => start("accept")}>
              Accept
            </button>
            <button type="button" className={m.link} onClick={() => start("edit")}>
              Edit
            </button>
            <button type="button" className={m.link} onClick={() => start("dismiss")}>
              Dismiss
            </button>
          </div>
        )}
      </td>
      <td className={h.text}>
        {form ? (
          <form
            className={h.link}
            aria-label="Decision"
            onSubmit={(x) => {
              x.preventDefault();
              void save();
            }}
          >
            <label className={m.field}>
              Reason ({form.action})
              <textarea className={h.input} value={form.reason} rows={3} maxLength={2000} onChange={(x) => setForm({ ...form, reason: x.target.value })} />
            </label>
            {error && (
              <p className={e.warn} role="alert">
                {error}
              </p>
            )}
            <span className={m.headTools}>
              <button type="submit" className={e.action} disabled={!form.reason.trim()}>
                Save
              </button>
              <button type="button" className={e.clear} onClick={() => setForm(null)}>
                Cancel
              </button>
            </span>
          </form>
        ) : (
          (o.review.reason ?? <span className={m.small}>None yet</span>)
        )}
      </td>
    </tr>
  );
}

export function ObjectionsPanel({ caseId, loc, go }: { caseId: string; loc: CaseLocation; go: Workspace["go"] }) {
  const [data, setData] = useState<ObjectionsResponse | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(
    () =>
      objectionsApi
        .list(caseId)
        .then((x) => setData(expectKeys(x, "objections")))
        .catch((err: unknown) => setError(errorText(err, "The objections could not be read."))),
    [caseId],
  );
  useEffect(() => {
    void load();
  }, [load]);

  const p = loc.params;
  const pinned = p.sa && p.ss && p.sr && p.se ? { account_ref: p.sa, start: p.ss, reference_end: p.sr, end: p.se, include_assumed: loc.scope.assumed } : null;
  const review = async () => {
    setBusy(true);
    setError("");
    try {
      setData(await objectionsApi.review(caseId, { coverage: sentCoverage(loc.scope), style_change: pinned ? [pinned] : [] }));
    } catch (err) {
      setError(errorText(err, "The review could not be run."));
    } finally {
      setBusy(false);
    }
  };
  const saved = (x: ObjectionOut) =>
    setData((d) => d && { ...d, objections: d.objections.map((y) => (y.objection.objection_id === x.objection.objection_id ? x : y)) });

  const list = data?.objections ?? [];
  const open = list.filter((x) => x.review.state === "proposed" && x.current).length;
  return (
    <section className={v.panel} aria-labelledby="obj-h">
      <div className={v.panelHead}>
        <h2 id="obj-h">Objections</h2>
        <span className={m.headTools}>
          <button type="button" className={e.action} onClick={() => void review()} disabled={busy}>
            {busy ? "Reviewing…" : "Review case"}
          </button>
        </span>
      </div>
      <p className={v.panelNote}>
        Challenges an opposing expert could raise, proposed by fixed rules from what this case records: your hypotheses, kept comparisons,
        coverage, reuse{pinned ? ", the pinned style-change scan" : ""}. Each cites its grounds and a test that could resolve it. They are
        prompts for review, not findings.
      </p>
      {error && (
        <p className={e.warn} role="alert">
          {error}
        </p>
      )}
      {data && !data.last_review && !list.length && <p className={v.none}>No review run yet for this case.</p>}
      {data?.last_review && (
        <p className={m.small} role="status">
          {list.filter((x) => x.current).length} proposed by the last review, {open} open.
        </p>
      )}
      {list.length > 0 && (
        <div className={m.tableWrap}>
          <table className={m.table} aria-label="Objections">
            <colgroup>
              {[28, 26, 26, 9, 11].map((w, i) => (
                <col key={i} style={{ width: `${w}%` }} />
              ))}
            </colgroup>
            <thead>
              <tr>
                <th scope="col">Objection</th>
                <th scope="col">Grounds</th>
                <th scope="col">Proposed test</th>
                <th scope="col">State</th>
                <th scope="col">Reason</th>
              </tr>
            </thead>
            <tbody>
              {list.map((o) => (
                <Row key={o.objection.objection_id} o={o} caseId={caseId} go={go} onSaved={saved} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
