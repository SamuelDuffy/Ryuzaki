"use client";

// Findings > Objections (ER02): the virtual opposing expert in the design system. "Review case"
// runs fixed rules (no model) over what the case records now: the hypothesis matrices, the kept
// comparisons, the import coverage, the activity view with the declared coverage in the scope,
// the case-wide reuse search, and the style-change scan pinned in the URL if any. One objection
// per row (what it says, the record it rests on, the test that could resolve it, the decision);
// the open objection (`ob`) is in the inspector with its grounds, the cited originals (Copy
// reference, Open original) and the decision: accept, edit or dismiss, always with a reason. A
// decision carries the revision decided on, so another tab's decision is not overwritten. The
// trail records the decision, never the reason. Nothing here is a finding about the evidence.
import { useCallback, useEffect, useMemo, useState } from "react";
import { errorText } from "@/lib/api/client";
import type { ArtifactRef } from "@/lib/api/artifacts";
import { objectionsApi, type ObjectionOut, type ObjectionsResponse } from "@/lib/api/objections";
import { expectKeys } from "@/lib/api/shape";
import { sentCoverage, useWorkspace } from "@/components/cases/workspace";
import { useCaseShell } from "@/components/shell/caseShellContext";
import {
  AvailabilityState,
  Button,
  DataTable,
  EvidenceRef,
  ExperimentalNotice,
  Facts,
  FilterBar,
  HelpTip,
  Inspector,
  InspectorSection,
  Panel,
  Timestamp,
  useShortcuts,
  type Column,
} from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import { refId, refKey, refLabel, refParams, REF_STATUS } from "./refs";
import f from "./findings.module.css";

export const OBJECTIONS_GATE = "Fixed rules over what the case records, not validated on casework: prompts for your review, never findings.";

const STATE: Record<string, string> = { proposed: "Open", accepted: "Accepted", edited: "Edited", dismissed: "Dismissed" };
const BASIS: Record<string, string> = {
  hypothesis_matrix: "Hypotheses",
  comparison: "Comparison",
  import_coverage: "Import coverage",
  activity_heatmap: "Activity view",
  text_reuse: "Reuse search",
  style_change_scan: "Style-change scan",
};
type Action = "accept" | "edit" | "dismiss";
const ACTION: Record<Action, string> = { accept: "Accept", edit: "Edit", dismiss: "Dismiss" };
type Form = { action: Action; reason: string; statement: string; test: string };
type StateFilter = "" | "open" | "decided" | "stale";

const statementOf = (o: ObjectionOut) => o.review.statement ?? o.objection.statement;
const testOf = (o: ObjectionOut) => o.review.proposed_test ?? o.objection.proposed_test;
const refsOf = (o: ObjectionOut): ArtifactRef[] => o.review.exhibits ?? o.objection.exhibits;
const basisText = (o: ObjectionOut) => {
  const b = o.objection.basis;
  return `${BASIS[b.feature] ?? b.feature}${b.entry_id ? ` · ${b.entry_id}` : ""} · ${b.code.replace(/_/g, " ")}`;
};

function Decide({ o, caseId, start, onSaved }: { o: ObjectionOut; caseId: string; start: { action: Action; n: number } | null; onSaved: (x: ObjectionOut) => void }) {
  const ob = o.objection;
  const [form, setForm] = useState<Form | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const begin = useCallback((action: Action) => setForm({ action, reason: "", statement: statementOf(o), test: testOf(o) }), [o]);
  // A shortcut (a, e, d) starts the decision from the table.
  useEffect(() => {
    if (start) begin(start.action);
  }, [start, begin]);

  const save = async () => {
    if (!form || !form.reason.trim()) return;
    setBusy(true);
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
    } finally {
      setBusy(false);
    }
  };

  if (!form)
    return (
      <div className={f.steps}>
        <Facts
          items={[
            ["State", STATE[o.review.state] ?? o.review.state],
            ["Reason", o.review.reason ? <span className={f.prose}>{o.review.reason}</span> : <span className={u.muted}>None yet</span>],
            ...(o.decided_at ? ([["Decided", <Timestamp key="t" value={o.decided_at} />]] as [string, React.ReactNode][]) : []),
          ]}
        />
        <div className={f.actions}>
          <Button small variant="primary" icon="check" onClick={() => begin("accept")}>
            Accept
          </Button>
          <Button small icon="edit" onClick={() => begin("edit")}>
            Edit
          </Button>
          <Button small variant="ghost" icon="close" onClick={() => begin("dismiss")}>
            Dismiss
          </Button>
        </div>
      </div>
    );
  return (
    <form
      className={f.form}
      aria-label="Decision"
      onSubmit={(x) => {
        x.preventDefault();
        void save();
      }}
    >
      {form.action === "edit" && (
        <>
          <label className={u.field}>
            Objection statement
            <textarea className={u.input} rows={4} maxLength={2000} value={form.statement} onChange={(x) => setForm({ ...form, statement: x.target.value })} />
          </label>
          <label className={u.field}>
            Proposed test
            <textarea className={u.input} rows={4} maxLength={2000} value={form.test} onChange={(x) => setForm({ ...form, test: x.target.value })} />
          </label>
        </>
      )}
      <label className={u.field}>
        <span>
          Reason ({ACTION[form.action].toLowerCase()}) <span className={f.hint}>kept with the case, never in the history</span>
        </span>
        <textarea className={u.input} rows={3} maxLength={2000} value={form.reason} onChange={(x) => setForm({ ...form, reason: x.target.value })} autoFocus={form.action !== "edit"} />
      </label>
      {error && (
        <p className={f.error} role="alert">
          {error}
        </p>
      )}
      <div className={f.actions}>
        <Button type="submit" variant="primary" disabled={!form.reason.trim() || busy}>
          Save
        </Button>
        <Button variant="ghost" onClick={() => setForm(null)}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

export default function ObjectionsView() {
  const w = useWorkspace();
  const { review: session } = useCaseShell();
  const caseId = w.caseData.case_id;
  const [data, setData] = useState<ObjectionsResponse | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [q, setQ] = useState("");
  const [state, setState] = useState<StateFilter>("");
  const [start, setStart] = useState<{ action: Action; n: number } | null>(null);
  const openId = w.loc.params.ob ?? null;

  const load = useCallback(
    () =>
      objectionsApi
        .list(caseId)
        .then((x) => setData(expectKeys(x, "objections")))
        .catch((err: unknown) => setError(errorText(err, "The objections could not be read."))),
    [caseId],
  );
  useEffect(() => {
    if (session.active) return;
    void load();
  }, [load, w.epoch, session.active]);

  const p = w.loc.params;
  const pinned = p.sa && p.ss && p.sr && p.se ? { account_ref: p.sa, start: p.ss, reference_end: p.sr, end: p.se, include_assumed: w.loc.scope.assumed } : null;
  const runReview = async () => {
    setBusy(true);
    setError("");
    try {
      setData(await objectionsApi.review(caseId, { coverage: sentCoverage(w.loc.scope), style_change: pinned ? [pinned] : [] }));
    } catch (err) {
      setError(errorText(err, "The review could not be run."));
    } finally {
      setBusy(false);
    }
  };
  const saved = (x: ObjectionOut) =>
    setData((d) => d && { ...d, objections: d.objections.map((y) => (y.objection.objection_id === x.objection.objection_id ? x : y)) });
  const openEvidence = (r: ArtifactRef) => w.go({ tab: "evidence", scope: { fileIds: [r.file_id] }, merge: refParams(r) }, true);

  const list = data?.objections ?? [];
  const selected = list.find((o) => o.objection.objection_id === openId) ?? null;
  const decideShortcut = (action: Action) => () => selected && setStart((s) => ({ action, n: (s?.n ?? 0) + 1 }));
  const shortcuts = useMemo(
    () => [
      { keys: "r", label: "Review the case again", group: "Objections", run: () => void runReview() },
      { keys: "a", label: "Accept the open objection", group: "Objections", run: decideShortcut("accept") },
      { keys: "e", label: "Edit the open objection", group: "Objections", run: decideShortcut("edit") },
      { keys: "d", label: "Dismiss the open objection", group: "Objections", run: decideShortcut("dismiss") },
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [selected?.objection.objection_id, caseId, pinned?.account_ref, w.loc.scope],
  );
  useShortcuts(shortcuts);

  if (session.active)
    return (
      <AvailabilityState kind="unavailable" title="Objections are withheld during the review session">
        An objection can cite material the session has not released. End or complete the session to review them.
      </AvailabilityState>
    );

  const open = list.filter((x) => x.review.state === "proposed" && x.current).length;
  const rows = list.filter((o) => {
    if (state === "open" && !(o.review.state === "proposed" && o.current)) return false;
    if (state === "decided" && o.review.state === "proposed") return false;
    if (state === "stale" && o.current) return false;
    return !q || `${statementOf(o)} ${testOf(o)} ${basisText(o)}`.toLowerCase().includes(q.toLowerCase());
  });

  const cols: Column<ObjectionOut>[] = [
    {
      id: "s",
      header: "Objection",
      cell: (o) => (
        <>
          <span className={f.prose}>{statementOf(o)}</span>
          {!o.current && <div className={f.warnText}>No longer proposed: its grounds are not recorded now.</div>}
          {o.changed_since_decision && <div className={f.warnText}>Changed since your decision.</div>}
        </>
      ),
    },
    {
      id: "g",
      header: "Grounds",
      width: "22%",
      sortValue: basisText,
      cell: (o) => (
        <>
          {basisText(o)}
          {refsOf(o).length > 0 && <div className={u.muted}>{refsOf(o).length} cited original{refsOf(o).length === 1 ? "" : "s"}</div>}
        </>
      ),
    },
    { id: "t", header: "Proposed test", width: "26%", cell: (o) => <span className={f.prose}>{testOf(o)}</span> },
    {
      id: "state",
      header: "Decision",
      width: "18%",
      sortValue: (o) => o.review.state,
      cell: (o) => (
        <>
          {STATE[o.review.state] ?? o.review.state}
          {o.review.reason && <div className={f.prose}>{o.review.reason}</div>}
        </>
      ),
    },
  ];

  const refs = selected ? refsOf(selected) : [];
  return (
    <div className={`${f.container} ${f.stack}`}>
      {error && (
        <AvailabilityState kind="error" title="Objections could not be updated">
          {error}
        </AvailabilityState>
      )}
      <Panel
        title="Objections"
        titleId="obj-h"
        meta={data?.last_review ? `${list.length}` : undefined}
        help={
          <HelpTip title="Objections">
            Challenges an opposing expert could raise, proposed by fixed rules (no model) from what this case records: your hypotheses, the kept
            comparisons, coverage, reuse{pinned ? " and the pinned style-change scan" : ""}. Each cites its grounds and a test that could resolve it.
            Accept, edit or dismiss each with a reason. They are prompts for review, not findings.
          </HelpTip>
        }
        actions={
          <Button small variant="primary" icon="refresh" onClick={() => void runReview()} disabled={busy}>
            {busy ? "Reviewing…" : "Review case"}
          </Button>
        }
        flush
      >
        <div className={f.pad} style={{ display: "grid", gap: 8, color: "inherit" }}>
          <ExperimentalNotice gate={OBJECTIONS_GATE} />
          {data?.last_review && (
            <p className={u.muted} role="status" style={{ margin: 0 }}>
              {list.filter((x) => x.current).length} proposed by the last review (<Timestamp value={data.last_review.at} />), {open} open.
            </p>
          )}
        </div>
        {data && !data.last_review && !list.length && (
          <div className={f.pad}>
            <AvailabilityState kind="empty" title="No review run yet for this case." inline>
              The review reads only what the case records now; run it again after the case changes.
            </AvailabilityState>
          </div>
        )}
        {list.length > 0 && (
          <>
            <FilterBar
              query={q}
              onQuery={setQ}
              placeholder="Filter objections"
              queryLabel="Filter the objections"
              count={`${rows.length} of ${list.length}`}
              active={!!q || !!state}
              onReset={() => {
                setQ("");
                setState("");
              }}
            >
              <select className={u.input} style={{ width: "auto" }} aria-label="Decision state" value={state} onChange={(x) => setState(x.target.value as StateFilter)}>
                <option value="">Every objection</option>
                <option value="open">Open</option>
                <option value="decided">Decided</option>
                <option value="stale">No longer proposed</option>
              </select>
            </FilterBar>
            <DataTable
              caption="Objections"
              hideCaption
              columns={cols}
              rows={rows}
              rowKey={(o) => o.objection.objection_id}
              rowLabel={(o) => `${STATE[o.review.state] ?? o.review.state} objection, ${basisText(o)}`}
              rowAttrs={(o) => ({
                "data-objection": o.objection.objection_id,
                "data-rule": o.objection.rule,
                "data-state": o.review.state,
                "data-current": String(o.current),
              })}
              activeKey={openId}
              onActiveChange={(k) => {
                if (k === openId) return;
                setStart(null);
                w.go({ merge: { ob: k ?? "" } });
              }}
              empty={<AvailabilityState kind="empty" title="No objection matches the filter." inline />}
            />
          </>
        )}
      </Panel>
      {selected && (
        <Inspector title="Objection" subtitle={`${basisText(selected)} · ${STATE[selected.review.state] ?? selected.review.state}`} onClose={() => w.go({ merge: { ob: "" } })}>
          <InspectorSection title="Statement">
            <p className={f.prose}>{statementOf(selected)}</p>
            {!selected.current && <p className={f.warnText}>No longer proposed: its grounds are not recorded now.</p>}
            {selected.changed_since_decision && <p className={f.warnText}>Changed since your decision.</p>}
          </InspectorSection>
          <InspectorSection title="Grounds">
            <Facts
              items={[
                ["Record read", BASIS[selected.objection.basis.feature] ?? selected.objection.basis.feature],
                ["Rule", selected.objection.basis.code.replace(/_/g, " ")],
                ...(selected.objection.basis.entry_id ? ([["Entry", selected.objection.basis.entry_id]] as [string, string][]) : []),
                ["Proposed", <Timestamp key="p" value={selected.proposed_at} />],
              ]}
            />
            {selected.objection.limitation && <p className={f.note} style={{ marginTop: 8 }}>Limitation: {selected.objection.limitation.statement}</p>}
          </InspectorSection>
          {refs.length > 0 && (
            <InspectorSection title={`Cited originals (${refs.length})`}>
              <ul className={f.refList} aria-label="Cited originals">
                {refs.map((r, i) => {
                  const st = selected.exhibits[i]?.status ?? "ok";
                  return (
                    <li key={`${refKey(r)}-${i}`} data-ref-label={refLabel(r)}>
                      <EvidenceRef value={refId(r)} label={refLabel(r)} onOpen={st === "ok" ? () => openEvidence(r) : undefined} compact />
                      {st !== "ok" && <span className={f.warnText}>{REF_STATUS[st] ?? st}</span>}
                    </li>
                  );
                })}
              </ul>
            </InspectorSection>
          )}
          <InspectorSection title="Test that could resolve it">
            <p className={f.prose}>{testOf(selected)}</p>
          </InspectorSection>
          <InspectorSection title="Your decision">
            <Decide
              key={`${selected.objection.objection_id}-${selected.revision}`}
              o={selected}
              caseId={caseId}
              start={start}
              onSaved={(x) => {
                setStart(null);
                saved(x);
              }}
            />
          </InspectorSection>
        </Inspector>
      )}
    </div>
  );
}
