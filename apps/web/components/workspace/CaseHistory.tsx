"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api, apiBaseUrl, errorText } from "@/lib/api/client";
import type { CaseEvent, CaseHistory as History, CaseResponse } from "@/lib/api/types";
import { comparisonSetup, describeEvent, eventTime, latestJob } from "@/lib/caseHistory";
import type { WsRules } from "@/lib/caseWorkspace";
import s from "./workspace.module.css";
import h from "./CaseHistory.module.css";

/** Download a JSON file built in the browser (nothing is sent anywhere). */
function download(name: string, data: unknown) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

/**
 * What happened to a saved case, read back from the audit trail, in plain words with times.
 * Also exports the comparison setup (ids, hashes, counts, choices, rules, job) as JSON.
 */
function EventList({ events }: { events: CaseEvent[] }) {
  if (events.length === 0) return <p className={h.note}>Nothing recorded for this case yet.</p>;
  return (
    <ol className={h.list} aria-label="Events, oldest first">
      {events.map((e) => (
        <li key={e.seq} className={h.item}>
          <time className={h.when} dateTime={e.time}>
            {eventTime(e.time)}
          </time>
          <span>{describeEvent(e)}</span>
        </li>
      ))}
    </ol>
  );
}

export function CaseHistory({
  saved,
  rules,
  onClose,
}: {
  saved: CaseResponse;
  rules: WsRules;
  onClose: () => void;
}) {
  const [history, setHistory] = useState<History | null>(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const heading = useRef<HTMLHeadingElement>(null);
  const caseId = saved.case_id;

  const load = useCallback(async () => {
    setError("");
    try {
      setHistory(await api.getCaseHistory(caseId));
    } catch (e) {
      setError(errorText(e, "The case history could not be loaded. Is the Ryuzaki service running?"));
    }
  }, [caseId]);

  useEffect(() => {
    heading.current?.focus();
  }, []);

  // Reload whenever the saved case changes (a file added, a choice saved).
  useEffect(() => {
    void load();
  }, [load, saved.updated_at]);

  const events = history?.events ?? [];
  const jobId = latestJob(events);

  const exportSetup = () => {
    const started = events.findLast((e) => e.event === "comparison_started" && e.job_id === jobId);
    download(`comparison-setup-${caseId.slice(0, 8)}.json`, comparisonSetup(saved, rules, jobId, started));
    setNote("Downloaded the comparison setup. It holds ids, hashes, counts and your choices, never message text.");
  };

  return (
    <section id="case-history" aria-labelledby="case-history-h" className={h.panel}>
      <div className={h.head}>
        <h2 id="case-history-h" ref={heading} tabIndex={-1} className={h.title}>
          Case history
        </h2>
        <div className={h.actions}>
          <button type="button" className={s.secondary} onClick={exportSetup}>
            Download comparison setup
          </button>
          {jobId && (
            <a
              className={h.link}
              href={`${apiBaseUrl()}/v1/comparisons/${encodeURIComponent(jobId)}/report/document`}
              target="_blank"
              rel="noreferrer"
            >
              Open the printable report
            </a>
          )}
          <button type="button" className={s.secondary} onClick={onClose}>
            Close history
          </button>
        </div>
      </div>
      {history && !history.audit_persistent && (
        <p className={h.note}>
          This service keeps its record in memory only, so this history is lost when the service stops.
        </p>
      )}
      {error && (
        <div className={s.problem} role="alert">
          <p>{error}</p>
          <button type="button" className={s.secondary} onClick={() => void load()}>
            Try again
          </button>
        </div>
      )}
      {!error && !history && (
        <p className={h.note} role="status">
          Loading the history…
        </p>
      )}
      {!error && history && <EventList events={events} />}
      <p className={h.status} role="status">
        {note}
      </p>
    </section>
  );
}
