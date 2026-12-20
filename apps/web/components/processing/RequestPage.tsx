"use client";

// Processing > Requests > one request: its facts and next steps (each recorded under a role
// label), its processing runs (RP02 intake batches: progress, failed items with their failure
// history, retry and cancel, each committed item linked to its exhibit), the case's retention
// policy and what it does to export and sharing now, and the request's audit trail.
import { useCallback, useEffect, useState } from "react";
import { errorText } from "@/lib/api/client";
import { PRIORITY_LABEL, ROLE_LABEL, STATE_LABEL, actionsFor, dueText, labApi, type LabAction, type LabRequestOut, type RequestPriority } from "@/lib/api/lab";
import { readPrefs } from "@/lib/prefs";
import { AvailabilityState, Button, ButtonLink, DataTable, Facts, HelpTip, Panel, Timestamp, ViewHeader, type Column } from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import { Crumbs } from "@/components/global/frames";
import g from "@/components/global/global.module.css";
import { CaseLink, ExhibitLink, RequestStateText } from "./parts";
import { RetentionPanel } from "./RetentionPanel";
import { RunsPanel } from "./RunsPanel";

export type Act = (p: Promise<LabRequestOut>, done: string) => Promise<void>;

export const words = (s: string) => s.replaceAll("_", " ");

export function RequestPage({ caseId, requestId }: { caseId: string; requestId: string }) {
  const [out, setOut] = useState<LabRequestOut | null>(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [zone, setZone] = useState("UTC");
  useEffect(() => setZone(readPrefs().zone), []);

  const load = useCallback(() => {
    if (!caseId || !/^R[1-9][0-9]{0,3}$/.test(requestId)) return setError("No such request.");
    labApi
      .get(caseId, requestId)
      .then((o) => {
        setOut(o);
        setError("");
      })
      .catch((e) => setError(errorText(e, "The request could not be read. Is the Ryuzaki service running?")));
  }, [caseId, requestId]);
  useEffect(load, [load]);

  // While a run is being processed, read it again until it settles.
  const running = out?.runs.some((r) => r.status === "running") ?? false;
  useEffect(() => {
    if (!running) return;
    const t = setTimeout(load, 1000);
    return () => clearTimeout(t);
  }, [running, out, load]);

  const act: Act = async (p, done) => {
    setNote("");
    try {
      setOut(await p);
      setError("");
      setNote(done);
    } catch (e) {
      setError(errorText(e, "That change could not be made."));
    }
  };

  return (
    <main id="main" className={g.page}>
      <Crumbs trail={[{ label: "Processing", href: "/lab" }, { label: "Requests", href: "/lab" }, { label: requestId }]} />
      <ViewHeader
        title={`Request ${requestId}`}
        description={out ? <>Case <CaseLink caseId={caseId} name={out.case_name} /></> : undefined}
        status={out ? <RequestStateText state={out.request.state} /> : undefined}
        actions={out ? <ButtonLink href={`/case/${caseId}`} small icon="cases">Open case</ButtonLink> : undefined}
      />
      {error && (
        <p className={g.alert} role="alert">
          {error}
        </p>
      )}
      {note && (
        <p className={g.status} role="status">
          {note}
        </p>
      )}
      {!out && !error && <p className={g.note}>Reading the request…</p>}
      {out && (
        <>
          <div className={g.cols}>
            <RequestPanel caseId={caseId} out={out} onAct={act} zone={zone} />
            <RetentionPanel caseId={caseId} retention={out.retention} onSaved={load} zone={zone} />
          </div>
          <RunsPanel caseId={caseId} out={out} onAct={act} onError={setError} onReload={load} zone={zone} />
          <TrailPanel out={out} zone={zone} />
        </>
      )}
      {error === "No such request." && <AvailabilityState kind="unavailable" title="No such request" action={{ label: "Back to requests", href: "/lab" }} />}
    </main>
  );
}

function RequestPanel({ caseId, out, onAct, zone }: { caseId: string; out: LabRequestOut; onAct: Act; zone: string }) {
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
  const missing = new Set(out.missing_exhibits ?? []);

  return (
    <Panel
      title="Request"
      titleId="req-h"
      meta={`Revision ${req.revision}`}
      help={
        <HelpTip title="Next steps">
          Each step is offered only in the state that allows it and is recorded in the trail under the role shown. The service checks the step again.
        </HelpTip>
      }
      flush
    >
      <div style={{ padding: "12px 16px" }}>
        <Facts
          items={[
            ["State", <span key="s" data-testid="request-state">{STATE_LABEL[req.state]}</span>],
            ["Requester", req.requester],
            ["Question", req.question],
            ["Priority", PRIORITY_LABEL[req.priority]],
            [
              "Due",
              req.due_date ? (
                <span key="d" className={g.state} data-tone={out.overdue ? "danger" : undefined}>
                  {req.due_date} <span className={out.overdue ? undefined : g.muted}>{dueText(out.days_until_due, out.overdue)}</span>
                </span>
              ) : (
                <span key="d" className={g.muted}>None</span>
              ),
            ],
            ["Assignee", req.assignee ?? <span key="a" className={g.muted}>Unassigned</span>],
            [
              "Exhibits",
              req.exhibit_ids.length === 0 ? (
                <span key="x" className={g.muted}>None linked</span>
              ) : (
                <span key="x" style={{ display: "inline-flex", flexWrap: "wrap", gap: "2px 10px" }}>
                  {req.exhibit_ids.map((f) => (missing.has(f) ? <span key={f} className={g.muted}>{f} (no longer in the case)</span> : <ExhibitLink key={f} caseId={caseId} fileId={f} />))}
                </span>
              ),
            ],
            ["Submitted", <Timestamp key="t" value={req.submitted_at} zone={zone} />],
          ]}
        />
      </div>
      {actions.length > 0 && (
        <div className={g.actionRow} aria-label="Next steps" role="group">
          {needs && (
            <label className={g.inline}>
              Assignee
              <input className={u.input} value={assignee} maxLength={120} onChange={(e) => setAssignee(e.target.value)} />
            </label>
          )}
          {actions.map((a, i) => (
            <Button key={a.key} small variant={i === 0 ? "primary" : "secondary"} disabled={a.needsAssignee && !assignee.trim()} onClick={() => void run(a)}>
              {a.label} <span style={{ opacity: 0.75, fontWeight: 400 }}>as {ROLE_LABEL[a.role]}</span>
            </Button>
          ))}
        </div>
      )}
      {req.state !== "closed" && (
        <form
          className={g.actionRow}
          aria-label="Priority and due date"
          onSubmit={(e) => {
            e.preventDefault();
            void onAct(
              labApi.update(caseId, req.request_id, { base_revision: req.revision, actor_role: "lab_manager", priority, due_date: due || null }),
              "Priority and due date saved: recorded as lab manager.",
            );
          }}
        >
          <label className={g.inline}>
            Priority
            <select className={u.input} value={priority} onChange={(e) => setPriority(e.target.value as RequestPriority)}>
              {(Object.keys(PRIORITY_LABEL) as RequestPriority[]).map((p) => (
                <option key={p} value={p}>
                  {PRIORITY_LABEL[p]}
                </option>
              ))}
            </select>
          </label>
          <label className={g.inline}>
            Due date
            <input className={u.input} type="date" value={due} onChange={(e) => setDue(e.target.value)} />
          </label>
          <Button type="submit" small disabled={!edited}>
            Save
          </Button>
          <span className={g.note}>Recorded as lab manager.</span>
        </form>
      )}
    </Panel>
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

type TrailEntry = LabRequestOut["trail"][number];

/** "accepted to assigned (completed)", "P1, attempt 2", "priority, due date". */
function trailDetail(e: TrailEntry): string {
  const parts: string[] = [];
  if (e.from_state && e.to_state) parts.push(`${words(e.from_state)} to ${words(e.to_state)}`);
  else if (e.to_state) parts.push(words(e.to_state));
  if (e.reason_code) parts.push(`(${words(e.reason_code)})`);
  if (e.lab_run_id) parts.push(e.attempt ? `${e.lab_run_id}, attempt ${e.attempt}` : e.lab_run_id);
  if (e.changed?.length) parts.push(e.changed.map(words).join(", "));
  return parts.join(" ");
}

function TrailPanel({ out, zone }: { out: LabRequestOut; zone: string }) {
  const cols: Column<TrailEntry>[] = [
    { id: "seq", header: "Entry", cell: (e) => e.seq, sortValue: (e) => e.seq, align: "end", width: "68px" },
    { id: "time", header: "Time", cell: (e) => <Timestamp value={e.time} zone={zone} style="seconds" />, sortValue: (e) => e.time, width: "220px" },
    { id: "event", header: "Event", cell: (e) => EVENT[e.event] ?? e.event, width: "150px" },
    { id: "role", header: "Role", cell: (e) => (e.actor_role ? words(e.actor_role) : ""), width: "130px" },
    { id: "detail", header: "Detail", cell: trailDetail },
  ];
  return (
    <Panel title="Request trail" titleId="trail-h" meta={`${out.trail.length}`} flush>
      <DataTable caption="Request trail" hideCaption columns={cols} rows={out.trail} rowKey={(e) => String(e.seq)} defaultSort={{ column: "seq", dir: "asc" }} />
      <p className={g.panelNote}>From the case audit trail: roles, states and ids only.</p>
    </Panel>
  );
}
