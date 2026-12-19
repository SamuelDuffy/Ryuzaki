"use client";

// ER04: the case's competing hypothesis matrices, in the Overview tab. One block per examiner
// question: the hypotheses, then the observations as a matrix (what each hypothesis expects of
// each observation, whether the observation is shared or discriminating, and where in the
// evidence it was made), the tests still to do, and the uncertainties. Every entry is the
// examiner's assertion: nothing is computed or scored. A save carries the revision that was
// edited, so a save from another tab is refused instead of overwritten. Sources are added from
// the Evidence tab ("Link to hypothesis"); here they can be read and removed.
import { expectKeys } from "@/lib/api/shape";
import { useCallback, useEffect, useState } from "react";
import { HYPOTHESES_CHANGED } from "@/lib/api/acquisitions";
import { errorText } from "@/lib/api/client";
import type { ArtifactRef } from "@/lib/api/artifacts";
import { locatorKey } from "@/lib/api/artifacts";
import {
  entriesOf,
  hypothesesApi,
  type Expectation,
  type HypothesisDraft,
  type HypothesisMatrixOut,
  type HypothesisSourceStatus,
  type MissingTest,
  type Observation,
} from "@/lib/api/hypotheses";
import e from "./evidence.module.css";
import h from "./hypotheses.module.css";
import m from "./modules.module.css";
import v from "./caseView.module.css";
import { ExportSelected } from "./ExportSelected";

type Draft = HypothesisDraft;

const EXPECT: Record<Expectation, string> = { expected: "Expected", not_expected: "Not expected", indifferent: "Neutral" };
const ROLE: Record<Observation["role"], string> = {
  shared: "Shared",
  discriminating: "Discriminating",
  unassigned: "Not assigned",
};
const OBS_STATUS: Record<Observation["status"], string> = { observed: "Observed", predicted: "Predicted, not yet looked for" };
const TEST_STATUS: Record<MissingTest["status"], string> = { pending: "Pending", done: "Done", not_possible: "Not possible" };
const REF_STATUS: Record<string, string> = {
  source_deleted: "exhibit deleted",
  revision_incompatible: "exhibit changed",
  source_unavailable: "exhibit unreadable",
  locator_unsupported: "not readable here",
  locator_out_of_range: "no longer found",
  ref_other_case: "another case",
};

/** A source as one line: exhibit and locator (`E8 · record 2`), never content. */
export function refLabel(r: ArtifactRef): string {
  const l = r.locator;
  switch (l.kind) {
    case "message":
      return `${r.file_id} · message ${l.row_index}`;
    case "record":
      return `${r.file_id} · record ${l.record_index}`;
    case "image":
      return `${r.file_id} · ${l.region ? "image region" : "image"}`;
    case "page":
      return `${r.file_id} · page ${l.page_index + 1}`;
    case "whole":
      return `${r.file_id} · whole exhibit`;
    case "video_frame":
      return `${r.file_id} · video frame ${locatorKey(r).slice(1)}`;
    case "audio_range":
      return `${r.file_id} · audio ${locatorKey(r).slice(1)}`;
  }
}

const refId = (r: ArtifactRef) => JSON.stringify([r.file_id, r.file_sha256, r.parse_revision, r.locator]);

function nextId(prefix: string, ids: string[]): string {
  let n = 1;
  while (ids.includes(`${prefix}${n}`)) n += 1;
  return `${prefix}${n}`;
}

function allIds(d: Draft): string[] {
  return [
    ...d.hypotheses.map((x) => x.hypothesis_id),
    ...d.observations.map((x) => x.observation_id),
    ...d.tests.map((x) => x.test_id),
    ...d.uncertainties.map((x) => x.uncertainty_id),
  ];
}

/** Remove an entry and every reference to it, so the draft stays consistent. */
function without(d: Draft, id: string): Draft {
  return {
    ...d,
    hypotheses: d.hypotheses.filter((x) => x.hypothesis_id !== id),
    observations: d.observations
      .filter((x) => x.observation_id !== id)
      .map((o) => ({ ...o, expectations: o.expectations.filter((x) => x.hypothesis_id !== id) })),
    tests: d.tests
      .filter((x) => x.test_id !== id)
      .map((t) => ({
        ...t,
        hypothesis_ids: t.hypothesis_ids.filter((x) => x !== id),
        expected_outcomes: t.expected_outcomes.filter((x) => x.hypothesis_id !== id),
      })),
    uncertainties: d.uncertainties
      .filter((x) => x.uncertainty_id !== id)
      .map((u) => ({ ...u, applies_to: u.applies_to.filter((x) => x !== id) })),
  };
}

function Sources({
  refs,
  status,
  editing,
  label,
  onRemove,
}: {
  refs: ArtifactRef[];
  status: Map<string, HypothesisSourceStatus["status"]>;
  editing: boolean;
  label: string;
  onRemove: (i: number) => void;
}) {
  if (!refs.length) return <span className={m.small}>None</span>;
  return (
    <ul className={h.sources} aria-label={`${label} sources`}>
      {refs.map((r, i) => {
        const st = status.get(refId(r));
        return (
          <li key={refId(r)}>
            <span className={m.mono}>{refLabel(r)}</span>
            {st && st !== "ok" && <span className={m.warnNote}> ({REF_STATUS[st] ?? st})</span>}
            {editing && (
              <button type="button" className={e.clear} aria-label={`Remove ${refLabel(r)} from ${label}`} onClick={() => onRemove(i)}>
                Remove
              </button>
            )}
          </li>
        );
      })}
    </ul>
  );
}

function Expected({ value }: { value: Expectation | undefined }) {
  return value ? <>{EXPECT[value]}</> : <span className={m.small}>Not assessed</span>;
}

function AppliesTo({ ids }: { ids: string[] }) {
  return ids.length ? <>{ids.join(", ")}</> : <span className={m.small}>The whole question</span>;
}

function Statement({ value, label, editing, onChange }: { value: string; label: string; editing: boolean; onChange: (s: string) => void }) {
  if (!editing) return <span className={h.text}>{value}</span>;
  return <textarea className={h.input} aria-label={label} rows={2} maxLength={2000} value={value} onChange={(x) => onChange(x.target.value)} />;
}

function Matrix({
  caseId,
  record,
  onChanged,
}: {
  caseId: string;
  record: HypothesisMatrixOut;
  onChanged: (next: HypothesisMatrixOut | null) => void;
}) {
  const kept = record.matrix;
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const editing = draft !== null;
  const d: Draft = draft ?? entriesOf(kept);
  // The API lists each distinct kept ref once, in first-use order (observations, then tests):
  // pair them with the refs in the same order.
  const status = new Map<string, HypothesisSourceStatus["status"]>();
  const distinct = [...new Set([...kept.observations.flatMap((o) => o.sources), ...kept.tests.flatMap((t) => t.sources)].map(refId))];
  distinct.forEach((key, i) => {
    const st = record.sources[i]?.status;
    if (st) status.set(key, st);
  });
  const set = (next: Draft) => setDraft(next);
  const hyps = d.hypotheses;
  const mid = kept.matrix_id;

  const save = async () => {
    if (!draft) return;
    setBusy(true);
    setError("");
    try {
      onChanged(await hypothesesApi.save(caseId, mid, record.revision, draft));
      setDraft(null);
    } catch (err) {
      setError(errorText(err, "The hypotheses could not be saved."));
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    setBusy(true);
    setError("");
    try {
      await hypothesesApi.remove(caseId, mid, record.revision);
      onChanged(null);
    } catch (err) {
      setError(errorText(err, "The hypotheses could not be deleted."));
      setBusy(false);
    }
  };

  const obs = (i: number, patch: Partial<Observation>) =>
    set({ ...d, observations: d.observations.map((o, j) => (j === i ? { ...o, ...patch } : o)) });
  const test = (i: number, patch: Partial<MissingTest>) =>
    set({ ...d, tests: d.tests.map((t, j) => (j === i ? { ...t, ...patch } : t)) });

  return (
    <section className={h.matrix} aria-labelledby={`hq-${mid}`} data-matrix={mid}>
      <div className={m.head}>
        {editing ? (
          <input
            className={h.question}
            aria-label="Question"
            maxLength={300}
            value={d.question}
            onChange={(x) => set({ ...d, question: x.target.value })}
          />
        ) : (
          <h3 id={`hq-${mid}`} className={h.qTitle}>
            {kept.question}
          </h3>
        )}
        <span className={m.headMeta}>
          Examiner assertions · save {record.revision}
        </span>
        <span className={m.headTools}>
          {editing && (
            <>
              <button type="button" className={e.action} disabled={busy} onClick={() => void save()}>
                {busy ? "Saving…" : "Save"}
              </button>
              <button
                type="button"
                className={e.clear}
                onClick={() => {
                  setDraft(null);
                  setError("");
                }}
              >
                Cancel
              </button>
            </>
          )}
          {!editing && confirmDelete && (
            <>
              <button type="button" className={e.action} disabled={busy} onClick={() => void remove()}>
                Delete these hypotheses
              </button>
              <button type="button" className={e.clear} onClick={() => setConfirmDelete(false)}>
                Keep
              </button>
            </>
          )}
          {!editing && !confirmDelete && (
            <>
              <button type="button" className={e.action} onClick={() => setDraft(entriesOf(kept))}>
                Edit
              </button>
              <button type="button" className={e.clear} onClick={() => setConfirmDelete(true)}>
                Delete
              </button>
            </>
          )}
        </span>
      </div>
      {editing && <h3 id={`hq-${mid}`} className={m.srOnly}>{kept.question}</h3>}
      {error && (
        <p className={e.warn} role="alert">
          {error}
        </p>
      )}

      <div className={m.tableWrap}>
        <table className={m.table} aria-label="Hypotheses">
          <caption className={h.caption}>Hypotheses</caption>
          <thead>
            <tr>
              <th scope="col">ID</th>
              <th scope="col">Hypothesis</th>
              {editing && <th scope="col"><span className={m.srOnly}>Actions</span></th>}
            </tr>
          </thead>
          <tbody>
            {hyps.map((x, i) => (
              <tr key={x.hypothesis_id}>
                <th scope="row" className={h.id}>{x.hypothesis_id}</th>
                <td>
                  <Statement
                    value={x.statement}
                    label={`${x.hypothesis_id} statement`}
                    editing={editing}
                    onChange={(s) => set({ ...d, hypotheses: hyps.map((y, j) => (j === i ? { ...y, statement: s } : y)) })}
                  />
                </td>
                {editing && (
                  <td className={m.right}>
                    <button type="button" className={e.clear} onClick={() => set(without(d, x.hypothesis_id))}>
                      Remove {x.hypothesis_id}
                    </button>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {editing && (
        <button
          type="button"
          className={h.add}
          onClick={() => set({ ...d, hypotheses: [...hyps, { hypothesis_id: nextId("H", allIds(d)), statement: "" }] })}
        >
          Add hypothesis
        </button>
      )}

      <div className={m.tableWrap}>
        <table className={m.table} aria-label="Observations">
          <caption className={h.caption}>Observations and what each hypothesis expects</caption>
          <thead>
            <tr>
              <th scope="col">ID</th>
              <th scope="col">Observation</th>
              <th scope="col">Status</th>
              <th scope="col">Role</th>
              {hyps.map((x) => (
                <th key={x.hypothesis_id} scope="col">
                  Under {x.hypothesis_id}
                </th>
              ))}
              <th scope="col">Sources</th>
              {editing && <th scope="col"><span className={m.srOnly}>Actions</span></th>}
            </tr>
          </thead>
          <tbody>
            {d.observations.map((o, i) => (
              <tr key={o.observation_id} data-observation={o.observation_id} data-role={o.role}>
                <th scope="row" className={h.id}>{o.observation_id}</th>
                <td>
                  <Statement value={o.statement} label={`${o.observation_id} statement`} editing={editing} onChange={(s) => obs(i, { statement: s })} />
                </td>
                <td>
                  {editing ? (
                    <select aria-label={`${o.observation_id} status`} value={o.status} onChange={(x) => obs(i, { status: x.target.value as Observation["status"] })}>
                      {Object.entries(OBS_STATUS).map(([k, t]) => (
                        <option key={k} value={k}>{t}</option>
                      ))}
                    </select>
                  ) : (
                    OBS_STATUS[o.status]
                  )}
                </td>
                <td>
                  {editing ? (
                    <select aria-label={`${o.observation_id} role`} value={o.role} onChange={(x) => obs(i, { role: x.target.value as Observation["role"] })}>
                      {Object.entries(ROLE).map(([k, t]) => (
                        <option key={k} value={k}>{t}</option>
                      ))}
                    </select>
                  ) : (
                    <span className={h.role}>{ROLE[o.role]}</span>
                  )}
                </td>
                {hyps.map((x) => {
                  const cur = o.expectations.find((y) => y.hypothesis_id === x.hypothesis_id)?.expectation;
                  return (
                    <td key={x.hypothesis_id} data-under={x.hypothesis_id}>
                      {editing ? (
                        <select
                          aria-label={`${o.observation_id} under ${x.hypothesis_id}`}
                          value={cur ?? ""}
                          onChange={(ev) => {
                            const rest = o.expectations.filter((y) => y.hypothesis_id !== x.hypothesis_id);
                            const val = ev.target.value as Expectation | "";
                            obs(i, { expectations: val ? [...rest, { hypothesis_id: x.hypothesis_id, expectation: val }] : rest });
                          }}
                        >
                          <option value="">Not assessed</option>
                          {Object.entries(EXPECT).map(([k, t]) => (
                            <option key={k} value={k}>{t}</option>
                          ))}
                        </select>
                      ) : (
                        <Expected value={cur} />
                      )}
                    </td>
                  );
                })}
                <td>
                  <Sources
                    refs={o.sources}
                    status={status}
                    editing={editing}
                    label={o.observation_id}
                    onRemove={(k) => obs(i, { sources: o.sources.filter((_, j) => j !== k) })}
                  />
                </td>
                {editing && (
                  <td className={m.right}>
                    <button type="button" className={e.clear} onClick={() => set(without(d, o.observation_id))}>
                      Remove {o.observation_id}
                    </button>
                  </td>
                )}
              </tr>
            ))}
            {!d.observations.length && (
              <tr>
                <td colSpan={5 + hyps.length} className={m.small}>No observations yet.</td>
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
              observations: [
                ...d.observations,
                { observation_id: nextId("O", allIds(d)), statement: "", status: "observed", role: "unassigned", expectations: [], sources: [] },
              ],
            })
          }
        >
          Add observation
        </button>
      )}

      <div className={m.tableWrap}>
        <table className={m.table} aria-label="Tests">
          <caption className={h.caption}>Tests and checks</caption>
          <thead>
            <tr>
              <th scope="col">ID</th>
              <th scope="col">Test</th>
              <th scope="col">Status</th>
              {hyps.map((x) => (
                <th key={x.hypothesis_id} scope="col">
                  Expected under {x.hypothesis_id}
                </th>
              ))}
              <th scope="col">Sources</th>
              {editing && <th scope="col"><span className={m.srOnly}>Actions</span></th>}
            </tr>
          </thead>
          <tbody>
            {d.tests.map((t, i) => (
              <tr key={t.test_id} data-test={t.test_id} data-status={t.status}>
                <th scope="row" className={h.id}>{t.test_id}</th>
                <td>
                  <Statement value={t.statement} label={`${t.test_id} statement`} editing={editing} onChange={(s) => test(i, { statement: s })} />
                </td>
                <td>
                  {editing ? (
                    <select aria-label={`${t.test_id} status`} value={t.status} onChange={(x) => test(i, { status: x.target.value as MissingTest["status"] })}>
                      {Object.entries(TEST_STATUS).map(([k, s]) => (
                        <option key={k} value={k}>{s}</option>
                      ))}
                    </select>
                  ) : (
                    TEST_STATUS[t.status]
                  )}
                </td>
                {hyps.map((x) => {
                  const on = t.hypothesis_ids.includes(x.hypothesis_id);
                  const outcome = t.expected_outcomes.find((y) => y.hypothesis_id === x.hypothesis_id)?.outcome ?? "";
                  if (!editing)
                    return (
                      <td key={x.hypothesis_id}>
                        {on ? outcome || <span className={m.small}>Not stated</span> : <span className={m.small}>Not relevant</span>}
                      </td>
                    );
                  const setOutcome = (bears: boolean, text: string) => {
                    const ids = t.hypothesis_ids.filter((y) => y !== x.hypothesis_id);
                    const outs = t.expected_outcomes.filter((y) => y.hypothesis_id !== x.hypothesis_id);
                    test(i, {
                      hypothesis_ids: bears ? [...ids, x.hypothesis_id] : ids,
                      expected_outcomes: bears && text.trim() ? [...outs, { hypothesis_id: x.hypothesis_id, outcome: text }] : outs,
                    });
                  };
                  return (
                    <td key={x.hypothesis_id}>
                      <label className={m.inline}>
                        <input type="checkbox" checked={on} onChange={(ev) => setOutcome(ev.target.checked, outcome)} />
                        Bears on {x.hypothesis_id}
                      </label>
                      {on && (
                        <textarea
                          className={h.input}
                          rows={2}
                          maxLength={2000}
                          aria-label={`${t.test_id} expected outcome under ${x.hypothesis_id}`}
                          value={outcome}
                          onChange={(ev) => setOutcome(true, ev.target.value)}
                        />
                      )}
                    </td>
                  );
                })}
                <td>
                  <Sources
                    refs={t.sources}
                    status={status}
                    editing={editing}
                    label={t.test_id}
                    onRemove={(k) => test(i, { sources: t.sources.filter((_, j) => j !== k) })}
                  />
                </td>
                {editing && (
                  <td className={m.right}>
                    <button type="button" className={e.clear} onClick={() => set(without(d, t.test_id))}>
                      Remove {t.test_id}
                    </button>
                  </td>
                )}
              </tr>
            ))}
            {!d.tests.length && (
              <tr>
                <td colSpan={4 + hyps.length} className={m.small}>No tests recorded.</td>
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
              tests: [
                ...d.tests,
                { test_id: nextId("T", allIds(d)), statement: "", status: "pending", hypothesis_ids: [], expected_outcomes: [], sources: [] },
              ],
            })
          }
        >
          Add test
        </button>
      )}

      <div className={m.tableWrap}>
        <table className={m.table} aria-label="Uncertainties">
          <caption className={h.caption}>Uncertainties</caption>
          <thead>
            <tr>
              <th scope="col">ID</th>
              <th scope="col">Uncertainty</th>
              <th scope="col">Applies to</th>
              {editing && <th scope="col"><span className={m.srOnly}>Actions</span></th>}
            </tr>
          </thead>
          <tbody>
            {d.uncertainties.map((u, i) => {
              const upd = (patch: Partial<typeof u>) =>
                set({ ...d, uncertainties: d.uncertainties.map((y, j) => (j === i ? { ...y, ...patch } : y)) });
              return (
                <tr key={u.uncertainty_id}>
                  <th scope="row" className={h.id}>{u.uncertainty_id}</th>
                  <td>
                    <Statement value={u.statement} label={`${u.uncertainty_id} statement`} editing={editing} onChange={(s) => upd({ statement: s })} />
                  </td>
                  <td>
                    {editing ? (
                      <input
                        className={h.ids}
                        aria-label={`${u.uncertainty_id} applies to (entry ids, comma separated)`}
                        defaultValue={u.applies_to.join(", ")}
                        onBlur={(x) => upd({ applies_to: x.target.value.split(/[\s,]+/).filter(Boolean) })}
                      />
                    ) : (
                      <AppliesTo ids={u.applies_to} />
                    )}
                  </td>
                  {editing && (
                    <td className={m.right}>
                      <button type="button" className={e.clear} onClick={() => set(without(d, u.uncertainty_id))}>
                        Remove {u.uncertainty_id}
                      </button>
                    </td>
                  )}
                </tr>
              );
            })}
            {!d.uncertainties.length && (
              <tr>
                <td colSpan={3} className={m.small}>No uncertainties recorded.</td>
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
            set({ ...d, uncertainties: [...d.uncertainties, { uncertainty_id: nextId("U", allIds(d)), statement: "", applies_to: [] }] })
          }
        >
          Add uncertainty
        </button>
      )}
    </section>
  );
}

export function HypothesesPanel({ caseId }: { caseId: string }) {
  const [list, setList] = useState<HypothesisMatrixOut[] | null>(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [question, setQuestion] = useState<string | null>(null);

  const load = useCallback(
    () =>
      hypothesesApi
        .list(caseId)
        .then((x) => setList(expectKeys(x, "matrices").matrices))
        .catch((err: unknown) => setError(errorText(err, "The hypotheses could not be read."))),
    [caseId],
  );
  useEffect(() => {
    void load();
  }, [load]);
  // ER06: the Acquisitions panel reads the current questions after each change here.
  useEffect(() => {
    if (list) window.dispatchEvent(new Event(HYPOTHESES_CHANGED));
  }, [list]);

  const create = async () => {
    if (!question?.trim()) return;
    setError("");
    try {
      const made = await hypothesesApi.create(caseId, { question: question.trim() });
      setList([...(list ?? []), made]);
      setQuestion(null);
    } catch (err) {
      setError(errorText(err, "The question could not be added."));
    }
  };

  return (
    <section className={v.panel} aria-labelledby="hyp-h">
      <div className={v.panelHead}>
        <h2 id="hyp-h">Hypotheses</h2>
        <span className={m.headTools}>
          {!!list?.length && (
            <ExportSelected
              caseId={caseId}
              choices={list.map((r) => ({
                key: r.matrix.matrix_id,
                label: `${r.matrix.question} (save ${r.revision})`,
                item: { kind: "hypotheses", matrix_id: r.matrix.matrix_id, revision: r.revision },
              }))}
              onDone={setNote}
            />
          )}
          {question === null && (
            <button type="button" className={e.action} onClick={() => setQuestion("")}>
              New question
            </button>
          )}
        </span>
      </div>
      <p className={v.panelNote}>
        Your competing explanations, what each predicts, and the checks still to do. These are your assertions: nothing here is
        computed or scored. Add sources from the Evidence tab with “Link to hypothesis”.
      </p>
      <p className={m.live} role="status" aria-live="polite">
        {note}
      </p>
      {error && (
        <p className={e.warn} role="alert">
          {error}
        </p>
      )}
      {question !== null && (
        <form
          className={m.form}
          onSubmit={(x) => {
            x.preventDefault();
            void create();
          }}
        >
          <label className={`${m.field} ${h.grow}`}>
            Question
            <input value={question} maxLength={300} onChange={(x) => setQuestion(x.target.value)} />
          </label>
          <button type="submit" className={e.action} disabled={!question.trim()}>
            Add
          </button>
          <button type="button" className={e.clear} onClick={() => setQuestion(null)}>
            Cancel
          </button>
        </form>
      )}
      {list && !list.length && question === null && <p className={v.none}>No hypotheses recorded for this case.</p>}
      {list?.map((r) => (
        <Matrix
          key={r.matrix.matrix_id}
          caseId={caseId}
          record={r}
          onChanged={(next) =>
            setList((cur) =>
              (cur ?? []).flatMap((x) => {
                if (x.matrix.matrix_id !== r.matrix.matrix_id) return [x];
                return next ? [next] : [];
              }),
            )
          }
        />
      ))}
    </section>
  );
}
