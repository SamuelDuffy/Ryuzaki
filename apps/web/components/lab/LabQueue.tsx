"use client";

// Lab: the queue of examination requests across every case on this computer, in queue order
// (open before returned before closed; overdue first; then priority, due date, submission), with
// the run throughput counts, and "New request". One request per row; the request opens its detail.
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { api, errorText } from "@/lib/api/client";
import { artifactsApi, type ManifestExhibit } from "@/lib/api/artifacts";
import {
  PRIORITY_LABEL,
  RUN_LABEL,
  STATE_LABEL,
  dueText,
  labApi,
  type LabQueue as Queue,
  type RequestPriority,
} from "@/lib/api/lab";
import type { CaseSummary } from "@/lib/api/types";
import { SiteNav } from "@/components/site/SiteNav";
import s from "@/components/workspace/workspace.module.css";
import l from "./lab.module.css";

const plural = (n: number, one: string, many = `${one}s`) =>
  `${n} ${n === 1 ? one : many}`;

export function LabQueue() {
  const [queue, setQueue] = useState<Queue | null>(null);
  const [closed, setClosed] = useState(false);
  const [error, setError] = useState("");
  const [creating, setCreating] = useState(false);

  const load = useCallback(() => {
    labApi
      .queue(closed)
      .then((q) => {
        setQueue(q);
        setError("");
      })
      .catch(() =>
        setError(
          "The lab queue needs the Ryuzaki service running on this computer.",
        ),
      );
  }, [closed]);
  useEffect(load, [load]);

  const t = queue?.throughput;
  const open = queue
    ? Object.entries(queue.n_by_state)
        .filter(([k]) => k !== "closed" && k !== "returned")
        .reduce((a, [, n]) => a + n, 0)
    : 0;

  return (
    <div className={s.root}>
      <SiteNav />
      <main id="main" className={l.main}>
        <div className={l.head}>
          <div>
            <h1>Lab</h1>
            <p className={l.sub}>
              Examination requests from every case, in the order they should be
              worked.
            </p>
          </div>
          <button
            type="button"
            className={l.primary}
            onClick={() => setCreating(true)}
          >
            New request
          </button>
        </div>

        {error && <p className={l.err}>{error}</p>}
        {creating && (
          <NewRequest
            onCancel={() => setCreating(false)}
            onDone={() => {
              setCreating(false);
              load();
            }}
          />
        )}

        {queue && t && (
          <section className={l.panel} aria-labelledby="queue-h">
            <div className={l.panelHead}>
              <h2 id="queue-h">Queue</h2>
              <p className={l.counts} data-testid="queue-counts">
                <span>
                  <b>{open}</b> open
                </span>
                <span>
                  <b>{queue.n_overdue}</b> overdue
                </span>
                <span>
                  <b>{queue.n_unassigned}</b> unassigned
                </span>
                <span>
                  <b>{t.n_runs}</b> processing {t.n_runs === 1 ? "run" : "runs"}
                  : {plural(t.n_items_committed, "item")} committed,{" "}
                  {t.n_items_failed} failed, {plural(t.n_retries, "retry", "retries")}
                </span>
              </p>
              <span className={l.spacer} />
              <label className={l.inline}>
                <input
                  type="checkbox"
                  checked={closed}
                  onChange={(e) => setClosed(e.target.checked)}
                />{" "}
                Show closed
              </label>
            </div>
            {queue.rows.length === 0 ? (
              <p className={l.note}>
                No requests{closed ? "" : " open"}. Register one with New
                request.
              </p>
            ) : (
              <div className={l.wrap}>
                <table className={l.table} aria-label="Lab queue">
                  <thead>
                    <tr>
                      <th scope="col" className={l.num}>
                        #
                      </th>
                      <th scope="col">Request</th>
                      <th scope="col">Case</th>
                      <th scope="col">Question</th>
                      <th scope="col">Priority</th>
                      <th scope="col">Due</th>
                      <th scope="col">State</th>
                      <th scope="col">Assignee</th>
                      <th scope="col">Last run</th>
                    </tr>
                  </thead>
                  <tbody>
                    {queue.rows.map((r) => (
                      <tr
                        key={`${r.case_id}/${r.request_id}`}
                        data-request={`${r.case_id}/${r.request_id}`}
                      >
                        <td className={l.num}>{r.position}</td>
                        <th scope="row">
                          {r.blinded ? (
                            r.request_id
                          ) : (
                            <Link href={`/lab/${r.case_id}/${r.request_id}`}>
                              {r.request_id}
                            </Link>
                          )}
                        </th>
                        <td>
                          <Link href={`/case/${r.case_id}`}>{r.case_name}</Link>
                        </td>
                        <td className={l.question}>
                          {r.blinded ? (
                            <span className={l.muted}>
                              Withheld during a review session
                            </span>
                          ) : (
                            r.question
                          )}
                        </td>
                        <td>{PRIORITY_LABEL[r.priority]}</td>
                        <td>
                          {r.due_date ? (
                            <>
                              {r.due_date}{" "}
                              <span className={r.overdue ? l.overdue : l.muted}>
                                {dueText(r.days_until_due, r.overdue)}
                              </span>
                            </>
                          ) : (
                            <span className={l.muted}>None</span>
                          )}
                        </td>
                        <td>{STATE_LABEL[r.state]}</td>
                        <td>
                          {r.assignee ?? (
                            <span className={l.muted}>Unassigned</span>
                          )}
                        </td>
                        <td>
                          {r.last_run_status ? (
                            RUN_LABEL[r.last_run_status]
                          ) : (
                            <span className={l.muted}>None</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <p className={l.note}>
              Order: open requests first, overdue first, then priority, due date
              and time submitted. As of {queue.as_of}.
            </p>
          </section>
        )}
      </main>
    </div>
  );
}

function NewRequest({
  onCancel,
  onDone,
}: {
  onCancel: () => void;
  onDone: () => void;
}) {
  const router = useRouter();
  const [cases, setCases] = useState<CaseSummary[]>([]);
  const [caseId, setCaseId] = useState("");
  const [exhibits, setExhibits] = useState<ManifestExhibit[]>([]);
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
    if (!caseId) return setExhibits([]);
    artifactsApi
      .manifest(caseId)
      .then((m) => setExhibits(m.exhibits))
      .catch(() => setExhibits([]));
  }, [caseId]);

  const submit = async () => {
    setBusy(true);
    setError("");
    try {
      const made = await labApi.create(caseId, {
        requester: requester.trim(),
        question: question.trim(),
        exhibit_ids: exhibits
          .map((x) => x.source.file_id)
          .filter((f) => picked.has(f)),
        priority,
        due_date: due || null,
        actor_role: "requester",
      });
      onDone();
      router.push(`/lab/${caseId}/${made.request.request_id}`);
    } catch (err) {
      setError(errorText(err, "The request could not be registered."));
      setBusy(false);
    }
  };

  return (
    <form
      className={`${l.panel} ${l.form}`}
      aria-label="New examination request"
      onSubmit={(e) => {
        e.preventDefault();
        if (caseId && requester.trim() && question.trim()) void submit();
      }}
    >
      <label>
        <span>Case</span>
        <select value={caseId} onChange={(e) => setCaseId(e.target.value)}>
          {cases.map((c) => (
            <option key={c.case_id} value={c.case_id}>
              {c.name}
            </option>
          ))}
        </select>
      </label>
      <label>
        <span>Requester</span>
        <input
          value={requester}
          maxLength={120}
          onChange={(e) => setRequester(e.target.value)}
          placeholder="Unit or officer"
        />
      </label>
      <label>
        <span>Priority</span>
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
        <span>Due date</span>
        <input
          type="date"
          value={due}
          onChange={(e) => setDue(e.target.value)}
        />
      </label>
      <label className={l.wide}>
        <span>Question</span>
        <textarea
          value={question}
          maxLength={2000}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="What the requester asks the lab to examine"
        />
      </label>
      <fieldset className={`${l.picks} ${l.wide}`}>
        <legend>Exhibits</legend>
        {exhibits.length === 0 && (
          <span className={l.muted}>This case has no exhibits yet.</span>
        )}
        {exhibits.map((x) => (
          <label key={x.source.file_id}>
            <input
              type="checkbox"
              checked={picked.has(x.source.file_id)}
              onChange={(e) => {
                const next = new Set(picked);
                if (e.target.checked) next.add(x.source.file_id);
                else next.delete(x.source.file_id);
                setPicked(next);
              }}
            />
            {x.source.file_id}{" "}
            <span className={l.muted}>{x.artifact_kind}</span>
          </label>
        ))}
      </fieldset>
      {error && (
        <p className={`${l.err} ${l.wide}`} role="alert">
          {error}
        </p>
      )}
      <div className={l.formActions}>
        <button
          type="submit"
          className={l.primary}
          disabled={busy || !caseId || !requester.trim() || !question.trim()}
        >
          Register request
        </button>
        <button type="button" className={l.ghost} onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}
