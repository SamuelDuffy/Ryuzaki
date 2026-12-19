"use client";

// One examination request: its facts and next steps (each recorded under a role label), its
// processing runs (RP02 intake batches: inputs, status, counts and retry history), the case's
// retention policy and what it does to export and sharing, and the request's audit trail.
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { errorText } from "@/lib/api/client";
import {
  PRIORITY_LABEL,
  ROLE_LABEL,
  STATE_LABEL,
  actionsFor,
  dueText,
  labApi,
  type LabAction,
  type LabRequestOut,
  type RequestPriority,
} from "@/lib/api/lab";
import { SiteNav } from "@/components/site/SiteNav";
import s from "@/components/workspace/workspace.module.css";
import l from "./lab.module.css";
import { RetentionPanel } from "./LabRetention";
import { RunsPanel } from "./LabRuns";
import { exhibitHref, time, words, type Act } from "./labText";

export function LabRequest({
  caseId,
  requestId,
}: {
  caseId: string;
  requestId: string;
}) {
  const [out, setOut] = useState<LabRequestOut | null>(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");

  const load = useCallback(() => {
    if (!caseId || !/^R[1-9][0-9]{0,3}$/.test(requestId))
      return setError("No such request.");
    labApi
      .get(caseId, requestId)
      .then((o) => {
        setOut(o);
        setError("");
      })
      .catch((e) =>
        setError(
          errorText(
            e,
            "The request could not be read. Is the Ryuzaki service running?",
          ),
        ),
      );
  }, [caseId, requestId]);
  useEffect(load, [load]);

  // While a run is being processed, read it again until it settles.
  const running = out?.runs.some((r) => r.status === "running") ?? false;
  useEffect(() => {
    if (!running) return;
    const t = setTimeout(load, 1000);
    return () => clearTimeout(t);
  }, [running, out, load]);

  const act = async (p: Promise<LabRequestOut>, done: string) => {
    setNote("");
    try {
      setOut(await p);
      setError("");
      setNote(done);
    } catch (e) {
      setError(errorText(e, "That change could not be made."));
    }
  };

  const req = out?.request;
  return (
    <div className={s.root}>
      <SiteNav />
      <main id="main" className={l.main}>
        <Link href="/lab" className={l.back}>
          Lab queue
        </Link>
        <div className={l.head}>
          <div>
            <h1>Request {requestId}</h1>
            {out && (
              <p className={l.sub}>
                Case <Link href={`/case/${caseId}`}>{out.case_name}</Link>
              </p>
            )}
          </div>
          {out && (
            <Link href={`/case/${caseId}`} className={l.ghost}>
              Open case workspace
            </Link>
          )}
        </div>
        {error && (
          <p className={l.err} role="alert">
            {error}
          </p>
        )}
        {note && (
          <p className={l.note} role="status">
            {note}
          </p>
        )}
        {out && req && (
          <>
            <RequestPanel caseId={caseId} out={out} onAct={act} />
            <RunsPanel
              caseId={caseId}
              out={out}
              onAct={act}
              onError={setError}
              onReload={load}
            />
            <RetentionPanel
              caseId={caseId}
              retention={out.retention}
              onSaved={load}
            />
            <TrailPanel out={out} />
          </>
        )}
      </main>
    </div>
  );
}

function RequestPanel({
  caseId,
  out,
  onAct,
}: {
  caseId: string;
  out: LabRequestOut;
  onAct: Act;
}) {
  const req = out.request;
  const [assignee, setAssignee] = useState("");
  const [priority, setPriority] = useState<RequestPriority>(req.priority);
  const [due, setDue] = useState(req.due_date ?? "");
  useEffect(() => {
    setPriority(req.priority);
    setDue(req.due_date ?? "");
  }, [req.priority, req.due_date, req.revision]);

  const run = (a: LabAction) =>
    onAct(
      labApi.transition(caseId, req.request_id, {
        base_revision: req.revision,
        to_state: a.to,
        actor_role: a.role,
        reason: a.reason ?? null,
        assignee: a.needsAssignee ? assignee.trim() : null,
      }),
      `${a.label}: recorded as ${ROLE_LABEL[a.role]}.`,
    );
  const actions = actionsFor(req.state);
  const needs = actions.some((a) => a.needsAssignee);
  const edited = priority !== req.priority || due !== (req.due_date ?? "");

  return (
    <section className={l.panel} aria-labelledby="req-h">
      <div className={l.panelHead}>
        <h2 id="req-h">Request</h2>
        <span className={l.note}>Revision {req.revision}</span>
      </div>
      <dl className={l.facts}>
        <dt>State</dt>
        <dd data-testid="request-state">{STATE_LABEL[req.state]}</dd>
        <dt>Requester</dt>
        <dd>{req.requester}</dd>
        <dt>Question</dt>
        <dd>{req.question}</dd>
        <dt>Priority</dt>
        <dd>{PRIORITY_LABEL[req.priority]}</dd>
        <dt>Due</dt>
        <dd>
          {req.due_date ? (
            <>
              {req.due_date}{" "}
              <span className={out.overdue ? l.overdue : l.muted}>
                {dueText(out.days_until_due, out.overdue)}
              </span>
            </>
          ) : (
            <span className={l.muted}>None</span>
          )}
        </dd>
        <dt>Assignee</dt>
        <dd>{req.assignee ?? <span className={l.muted}>Unassigned</span>}</dd>
        <dt>Exhibits</dt>
        <dd>
          {req.exhibit_ids.length === 0 && (
            <span className={l.muted}>None linked</span>
          )}
          {req.exhibit_ids.map((f, i) => (
            <span key={f}>
              {i > 0 && ", "}
              {(out.missing_exhibits ?? []).includes(f) ? (
                <span className={l.muted}>{f} (no longer in the case)</span>
              ) : (
                <Link href={exhibitHref(caseId, f)}>{f}</Link>
              )}
            </span>
          ))}
        </dd>
        <dt>Submitted</dt>
        <dd>{time(req.submitted_at)}</dd>
      </dl>
      {actions.length > 0 && (
        <div className={l.actions} aria-label="Next steps" role="group">
          {needs && (
            <label className={l.inline}>
              Assignee
              <input
                value={assignee}
                maxLength={120}
                onChange={(e) => setAssignee(e.target.value)}
              />
            </label>
          )}
          {actions.map((a) => (
            <button
              key={a.key}
              type="button"
              className={l.ghost}
              disabled={a.needsAssignee && !assignee.trim()}
              onClick={() => void run(a)}
            >
              {a.label} <span className={l.muted}>as {ROLE_LABEL[a.role]}</span>
            </button>
          ))}
        </div>
      )}
      {req.state !== "closed" && (
        <form
          className={l.inline}
          aria-label="Priority and due date"
          onSubmit={(e) => {
            e.preventDefault();
            void onAct(
              labApi.update(caseId, req.request_id, {
                base_revision: req.revision,
                actor_role: "lab_manager",
                priority,
                due_date: due || null,
              }),
              "Priority and due date saved: recorded as lab manager.",
            );
          }}
        >
          <label>
            Priority
            <select
              value={priority}
              onChange={(e) => setPriority(e.target.value as RequestPriority)}
            >
              {(Object.keys(PRIORITY_LABEL) as RequestPriority[]).map((p) => (
                <option key={p} value={p}>
                  {PRIORITY_LABEL[p]}
                </option>
              ))}
            </select>
          </label>
          <label>
            Due date
            <input
              type="date"
              value={due}
              onChange={(e) => setDue(e.target.value)}
            />
          </label>
          <button type="submit" className={l.act} disabled={!edited}>
            Save
          </button>
        </form>
      )}
    </section>
  );
}

const EVENT: Record<string, string> = {
  lab_request_submitted: "Submitted",
  lab_request_updated: "Changed",
  lab_request_transitioned: "State changed",
  lab_run_started: "Run started",
  lab_run_retried: "Run retried",
  lab_run_cancelled: "Run cancelled",
};

/** "accepted to assigned (completed)", "P1, attempt 2", "priority, due date". */
function trailDetail(e: LabRequestOut["trail"][number]): string {
  const parts: string[] = [];
  if (e.from_state && e.to_state)
    parts.push(`${words(e.from_state)} to ${words(e.to_state)}`);
  else if (e.to_state) parts.push(words(e.to_state));
  if (e.reason_code) parts.push(`(${words(e.reason_code)})`);
  if (e.lab_run_id)
    parts.push(
      e.attempt ? `${e.lab_run_id}, attempt ${e.attempt}` : e.lab_run_id,
    );
  if (e.changed?.length) parts.push(e.changed.map(words).join(", "));
  return parts.join(" ");
}

function TrailPanel({ out }: { out: LabRequestOut }) {
  return (
    <section className={l.panel} aria-labelledby="trail-h">
      <div className={l.panelHead}>
        <h2 id="trail-h">Request trail</h2>
        <span className={l.note}>
          From the case audit trail: roles, states and ids only.
        </span>
      </div>
      <div className={l.wrap}>
        <table className={l.table} aria-label="Request trail">
          <thead>
            <tr>
              <th scope="col" className={l.num}>
                Entry
              </th>
              <th scope="col">Time</th>
              <th scope="col">Event</th>
              <th scope="col">Role</th>
              <th scope="col">Detail</th>
            </tr>
          </thead>
          <tbody>
            {out.trail.map((e) => (
              <tr key={e.seq}>
                <td className={l.num}>{e.seq}</td>
                <td>{time(e.time)}</td>
                <td>{EVENT[e.event] ?? e.event}</td>
                <td>{e.actor_role ? words(e.actor_role) : ""}</td>
                <td>{trailDetail(e)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
