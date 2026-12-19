"use client";

// ER06: acquisition recommendations for information gain, in the Overview tab after Hypotheses.
// For each hypothesis question the examiner declares a prior for every hypothesis, the candidate
// acquisitions (cost, whether authorized, the ER04 test each serves) and, for each candidate, its
// possible outcomes with their probability under each hypothesis. The API ranks the authorized
// candidates by expected information gain per unit cost and runs the declared sensitivity sweep;
// a candidate whose rank changes anywhere in the sweep is marked unstable. Every number comes
// from the declared probabilities, not from evidence, and nothing is requested or acted on:
// which acquisition to make is the examiner's decision.
import { expectKeys } from "@/lib/api/shape";
import { useCallback, useEffect, useState } from "react";
import { errorText } from "@/lib/api/client";
import {
  acquisitionsApi,
  type AcquisitionPlanIn,
  type AcquisitionPlanOut,
  type AcquisitionRanking,
  type CandidateScore,
} from "@/lib/api/acquisitions";
import { HYPOTHESES_CHANGED } from "@/lib/api/acquisitions";
import { hypothesesApi, type HypothesisMatrixOut } from "@/lib/api/hypotheses";
import a from "./acquisitions.module.css";
import e from "./evidence.module.css";
import h from "./hypotheses.module.css";
import m from "./modules.module.css";
import v from "./caseView.module.css";

type ODraft = { outcome_id: string; label: string; p: Record<string, string> };
type CDraft = { candidate_id: string; statement: string; authorized: boolean; cost: string; test_id: string; outcomes: ODraft[] };
type PDraft = { cost_unit: string; prior_delta: string; likelihood_delta: string; priors: Record<string, string>; candidates: CDraft[] };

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

function blankOutcome(id: string): ODraft {
  return { outcome_id: id, label: "", p: {} };
}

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
  if (!editing) return <>{value === "" ? <span className={m.small}>Not declared</span> : value}</>;
  return <input className={a.num} type="number" inputMode="decimal" step="any" min={0} aria-label={label} value={value} onChange={(x) => onChange(x.target.value)} />;
}

function TextCell({ value, label, editing, onChange }: { value: string; label: string; editing: boolean; onChange: (s: string) => void }) {
  if (!editing) return <span className={h.text}>{value}</span>;
  return <input className={h.input} aria-label={label} maxLength={300} value={value} onChange={(x) => onChange(x.target.value)} />;
}

function stabilityText(c: CandidateScore, r: AcquisitionRanking): string {
  if (c.stability === "stable") return `Stable in all ${r.scenarios} scenarios`;
  if (c.stability === "unstable")
    return `Unstable: rank ${c.rank_min}–${c.rank_max}, changed in ${c.scenarios_changed} of ${r.scenarios} scenarios (first: ${c.first_change})`;
  return c.authorized ? "Not assessed (no sweep)" : "Not assessed";
}

function Ranking({ r, statements }: { r: AcquisitionRanking; statements: Map<string, string> }) {
  const unit = r.cost_unit;
  if (r.status !== "ready")
    return (
      <p className={e.warn} data-testid="acq-inconclusive">
        Inconclusive, no ranking: {r.reasons.map((x) => REASON[x] ?? x).join("; ")}.
      </p>
    );
  return (
    <div className={m.tableWrap}>
      <table className={m.table} aria-label="Ranked acquisitions">
        <caption className={h.caption}>
          Ranked by expected information gain per {unit} · prior uncertainty {fixed(r.prior_entropy_bits, 3)} bits
        </caption>
        <thead>
          <tr>
            <th scope="col">Rank</th>
            <th scope="col">ID</th>
            <th scope="col">Acquisition</th>
            <th scope="col" className={m.right}>Expected gain (bits)</th>
            <th scope="col" className={m.right}>Cost ({unit})</th>
            <th scope="col" className={m.right}>Gain per {unit}</th>
            <th scope="col">Outcome probabilities</th>
            <th scope="col">Stability</th>
          </tr>
        </thead>
        <tbody>
          {r.candidates.map((c) => (
            <tr key={c.candidate_id} data-candidate={c.candidate_id} data-rank={c.rank ?? ""} data-stability={c.stability}>
              <td>{c.rank ?? <span className={m.small}>Not ranked: not authorized</span>}</td>
              <th scope="row" className={h.id}>{c.candidate_id}</th>
              <td className={h.text}>{statements.get(c.candidate_id)}</td>
              <td className={m.right}>{fixed(c.expected_information_gain_bits, 3)}</td>
              <td className={m.right}>{sig(c.cost)}</td>
              <td className={m.right}>{c.gain_per_cost === null || c.gain_per_cost === undefined ? "–" : sig(c.gain_per_cost)}</td>
              <td>{c.outcome_probabilities.map((o) => `${o.outcome_id} ${fixed(o.probability, 2)}`).join(" · ")}</td>
              <td className={c.stability === "unstable" ? m.warnNote : undefined}>{stabilityText(c, r)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Assumptions({ r }: { r: AcquisitionRanking }) {
  return (
    <details className={a.assume} open>
      <summary>Formula and assumptions</summary>
      <p>{r.formula}</p>
      <ul>
        {r.assumptions.map((x) => (
          <li key={x}>{x}</li>
        ))}
      </ul>
      <p>
        Sensitivity sweep (prior delta {sig(r.sweep.prior_delta)}, likelihood delta {sig(r.sweep.likelihood_delta)}, {r.scenarios}{" "}
        scenarios): {r.sweep_description}
      </p>
      <p>Dependency-aware scoring is not available yet (ER09): no candidate is discounted for depending on evidence already in the case.</p>
    </details>
  );
}

function Plan({
  caseId,
  matrix,
  record,
  onChanged,
  onEdit,
}: {
  caseId: string;
  matrix: HypothesisMatrixOut;
  record: AcquisitionPlanOut | undefined;
  onChanged: (next: AcquisitionPlanOut | null) => void;
  onEdit: () => void;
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
    set({
      ...d,
      candidates: d.candidates.map((c, j) => (j === i ? { ...c, outcomes: c.outcomes.map((o, n) => (n === k ? { ...o, ...patch } : o)) } : c)),
    });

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
  return (
    <section className={h.matrix} aria-labelledby={`aq-${mid}`} data-acq-matrix={mid}>
      <div className={m.head}>
        <h3 id={`aq-${mid}`} className={h.qTitle}>
          {mx.question}
        </h3>
        <span className={m.headMeta}>{record ? `Declared inputs · save ${record.revision}` : "No inputs declared"}</span>
        <span className={m.headTools}>
          {editing && (
            <>
              <button type="button" className={e.action} disabled={busy} onClick={() => void save()}>
                {busy ? "Saving…" : "Save inputs"}
              </button>
              <button type="button" className={e.clear} onClick={() => (setDraft(null), setError(""))}>
                Cancel
              </button>
            </>
          )}
          {!editing && confirmDelete && (
            <>
              <button type="button" className={e.action} disabled={busy} onClick={() => void remove()}>
                Delete these inputs
              </button>
              <button type="button" className={e.clear} onClick={() => setConfirmDelete(false)}>
                Keep
              </button>
            </>
          )}
          {!editing && !confirmDelete && (
            <>
              <button
                type="button"
                className={e.action}
                disabled={mx.hypotheses.length < 2}
                onClick={() => {
                  onEdit();
                  setDraft(draftOf(record));
                }}
              >
                {record ? "Edit inputs" : "Declare inputs"}
              </button>
              {record && (
                <button type="button" className={e.clear} onClick={() => setConfirmDelete(true)}>
                  Delete
                </button>
              )}
            </>
          )}
        </span>
      </div>
      {mx.hypotheses.length < 2 && !record && <p className={m.small}>Add at least two hypotheses to this question first.</p>}
      {changedSince && (
        <p className={m.warnNote}>
          The hypotheses were saved again (save {record.matrix_revision_now}) after these inputs were declared against save{" "}
          {record.plan.matrix_revision}. Check the inputs still apply.
        </p>
      )}
      {error && (
        <p className={e.warn} role="alert">
          {error}
        </p>
      )}

      {(record || editing) && (
        <>
          <div className={a.settings}>
            <label className={m.field}>
              Cost unit
              {editing ? (
                <input value={d.cost_unit} maxLength={40} onChange={(x) => set({ ...d, cost_unit: x.target.value })} />
              ) : (
                <span className={a.value}>{d.cost_unit}</span>
              )}
            </label>
            <label className={m.field}>
              Sweep: prior delta
              {editing ? (
                <input type="number" step="any" min={0} max={0.5} value={d.prior_delta} onChange={(x) => set({ ...d, prior_delta: x.target.value })} />
              ) : (
                <span className={a.value}>{d.prior_delta}</span>
              )}
            </label>
            <label className={m.field}>
              Sweep: likelihood delta
              {editing ? (
                <input type="number" step="any" min={0} max={0.5} value={d.likelihood_delta} onChange={(x) => set({ ...d, likelihood_delta: x.target.value })} />
              ) : (
                <span className={a.value}>{d.likelihood_delta}</span>
              )}
            </label>
          </div>

          <div className={m.tableWrap}>
            <table className={m.table} aria-label="Priors">
              <caption className={h.caption}>Declared priors (must sum to 1)</caption>
              <thead>
                <tr>
                  <th scope="col">ID</th>
                  <th scope="col">Hypothesis</th>
                  <th scope="col" className={m.right}>Prior probability</th>
                </tr>
              </thead>
              <tbody>
                {hyps.map((x) => (
                  <tr key={x}>
                    <th scope="row" className={h.id}>{x}</th>
                    <td className={h.text}>{hypText.get(x) ?? <span className={m.small}>No longer in the question</span>}</td>
                    <td className={m.right}>
                      <NumberCell value={d.priors[x] ?? ""} label={`Prior of ${x}`} editing={editing} onChange={(s) => set({ ...d, priors: { ...d.priors, [x]: s } })} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className={m.tableWrap}>
            <table className={m.table} aria-label="Candidate acquisitions">
              <caption className={h.caption}>Candidate acquisitions</caption>
              <thead>
                <tr>
                  <th scope="col">ID</th>
                  <th scope="col">Acquisition</th>
                  <th scope="col">Serves test</th>
                  <th scope="col">Authorized</th>
                  <th scope="col" className={m.right}>Cost ({d.cost_unit})</th>
                  {editing && <th scope="col"><span className={m.srOnly}>Actions</span></th>}
                </tr>
              </thead>
              <tbody>
                {d.candidates.map((c, i) => (
                  <tr key={c.candidate_id} data-input-candidate={c.candidate_id}>
                    <th scope="row" className={h.id}>{c.candidate_id}</th>
                    <td>
                      <TextCell value={c.statement} label={`${c.candidate_id} acquisition`} editing={editing} onChange={(s) => cand(i, { statement: s })} />
                    </td>
                    <td>
                      {editing ? (
                        <select aria-label={`${c.candidate_id} serves test`} value={c.test_id} onChange={(x) => cand(i, { test_id: x.target.value })}>
                          <option value="">None</option>
                          {mx.tests.map((t) => (
                            <option key={t.test_id} value={t.test_id}>{t.test_id}</option>
                          ))}
                        </select>
                      ) : (
                        c.test_id || <span className={m.small}>None</span>
                      )}
                    </td>
                    <td>
                      {editing ? (
                        <label className={m.inline}>
                          <input type="checkbox" checked={c.authorized} onChange={(x) => cand(i, { authorized: x.target.checked })} />
                          Authorized
                        </label>
                      ) : (
                        <>{c.authorized ? "Yes" : "No"}</>
                      )}
                    </td>
                    <td className={m.right}>
                      <NumberCell value={c.cost} label={`${c.candidate_id} cost`} editing={editing} onChange={(s) => cand(i, { cost: s })} />
                    </td>
                    {editing && (
                      <td className={m.right}>
                        <button type="button" className={e.clear} onClick={() => set({ ...d, candidates: d.candidates.filter((_, j) => j !== i) })}>
                          Remove {c.candidate_id}
                        </button>
                      </td>
                    )}
                  </tr>
                ))}
                {!d.candidates.length && (
                  <tr>
                    <td colSpan={5} className={m.small}>No candidates yet.</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
          {editing && (
            <button
              type="button"
              className={h.add}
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
            </button>
          )}

          {!!d.candidates.length && (
            <div className={m.tableWrap}>
              <table className={m.table} aria-label="Outcome probabilities">
                <caption className={h.caption}>Expected outcomes: probability of each outcome under each hypothesis (each column of a candidate sums to 1)</caption>
                <thead>
                  <tr>
                    <th scope="col">Candidate</th>
                    <th scope="col">Outcome</th>
                    <th scope="col">Description</th>
                    {hyps.map((x) => (
                      <th key={x} scope="col" className={m.right}>
                        P(outcome | {x})
                      </th>
                    ))}
                    {editing && <th scope="col"><span className={m.srOnly}>Actions</span></th>}
                  </tr>
                </thead>
                <tbody>
                  {d.candidates.flatMap((c, i) =>
                    c.outcomes.map((o, k) => (
                      <tr key={`${c.candidate_id}-${o.outcome_id}`} data-outcome={`${c.candidate_id}:${o.outcome_id}`}>
                        <td className={h.id}>{c.candidate_id}</td>
                        <th scope="row" className={h.id}>{o.outcome_id}</th>
                        <td>
                          <TextCell value={o.label} label={`${c.candidate_id} ${o.outcome_id} description`} editing={editing} onChange={(s) => outc(i, k, { label: s })} />
                        </td>
                        {hyps.map((x) => (
                          <td key={x} className={m.right}>
                            <NumberCell
                              value={o.p[x] ?? ""}
                              label={`${c.candidate_id} ${o.outcome_id} under ${x}`}
                              editing={editing}
                              onChange={(s) => outc(i, k, { p: { ...o.p, [x]: s } })}
                            />
                          </td>
                        ))}
                        {editing && (
                          <td className={m.right}>
                            {k === c.outcomes.length - 1 && c.outcomes.length < 6 && (
                              <button
                                type="button"
                                className={e.clear}
                                onClick={() => cand(i, { outcomes: [...c.outcomes, blankOutcome(nextId("R", c.outcomes.map((y) => y.outcome_id)))] })}
                              >
                                Add outcome to {c.candidate_id}
                              </button>
                            )}
                            {c.outcomes.length > 2 && (
                              <button type="button" className={e.clear} onClick={() => cand(i, { outcomes: c.outcomes.filter((_, j) => j !== k) })}>
                                Remove {o.outcome_id}
                              </button>
                            )}
                          </td>
                        )}
                      </tr>
                    )),
                  )}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}

      {record && !editing && (
        <>
          <Ranking r={record.ranking} statements={new Map(record.plan.candidates.map((c) => [c.candidate_id, c.statement]))} />
          <Assumptions r={record.ranking} />
        </>
      )}
    </section>
  );
}

export function AcquisitionsPanel({ caseId }: { caseId: string }) {
  const [matrices, setMatrices] = useState<HypothesisMatrixOut[] | null>(null);
  const [plans, setPlans] = useState<AcquisitionPlanOut[]>([]);
  const [notes, setNotes] = useState<{ basis: string; decision: string } | null>(null);
  const [error, setError] = useState("");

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
    void load();
    const on = () => void load();
    window.addEventListener(HYPOTHESES_CHANGED, on);
    return () => window.removeEventListener(HYPOTHESES_CHANGED, on);
  }, [load]);

  return (
    <section className={v.panel} aria-labelledby="acq-h">
      <div className={v.panelHead}>
        <h2 id="acq-h">Acquisitions</h2>
        <span className={m.experimental}>From declared probabilities</span>
      </div>
      <p className={v.panelNote} data-testid="acq-basis">
        Which further acquisition would best separate your hypotheses, per unit of cost. {notes?.basis}{" "}
        {notes?.decision}
      </p>
      {error && (
        <p className={e.warn} role="alert">
          {error}
        </p>
      )}
      {matrices && !matrices.length && <p className={v.none}>No hypotheses recorded. Add a question under Hypotheses first.</p>}
      {matrices?.map((mx) => (
        <Plan
          key={mx.matrix.matrix_id}
          caseId={caseId}
          matrix={mx}
          record={plans.find((p) => p.plan.matrix_id === mx.matrix.matrix_id)}
          onEdit={() => void load()}
          onChanged={(next) =>
            setPlans((cur) => [...cur.filter((p) => p.plan.matrix_id !== mx.matrix.matrix_id), ...(next ? [next] : [])])
          }
        />
      ))}
    </section>
  );
}
