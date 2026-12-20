"use client";

// Findings > Acquisition planning (ER06) in the design system. For each hypothesis question
// (`hq`, shared with Hypotheses) the examiner declares a prior for every hypothesis, the
// candidate acquisitions (cost, whether authorized, the ER04 test each serves) and, for each
// candidate, its possible outcomes with their probability under each hypothesis. The API ranks
// the authorized candidates by expected information gain per unit cost and runs the declared
// sensitivity sweep; a candidate whose rank changes anywhere in the sweep is unstable. A ranked
// candidate opens in the inspector (`ac`). Every number comes from the declared probabilities,
// not from evidence, and nothing is requested or acted on: which acquisition to make is the
// examiner's decision.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { errorText } from "@/lib/api/client";
import {
  acquisitionsApi,
  HYPOTHESES_CHANGED,
  type AcquisitionPlanIn,
  type AcquisitionPlanOut,
  type AcquisitionRanking,
  type CandidateScore,
} from "@/lib/api/acquisitions";
import { hypothesesApi, type HypothesisMatrixOut } from "@/lib/api/hypotheses";
import { expectKeys } from "@/lib/api/shape";
import { caseHash } from "@/lib/caseScope";
import { useWorkspace } from "@/components/cases/workspace";
import { useCaseShell } from "@/components/shell/caseShellContext";
import {
  AvailabilityState,
  Button,
  DataTable,
  ExperimentalNotice,
  Facts,
  HelpTip,
  Inspector,
  InspectorSection,
  Panel,
  Timestamp,
  useShortcuts,
  type Column,
} from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import f from "./findings.module.css";

export const ACQUISITIONS_GATE = "Ranks from declared probabilities only; the evidence is not read.";

type ODraft = { outcome_id: string; label: string; p: Record<string, string> };
type CDraft = { candidate_id: string; statement: string; authorized: boolean; cost: string; test_id: string; outcomes: ODraft[] };
type PDraft = { cost_unit: string; prior_delta: string; likelihood_delta: string; priors: Record<string, string>; candidates: CDraft[] };
type OutcomeRow = { c: CDraft; i: number; o: ODraft; k: number };

const REASON: Record<string, string> = {
  fewer_than_two_hypotheses: "the question needs at least two hypotheses with priors",
  no_authorized_candidates: "no candidate is marked authorized",
  no_uncertainty: "the priors put all the probability on one hypothesis, so no acquisition can add information",
  hypotheses_changed: "the question's hypotheses changed after these inputs were saved; edit the inputs and save them again",
  matrix_deleted: "the question was deleted",
};

const str = (x: number | null | undefined) => (x === null || x === undefined ? "" : String(x));
const fixed = (x: number | null | undefined, d: number) =>
  x === null || x === undefined ? "–" : x.toLocaleString("en-GB", { minimumFractionDigits: d, maximumFractionDigits: d });
const sig = (x: number | null | undefined) => (x === null || x === undefined ? "–" : Number(x.toPrecision(3)).toLocaleString("en-GB"));

function nextId(prefix: string, ids: string[]): string {
  let n = 1;
  while (ids.includes(`${prefix}${n}`)) n += 1;
  return `${prefix}${n}`;
}
const blankOutcome = (id: string): ODraft => ({ outcome_id: id, label: "", p: {} });

function draftOf(rec: AcquisitionPlanOut | undefined): PDraft {
  if (!rec) return { cost_unit: "examiner hours", prior_delta: "0.1", likelihood_delta: "0.1", priors: {}, candidates: [] };
  const p = rec.plan;
  return {
    cost_unit: p.cost_unit,
    prior_delta: str(p.sweep.prior_delta),
    likelihood_delta: str(p.sweep.likelihood_delta),
    priors: Object.fromEntries(p.priors.map((x) => [x.hypothesis_id, str(x.probability)])),
    candidates: p.candidates.map((c) => ({
      candidate_id: c.candidate_id,
      statement: c.statement,
      authorized: c.authorized,
      cost: str(c.cost),
      test_id: c.test_id ?? "",
      outcomes: c.outcomes.map((o) => ({
        outcome_id: o.outcome_id,
        label: o.label,
        p: Object.fromEntries(o.likelihoods.map((x) => [x.hypothesis_id, str(x.probability)])),
      })),
    })),
  };
}

function inputsOf(d: PDraft, hids: string[]): AcquisitionPlanIn {
  const n = (s: string | undefined) => Number(s ?? "");
  return {
    cost_unit: d.cost_unit,
    priors: hids.map((x) => ({ hypothesis_id: x, probability: n(d.priors[x]) })),
    candidates: d.candidates.map((c) => ({
      candidate_id: c.candidate_id,
      statement: c.statement,
      authorized: c.authorized,
      cost: n(c.cost),
      test_id: c.test_id || null,
      outcomes: c.outcomes.map((o) => ({
        outcome_id: o.outcome_id,
        label: o.label,
        likelihoods: hids.map((x) => ({ hypothesis_id: x, probability: n(o.p[x]) })),
      })),
    })),
    sweep: { prior_delta: n(d.prior_delta), likelihood_delta: n(d.likelihood_delta) },
  };
}

function NumberCell({ value, label, editing, onChange }: { value: string; label: string; editing: boolean; onChange: (s: string) => void }) {
  if (!editing) return value === "" ? <span className={u.muted}>Not declared</span> : <>{value}</>;
  return <input className={`${u.input} ${f.numInput}`} type="number" inputMode="decimal" step="any" min={0} aria-label={label} value={value} onChange={(x) => onChange(x.target.value)} />;
}

function TextCell({ value, label, editing, onChange }: { value: string; label: string; editing: boolean; onChange: (s: string) => void }) {
  if (!editing) return <span className={f.prose}>{value}</span>;
  return <input className={`${u.input} ${f.cellInput}`} aria-label={label} maxLength={300} value={value} onChange={(x) => onChange(x.target.value)} />;
}

function stabilityText(c: CandidateScore, r: AcquisitionRanking): string {
  if (c.stability === "stable") return `Stable in all ${r.scenarios} scenarios`;
  if (c.stability === "unstable") return `Unstable: rank ${c.rank_min}–${c.rank_max}, changed in ${c.scenarios_changed} of ${r.scenarios} scenarios (first: ${c.first_change})`;
  return c.authorized ? "Not assessed (no sweep)" : "Not assessed";
}

function Ranking({ r, statements, active, onActive }: { r: AcquisitionRanking; statements: Map<string, string>; active: string | null; onActive: (k: string | null) => void }) {
  const unit = r.cost_unit;
  if (r.status !== "ready")
    return (
      <AvailabilityState kind="insufficient" title="Inconclusive: no ranking" data-testid="acq-inconclusive" inline>
        Inconclusive, no ranking: {r.reasons.map((x) => REASON[x] ?? x).join("; ")}.
      </AvailabilityState>
    );
  const cols: Column<CandidateScore>[] = [
    { id: "rank", header: "Rank", cell: (c) => c.rank ?? <span className={u.muted}>Not ranked: not authorized</span>, sortValue: (c) => c.rank ?? null, width: "96px" },
    { id: "id", header: "ID", cell: (c) => <span className={u.mono}>{c.candidate_id}</span>, width: "56px" },
    { id: "s", header: "Acquisition", cell: (c) => <span className={f.prose}>{statements.get(c.candidate_id)}</span> },
    { id: "gain", header: "Expected gain (bits)", cell: (c) => fixed(c.expected_information_gain_bits, 3), align: "end", width: "130px" },
    { id: "cost", header: `Cost (${unit})`, cell: (c) => sig(c.cost), align: "end", width: "120px" },
    { id: "gpc", header: `Gain per ${unit}`, cell: (c) => (c.gain_per_cost === null || c.gain_per_cost === undefined ? "–" : sig(c.gain_per_cost)), align: "end", width: "120px" },
    {
      id: "stab",
      header: "Stability",
      width: "24%",
      cell: (c) => <span className={c.stability === "unstable" ? f.warnText : undefined}>{stabilityText(c, r)}</span>,
    },
  ];
  return (
    <DataTable
      caption={`Ranked acquisitions by expected information gain per ${unit} · prior uncertainty ${fixed(r.prior_entropy_bits, 3)} bits`}
      columns={cols}
      rows={r.candidates}
      rowKey={(c) => c.candidate_id}
      rowAttrs={(c) => ({ "data-candidate": c.candidate_id, "data-rank": c.rank == null ? "" : String(c.rank), "data-stability": c.stability })}
      activeKey={active}
      onActiveChange={onActive}
    />
  );
}

function Assumptions({ r }: { r: AcquisitionRanking }) {
  return (
    <section className={f.assume} aria-label="Formula and assumptions">
      <h4>Formula and assumptions</h4>
      <p className={u.mono}>{r.formula}</p>
      <ul>
        {r.assumptions.map((x) => (
          <li key={x}>{x}</li>
        ))}
      </ul>
      <p>
        Sensitivity sweep (prior delta {sig(r.sweep.prior_delta)}, likelihood delta {sig(r.sweep.likelihood_delta)}, {r.scenarios} scenarios):{" "}
        {r.sweep_description}
      </p>
      <p>Dependency-aware scoring is not available yet (ER09): no candidate is discounted for depending on evidence already in the case.</p>
    </section>
  );
}

function Plan({
  caseId,
  matrix,
  record,
  candidate,
  onCandidate,
  onChanged,
  onEdit,
  editRequest,
}: {
  caseId: string;
  matrix: HypothesisMatrixOut;
  record: AcquisitionPlanOut | undefined;
  candidate: string | null;
  onCandidate: (k: string | null) => void;
  onChanged: (next: AcquisitionPlanOut | null) => void;
  onEdit: () => void;
  editRequest: number;
}) {
  const mx = matrix.matrix;
  const mid = mx.matrix_id;
  const [draft, setDraft] = useState<PDraft | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const editing = draft !== null;
  const d = draft ?? draftOf(record);
  const hyps = editing || !record ? mx.hypotheses.map((x) => x.hypothesis_id) : record.plan.priors.map((x) => x.hypothesis_id);
  const hypText = new Map(mx.hypotheses.map((x) => [x.hypothesis_id, x.statement]));
  const set = (next: PDraft) => setDraft(next);
  const cand = (i: number, patch: Partial<CDraft>) => set({ ...d, candidates: d.candidates.map((c, j) => (j === i ? { ...c, ...patch } : c)) });
  const outc = (i: number, k: number, patch: Partial<ODraft>) =>
    set({ ...d, candidates: d.candidates.map((c, j) => (j === i ? { ...c, outcomes: c.outcomes.map((o, n) => (n === k ? { ...o, ...patch } : o)) } : c)) });
  const canEdit = mx.hypotheses.length >= 2;
  const startEdit = () => {
    onEdit();
    setDraft(draftOf(record));
  };
  const seenRequest = useRef(editRequest);
  useEffect(() => {
    if (editRequest === seenRequest.current) return;
    seenRequest.current = editRequest;
    if (canEdit && !draft) startEdit();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editRequest]);

  const save = async () => {
    if (!draft) return;
    setBusy(true);
    setError("");
    try {
      onChanged(await acquisitionsApi.save(caseId, mid, record?.revision ?? null, inputsOf(draft, hyps)));
      setDraft(null);
    } catch (err) {
      setError(errorText(err, "The acquisition inputs could not be saved."));
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    if (!record) return;
    setBusy(true);
    setError("");
    try {
      await acquisitionsApi.remove(caseId, mid, record.revision);
      onChanged(null);
      setConfirmDelete(false);
    } catch (err) {
      setError(errorText(err, "The acquisition inputs could not be deleted."));
    } finally {
      setBusy(false);
    }
  };

  const changedSince = record && record.matrix_revision_now !== null && record.matrix_revision_now !== record.plan.matrix_revision;

  const priorCols: Column<string>[] = [
    { id: "id", header: "ID", cell: (x) => <span className={u.mono}>{x}</span>, width: "56px" },
    { id: "h", header: "Hypothesis", cell: (x) => (hypText.has(x) ? <span className={f.prose}>{hypText.get(x)}</span> : <span className={u.muted}>No longer in the question</span>) },
    {
      id: "p",
      header: "Prior probability",
      align: "end",
      width: "150px",
      cell: (x) => <NumberCell value={d.priors[x] ?? ""} label={`Prior of ${x}`} editing={editing} onChange={(s) => set({ ...d, priors: { ...d.priors, [x]: s } })} />,
    },
  ];
  const candCols: Column<CDraft>[] = [
    { id: "id", header: "ID", cell: (c) => <span className={u.mono}>{c.candidate_id}</span>, width: "56px" },
    {
      id: "s",
      header: "Acquisition",
      cell: (c) => <TextCell value={c.statement} label={`${c.candidate_id} acquisition`} editing={editing} onChange={(s) => cand(d.candidates.indexOf(c), { statement: s })} />,
    },
    {
      id: "test",
      header: "Serves test",
      width: "110px",
      cell: (c) =>
        editing ? (
          <select className={f.cellSelect} aria-label={`${c.candidate_id} serves test`} value={c.test_id} onChange={(x) => cand(d.candidates.indexOf(c), { test_id: x.target.value })}>
            <option value="">None</option>
            {mx.tests.map((t) => (
              <option key={t.test_id} value={t.test_id}>
                {t.test_id}
              </option>
            ))}
          </select>
        ) : (
          c.test_id || <span className={u.muted}>None</span>
        ),
    },
    {
      id: "auth",
      header: "Authorized",
      width: "120px",
      cell: (c) =>
        editing ? (
          <label className={f.inline}>
            <input type="checkbox" checked={c.authorized} onChange={(x) => cand(d.candidates.indexOf(c), { authorized: x.target.checked })} />
            Authorized
          </label>
        ) : (
          <>{c.authorized ? "Yes" : "No"}</>
        ),
    },
    {
      id: "cost",
      header: `Cost (${d.cost_unit})`,
      align: "end",
      width: "140px",
      cell: (c) => <NumberCell value={c.cost} label={`${c.candidate_id} cost`} editing={editing} onChange={(s) => cand(d.candidates.indexOf(c), { cost: s })} />,
    },
    ...(editing
      ? [
          {
            id: "rm",
            header: <span className={u.srOnly}>Actions</span>,
            headerText: "Actions",
            align: "end" as const,
            width: "120px",
            cell: (c: CDraft) => (
              <Button small variant="ghost" onClick={() => set({ ...d, candidates: d.candidates.filter((x) => x !== c) })}>
                Remove {c.candidate_id}
              </Button>
            ),
          },
        ]
      : []),
  ];
  const outcomes: OutcomeRow[] = d.candidates.flatMap((c, i) => c.outcomes.map((o, k) => ({ c, i, o, k })));
  const outCols: Column<OutcomeRow>[] = [
    { id: "c", header: "Candidate", cell: (r) => <span className={u.mono}>{r.c.candidate_id}</span>, width: "88px" },
    { id: "o", header: "Outcome", cell: (r) => <span className={u.mono}>{r.o.outcome_id}</span>, width: "80px" },
    {
      id: "l",
      header: "Description",
      cell: (r) => <TextCell value={r.o.label} label={`${r.c.candidate_id} ${r.o.outcome_id} description`} editing={editing} onChange={(s) => outc(r.i, r.k, { label: s })} />,
    },
    ...hyps.map(
      (x): Column<OutcomeRow> => ({
        id: `p-${x}`,
        header: `P(outcome | ${x})`,
        align: "end",
        width: "130px",
        cell: (r) => (
          <NumberCell value={r.o.p[x] ?? ""} label={`${r.c.candidate_id} ${r.o.outcome_id} under ${x}`} editing={editing} onChange={(s) => outc(r.i, r.k, { p: { ...r.o.p, [x]: s } })} />
        ),
      }),
    ),
    ...(editing
      ? [
          {
            id: "rm",
            header: <span className={u.srOnly}>Actions</span>,
            headerText: "Actions",
            align: "end" as const,
            width: "220px",
            cell: (r: OutcomeRow) => (
              <span className={f.actions} style={{ justifyContent: "flex-end" }}>
                {r.k === r.c.outcomes.length - 1 && r.c.outcomes.length < 6 && (
                  <Button small variant="ghost" onClick={() => cand(r.i, { outcomes: [...r.c.outcomes, blankOutcome(nextId("R", r.c.outcomes.map((y) => y.outcome_id)))] })}>
                    Add outcome to {r.c.candidate_id}
                  </Button>
                )}
                {r.c.outcomes.length > 2 && (
                  <Button small variant="ghost" onClick={() => cand(r.i, { outcomes: r.c.outcomes.filter((_, j) => j !== r.k) })}>
                    Remove {r.o.outcome_id}
                  </Button>
                )}
              </span>
            ),
          },
        ]
      : []),
  ];

  let actions: React.ReactNode;
  if (editing)
    actions = (
      <>
        <Button small variant="primary" icon="check" disabled={busy} onClick={() => void save()}>
          {busy ? "Saving…" : "Save inputs"}
        </Button>
        <Button small variant="ghost" onClick={() => (setDraft(null), setError(""))}>
          Cancel
        </Button>
      </>
    );
  else if (confirmDelete)
    actions = (
      <>
        <Button small variant="danger" disabled={busy} onClick={() => void remove()}>
          Delete these inputs
        </Button>
        <Button small variant="ghost" onClick={() => setConfirmDelete(false)}>
          Keep
        </Button>
      </>
    );
  else
    actions = (
      <>
        <Button small variant={record ? "secondary" : "primary"} icon="edit" disabled={!canEdit} onClick={startEdit}>
          {record ? "Edit inputs" : "Declare inputs"}
        </Button>
        {record && (
          <Button small variant="ghost" onClick={() => setConfirmDelete(true)}>
            Delete
          </Button>
        )}
      </>
    );

  return (
    <section aria-labelledby={`aq-${mid}`} data-acq-matrix={mid}>
      <div className={f.blockHead}>
        <h3 id={`aq-${mid}`} className={f.blockTitle}>
          {mx.question}
        </h3>
        <span className={f.blockMeta}>
          {record ? (
            <>
              Declared inputs · save {record.revision} · <Timestamp value={record.saved_at} />
            </>
          ) : (
            "No inputs declared"
          )}
        </span>
        <span className={f.actions}>{actions}</span>
      </div>
      <div className={f.blockBody}>
        {!canEdit && !record && <p className={f.note}>Add at least two hypotheses to this question first (Findings &gt; Hypotheses).</p>}
        {changedSince && (
          <p className={f.warnText} style={{ margin: 0 }}>
            The hypotheses were saved again (save {record.matrix_revision_now}) after these inputs were declared against save {record.plan.matrix_revision}. Check the
            inputs still apply.
          </p>
        )}
        {error && (
          <p className={f.error} role="alert">
            {error}
          </p>
        )}
        {(record || editing) && (
          <>
            {editing ? (
              <div className={f.settings}>
                <label className={u.field}>
                  Cost unit
                  <input className={u.input} value={d.cost_unit} maxLength={40} onChange={(x) => set({ ...d, cost_unit: x.target.value })} />
                </label>
                <label className={u.field}>
                  Sweep: prior delta
                  <input className={u.input} type="number" step="any" min={0} max={0.5} value={d.prior_delta} onChange={(x) => set({ ...d, prior_delta: x.target.value })} />
                </label>
                <label className={u.field}>
                  Sweep: likelihood delta
                  <input className={u.input} type="number" step="any" min={0} max={0.5} value={d.likelihood_delta} onChange={(x) => set({ ...d, likelihood_delta: x.target.value })} />
                </label>
              </div>
            ) : (
              <Facts
                items={[
                  ["Cost unit", d.cost_unit],
                  ["Sweep: prior delta", d.prior_delta],
                  ["Sweep: likelihood delta", d.likelihood_delta],
                ]}
              />
            )}
            <DataTable caption="Declared priors (must sum to 1)" columns={priorCols} rows={hyps} rowKey={(x) => x} />
            <div>
              <DataTable
                caption="Candidate acquisitions"
                columns={candCols}
                rows={d.candidates}
                rowKey={(c) => c.candidate_id}
                rowAttrs={(c) => ({ "data-input-candidate": c.candidate_id })}
                empty={<p className={f.pad}>No candidates yet.</p>}
              />
              {editing && (
                <div className={f.addRow} style={{ paddingTop: 6 }}>
                  <Button
                    small
                    icon="plus"
                    onClick={() =>
                      set({
                        ...d,
                        candidates: [
                          ...d.candidates,
                          {
                            candidate_id: nextId("A", d.candidates.map((c) => c.candidate_id)),
                            statement: "",
                            authorized: false,
                            cost: "",
                            test_id: "",
                            outcomes: [blankOutcome("R1"), blankOutcome("R2")],
                          },
                        ],
                      })
                    }
                  >
                    Add candidate
                  </Button>
                </div>
              )}
            </div>
            {!!d.candidates.length && (
              <DataTable
                caption="Outcome probabilities: each outcome under each hypothesis (each column of a candidate sums to 1)"
                columns={outCols}
                rows={outcomes}
                rowKey={(r) => `${r.c.candidate_id}:${r.o.outcome_id}`}
                rowAttrs={(r) => ({ "data-outcome": `${r.c.candidate_id}:${r.o.outcome_id}` })}
              />
            )}
          </>
        )}
        {record && !editing && (
          <>
            <Ranking r={record.ranking} statements={new Map(record.plan.candidates.map((c) => [c.candidate_id, c.statement]))} active={candidate} onActive={onCandidate} />
            <Assumptions r={record.ranking} />
          </>
        )}
      </div>
    </section>
  );
}

function CandidateInspector({ record, id, onClose }: { record: AcquisitionPlanOut; id: string; onClose: () => void }) {
  const r = record.ranking;
  const c = r.candidates.find((x) => x.candidate_id === id);
  const plan = record.plan.candidates.find((x) => x.candidate_id === id);
  if (!c || !plan) return null;
  const unit = r.cost_unit;
  return (
    <Inspector title={`Acquisition ${id}`} subtitle="From declared probabilities · Acquisition planning" onClose={onClose}>
      <InspectorSection title="Acquisition">
        <p className={f.prose}>{plan.statement}</p>
      </InspectorSection>
      <InspectorSection title="Ranking">
        <Facts
          items={[
            ["Rank", c.rank ?? "Not ranked: not authorized"],
            ["Expected gain", `${fixed(c.expected_information_gain_bits, 3)} bits`],
            [`Cost (${unit})`, sig(c.cost)],
            [`Gain per ${unit}`, c.gain_per_cost === null || c.gain_per_cost === undefined ? "–" : sig(c.gain_per_cost)],
            ["Stability", stabilityText(c, r)],
            ["Serves test", plan.test_id ?? "None"],
          ]}
        />
      </InspectorSection>
      <InspectorSection title="Outcome probabilities">
        <Facts items={c.outcome_probabilities.map((o): [string, string] => [`${o.outcome_id} ${plan.outcomes.find((y) => y.outcome_id === o.outcome_id)?.label ?? ""}`.trim(), fixed(o.probability, 2)])} />
      </InspectorSection>
    </Inspector>
  );
}

export default function AcquisitionsView() {
  const w = useWorkspace();
  const { review, base } = useCaseShell();
  const caseId = w.caseData.case_id;
  const [matrices, setMatrices] = useState<HypothesisMatrixOut[] | null>(null);
  const [plans, setPlans] = useState<AcquisitionPlanOut[]>([]);
  const [notes, setNotes] = useState<{ basis: string; decision: string } | null>(null);
  const [error, setError] = useState("");
  const [editRequest, setEditRequest] = useState(0);

  const load = useCallback(
    () =>
      Promise.all([hypothesesApi.list(caseId), acquisitionsApi.list(caseId)])
        .then(([hs, aq]) => {
          setMatrices(expectKeys(hs, "matrices").matrices);
          setPlans(expectKeys(aq, "plans").plans);
          setNotes({ basis: aq.basis_note, decision: aq.decision_note });
        })
        .catch((err: unknown) => setError(errorText(err, "The acquisition inputs could not be read."))),
    [caseId],
  );
  useEffect(() => {
    if (review.active) return;
    void load();
    const on = () => void load();
    window.addEventListener(HYPOTHESES_CHANGED, on);
    return () => window.removeEventListener(HYPOTHESES_CHANGED, on);
  }, [load, w.epoch, review.active]);

  const shortcuts = useMemo(() => [{ keys: "e", label: "Declare or edit the open question's inputs", group: "Acquisition planning", run: () => setEditRequest((n) => n + 1) }], []);
  useShortcuts(shortcuts);

  if (review.active)
    return (
      <AvailabilityState kind="unavailable" title="Acquisition planning is withheld during the review session">
        The plans are built on hypotheses that can name material the session has not released. End or complete the session to read them.
      </AvailabilityState>
    );

  const open = (matrices ?? []).find((m) => m.matrix.matrix_id === w.loc.params.hq) ?? matrices?.[0] ?? null;
  const planOf = (id: string) => plans.find((p) => p.plan.matrix_id === id);
  const record = open ? planOf(open.matrix.matrix_id) : undefined;
  const candidate = w.loc.params.ac ?? null;

  const cols: Column<HypothesisMatrixOut>[] = [
    { id: "q", header: "Question", cell: (m) => m.matrix.question, sortValue: (m) => m.matrix.question },
    { id: "h", header: "Hypotheses", cell: (m) => m.matrix.hypotheses.length, align: "end", width: "100px" },
    { id: "c", header: "Candidates", cell: (m) => planOf(m.matrix.matrix_id)?.plan.candidates.length ?? "–", align: "end", width: "100px" },
    {
      id: "r",
      header: "Ranking",
      width: "150px",
      cell: (m) => {
        const p = planOf(m.matrix.matrix_id);
        if (!p) return <span className={u.muted}>No inputs declared</span>;
        return p.ranking.status === "ready" ? "Ranked" : "Inconclusive";
      },
    },
  ];

  return (
    <div className={`${f.container} ${f.stack}`}>
      {error && (
        <AvailabilityState kind="error" title="Acquisition planning could not be updated">
          {error}
        </AvailabilityState>
      )}
      <Panel
        title="Acquisitions"
        titleId="acq-h"
        meta={matrices ? `${matrices.length} question${matrices.length === 1 ? "" : "s"}` : undefined}
        help={
          <HelpTip title="Acquisition planning">
            Which further acquisition would best separate your hypotheses, per unit of cost. You declare the priors, the candidates, their costs and
            how likely each outcome is under each hypothesis; the ranking is computed from those numbers only, with a sensitivity sweep. Nothing is
            requested or acted on.
          </HelpTip>
        }
        flush
      >
        <div className={f.pad} style={{ color: "inherit" }}>
          <ExperimentalNotice gate={ACQUISITIONS_GATE} data-testid="acq-basis">
            Which further acquisition would best separate your hypotheses, per unit of cost. {notes?.basis} {notes?.decision}
          </ExperimentalNotice>
        </div>
        {matrices && !matrices.length && (
          <div className={f.pad}>
            <AvailabilityState kind="empty" title="No hypotheses recorded." inline action={{ label: "Open Hypotheses", href: `${base}${caseHash({ ...w.loc, tab: "hypotheses", params: {} })}` }}>
              Add a question under Hypotheses first.
            </AvailabilityState>
          </div>
        )}
        {matrices && matrices.length > 0 && (
          <DataTable
            caption="Questions"
            hideCaption
            columns={cols}
            rows={matrices}
            rowKey={(m) => m.matrix.matrix_id}
            rowAttrs={(m) => ({ "data-question": m.matrix.matrix_id })}
            activeKey={open?.matrix.matrix_id ?? null}
            onActiveChange={(k) => k && k !== w.loc.params.hq && w.go({ merge: { hq: k, ac: k === open?.matrix.matrix_id ? (w.loc.params.ac ?? "") : "" } })}
          />
        )}
        {open && (
          <Plan
            key={open.matrix.matrix_id}
            caseId={caseId}
            matrix={open}
            record={record}
            candidate={candidate}
            onCandidate={(k) => w.go({ merge: { ac: k ?? "" } })}
            onEdit={() => void load()}
            onChanged={(next) => setPlans((cur) => [...cur.filter((p) => p.plan.matrix_id !== open.matrix.matrix_id), ...(next ? [next] : [])])}
            editRequest={editRequest}
          />
        )}
      </Panel>
      {record && candidate && <CandidateInspector record={record} id={candidate} onClose={() => w.go({ merge: { ac: "" } })} />}
    </div>
  );
}
