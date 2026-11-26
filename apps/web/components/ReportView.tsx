"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { apiBaseUrl, errorText } from "@/lib/api/client";
import type { CaseValidation, ReportResponse, StyleFeatures, ValidatedRate } from "@/lib/api/types";
import { basePath, clientFor, type Mode } from "@/lib/mode";
import { DECISION_DISPLAY, SEMANTICS_LABEL } from "@/lib/semantics";
import { QualityCard } from "./QualityCard";

type State =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "ready"; response: ReportResponse }
  | { kind: "deleted" };

// Verbal scale for |log10 LR| (ENFSI-style bands). Wording states direction explicitly.
function describeLr(log10Lr: number): string {
  const mag = Math.abs(log10Lr);
  const band =
    mag < 1 ? "weak" : mag < 2 ? "moderate" : mag < 3 ? "moderately strong" : mag < 4 ? "strong" : "very strong";
  const ratio = Math.pow(10, mag);
  const times = ratio >= 100 ? Math.round(ratio).toLocaleString("en-US") : ratio.toFixed(1);
  if (log10Lr >= 0) {
    return `log10 LR = ${log10Lr.toFixed(2)}: the writing is about ${times} times more likely if the same person wrote both sides than if a different member of the reference population did (${band} support).`;
  }
  return `log10 LR = ${log10Lr.toFixed(2)}: the writing is about ${times} times more likely if different people wrote the two sides (${band} support for different authorship).`;
}

function pct(r: ValidatedRate): string {
  if (r.value === null || r.value === undefined) return "unavailable";
  const v = `${(100 * r.value).toFixed(0)}%`;
  const ci =
    r.ci_lower === null || r.ci_lower === undefined || r.ci_upper === null || r.ci_upper === undefined
      ? "no CI"
      : `95% CI ${(100 * r.ci_lower).toFixed(0)}–${(100 * r.ci_upper).toFixed(0)}%`;
  return `${v} (${r.numerator}/${r.denominator} pairs; ${ci})`;
}

function CaseValidationCard({ cv }: { cv: CaseValidation | null | undefined }) {
  return (
    <section className="card" aria-labelledby="cv-h">
      <h3 id="cv-h">Validation for this case&apos;s conditions</h3>
      {cv === null || cv === undefined ? (
        <p data-testid="case-validation">
          <strong>Unavailable.</strong> No validation results match this comparison&apos;s conditions.
        </p>
      ) : (
        <div data-testid="case-validation">
          <p>
            How this method, with these thresholds, performed on {cv.writing_register} validation pairs with{" "}
            {cv.condition_known_messages} known and {cv.condition_questioned_messages} questioned messages (this case:{" "}
            {cv.case_known_messages} and {cv.case_questioned_messages}). Population: {cv.calibration_population}. Run:{" "}
            <code>{cv.validated_run}</code>.
          </p>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th scope="col">Validation pairs</th>
                  <th scope="col">Authors</th>
                  <th scope="col">Supports</th>
                  <th scope="col">Inconclusive</th>
                  <th scope="col">Inconsistent</th>
                  <th scope="col">LR pointed the wrong way</th>
                </tr>
              </thead>
              <tbody>
                {(
                  [
                    ["Same author", cv.same_author],
                    ["Different authors", cv.different_author],
                  ] as const
                ).map(([label, o]) => (
                  <tr key={label}>
                    <th scope="row">{label}</th>
                    <td>{o.n_authors}</td>
                    <td>{pct(o.supports)}</td>
                    <td>{pct(o.inconclusive)}</td>
                    <td>{pct(o.inconsistent)}</td>
                    <td>{pct(o.misleading_lr)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="hint">
            Errors: &quot;Supports&quot; on different-author pairs is a false match; &quot;Inconsistent&quot; on
            same-author pairs is a false exclusion. Cllr {cv.cllr === null || cv.cllr === undefined ? "unavailable" : `${cv.cllr.toFixed(2)} bits`}{" "}
            (0 is perfect, 1 is uninformative). {cv.note}
          </p>
        </div>
      )}
    </section>
  );
}

const DIFFERENCE_TEXT = {
  similar: "similar",
  within_normal_variation: "within normal variation for one writer",
  unusually_different: "unusually different for one writer",
} as const;

function StyleFeaturesCard({ sf }: { sf: StyleFeatures | null | undefined }) {
  return (
    <section className="card" aria-labelledby="sf-h">
      <h3 id="sf-h">Readable style habits (illustration)</h3>
      {sf === null || sf === undefined ? (
        <p data-testid="style-features">
          <strong>Unavailable.</strong> No readable feature has been confirmed on held-out validation authors for this
          kind of writing, or the comparison was not scored.
        </p>
      ) : (
        <div data-testid="style-features">
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th scope="col">Habit</th>
                  <th scope="col">Known (percentile)</th>
                  <th scope="col">Questioned (percentile)</th>
                  <th scope="col">Difference</th>
                  <th scope="col">Validated AUC</th>
                </tr>
              </thead>
              <tbody>
                {sf.features.map((f) => (
                  <tr key={f.name}>
                    <th scope="row">
                      {f.label}
                      {f.shared_unusual && <span className="tag">shared unusual habit</span>}
                    </th>
                    <td>
                      {f.value_known.toFixed(2)} ({f.percentile_known.toFixed(0)})
                    </td>
                    <td>
                      {f.value_questioned.toFixed(2)} ({f.percentile_questioned.toFixed(0)})
                    </td>
                    <td>{DIFFERENCE_TEXT[f.difference]}</td>
                    <td>
                      {f.validated_auc.toFixed(2)} ({f.validated_auc_ci_lower.toFixed(2)}–{f.validated_auc_ci_upper.toFixed(2)},{" "}
                      {f.validated_n_authors} authors)
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="hint">
            Values are {sf.features[0]?.units ?? "rates"} (see each habit); the percentile is where the value sits among
            reference {sf.writing_register} writers. {sf.note}
          </p>
        </div>
      )}
    </section>
  );
}

export function ReportView({ mode, jobId }: { mode: Mode; jobId: string }) {
  const client = clientFor(mode);
  const [state, setState] = useState<State>({ kind: "loading" });
  const [confirming, setConfirming] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    client.getReport(jobId).then(
      (response) => !cancelled && setState({ kind: "ready", response }),
      (e: unknown) => !cancelled && setState({ kind: "error", message: errorText(e, "Could not load the report.") }),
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
      setDeleteError(errorText(e, "Delete failed. Please try again."));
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
          Report deleted.
        </p>
        {startAgain}
      </>
    );
  }

  const { report: r, ...meta } = state.response;
  const decision = DECISION_DISPLAY[r.decision];
  const isDemo = mode === "demo";

  return (
    <article aria-labelledby="report-title">
      <h2 id="report-title">Comparison report</h2>
      <p className="hint">
        This compares writing style only. It does not identify anyone. Report schema v{r.schema_version}.
      </p>
      <dl className="facts">
        <dt>Job</dt>
        <dd>
          {meta.job_id} ({meta.status})
        </dd>
        <dt>Generated</dt>
        <dd>{new Date(meta.generated_at).toLocaleString()}</dd>
        <dt>Deleted automatically by</dt>
        <dd>
          {new Date(meta.deletion_deadline).toLocaleString()}
          {isDemo && " (demo jobs live only in this browser tab)"}
        </dd>
      </dl>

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

      <section className="card" aria-labelledby="lr-h">
        <h3 id="lr-h">Likelihood ratio</h3>
        {r.log10_likelihood_ratio === null || r.log10_likelihood_ratio === undefined ? (
          <p data-testid="likelihood-ratio">
            <strong>Unavailable.</strong> No validation-calibrated likelihood ratio was produced for this comparison.
          </p>
        ) : (
          <p data-testid="likelihood-ratio">
            {describeLr(r.log10_likelihood_ratio)} Calibrated on population:{" "}
            {r.calibration_population ?? "not named"}. A likelihood ratio weighs the writing evidence only; it is not
            the probability that the same person wrote both.
          </p>
        )}
      </section>

      <CaseValidationCard cv={r.case_validation} />

      <StyleFeaturesCard sf={r.style_features} />

      <section className="card" aria-labelledby="evidence-h">
        <h3 id="evidence-h">Evidence and integrity</h3>
        {meta.evidence ? (
          <ul>
            <li>
              Known (A): {meta.evidence.file_a.speaker}, SHA-256 <code>{meta.evidence.file_a.sha256}</code>
            </li>
            <li>
              Questioned (B): {meta.evidence.file_b.speaker}, SHA-256 <code>{meta.evidence.file_b.sha256}</code>
            </li>
            <li>
              Report SHA-256 <code>{meta.report_sha256}</code>; audit entry <code>{meta.audit_entry_sha256}</code>
            </li>
          </ul>
        ) : (
          <p>Evidence hashes are unavailable{isDemo ? " in demo mode" : ""}.</p>
        )}
        {!isDemo && (
          <p>
            <a href={`${apiBaseUrl()}/v1/comparisons/${encodeURIComponent(meta.job_id)}/report/document`} target="_blank" rel="noreferrer">
              Open the printable report for signature
            </a>{" "}
            (save it as PDF from the browser; each export is recorded in the audit trail).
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
                <th scope="col">Messages</th>
              </tr>
            </thead>
            <tbody>
              {r.components.length === 0 && (
                <tr>
                  <td colSpan={6}>No component was scored for this comparison (see the reason above).</td>
                </tr>
              )}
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
                  <td>{c.n_messages ?? "unavailable"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section aria-labelledby="quality-h">
        <h3 id="quality-h">Input quality</h3>
        {isDemo && (
          <p className="hint">
            DEMO FIXTURE: message, token, unique-word and time-span figures are counted from the synthetic text;
            windows, sufficiency and warnings are fixture values.
          </p>
        )}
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
            Delete report
          </button>
        ) : (
          <div role="group" aria-label="Confirm deletion">
            <p>This permanently deletes this report. The API does not keep your uploaded files. Continue?</p>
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
