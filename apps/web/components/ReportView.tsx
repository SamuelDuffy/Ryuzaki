"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ApiError } from "@/lib/api/client";
import type { ComparisonReport } from "@/lib/api/types";
import { basePath, clientFor, type Mode } from "@/lib/mode";
import { DECISION_DISPLAY, SEMANTICS_LABEL } from "@/lib/semantics";
import { QualityCard } from "./QualityCard";

type State =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "ready"; report: ComparisonReport }
  | { kind: "deleted" };

export function ReportView({ mode, jobId }: { mode: Mode; jobId: string }) {
  const client = clientFor(mode);
  const [state, setState] = useState<State>({ kind: "loading" });
  const [confirming, setConfirming] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    client.getReport(jobId).then(
      (report) => !cancelled && setState({ kind: "ready", report }),
      (e: unknown) =>
        !cancelled &&
        setState({ kind: "error", message: e instanceof ApiError ? e.message : "Could not load the report." }),
    );
    return () => {
      cancelled = true;
    };
  }, [client, jobId]);

  async function onDelete() {
    setDeleteError(null);
    try {
      await client.deleteComparison(jobId);
      setState({ kind: "deleted" });
    } catch (e) {
      setDeleteError(e instanceof ApiError ? e.message : "Delete failed. Please try again.");
    }
  }

  const startAgain = (
    <Link href={basePath(mode)} className="button-link">
      Start a new comparison
    </Link>
  );

  if (state.kind === "loading") return <p role="status">Loading report…</p>;
  if (state.kind === "error") {
    return (
      <>
        <p role="alert" className="error">
          <span aria-hidden="true">⚠ </span>
          {state.message}
        </p>
        {startAgain}
      </>
    );
  }
  if (state.kind === "deleted") {
    return (
      <>
        <p role="status" className="status ok">
          <span aria-hidden="true">✓ </span>
          Uploads and report deleted.
        </p>
        {startAgain}
      </>
    );
  }

  const r = state.report;
  const decision = DECISION_DISPLAY[r.decision];
  const isDemo = mode === "demo";

  return (
    <article aria-labelledby="report-title">
      <h2 id="report-title">Comparison report</h2>
      <p className="hint">
        This compares writing style only. It does not identify anyone. Report schema v{r.schema_version}.
      </p>

      <section className={`card decision decision-${r.decision.toLowerCase()}`} aria-labelledby="decision-h">
        <h3 id="decision-h">Decision</h3>
        <p className="decision-title" data-testid="decision">
          <span className="decision-icon" aria-hidden="true">
            {decision.icon}
          </span>{" "}
          {decision.title}
          {isDemo && <span className="tag">DEMO FIXTURE</span>}
        </p>
        <p>{decision.detail}</p>
        {r.abstention_reason && (
          <p>
            <strong>Reason:</strong> {r.abstention_reason}
          </p>
        )}
      </section>

      <section className="card" aria-labelledby="score-h">
        <h3 id="score-h">Calibrated score</h3>
        {r.calibrated_score === null || r.calibrated_score === undefined ? (
          <p data-testid="calibrated-score">
            <strong>Unavailable.</strong> No validation-calibrated model produced a score for this comparison.
          </p>
        ) : (
          <p data-testid="calibrated-score">
            {r.calibrated_score.toFixed(3)} — calibrated on population: {r.calibration_population ?? "not named"}
          </p>
        )}
      </section>

      <section className="card" aria-labelledby="components-h">
        <h3 id="components-h">Component scores</h3>
        <p className="hint">
          Raw component scores are uncalibrated. They are not probabilities and must not be read as the chance of
          common authorship.
          {isDemo && " In demo mode every value is a DEMO FIXTURE value, not a result."}
        </p>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th scope="col">Component</th>
                <th scope="col">Version</th>
                <th scope="col">Raw score</th>
                <th scope="col">Meaning</th>
                <th scope="col">Windows</th>
              </tr>
            </thead>
            <tbody>
              {r.components.map((c) => (
                <tr key={`${c.name}@${c.version}`}>
                  <th scope="row">{c.name}</th>
                  <td>{c.version}</td>
                  <td>
                    {c.raw_score === null ? (
                      "unavailable"
                    ) : (
                      <>
                        {c.raw_score.toFixed(3)}
                        {isDemo && <span className="tag">demo fixture value, not a result</span>}
                      </>
                    )}
                  </td>
                  <td>{SEMANTICS_LABEL[c.score_semantics]}</td>
                  <td>{c.n_windows}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section aria-labelledby="quality-h">
        <h3 id="quality-h">Input quality</h3>
        <div className="grid-2">
          <QualityCard title="Collection A" quality={r.quality_a} />
          <QualityCard title="Collection B" quality={r.quality_b} />
        </div>
      </section>

      <section className="card" aria-labelledby="limits-h">
        <h3 id="limits-h">Limitations</h3>
        <ul>
          {r.limitations.map((l) => (
            <li key={l}>{l}</li>
          ))}
        </ul>
      </section>

      <section className="card" aria-labelledby="versions-h">
        <h3 id="versions-h">Model versions</h3>
        <dl className="facts">
          {Object.entries(r.model_versions).map(([k, v]) => (
            <div key={k} className="fact">
              <dt>{k}</dt>
              <dd>{v}</dd>
            </div>
          ))}
        </dl>
      </section>

      <section className="card danger-zone" aria-labelledby="delete-h">
        <h3 id="delete-h">Delete</h3>
        {!confirming ? (
          <button type="button" className="danger" onClick={() => setConfirming(true)}>
            Delete uploads and report
          </button>
        ) : (
          <div role="group" aria-label="Confirm deletion">
            <p>This permanently deletes both uploads and this report. Continue?</p>
            <div className="button-row">
              <button type="button" className="danger" onClick={onDelete} autoFocus>
                Yes, delete permanently
              </button>
              <button type="button" onClick={() => setConfirming(false)}>
                Keep report
              </button>
            </div>
          </div>
        )}
        {deleteError && (
          <p role="alert" className="error">
            {deleteError}
          </p>
        )}
      </section>
    </article>
  );
}
