"use client";

// ER07: review session (sequential disclosure). Entered from the case header: the examiner
// declares the release stages, then the persistent bar shows the current stage and the one way
// to see more, "Record decision and release next". The blinding is enforced by the API (every
// case route answers from released material only while a session is active); this component
// only plans, shows and records.
import { useCallback, useEffect, useState } from "react";
import { errorText } from "@/lib/api/client";
import type { CaseManifest } from "@/lib/api/artifacts";
import {
  CONTEXT_ITEMS,
  CONTEXT_TEXT,
  reviewApi,
  type ContextItem,
  type ReleaseStage,
  type ReviewSession,
} from "@/lib/api/reviewSession";
import c from "./cases.module.css";
import r from "./reviewSession.module.css";

const KIND: Record<string, string> = {
  message: "Messages",
  record: "Records",
  image: "Image",
  document: "Document",
  video: "Video",
  audio: "Audio",
  unsupported: "Unsupported file",
};

const STATUS: Record<ReviewSession["status"], string> = { active: "active", completed: "completed", ended_early: "ended early" };
const when = (iso: string) =>
  new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
const ids = (xs: string[]) => (xs.length ? xs.join(", ") : "none");
const ctx = (xs: ContextItem[]) => (xs.length ? xs.map((x) => CONTEXT_TEXT[x]).join(", ") : "none");

/** The case's review sessions, read again whenever `epoch` changes. */
export function useReviewSessions(caseId: string, epoch: number) {
  const [sessions, setSessions] = useState<ReviewSession[]>([]);
  const [active, setActive] = useState<ReviewSession | null>(null);
  const [loaded, setLoaded] = useState(false);
  const reload = useCallback(async () => {
    const x = await reviewApi.list(caseId);
    setActive(x.active);
    setSessions(x.sessions);
    setLoaded(true);
  }, [caseId]);
  useEffect(() => {
    reload().catch(() => setLoaded(true));
  }, [reload, epoch]);
  return { active, sessions, loaded, reload };
}

type Plan = { labels: string[]; exhibit: Record<string, number>; context: Partial<Record<ContextItem, number>> };
const WITHHELD = -1;

type Stage = ReleaseStage & { file_ids: string[]; context: ContextItem[] };

function toStages(plan: Plan, order: string[]): Stage[] {
  return plan.labels.map((label, i) => ({
    label: label.trim() || `Stage ${i + 1}`,
    file_ids: order.filter((f) => plan.exhibit[f] === i),
    context: CONTEXT_ITEMS.filter((x) => plan.context[x] === i),
  }));
}

/** Plan and start a session: one row per exhibit and per context item, each assigned to the
 *  stage that releases it (or never released in this session). */
export function ReviewSessionPlan({
  caseId,
  manifest,
  sessions,
  onStarted,
  onCancel,
}: {
  caseId: string;
  manifest: CaseManifest | null;
  sessions: ReviewSession[];
  onStarted: () => Promise<void>;
  onCancel: () => void;
}) {
  const exhibits = manifest?.exhibits ?? [];
  // Each exhibit by its file name (exhibit-files-v1), so eight videos are not all "Video".
  const names = new Map((manifest?.exhibit_files?.files ?? []).map((x) => [x.file_id, x.filename]));
  const order = exhibits.map((x) => x.source.file_id);
  const [plan, setPlan] = useState<Plan>({ labels: ["", ""], exhibit: {}, context: {} });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const stageOf = (f: string) => plan.exhibit[f] ?? WITHHELD;
  const stages = toStages(plan, order);
  const firstEmpty = !stages[0]?.file_ids.length;
  const emptyStage = stages.findIndex((s) => !s.file_ids.length && !s.context.length);

  const setLabels = (labels: string[]) => {
    const n = labels.length;
    const clip = <T extends Record<string, number | undefined>>(m: T): T =>
      Object.fromEntries(Object.entries(m).filter(([, v]) => v !== undefined && v < n)) as T;
    setPlan({ labels, exhibit: clip(plan.exhibit), context: clip(plan.context) });
  };
  const choice = (value: number, onChange: (v: number) => void, label: string) => (
    <select aria-label={label} value={value} onChange={(e) => onChange(Number(e.target.value))}>
      {plan.labels.map((_, i) => (
        <option key={i} value={i}>
          Stage {i + 1}
        </option>
      ))}
      <option value={WITHHELD}>Not released</option>
    </select>
  );

  const start = async () => {
    setBusy(true);
    setError("");
    try {
      await reviewApi.start(caseId, stages);
      await onStarted();
    } catch (err) {
      setError(errorText(err, "The review session could not be started."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className={r.plan} aria-labelledby="rs-plan-h">
      <div className={r.planHead}>
        <h2 id="rs-plan-h">Plan a review session</h2>
        <p className={r.note}>
          Choose what each stage releases. During the session only released material can be read, here and through the API,
          and each release needs a recorded decision first.
        </p>
      </div>
      <table className={r.table} aria-label="Release stages">
        <thead>
          <tr>
            <th scope="col">Stage</th>
            <th scope="col">Name</th>
            <th scope="col" aria-label="Remove" />
          </tr>
        </thead>
        <tbody>
          {plan.labels.map((label, i) => (
            <tr key={i}>
              <td>Stage {i + 1}</td>
              <td>
                <input
                  aria-label={`Stage ${i + 1} name`}
                  value={label}
                  maxLength={120}
                  placeholder={`Stage ${i + 1}`}
                  onChange={(e) => setLabels(plan.labels.map((x, j) => (j === i ? e.target.value : x)))}
                />
              </td>
              <td>
                {plan.labels.length > 2 && (
                  <button type="button" className={r.link} onClick={() => setLabels(plan.labels.filter((_, j) => j !== i))}>
                    Remove
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {plan.labels.length < 12 && (
        <button type="button" className={`${c.ghost} ${r.add}`} onClick={() => setLabels([...plan.labels, ""])}>
          Add a stage
        </button>
      )}
      <div className={r.cols}>
        <table className={r.table} aria-label="Exhibits by stage">
          <thead>
            <tr>
              <th scope="col">Exhibit</th>
              <th scope="col">Type</th>
              <th scope="col">Released at</th>
            </tr>
          </thead>
          <tbody>
            {exhibits.map((x) => {
              const f = x.source.file_id;
              return (
                <tr key={f}>
                  <th scope="row">
                    <span className={r.exhibit}>
                      {f}
                      {names.get(f) && (
                        <span className={r.file} title={names.get(f)}>
                          {names.get(f)}
                        </span>
                      )}
                    </span>
                  </th>
                  <td>{KIND[x.artifact_kind] ?? x.artifact_kind}</td>
                  <td>{choice(stageOf(f), (v) => setPlan({ ...plan, exhibit: { ...plan.exhibit, [f]: v } }), `${f} released at`)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <table className={r.table} aria-label="Case context by stage">
          <thead>
            <tr>
              <th scope="col">Context</th>
              <th scope="col">Released at</th>
            </tr>
          </thead>
          <tbody>
            {CONTEXT_ITEMS.map((x) => (
              <tr key={x}>
                <th scope="row">{CONTEXT_TEXT[x]}</th>
                <td>
                  {choice(
                    plan.context[x] ?? WITHHELD,
                    (v) => setPlan({ ...plan, context: { ...plan.context, [x]: v } }),
                    `${CONTEXT_TEXT[x]} released at`,
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {(firstEmpty || emptyStage >= 0) && (
        <p className={r.note} role="status">
          {firstEmpty ? "Stage 1 must release at least one exhibit." : `Stage ${emptyStage + 1} releases nothing yet.`}
        </p>
      )}
      {error && <p className={c.err}>{error}</p>}
      <div className={r.actions}>
        <button type="button" className={c.primary} disabled={busy || firstEmpty || emptyStage >= 0} onClick={() => void start()}>
          Start review session
        </button>
        <button type="button" className={c.ghost} onClick={onCancel}>
          Cancel
        </button>
      </div>
      {sessions.length > 0 && <Decisions title="Earlier sessions" sessions={sessions} />}
    </section>
  );
}

function Decisions({ title, sessions }: { title: string; sessions: ReviewSession[] }) {
  return (
    <details className={r.record}>
      <summary>
        {title} ({sessions.length})
      </summary>
      {sessions.map((s) => (
        <table key={s.session_id} className={r.table} aria-label={`Decisions of the session started ${when(s.created_at)}`}>
          <caption>
            Started {when(s.created_at)} ·{" "}
            {STATUS[s.status]}
          </caption>
          <thead>
            <tr>
              <th scope="col">Stage</th>
              <th scope="col">Recorded</th>
              <th scope="col">Decision</th>
              <th scope="col">Readable at the time</th>
            </tr>
          </thead>
          <tbody>
            {s.decisions.map((d) => (
              <tr key={d.stage_index}>
                <td>{s.stages[d.stage_index]?.label ?? `Stage ${d.stage_index + 1}`}</td>
                <td>{when(d.recorded_at)}</td>
                <td className={r.statement}>{d.statement}</td>
                <td>
                  Exhibits {ids(d.access.snapshot.sources.map((x) => x.file_id))}; context {ctx(d.access.context)}
                  <span className={r.hash}> · access record {d.access_sha256.slice(0, 12)}</span>
                </td>
              </tr>
            ))}
            {!s.decisions.length && (
              <tr>
                <td colSpan={4}>No decision recorded.</td>
              </tr>
            )}
          </tbody>
        </table>
      ))}
    </details>
  );
}

/** The persistent bar while a session is active: the stage, what is readable, and the one way
 *  to see more. */
export function ReviewSessionBar({ caseId, session, onChange }: { caseId: string; session: ReviewSession; onChange: () => Promise<void> }) {
  const [statement, setStatement] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [ending, setEnding] = useState(false);
  const i = session.current_stage;
  const stage = session.stages[i];
  const last = i + 1 === session.n_stages;

  const act = async (f: () => Promise<unknown>, fail: string) => {
    setBusy(true);
    setError("");
    try {
      await f();
      setStatement("");
      setEnding(false);
      await onChange();
    } catch (err) {
      setError(errorText(err, fail));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className={r.bar} aria-label="Review session">
      <div className={r.barHead}>
        <p className={r.stage}>
          <b>Review session</b> · Stage {i + 1} of {session.n_stages}: {stage?.label}
        </p>
        <dl className={r.facts}>
          <div>
            <dt>Released exhibits</dt>
            <dd>{ids(session.released_file_ids)}</dd>
          </div>
          <div>
            <dt>Released context</dt>
            <dd>{ctx(session.released_context)}</dd>
          </div>
          <div>
            <dt>Withheld</dt>
            <dd>
              {session.n_withheld_exhibits} exhibit{session.n_withheld_exhibits === 1 ? "" : "s"}, {session.withheld_context.length} context item
              {session.withheld_context.length === 1 ? "" : "s"}
            </dd>
          </div>
        </dl>
      </div>
      <form
        className={r.decide}
        onSubmit={(e) => {
          e.preventDefault();
          void act(() => reviewApi.decide(caseId, session.session_id, i, statement), "The decision could not be recorded.");
        }}
      >
        <label htmlFor="rs-statement">Decision on stage {i + 1}, recorded before anything more is released</label>
        <textarea id="rs-statement" rows={2} maxLength={4000} value={statement} onChange={(e) => setStatement(e.target.value)} />
        <div className={r.actions}>
          <button type="submit" className={c.primary} disabled={busy || !statement.trim()}>
            {last ? "Record final decision and end session" : "Record decision and release next"}
          </button>
          {ending ? (
            <>
              <span className={r.note}>End now? This is recorded, and the case opens fully.</span>
              <button
                type="button"
                className={c.ghost}
                disabled={busy}
                onClick={() => void act(() => reviewApi.end(caseId, session.session_id), "The session could not be ended.")}
              >
                End session
              </button>
              <button type="button" className={r.link} onClick={() => setEnding(false)}>
                Keep reviewing
              </button>
            </>
          ) : (
            <button type="button" className={r.link} onClick={() => setEnding(true)}>
              End session early
            </button>
          )}
        </div>
        {error && <p className={c.err}>{error}</p>}
      </form>
      {session.decisions.length > 0 && <Decisions title="Decisions recorded" sessions={[session]} />}
    </section>
  );
}
