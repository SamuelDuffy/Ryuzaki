"use client";

// Findings > Hypotheses (ER04): the case's competing hypothesis matrices in the design system.
// The questions are one table (`hq` = the open question, shared with Acquisition planning); the
// open question shows its hypotheses, the observations as a matrix (what each hypothesis
// expects, shared or discriminating, where in the evidence it was made), the tests still to do
// and the uncertainties. An entry opens in the inspector (`he`) with its sources, each with Copy
// reference and Open original. Every entry is the examiner's assertion: nothing is computed or
// scored. A save carries the revision that was edited (409 on another tab's save). Sources are
// added from Evidence ("Link to hypothesis"); here they are read and removed. The statements
// are case text: never in the URL, logs or trail (the audit records ids and counts).
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { HYPOTHESES_CHANGED } from "@/lib/api/acquisitions";
import { errorText } from "@/lib/api/client";
import type { ArtifactRef } from "@/lib/api/artifacts";
import { expectKeys } from "@/lib/api/shape";
import { caseHash } from "@/lib/caseScope";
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
import { ExportSelected } from "@/components/cases/ExportSelected";
import { useWorkspace } from "@/components/cases/workspace";
import { useCaseShell } from "@/components/shell/caseShellContext";
import {
  AvailabilityState,
  Button,
  ButtonLink,
  DataTable,
  EvidenceRef,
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
import { refId, refKey, refLabel, refParams, REF_STATUS } from "./refs";
import f from "./findings.module.css";

type Draft = HypothesisDraft;
type Hyp = Draft["hypotheses"][number];
type Unc = Draft["uncertainties"][number];
type Status = Map<string, HypothesisSourceStatus["status"]>;

const EXPECT: Record<Expectation, string> = { expected: "Expected", not_expected: "Not expected", indifferent: "Neutral" };
const ROLE: Record<Observation["role"], string> = { shared: "Shared", discriminating: "Discriminating", unassigned: "Not assigned" };
const OBS_STATUS: Record<Observation["status"], string> = { observed: "Observed", predicted: "Predicted, not yet looked for" };
const TEST_STATUS: Record<MissingTest["status"], string> = { pending: "Pending", done: "Done", not_possible: "Not possible" };
const KIND: Record<string, string> = { H: "Hypothesis", O: "Observation", T: "Test", U: "Uncertainty" };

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
      .map((x) => ({ ...x, applies_to: x.applies_to.filter((y) => y !== id) })),
  };
}

/** The API lists each distinct kept ref once, in first-use order (observations, then tests). */
function statusOf(record: HypothesisMatrixOut): Status {
  const kept = record.matrix;
  const out: Status = new Map();
  const distinct = [...new Set([...kept.observations.flatMap((o) => o.sources), ...kept.tests.flatMap((t) => t.sources)].map(refKey))];
  distinct.forEach((key, i) => {
    const st = record.sources[i]?.status;
    if (st) out.set(key, st);
  });
  return out;
}

function AppliesTo({ ids }: { ids: string[] }) {
  return ids.length ? <>{ids.join(", ")}</> : <span className={u.muted}>The whole question</span>;
}

function Statement({ value, label, editing, onChange }: { value: string; label: string; editing: boolean; onChange: (s: string) => void }) {
  if (!editing) return <span className={f.prose}>{value}</span>;
  return <textarea className={`${u.input} ${f.cellInput}`} aria-label={label} rows={2} maxLength={2000} value={value} onChange={(x) => onChange(x.target.value)} />;
}

/** The sources of an entry in its table cell: one label per row, never content. */
function Sources({ refs, status, editing, label, onRemove }: { refs: ArtifactRef[]; status: Status; editing: boolean; label: string; onRemove: (i: number) => void }) {
  if (!refs.length) return <span className={u.muted}>None</span>;
  return (
    <ul className={f.cellList} aria-label={`${label} sources`}>
      {refs.map((r, i) => {
        const st = status.get(refKey(r));
        return (
          <li key={refKey(r)}>
            <span className={u.mono}>{refLabel(r)}</span>
            {st && st !== "ok" && <span className={f.warnText}> ({(REF_STATUS[st] ?? st).toLowerCase()})</span>}
            {editing && <Button small variant="ghost" icon="close" label={`Remove ${refLabel(r)} from ${label}`} onClick={() => onRemove(i)} />}
          </li>
        );
      })}
    </ul>
  );
}

function Matrix({
  caseId,
  record,
  entry,
  onEntry,
  onChanged,
  editRequest,
}: {
  caseId: string;
  record: HypothesisMatrixOut;
  entry: string | null;
  onEntry: (id: string | null) => void;
  onChanged: (next: HypothesisMatrixOut | null) => void;
  editRequest: number;
}) {
  const kept = record.matrix;
  const mid = kept.matrix_id;
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const editing = draft !== null;
  const d: Draft = draft ?? entriesOf(kept);
  const status = useMemo(() => statusOf(record), [record]);
  const set = (next: Draft) => setDraft(next);
  const hyps = d.hypotheses;
  // The "e" shortcut asks the open question to start editing (a request made before this
  // question was opened does not count).
  const seenRequest = useRef(editRequest);
  useEffect(() => {
    if (editRequest === seenRequest.current) return;
    seenRequest.current = editRequest;
    setDraft((x) => x ?? entriesOf(kept));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editRequest]);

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

  const obs = (i: number, patch: Partial<Observation>) => set({ ...d, observations: d.observations.map((o, j) => (j === i ? { ...o, ...patch } : o)) });
  const test = (i: number, patch: Partial<MissingTest>) => set({ ...d, tests: d.tests.map((t, j) => (j === i ? { ...t, ...patch } : t)) });
  const rmCol = <T,>(get: (x: T) => string): Column<T>[] =>
    editing
      ? [
          {
            id: "rm",
            header: <span className={u.srOnly}>Actions</span>,
            headerText: "Actions",
            cell: (x) => (
              <Button small variant="ghost" onClick={() => set(without(d, get(x)))}>
                Remove {get(x)}
              </Button>
            ),
            align: "end",
            width: "120px",
          },
        ]
      : [];
  // While editing, rows do not open the inspector (the cells hold the controls).
  const active = editing ? { activeKey: null, onActiveChange: () => undefined } : { activeKey: entry, onActiveChange: (k: string | null) => onEntry(k) };
  const idCol = <T,>(get: (x: T) => string): Column<T> => ({ id: "id", header: "ID", cell: (x) => <span className={u.mono}>{get(x)}</span>, sortValue: get, width: "52px" });

  const hypCols: Column<Hyp>[] = [
    idCol((x) => x.hypothesis_id),
    {
      id: "s",
      header: "Hypothesis",
      cell: (x) => (
        <Statement
          value={x.statement}
          label={`${x.hypothesis_id} statement`}
          editing={editing}
          onChange={(s) => set({ ...d, hypotheses: hyps.map((y) => (y.hypothesis_id === x.hypothesis_id ? { ...y, statement: s } : y)) })}
        />
      ),
    },
    ...rmCol<Hyp>((x) => x.hypothesis_id),
  ];

  const obsCols: Column<Observation>[] = [
    idCol((o) => o.observation_id),
    {
      id: "s",
      header: "Observation",
      cell: (o) => {
        const i = d.observations.indexOf(o);
        return <Statement value={o.statement} label={`${o.observation_id} statement`} editing={editing} onChange={(s) => obs(i, { statement: s })} />;
      },
    },
    {
      id: "status",
      header: "Status",
      width: "13%",
      cell: (o) =>
        editing ? (
          <select className={f.cellSelect} aria-label={`${o.observation_id} status`} value={o.status} onChange={(x) => obs(d.observations.indexOf(o), { status: x.target.value as Observation["status"] })}>
            {Object.entries(OBS_STATUS).map(([k, t]) => (
              <option key={k} value={k}>
                {t}
              </option>
            ))}
          </select>
        ) : (
          OBS_STATUS[o.status]
        ),
    },
    {
      id: "role",
      header: "Role",
      width: "12%",
      sortValue: (o) => o.role,
      cell: (o) =>
        editing ? (
          <select className={f.cellSelect} aria-label={`${o.observation_id} role`} value={o.role} onChange={(x) => obs(d.observations.indexOf(o), { role: x.target.value as Observation["role"] })}>
            {Object.entries(ROLE).map(([k, t]) => (
              <option key={k} value={k}>
                {t}
              </option>
            ))}
          </select>
        ) : (
          ROLE[o.role]
        ),
    },
    ...hyps.map(
      (h): Column<Observation> => ({
        id: `u-${h.hypothesis_id}`,
        header: `Under ${h.hypothesis_id}`,
        width: "10%",
        cell: (o) => {
          const cur = o.expectations.find((y) => y.hypothesis_id === h.hypothesis_id)?.expectation;
          if (!editing)
            return (
              <span data-under={h.hypothesis_id} className={cur ? undefined : u.muted}>
                {cur ? EXPECT[cur] : "Not assessed"}
              </span>
            );
          return (
            <select
              className={f.cellSelect}
              aria-label={`${o.observation_id} under ${h.hypothesis_id}`}
              value={cur ?? ""}
              onChange={(ev) => {
                const rest = o.expectations.filter((y) => y.hypothesis_id !== h.hypothesis_id);
                const val = ev.target.value as Expectation | "";
                obs(d.observations.indexOf(o), { expectations: val ? [...rest, { hypothesis_id: h.hypothesis_id, expectation: val }] : rest });
              }}
            >
              <option value="">Not assessed</option>
              {Object.entries(EXPECT).map(([k, t]) => (
                <option key={k} value={k}>
                  {t}
                </option>
              ))}
            </select>
          );
        },
      }),
    ),
    {
      id: "src",
      header: "Sources",
      width: "15%",
      cell: (o) => (
        <Sources
          refs={o.sources}
          status={status}
          editing={editing}
          label={o.observation_id}
          onRemove={(k) => obs(d.observations.indexOf(o), { sources: o.sources.filter((_, j) => j !== k) })}
        />
      ),
    },
    ...rmCol<Observation>((o) => o.observation_id),
  ];

  const testCols: Column<MissingTest>[] = [
    idCol((t) => t.test_id),
    {
      id: "s",
      header: "Test",
      cell: (t) => <Statement value={t.statement} label={`${t.test_id} statement`} editing={editing} onChange={(s) => test(d.tests.indexOf(t), { statement: s })} />,
    },
    {
      id: "status",
      header: "Status",
      width: "11%",
      sortValue: (t) => t.status,
      cell: (t) =>
        editing ? (
          <select className={f.cellSelect} aria-label={`${t.test_id} status`} value={t.status} onChange={(x) => test(d.tests.indexOf(t), { status: x.target.value as MissingTest["status"] })}>
            {Object.entries(TEST_STATUS).map(([k, s]) => (
              <option key={k} value={k}>
                {s}
              </option>
            ))}
          </select>
        ) : (
          TEST_STATUS[t.status]
        ),
    },
    ...hyps.map(
      (h): Column<MissingTest> => ({
        id: `e-${h.hypothesis_id}`,
        header: `Expected under ${h.hypothesis_id}`,
        cell: (t) => {
          const i = d.tests.indexOf(t);
          const on = t.hypothesis_ids.includes(h.hypothesis_id);
          const outcome = t.expected_outcomes.find((y) => y.hypothesis_id === h.hypothesis_id)?.outcome ?? "";
          if (!editing) {
            if (!on) return <span className={u.muted}>Not relevant</span>;
            return outcome ? <span className={f.prose}>{outcome}</span> : <span className={u.muted}>Not stated</span>;
          }
          const setOutcome = (bears: boolean, text: string) => {
            const ids = t.hypothesis_ids.filter((y) => y !== h.hypothesis_id);
            const outs = t.expected_outcomes.filter((y) => y.hypothesis_id !== h.hypothesis_id);
            test(i, {
              hypothesis_ids: bears ? [...ids, h.hypothesis_id] : ids,
              expected_outcomes: bears && text.trim() ? [...outs, { hypothesis_id: h.hypothesis_id, outcome: text }] : outs,
            });
          };
          return (
            <div style={{ display: "grid", gap: 4 }}>
              <label className={f.inline}>
                <input type="checkbox" checked={on} onChange={(ev) => setOutcome(ev.target.checked, outcome)} />
                Bears on {h.hypothesis_id}
              </label>
              {on && (
                <textarea
                  className={`${u.input} ${f.cellInput}`}
                  rows={2}
                  maxLength={2000}
                  aria-label={`${t.test_id} expected outcome under ${h.hypothesis_id}`}
                  value={outcome}
                  onChange={(ev) => setOutcome(true, ev.target.value)}
                />
              )}
            </div>
          );
        },
      }),
    ),
    {
      id: "src",
      header: "Sources",
      width: "15%",
      cell: (t) => (
        <Sources refs={t.sources} status={status} editing={editing} label={t.test_id} onRemove={(k) => test(d.tests.indexOf(t), { sources: t.sources.filter((_, j) => j !== k) })} />
      ),
    },
    ...rmCol<MissingTest>((t) => t.test_id),
  ];

  const uncCols: Column<Unc>[] = [
    idCol((x) => x.uncertainty_id),
    {
      id: "s",
      header: "Uncertainty",
      cell: (x) => (
        <Statement
          value={x.statement}
          label={`${x.uncertainty_id} statement`}
          editing={editing}
          onChange={(s) => set({ ...d, uncertainties: d.uncertainties.map((y) => (y.uncertainty_id === x.uncertainty_id ? { ...y, statement: s } : y)) })}
        />
      ),
    },
    {
      id: "applies",
      header: "Applies to",
      width: "200px",
      cell: (x) =>
        editing ? (
          <input
            className={`${u.input} ${f.cellInput}`}
            aria-label={`${x.uncertainty_id} applies to (entry ids, comma separated)`}
            defaultValue={x.applies_to.join(", ")}
            onBlur={(ev) =>
              set({
                ...d,
                uncertainties: d.uncertainties.map((y) => (y.uncertainty_id === x.uncertainty_id ? { ...y, applies_to: ev.target.value.split(/[\s,]+/).filter(Boolean) } : y)),
              })
            }
          />
        ) : (
          <AppliesTo ids={x.applies_to} />
        ),
    },
    ...rmCol<Unc>((x) => x.uncertainty_id),
  ];

  let actions: React.ReactNode;
  if (editing)
    actions = (
      <>
        <Button small variant="primary" icon="check" disabled={busy} onClick={() => void save()}>
          {busy ? "Saving…" : "Save"}
        </Button>
        <Button
          small
          variant="ghost"
          onClick={() => {
            setDraft(null);
            setError("");
          }}
        >
          Cancel
        </Button>
      </>
    );
  else if (confirmDelete)
    actions = (
      <>
        <Button small variant="danger" disabled={busy} onClick={() => void remove()}>
          Delete these hypotheses
        </Button>
        <Button small variant="ghost" onClick={() => setConfirmDelete(false)}>
          Keep
        </Button>
      </>
    );
  else
    actions = (
      <>
        <Button small icon="edit" onClick={() => setDraft(entriesOf(kept))}>
          Edit
        </Button>
        <Button small variant="ghost" onClick={() => setConfirmDelete(true)}>
          Delete
        </Button>
      </>
    );

  return (
    <section aria-labelledby={`hq-${mid}`} data-matrix={mid}>
      <div className={f.blockHead}>
        {editing ? (
          <>
            <h3 id={`hq-${mid}`} className={u.srOnly}>
              {kept.question}
            </h3>
            <input className={`${u.input} ${f.blockTitle}`} aria-label="Question" maxLength={300} value={d.question} onChange={(x) => set({ ...d, question: x.target.value })} />
          </>
        ) : (
          <h3 id={`hq-${mid}`} className={f.blockTitle}>
            {kept.question}
          </h3>
        )}
        <span className={f.blockMeta}>
          Examiner assertions · save {record.revision} · <Timestamp value={record.saved_at} />
        </span>
        <span className={f.actions}>{actions}</span>
      </div>
      <div className={f.blockBody}>
        {error && (
          <AvailabilityState kind="error" title="Not saved" inline>
            {error}
          </AvailabilityState>
        )}
        <div>
          <DataTable caption="Hypotheses" columns={hypCols} rows={hyps} rowKey={(x) => x.hypothesis_id} {...active} empty={<p className={f.pad}>No hypotheses yet.</p>} />
          {editing && (
            <div className={f.addRow}>
              <Button small icon="plus" onClick={() => set({ ...d, hypotheses: [...hyps, { hypothesis_id: nextId("H", allIds(d)), statement: "" }] })}>
                Add hypothesis
              </Button>
            </div>
          )}
        </div>
        <div>
          <DataTable
            caption="Observations and what each hypothesis expects"
            columns={obsCols}
            rows={d.observations}
            rowKey={(o) => o.observation_id}
            rowAttrs={(o) => ({ "data-observation": o.observation_id, "data-role": o.role })}
            {...active}
            empty={<p className={f.pad}>No observations yet.</p>}
          />
          {editing && (
            <div className={f.addRow}>
              <Button
                small
                icon="plus"
                onClick={() =>
                  set({
                    ...d,
                    observations: [...d.observations, { observation_id: nextId("O", allIds(d)), statement: "", status: "observed", role: "unassigned", expectations: [], sources: [] }],
                  })
                }
              >
                Add observation
              </Button>
            </div>
          )}
        </div>
        <div>
          <DataTable
            caption="Tests and checks"
            columns={testCols}
            rows={d.tests}
            rowKey={(t) => t.test_id}
            rowAttrs={(t) => ({ "data-test": t.test_id, "data-status": t.status })}
            {...active}
            empty={<p className={f.pad}>No tests recorded.</p>}
          />
          {editing && (
            <div className={f.addRow}>
              <Button
                small
                icon="plus"
                onClick={() => set({ ...d, tests: [...d.tests, { test_id: nextId("T", allIds(d)), statement: "", status: "pending", hypothesis_ids: [], expected_outcomes: [], sources: [] }] })}
              >
                Add test
              </Button>
            </div>
          )}
        </div>
        <div>
          <DataTable caption="Uncertainties" columns={uncCols} rows={d.uncertainties} rowKey={(x) => x.uncertainty_id} {...active} empty={<p className={f.pad}>No uncertainties recorded.</p>} />
          {editing && (
            <div className={f.addRow}>
              <Button small icon="plus" onClick={() => set({ ...d, uncertainties: [...d.uncertainties, { uncertainty_id: nextId("U", allIds(d)), statement: "", applies_to: [] }] })}>
                Add uncertainty
              </Button>
            </div>
          )}
        </div>
      </div>
    </section>
  );
}

/** The open entry in the inspector: its statement, its place in the matrix and its sources. */
function EntryInspector({ record, id, onClose }: { record: HypothesisMatrixOut; id: string; onClose: () => void }) {
  const w = useWorkspace();
  const { base } = useCaseShell();
  const m = record.matrix;
  const status = statusOf(record);
  const open = (r: ArtifactRef) => w.go({ tab: "evidence", scope: { fileIds: [r.file_id] }, merge: refParams(r) }, true);
  const sources = (refs: ArtifactRef[]) => (
    <InspectorSection title="Sources">
      {refs.length ? (
        <ul className={f.refList} aria-label={`${id} sources in the inspector`}>
          {refs.map((r) => {
            const st = status.get(refKey(r)) ?? "ok";
            return (
              <li key={refKey(r)}>
                <EvidenceRef value={refId(r)} label={refLabel(r)} onOpen={st === "ok" ? () => open(r) : undefined} compact />
                <span className={st === "ok" ? u.muted : f.warnText}>{REF_STATUS[st] ?? st}</span>
              </li>
            );
          })}
        </ul>
      ) : (
        <p className={u.muted}>None yet. Link a record from Evidence (select it, then Link to hypothesis).</p>
      )}
      <div className={f.actions} style={{ marginTop: 8 }}>
        <ButtonLink small variant="ghost" icon="evidence" href={`${base}${caseHash({ ...w.loc, tab: "evidence", params: {} })}`}>
          Link from Evidence
        </ButtonLink>
      </div>
    </InspectorSection>
  );
  const hyp = m.hypotheses.find((x) => x.hypothesis_id === id);
  const o = m.observations.find((x) => x.observation_id === id);
  const t = m.tests.find((x) => x.test_id === id);
  const un = m.uncertainties.find((x) => x.uncertainty_id === id);
  let body: React.ReactNode = null;
  if (hyp)
    body = (
      <>
        <InspectorSection title="Statement">
          <p className={f.prose}>{hyp.statement}</p>
        </InspectorSection>
        <InspectorSection title="What it expects">
          <Facts
            items={m.observations.map((x) => {
              const e = x.expectations.find((y) => y.hypothesis_id === id)?.expectation;
              return [x.observation_id, e ? EXPECT[e] : "Not assessed"];
            })}
          />
        </InspectorSection>
      </>
    );
  else if (o)
    body = (
      <>
        <InspectorSection title="Statement">
          <p className={f.prose}>{o.statement}</p>
        </InspectorSection>
        <InspectorSection title="In the matrix">
          <Facts
            items={[
              ["Status", OBS_STATUS[o.status]],
              ["Role", ROLE[o.role]],
              ...m.hypotheses.map((h): [string, string] => {
                const e = o.expectations.find((y) => y.hypothesis_id === h.hypothesis_id)?.expectation;
                return [`Under ${h.hypothesis_id}`, e ? EXPECT[e] : "Not assessed"];
              }),
            ]}
          />
        </InspectorSection>
        {sources(o.sources)}
      </>
    );
  else if (t)
    body = (
      <>
        <InspectorSection title="Statement">
          <p className={f.prose}>{t.statement}</p>
        </InspectorSection>
        <InspectorSection title="Expected outcomes">
          <Facts
            items={[
              ["Status", TEST_STATUS[t.status]],
              ...m.hypotheses.map((h): [string, React.ReactNode] => {
                if (!t.hypothesis_ids.includes(h.hypothesis_id)) return [`Under ${h.hypothesis_id}`, "Not relevant"];
                const out = t.expected_outcomes.find((y) => y.hypothesis_id === h.hypothesis_id)?.outcome;
                return [`Under ${h.hypothesis_id}`, out ? <span className={f.prose}>{out}</span> : "Not stated"];
              }),
            ]}
          />
        </InspectorSection>
        {sources(t.sources)}
      </>
    );
  else if (un)
    body = (
      <>
        <InspectorSection title="Statement">
          <p className={f.prose}>{un.statement}</p>
        </InspectorSection>
        <InspectorSection title="Applies to">
          <p className={f.prose}>{un.applies_to.length ? un.applies_to.join(", ") : "The whole question"}</p>
        </InspectorSection>
      </>
    );
  if (!body) return null;
  return (
    <Inspector title={`${KIND[id[0] ?? ""] ?? "Entry"} ${id}`} subtitle="Examiner assertion · Hypotheses" onClose={onClose}>
      {body}
    </Inspector>
  );
}

export default function HypothesesView() {
  const w = useWorkspace();
  const { review } = useCaseShell();
  const caseId = w.caseData.case_id;
  const [list, setList] = useState<HypothesisMatrixOut[] | null>(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [question, setQuestion] = useState<string | null>(null);
  const [editRequest, setEditRequest] = useState(0);

  const load = useCallback(
    () =>
      hypothesesApi
        .list(caseId)
        .then((x) => setList(expectKeys(x, "matrices").matrices))
        .catch((err: unknown) => setError(errorText(err, "The hypotheses could not be read."))),
    [caseId],
  );
  useEffect(() => {
    if (review.active) return;
    void load();
  }, [load, w.epoch, review.active]);
  // ER06: Acquisition planning reads the current questions after each change here.
  useEffect(() => {
    if (list) window.dispatchEvent(new Event(HYPOTHESES_CHANGED));
  }, [list]);

  const open = (list ?? []).find((r) => r.matrix.matrix_id === w.loc.params.hq) ?? list?.[0] ?? null;
  const entry = w.loc.params.he ?? null;

  const shortcuts = useMemo(
    () => [
      { keys: "n", label: "New question", group: "Hypotheses", run: () => setQuestion((q) => q ?? "") },
      { keys: "e", label: "Edit the open question", group: "Hypotheses", run: () => setEditRequest((n) => n + 1) },
    ],
    [],
  );
  useShortcuts(shortcuts);

  if (review.active)
    return (
      <AvailabilityState kind="unavailable" title="Hypotheses are withheld during the review session">
        A hypothesis matrix can name material the session has not released. End or complete the session to read and edit them.
      </AvailabilityState>
    );

  const create = async () => {
    if (!question?.trim()) return;
    setError("");
    try {
      const made = await hypothesesApi.create(caseId, { question: question.trim() });
      setList([...(list ?? []), made]);
      setQuestion(null);
      w.go({ merge: { hq: made.matrix.matrix_id, he: "" } });
    } catch (err) {
      setError(errorText(err, "The question could not be added."));
    }
  };
  const changed = (id: string, next: HypothesisMatrixOut | null) => {
    setList((cur) => (cur ?? []).flatMap((x) => (x.matrix.matrix_id !== id ? [x] : [next]).filter((y): y is HypothesisMatrixOut => y !== null)));
    if (!next) w.go({ merge: { hq: "", he: "" } });
  };

  const cols: Column<HypothesisMatrixOut>[] = [
    { id: "q", header: "Question", cell: (r) => r.matrix.question, sortValue: (r) => r.matrix.question },
    { id: "h", header: "Hypotheses", cell: (r) => r.matrix.hypotheses.length, align: "end", width: "100px" },
    { id: "o", header: "Observations", cell: (r) => r.matrix.observations.length, align: "end", width: "112px" },
    { id: "t", header: "Tests pending", cell: (r) => r.matrix.tests.filter((t) => t.status === "pending").length, align: "end", width: "112px" },
    { id: "saved", header: "Saved", cell: (r) => <Timestamp value={r.saved_at} />, sortValue: (r) => r.saved_at, nowrap: true, width: "170px" },
  ];

  return (
    <div className={`${f.container} ${f.stack}`}>
      {error && (
        <AvailabilityState kind="error" title="Hypotheses could not be updated">
          {error}
        </AvailabilityState>
      )}
      <Panel
        title="Hypotheses"
        titleId="hyp-h"
        meta={list ? `${list.length} question${list.length === 1 ? "" : "s"}` : undefined}
        help={
          <HelpTip title="Hypotheses">
            Your competing explanations for each question, what each one expects of each observation, and the checks still to do. These are your
            assertions: nothing here is computed or scored. Sources are added from Evidence with Link to hypothesis; an entry opens in the inspector
            with its sources.
          </HelpTip>
        }
        actions={
          <>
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
              <Button small variant="primary" icon="plus" onClick={() => setQuestion("")}>
                New question
              </Button>
            )}
          </>
        }
        flush
      >
        <p className={u.srOnly} role="status" aria-live="polite">
          {note}
        </p>
        {question !== null && (
          <form
            className={`${f.pad} ${f.question}`}
            style={{ color: "inherit" }}
            onSubmit={(x) => {
              x.preventDefault();
              void create();
            }}
          >
            <label className={u.field}>
              Question
              <input className={u.input} value={question} maxLength={300} onChange={(x) => setQuestion(x.target.value)} autoFocus />
            </label>
            <Button type="submit" variant="primary" disabled={!question.trim()}>
              Add
            </Button>
            <Button variant="ghost" onClick={() => setQuestion(null)}>
              Cancel
            </Button>
          </form>
        )}
        {!list && <p className={f.pad}>Reading the hypotheses…</p>}
        {list && !list.length && question === null && (
          <div className={f.pad}>
            <AvailabilityState kind="empty" title="No hypotheses recorded for this case." inline>
              Start with the question the examination has to answer, then its competing hypotheses.
            </AvailabilityState>
          </div>
        )}
        {list && list.length > 0 && (
          <DataTable
            caption="Questions"
            hideCaption
            columns={cols}
            rows={list}
            rowKey={(r) => r.matrix.matrix_id}
            rowAttrs={(r) => ({ "data-question": r.matrix.matrix_id })}
            activeKey={open?.matrix.matrix_id ?? null}
            onActiveChange={(k) => k && k !== w.loc.params.hq && w.go({ merge: { hq: k, he: k === open?.matrix.matrix_id ? (w.loc.params.he ?? "") : "" } })}
          />
        )}
        {open && (
          <Matrix
            key={open.matrix.matrix_id}
            caseId={caseId}
            record={open}
            entry={entry}
            onEntry={(k) => w.go({ merge: { he: k ?? "" } })}
            onChanged={(next) => changed(open.matrix.matrix_id, next)}
            editRequest={editRequest}
          />
        )}
      </Panel>
      {open && entry && <EntryInspector record={open} id={entry} onClose={() => w.go({ merge: { he: "" } })} />}
    </div>
  );
}
