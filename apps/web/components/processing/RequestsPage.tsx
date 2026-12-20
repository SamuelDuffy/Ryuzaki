"use client";

// Processing > Requests: examination requests from every case on this computer, in queue order
// (open before returned before closed; overdue first; then priority, due date, submission), with
// the run throughput counts and "New request". One request per row; the selected row opens in
// the inspector, Enter or a double click opens the request. A request whose case is in an ER07
// review session is blinded: no link, its question withheld.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { api, errorText } from "@/lib/api/client";
import { artifactsApi, type ManifestExhibit } from "@/lib/api/artifacts";
import { PRIORITY_LABEL, STATE_LABEL, dueText, labApi, type LabQueue, type LabQueueRow, type RequestPriority, type RequestState } from "@/lib/api/lab";
import type { CaseSummary } from "@/lib/api/types";
import { readPrefs } from "@/lib/prefs";
import { AvailabilityState, Button, ButtonLink, DataTable, Facts, FilterBar, HelpTip, Inspector, InspectorSection, Panel, Timestamp, ViewHeader, useShortcuts, type Column } from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import { Crumbs } from "@/components/global/frames";
import g from "@/components/global/global.module.css";
import { CaseLink, RequestStateText, RunState, plural } from "./parts";

const key = (r: LabQueueRow) => `${r.case_id}/${r.request_id}`;
const STATES = Object.keys(STATE_LABEL) as RequestState[];

export function RequestsPage() {
  const router = useRouter();
  const [queue, setQueue] = useState<LabQueue | null>(null);
  const [closed, setClosed] = useState(false);
  const [error, setError] = useState("");
  const [creating, setCreating] = useState(false);
  const [query, setQuery] = useState("");
  const [state, setState] = useState<RequestState | "">("");
  const [active, setActive] = useState<string | null>(null);
  const [zone, setZone] = useState("UTC");
  const pageRef = useRef<HTMLElement>(null);

  const load = useCallback(() => {
    labApi
      .queue(closed)
      .then((q) => {
        setQueue(q);
        setError("");
      })
      .catch(() => setError("The lab queue needs the Ryuzaki service running on this computer."));
  }, [closed]);
  useEffect(load, [load]);
  useEffect(() => setZone(readPrefs().zone), []);

  const shortcuts = useMemo(
    () => [
      { keys: "n", label: "New request", group: "Requests", run: () => setCreating(true) },
      { keys: "/", label: "Filter requests", group: "Requests", run: () => pageRef.current?.querySelector<HTMLInputElement>('input[type="search"]')?.focus() },
    ],
    [],
  );
  useShortcuts(shortcuts);

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (queue?.rows ?? []).filter(
      (r) =>
        (!state || r.state === state) &&
        (!q || [r.request_id, r.case_name, r.assignee ?? "", r.blinded ? "" : (r.question ?? ""), r.blinded ? "" : (r.requester ?? "")].some((x) => x.toLowerCase().includes(q))),
    );
  }, [queue, query, state]);

  const t = queue?.throughput;
  const open = queue ? Object.entries(queue.n_by_state).filter(([k]) => k !== "closed" && k !== "returned").reduce((a, [, n]) => a + n, 0) : 0;
  const sel = rows.find((r) => key(r) === active) ?? null;
  const href = (r: LabQueueRow) => `/lab/${r.case_id}/${r.request_id}`;

  const cols: Column<LabQueueRow>[] = [
    { id: "pos", header: "#", cell: (r) => r.position, sortValue: (r) => r.position, align: "end", width: "48px" },
    {
      id: "req",
      header: "Request",
      cell: (r) =>
        r.blinded ? (
          <span className={g.mono}>{r.request_id}</span>
        ) : (
          <Link href={href(r)} className={`${u.link} ${g.mono}`} onClick={(e) => e.stopPropagation()}>
            {r.request_id}
          </Link>
        ),
      sortValue: (r) => Number(r.request_id.slice(1)),
      width: "84px",
    },
    { id: "case", header: "Case", cell: (r) => <CaseLink caseId={r.case_id} name={r.case_name} />, sortValue: (r) => r.case_name, width: "15%", nowrap: true },
    {
      id: "q",
      header: "Question",
      cell: (r) => (r.blinded ? <span className={g.muted}>Withheld during a review session</span> : r.question),
      nowrap: true,
    },
    { id: "prio", header: "Priority", cell: (r) => PRIORITY_LABEL[r.priority], sortValue: (r) => ["urgent", "high", "normal", "low"].indexOf(r.priority), width: "76px" },
    {
      id: "due",
      header: "Due",
      cell: (r) =>
        r.due_date ? (
          <span className={g.state} data-tone={r.overdue ? "danger" : undefined} title={r.due_date}>
            {r.due_date} <span className={r.overdue ? undefined : g.muted}>{dueText(r.days_until_due, r.overdue)}</span>
          </span>
        ) : (
          <span className={g.muted}>None</span>
        ),
      sortValue: (r) => r.due_date ?? "9999",
      width: "170px",
    },
    { id: "state", header: "State", cell: (r) => <RequestStateText state={r.state} />, sortValue: (r) => STATES.indexOf(r.state), width: "96px" },
    { id: "who", header: "Assignee", cell: (r) => r.assignee ?? <span className={g.muted}>Unassigned</span>, sortValue: (r) => r.assignee ?? "", width: "120px", nowrap: true },
    { id: "run", header: "Last run", cell: (r) => (r.last_run_status ? <RunState status={r.last_run_status} /> : <span className={g.muted}>None</span>), width: "160px" },
  ];

  return (
    <main id="main" className={g.page} ref={pageRef}>
      <Crumbs trail={[{ label: "Processing", href: "/lab" }, { label: "Requests" }]} note={queue ? <>As of <Timestamp value={queue.as_of} zone={zone} /></> : undefined} />
      <ViewHeader
        title="Requests"
        description="Examination requests from every case, in the order they should be worked."
        help={
          <HelpTip title="Requests">
            A request records who asked what of which exhibits, its priority and due date, and every step under a role label (requester, lab manager, examiner, custodian). Roles are declared, not
            authenticated, in this single-examiner deployment. Files for a request are processed through the intake queue in a run.
          </HelpTip>
        }
        actions={
          <Button variant="primary" small icon="plus" onClick={() => setCreating(true)}>
            New request
          </Button>
        }
      />
      {error && <AvailabilityState kind="unavailable" title={error} action={{ label: "Try again", onClick: load }} />}
      {creating && (
        <NewRequest
          onCancel={() => setCreating(false)}
          onDone={(to) => {
            setCreating(false);
            router.push(to);
          }}
        />
      )}
      {queue && t && (
        <ul className={g.summary} data-testid="queue-counts" aria-label="Queue counts">
          <li>
            <b>{open}</b>open
          </li>
          <li data-tone={queue.n_overdue ? "danger" : undefined}>
            <b>{queue.n_overdue}</b>overdue
          </li>
          <li data-tone={queue.n_unassigned ? "warn" : undefined}>
            <b>{queue.n_unassigned}</b>unassigned
          </li>
          <li>
            <b>{t.n_runs}</b>processing {t.n_runs === 1 ? "run" : "runs"}: {plural(t.n_items_committed, "item")} committed, {t.n_items_failed} failed, {plural(t.n_retries, "retry", "retries")}
          </li>
        </ul>
      )}
      {queue && (
        <Panel flush aria-label="Request queue">
          <FilterBar
            query={query}
            onQuery={setQuery}
            placeholder="Find by request, case, question or assignee"
            queryLabel="Filter requests"
            count={rows.length === queue.rows.length ? plural(rows.length, "request") : `${rows.length} of ${plural(queue.rows.length, "request")}`}
            active={!!query || !!state}
            onReset={() => {
              setQuery("");
              setState("");
            }}
          >
            <select className={u.input} style={{ width: "auto" }} aria-label="State" value={state} onChange={(e) => setState(e.target.value as RequestState | "")}>
              <option value="">Every state</option>
              {STATES.filter((s) => closed || s !== "closed").map((s) => (
                <option key={s} value={s}>
                  {STATE_LABEL[s]}
                </option>
              ))}
            </select>
            <label className={g.inline}>
              <input type="checkbox" checked={closed} onChange={(e) => setClosed(e.target.checked)} />
              Show closed
            </label>
          </FilterBar>
          <DataTable
            caption="Lab queue"
            hideCaption
            columns={cols}
            rows={rows}
            rowKey={key}
            rowAttrs={(r) => ({ "data-request": key(r) })}
            rowLabel={(r) => `${r.request_id}, ${r.case_name}`}
            activeKey={active}
            onActiveChange={(k) => setActive(k)}
            onOpen={(r) => !r.blinded && router.push(href(r))}
            empty={
              <AvailabilityState kind="empty" inline title={`No requests${closed ? "" : " open"}`}>
                Register one with New request (n).
              </AvailabilityState>
            }
          />
          <p className={g.panelNote}>Order: open requests first, overdue first, then priority, due date and time submitted.</p>
        </Panel>
      )}
      {sel && (
        <Inspector title={`Request ${sel.request_id}`} subtitle={sel.case_name} onClose={() => setActive(null)} actions={!sel.blinded ? <ButtonLink href={href(sel)} small icon="external">Open</ButtonLink> : undefined}>
          <InspectorSection title="Request">
            <Facts
              items={[
                ["State", STATE_LABEL[sel.state]],
                ["Priority", PRIORITY_LABEL[sel.priority]],
                ["Due", sel.due_date ? `${sel.due_date} (${dueText(sel.days_until_due, sel.overdue)})` : "None"],
                ["Assignee", sel.assignee ?? "Unassigned"],
                ["Requester", sel.blinded ? "Withheld" : (sel.requester ?? "")],
                ["Submitted", <Timestamp key="t" value={sel.submitted_at} zone={zone} />],
                ["Exhibits", sel.n_exhibits],
                ["Runs", sel.n_runs],
              ]}
            />
          </InspectorSection>
          <InspectorSection title="Question">
            <p style={{ margin: 0, fontSize: "var(--fs-sm)" }}>{sel.blinded ? <span className={g.muted}>Withheld during a review session.</span> : sel.question}</p>
          </InspectorSection>
          <InspectorSection title="Case">
            <CaseLink caseId={sel.case_id} name={sel.case_name} />
          </InspectorSection>
        </Inspector>
      )}
    </main>
  );
}

function NewRequest({ onCancel, onDone }: { onCancel: () => void; onDone: (href: string) => void }) {
  const [cases, setCases] = useState<CaseSummary[]>([]);
  const [caseId, setCaseId] = useState("");
  const [exhibits, setExhibits] = useState<ManifestExhibit[]>([]);
  const [names, setNames] = useState<Map<string, string>>(new Map());
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [requester, setRequester] = useState("");
  const [question, setQuestion] = useState("");
  const [priority, setPriority] = useState<RequestPriority>("normal");
  const [due, setDue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    api
      .listCases()
      .then((cs) => {
        setCases(cs);
        if (cs[0]) setCaseId(cs[0].case_id);
      })
      .catch(() => setError("The cases could not be read."));
  }, []);
  useEffect(() => {
    setPicked(new Set());
    setExhibits([]);
    if (!caseId) return;
    // A late answer for the case chosen before (the first case is read on open) must not list
    // its exhibits under the case chosen now.
    let live = true;
    artifactsApi
      .manifest(caseId)
      .then((m) => {
        if (!live) return;
        setExhibits(m.exhibits);
        setNames(new Map((m.exhibit_files?.files ?? []).map((f) => [f.file_id, f.filename])));
      })
      .catch(() => live && setExhibits([]));
    return () => {
      live = false;
    };
  }, [caseId]);

  const ready = !!caseId && !!requester.trim() && !!question.trim();
  const submit = async () => {
    setBusy(true);
    setError("");
    try {
      const made = await labApi.create(caseId, {
        requester: requester.trim(),
        question: question.trim(),
        exhibit_ids: exhibits.map((x) => x.source.file_id).filter((f) => picked.has(f)),
        priority,
        due_date: due || null,
        actor_role: "requester",
      });
      onDone(`/lab/${caseId}/${made.request.request_id}`);
    } catch (err) {
      setError(errorText(err, "The request could not be registered."));
      setBusy(false);
    }
  };

  return (
    <Panel title="New examination request" titleId="new-req-h">
      <form
        className={g.form}
        style={{ padding: 0 }}
        aria-label="New examination request"
        onSubmit={(e) => {
          e.preventDefault();
          if (ready) void submit();
        }}
      >
        <label className={u.field}>
          Case
          <select className={u.input} value={caseId} onChange={(e) => setCaseId(e.target.value)}>
            {cases.map((c) => (
              <option key={c.case_id} value={c.case_id}>
                {c.name}
              </option>
            ))}
          </select>
        </label>
        <label className={u.field}>
          Requester
          <input className={u.input} value={requester} maxLength={120} onChange={(e) => setRequester(e.target.value)} placeholder="Unit or officer" />
        </label>
        <label className={u.field}>
          Priority
          <select className={u.input} value={priority} onChange={(e) => setPriority(e.target.value as RequestPriority)}>
            {(Object.keys(PRIORITY_LABEL) as RequestPriority[]).map((p) => (
              <option key={p} value={p}>
                {PRIORITY_LABEL[p]}
              </option>
            ))}
          </select>
        </label>
        <label className={u.field}>
          Due date
          <input className={u.input} type="date" value={due} onChange={(e) => setDue(e.target.value)} />
        </label>
        <label className={`${u.field} ${g.wide}`}>
          Question
          <textarea className={u.input} value={question} maxLength={2000} onChange={(e) => setQuestion(e.target.value)} placeholder="What the requester asks the lab to examine" />
        </label>
        <fieldset className={g.wide}>
          <legend>Exhibits</legend>
          {exhibits.length === 0 ? (
            <span className={g.muted} style={{ fontSize: "var(--fs-sm)" }}>
              This case has no exhibits yet.
            </span>
          ) : (
            <div className={g.checks}>
              {exhibits.map((x) => {
                const f = x.source.file_id;
                return (
                  <label key={f}>
                    <input
                      type="checkbox"
                      checked={picked.has(f)}
                      onChange={(e) => {
                        const next = new Set(picked);
                        if (e.target.checked) next.add(f);
                        else next.delete(f);
                        setPicked(next);
                      }}
                    />
                    <span>
                      <span className={g.mono}>{f}</span> <span className={g.muted}>{names.get(f) ?? x.artifact_kind}</span>
                    </span>
                  </label>
                );
              })}
            </div>
          )}
        </fieldset>
        {error && (
          <p className={g.formError} role="alert">
            {error}
          </p>
        )}
        <div className={g.formActions}>
          <Button type="submit" variant="primary" small disabled={busy || !ready}>
            Register request
          </Button>
          <Button small onClick={onCancel}>
            Cancel
          </Button>
        </div>
      </form>
    </Panel>
  );
}
