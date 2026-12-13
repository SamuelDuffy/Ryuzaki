"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { REPORT_STATES, TERMINAL_STATES, apiBaseUrl, errorText } from "@/lib/api/client";
import type { ComparisonReport, JobStatus, QualityReport, ReportResponse } from "@/lib/api/types";
import { api } from "@/lib/api/client";
import { SiteNav } from "@/components/site/SiteNav";
import { BASIS_TEXT } from "@/lib/aliases";
import { DECISION_DISPLAY, STRENGTH_BANDS, verbalStrength, warningText } from "@/lib/semantics";
import { OUTCOME_COLS, OUTCOME_ROWS, materialFacts } from "@/lib/reportFormat";
import { F, factKeys, factMap, type FactMap } from "./Fact";
import ws from "./workspace.module.css";
import s from "./WorkspaceReport.module.css";

export { REASON_TEXT, STATE_LABEL, lrSentence } from "@/lib/reportFormat";

type EvidenceFile = NonNullable<ReportResponse["evidence"]>["file_a"];

/** Every number on this page comes from the job status or report response; nulls say "unavailable".
 * The report's material information is worded by lib/reportFormat.ts, the same rules as the
 * printable report (T04), and each piece sits in a data-fact element. */

type State =
  | { kind: "waiting"; status: JobStatus | null }
  | { kind: "error"; message: string }
  | { kind: "ready"; status: JobStatus | null; response: ReportResponse }
  | { kind: "deleted" };

/** Field mapping wording, the same as the printable document (document.py). */
const MAPPING_ROLES = [
  ["speaker", "Author (who wrote each message)"],
  ["text", "Message text"],
  ["timestamp", "Time"],
  ["conversation_id", "Conversation"],
] as const;
const MAPPING_SOURCE_TEXT: Record<string, string> = {
  assistant: "suggested by the local assistant, checked and approved by the examiner",
  heuristic: "suggested by fixed rules, checked and approved by the examiner",
  examiner: "chosen by the examiner",
};

/** "Fields used" and "Field mapping source" for a side read with a field mapping (F7b). */
function MappingFacts({ side, file }: { side: string; file: EvidenceFile | undefined }) {
  const m = file?.mapping;
  if (!m) return null;
  return (
    <>
      <dt>{side} file fields used</dt>
      <dd>
        {MAPPING_ROLES.filter(([role]) => m[role]).map(([role, text], i) => (
          <span key={role}>
            {i > 0 && <br />}
            {text}: <code>{m[role]}</code>
          </span>
        ))}
      </dd>
      <dt>{side} file field mapping source</dt>
      <dd>{MAPPING_SOURCE_TEXT[file.mapping_source ?? ""] ?? "not recorded"}</dd>
    </>
  );
}

const CASE_HREF = "/workspace";
const UNAVAILABLE = "unavailable";

/** Notes the pipeline adds about the checks it ran on this comparison (scoring_wiring.py). */
const CHECK_NOTE =
  /^(Register gate|AI-text gate|Genre detected|GENRE CHECK|Declared genre|Calibration band|Subsampled|Topic overlap|Not validated for this condition|Time gap|Evidence check)/;

function when(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? iso
    : d.toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
}

export { STRENGTH_BANDS };

/** Verbal strength (ENFSI 2015 scale) as a short label, e.g. "moderate" or "no support". */
export function strength(log10Lr: number, range?: { lower: number; upper: number } | null): string {
  const { label } = verbalStrength(log10Lr, range);
  return label === "no" ? "no support" : label;
}

function ExhibitSide({
  role,
  side,
  exhibit,
  file,
  fx,
}: {
  role: string;
  side: "known" | "questioned";
  exhibit: string | null;
  file: EvidenceFile | undefined;
  fx: FactMap;
}) {
  return (
    <span className={`${ws.slot} ${s.side}`}>
      <span className={s.sideTop}>
        <span className={ws.slotRole}>{role}</span>
        {exhibit && (
          <span className={ws.exhibit}>
            <span className={ws.exhibitHole} aria-hidden="true" />
            {exhibit}
          </span>
        )}
      </span>
      <span className={ws.slotName}>{file ? <F fx={fx} k={`evidence.${side}.account`} /> : "Account unavailable"}</span>
      <span className={ws.slotWhere}>
        {file ? (
          <>
            <F fx={fx} k={`evidence.${side}.messages`} /> messages used
            {file.pooled_with.length
              ? ` (pooled with ${file.pooled_with.length} linked account${file.pooled_with.length === 1 ? "" : "s"})`
              : ""}
            , {file.format} file
          </>
        ) : (
          "The report has no evidence record"
        )}
      </span>
    </span>
  );
}

/** F6b: which sides were pooled from accounts the examiner linked ("Known", "Questioned"). */
function pooled(ev: ReportResponse["evidence"]) {
  return (
    [
      ["Known", ev?.file_a],
      ["Questioned", ev?.file_b],
    ] as const
  ).flatMap(([label, f]) => (f?.pooled_with.length ? [{ label, f }] : []));
}

function pooledSides(ev: ReportResponse["evidence"]): string[] {
  return pooled(ev).map((x) => x.label);
}

const POOLED_CALIBRATION =
  "The calibration was fitted on single accounts, so the calibrated score, the likelihood ratio and the validation results below were not established for a pooled side. More messages from pooling do not make this result stronger.";

/** F6b: a side pooled from accounts the examiner linked. Their assumption, stated as such. */
function PooledSides({ ev }: { ev: ReportResponse["evidence"] }) {
  const sides = pooled(ev);
  if (!sides.length) return null;
  return (
    <div className={s.pooled} data-testid="ws-pooled">
      {sides.map(({ label, f }) => {
        const pool = f.pooled_with;
        const own = f.n_messages_used - pool.reduce((n, p) => n + p.n_messages_used, 0);
        return (
          <div key={label}>
            <p className={s.pooledHead}>
              {label} writing pooled from {pool.length + 1} accounts you linked as one person (your assumption)
            </p>
            <ul className={s.pooledList}>
              <li>
                {f.speaker}: {own.toLocaleString("en-GB")} messages (the chosen account)
              </li>
              {pool.map((p) => (
                <li key={`${p.sha256}-${p.speaker}`}>
                  {p.speaker}
                  {p.file_id ? ` in ${p.file_id}` : ""}: {p.n_messages_used.toLocaleString("en-GB")} messages, link basis:{" "}
                  {p.link_basis ? BASIS_TEXT[p.link_basis] : "not recorded"}
                  {p.n_duplicates_removed
                    ? `; ${p.n_duplicates_removed.toLocaleString("en-GB")} repeated message${p.n_duplicates_removed === 1 ? "" : "s"} removed`
                    : ""}
                </li>
              ))}
            </ul>
          </div>
        );
      })}
      <p className={s.pooledNote}>
        Ryuzaki did not establish that these accounts are one person. It compared them as one sample because you linked
        them. If they are not one person, this result does not hold. The checks and sizes below are for the pooled sample.
      </p>
      <p className={s.pooledNote} data-testid="ws-pooled-calibration">
        <strong>Outside calibrated conditions.</strong> {POOLED_CALIBRATION}
      </p>
    </div>
  );
}

function Verdict({ r, fx }: { r: ComparisonReport; fx: FactMap }) {
  const inconclusive = r.decision === "INCONCLUSIVE";
  const sides: [string, QualityReport][] = [
    ["Known side", r.quality_a],
    ["Questioned side", r.quality_b],
  ];
  const insufficient = sides
    .filter(([, q]) => !q.sufficient)
    .map(([label, q]) => {
      const w = (q.warnings ?? []).map(warningText).join(" ");
      return `${label}: not enough usable writing.${w ? ` ${w}` : ""}`;
    });
  const hasReasons = fx.has("reason") || insufficient.length > 0;
  if (inconclusive) {
    return (
      <section className={`${s.card} ${s.inconclusive}`} aria-labelledby="decision-h" data-testid="ws-decision">
        <h2 id="decision-h" className={s.cardLabel}>
          Decision
        </h2>
        <p className={s.verdictTitle}>
          <span className={s.markInconclusive} aria-hidden="true">
            ?
          </span>
          <F fx={fx} k="decision" />
        </p>
        <p className={s.verdictDetail}>
          This is not a result for or against the same writer. Read it as “no answer”, for the reasons below.
        </p>
        <div className={s.reasons}>
          <h3 className={ws.h3}>Why</h3>
          {hasReasons ? (
            <ul data-testid="ws-reasons">
              <F fx={fx} k="reason" as="li" />
              {insufficient.map((t) => (
                <li key={t}>{t}</li>
              ))}
            </ul>
          ) : (
            <p data-testid="ws-reasons">The report gives no reason.</p>
          )}
        </div>
      </section>
    );
  }
  const d = DECISION_DISPLAY[r.decision];
  return (
    <section className={`${s.card} ${s.verdict}`} aria-labelledby="decision-h" data-testid="ws-decision">
      <h2 id="decision-h" className={s.cardLabel}>
        Decision
      </h2>
      <p className={s.verdictTitle}>
        <span className={s.markVerdict} aria-hidden="true">
          {d.icon}
        </span>
        <F fx={fx} k="decision" />
      </p>
      <p className={s.verdictDetail}>{d.detail} Writing style is not identity: this never establishes who wrote a text.</p>
      {hasReasons && (
        <p className={s.verdictDetail}>
          <strong>Note:</strong> <F fx={fx} k="reason" /> {insufficient.join(" ")}
        </p>
      )}
    </section>
  );
}

/** The LR, its ENFSI verbal strength, and the range the validation data support (ELUB). Beyond
 * that range the verbal label is taken at the bound; the value is shown unchanged. */
function LrStatement({ fx }: { fx: FactMap }) {
  return (
    <div data-testid="ws-lr" className={s.lr}>
      <F fx={fx} k="lr.sentence" as="p" className={s.lrLead} />
      <p>
        <F fx={fx} k="lr.verbal" /> (<F fx={fx} k="lr" />
        .) It weighs the writing only; it is not the chance that the same person wrote both.
      </p>
      <p className={s.bound} data-testid="ws-lr-bound">
        <span className={s.boundLabel}>Supported by validation data</span>
        <F fx={fx} k="lr.bounds" />
        {fx.has("lr.bounds.position") && (
          <span className={s.boundNote}>
            {" "}
            <F fx={fx} k="lr.bounds.position" /> <F fx={fx} k="lr.bounds.basis" />
          </span>
        )}
      </p>
      <F fx={fx} k="lr.scale" as="p" className={s.scaleSource} testId="ws-scale-source" />
    </div>
  );
}

function Strength({ fx, pooled }: { fx: FactMap; pooled: string[] }) {
  return (
    <section className={s.card} aria-labelledby="strength-h">
      <h2 id="strength-h" className={s.cardLabel}>
        How strong is the evidence
      </h2>
      {fx.has("lr.withheld") ? (
        <p data-testid="ws-lr">
          <strong>
            <F fx={fx} k="lr" />
          </strong>{" "}
          <F fx={fx} k="lr.withheld" />
        </p>
      ) : (
        <LrStatement fx={fx} />
      )}
      <dl className={ws.facts}>
        <dt>Calibrated on</dt>
        <F fx={fx} k="population" as="dd" testId="ws-population" />
        <dt>Calibrated score</dt>
        <dd>
          <F fx={fx} k="calibrated_score" testId="ws-calibrated" />
          {pooled.length > 0 && (
            <span className={ws.factNote} data-testid="ws-calibrated-pooled">
              {" "}
              Outside calibrated conditions: the {pooled.join(" and ").toLowerCase()} side
              {pooled.length > 1 ? "s were" : " was"} pooled from linked accounts; the calibration was fitted on single
              accounts.
            </span>
          )}
        </dd>
        {factKeys(fx, "component.").map((k) => (
          <div key={k} className={s.factPair}>
            <dt>Raw score</dt>
            <F fx={fx} k={k} as="dd" />
          </div>
        ))}
      </dl>
    </section>
  );
}

function ChecksAndWarnings({ r, fx, status }: { r: ComparisonReport; fx: FactMap; status: JobStatus | null }) {
  const notes = r.limitations.flatMap((l, i) => (CHECK_NOTE.test(l) ? [`limitation.${i}`] : []));
  const sides: [string, QualityReport][] = [
    ["Known side", r.quality_a],
    ["Questioned side", r.quality_b],
  ];
  const warnings = factKeys(fx, "warning.");
  return (
    <section className={s.card} aria-labelledby="checks-h">
      <h2 id="checks-h" className={s.cardLabel}>
        Checks and warnings
      </h2>
      <ul className={ws.checks} data-testid="ws-checks">
        {sides.map(([label, q]) => (
          <li key={label} className={ws.check}>
            <span className={q.sufficient ? ws.dot_ok : ws.dot_problem} aria-hidden="true" />
            <span>
              <span className={ws.srOnly}>{q.sufficient ? "Passes: " : "Problem: "}</span>
              {label}: {q.sufficient ? "enough usable writing" : "not enough usable writing"}
            </span>
          </li>
        ))}
        {notes.map((k) => (
          <li key={k} className={ws.check}>
            <span className={ws.dot_todo} aria-hidden="true" />
            <F fx={fx} k={k} />
          </li>
        ))}
        {(status?.warnings ?? []).map((w) => (
          <li key={w} className={ws.check}>
            <span className={ws.dot_problem} aria-hidden="true" />
            <span>
              <span className={ws.srOnly}>Warning: </span>
              {w}
            </span>
          </li>
        ))}
        {warnings.map((k) => (
          <li key={k} className={ws.check}>
            <span className={ws.dot_problem} aria-hidden="true" />
            <span>
              <span className={ws.srOnly}>Warning: </span>
              <F fx={fx} k={k} />
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** R7 validation cells this case falls in, each with its own measured rates (schema 1.4). */
function Conditions({ fx }: { fx: FactMap }) {
  const cells = factKeys(fx, "cell.").filter((k) => k.endsWith(".title"));
  if (fx.has("cells")) return <F fx={fx} k="cells" as="p" className={s.small} testId="ws-conditions" />;
  if (!cells.length) return null;
  return (
    <div data-testid="ws-conditions">
      <h3 className={ws.h3}>Conditions of this case</h3>
      <ul className={s.cells}>
        {cells.map((title) => {
          const k = title.slice(0, -".title".length);
          return (
            <li key={k} className={s.cellItem}>
              <F fx={fx} k={title} as="p" className={s.cellTitle} />
              {fx.has(`${k}.data`) ? (
                <F fx={fx} k={`${k}.data`} as="p" className={s.small} />
              ) : (
                <div className={s.tableWrap} tabIndex={0} role="region" aria-label={`${fx.get(title)}: rates`}>
                  <table className={s.table}>
                    <thead>
                      <tr>
                        <th scope="col">Validation pairs</th>
                        <th scope="col">Distinct authors</th>
                        <th scope="col">Supports</th>
                        <th scope="col">Inconclusive</th>
                        <th scope="col">Inconsistent</th>
                      </tr>
                    </thead>
                    <tbody>
                      {OUTCOME_ROWS.map(([side, label]) => (
                        <tr key={side}>
                          <th scope="row">{label}</th>
                          {fx.has(`${k}.${side}`) ? (
                            <F fx={fx} k={`${k}.${side}`} as="td" />
                          ) : (
                            (["n_authors", "supports", "inconclusive", "inconsistent"] as const).map((c) => (
                              <F key={c} fx={fx} k={`${k}.${side}.${c}`} as="td" />
                            ))
                          )}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              <F fx={fx} k={`${k}.source`} as="p" className={s.small} />
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/** T03 (schema 1.5): validation eligibility, one row per condition that applies to this case. */
function EligibilityCard({ r, fx }: { r: ComparisonReport; fx: FactMap }) {
  const conds = r.eligibility?.conditions ?? [];
  return (
    <section className={s.card} aria-labelledby="elig-h" data-testid="ws-eligibility">
      <h2 id="elig-h" className={s.cardLabel}>
        Validation eligibility
      </h2>
      {!r.eligibility ? (
        <F fx={fx} k="eligibility" as="p" className={s.small} testId="ws-eligibility-unrecorded" />
      ) : (
        <>
          <F fx={fx} k="eligibility.coverage" as="p" className={s.small} testId="ws-eligibility-legacy" />
          <F fx={fx} k="eligibility" as="p" className={s.small} />
          {conds.length > 0 && (
            <ul className={s.cells}>
              {conds.map((c, i) => (
                <li key={`elig.${i}`} className={s.cellItem} data-testid={`ws-elig-${c.condition}`} data-state={c.state}>
                  <F fx={fx} k={`elig.${i}.state`} as="p" className={s.cellTitle} />
                  <p className={s.small}>
                    <F fx={fx} k={`elig.${i}.detail`} />
                    {fx.has(`elig.${i}.withheld`) && (
                      <>
                        {" "}
                        <F fx={fx} k={`elig.${i}.withheld`} as="strong" />
                      </>
                    )}
                  </p>
                  <F fx={fx} k={`elig.${i}.rates`} as="p" className={s.small} />
                  <F fx={fx} k={`elig.${i}.source`} as="p" className={s.small} />
                </li>
              ))}
            </ul>
          )}
          {fx.has("genre_check") && (
            <p className={s.small} data-testid="ws-genre-check">
              Genre check. <F fx={fx} k="genre_check" />
            </p>
          )}
          {conds.length > 0 && (
            <p className={s.small}>
              Rates are validation pairs with 95% intervals, counted by distinct authors. A condition that is not
              validated withholds the result it does not support.
            </p>
          )}
        </>
      )}
    </section>
  );
}

/** T07 evidence checks and T02 specification, as the printable report states them. */
function EvidenceRecord({ fx }: { fx: FactMap }) {
  const issues = factKeys(fx, "checks.").filter((k) => k !== "checks.limits");
  return (
    <section className={s.card} aria-labelledby="evidence-h" data-testid="ws-evidence">
      <h2 id="evidence-h" className={s.cardLabel}>
        Evidence checks and specification
      </h2>
      <F fx={fx} k="evidence" as="p" />
      <F fx={fx} k="checks" as="p" testId="ws-evidence-checks" />
      {issues.length > 0 && (
        <ul className={s.list}>
          {issues.map((k) => (
            <F key={k} fx={fx} k={k} as="li" />
          ))}
        </ul>
      )}
      <F fx={fx} k="checks.limits" as="p" className={s.small} />
      <p data-testid="ws-spec">
        <F fx={fx} k="spec" /> <F fx={fx} k="spec.screening" />
      </p>
      <p className={s.small}>
        <F fx={fx} k="evidence.genre" /> <F fx={fx} k="evidence.genre_confirmed" />
      </p>
    </section>
  );
}

function SampleSizes({ r, response, fx }: { r: ComparisonReport; response: ReportResponse; fx: FactMap }) {
  const ev = response.evidence;
  const pooled = pooledSides(ev);
  const cv = r.case_validation;
  return (
    <section className={s.card} aria-labelledby="sizes-h">
      <h2 id="sizes-h" className={s.cardLabel}>
        Sample sizes
      </h2>
      <div className={s.tableWrap} tabIndex={0} role="region" aria-label="Sample sizes table">
        <table className={s.table} data-testid="ws-sizes">
          <thead>
            <tr>
              <th scope="col">Side</th>
              <th scope="col">Messages used</th>
              <th scope="col">Usable messages</th>
              <th scope="col">Words</th>
              <th scope="col">Windows</th>
            </tr>
          </thead>
          <tbody>
            {(
              [
                ["known", "Known"],
                ["questioned", "Questioned"],
              ] as const
            ).map(([side, label]) => (
              <tr key={side}>
                <th scope="row">{label}</th>
                <td>{ev ? <F fx={fx} k={`evidence.${side}.messages`} /> : UNAVAILABLE}</td>
                {(["usable", "words", "windows"] as const).map((c) => (
                  <F key={c} fx={fx} k={`sizes.${side}.${c}`} as="td" />
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <h3 className={ws.h3}>How the method did on similar validation cases</h3>
      {cv ? (
        <div data-testid="ws-validation">
          <F fx={fx} k="validation.condition" as="p" className={s.small} />
          {pooled.length > 0 && (
            <p className={s.small} data-testid="ws-validation-pooled">
              <strong>Not the same conditions:</strong> these validation pairs used one account per side. This case’s{" "}
              {pooled.join(" and ").toLowerCase()} count{pooled.length > 1 ? "s are" : " is"} a pooled sample of linked
              accounts.
            </p>
          )}
          <div className={s.tableWrap} tabIndex={0} role="region" aria-label="Validation results table">
            <table className={s.table}>
              <thead>
                <tr>
                  <th scope="col">Validation pairs</th>
                  <th scope="col">Distinct authors</th>
                  <th scope="col">Pairs</th>
                  <th scope="col">Supports</th>
                  <th scope="col">Inconclusive</th>
                  <th scope="col">Inconsistent</th>
                  <th scope="col">Pointed the wrong way</th>
                </tr>
              </thead>
              <tbody>
                {OUTCOME_ROWS.map(([side, label]) => (
                  <tr key={side}>
                    <th scope="row">{label}</th>
                    {(["n_authors", "n_pairs", ...OUTCOME_COLS] as const).map((c) => (
                      <F key={c} fx={fx} k={`validation.${side}.${c}`} as="td" />
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className={s.small} data-testid="ws-cllr">
            Intervals are 95%. <F fx={fx} k="validation.cllr" /> <F fx={fx} k="validation.note" />
          </p>
        </div>
      ) : (
        <F fx={fx} k="validation" as="p" className={s.small} testId="ws-validation" />
      )}
      <Conditions fx={fx} />
    </section>
  );
}

export function WorkspaceReport({
  jobId,
  knownExhibit,
  questionedExhibit,
  caseId = null,
}: {
  jobId: string;
  knownExhibit: string | null;
  questionedExhibit: string | null;
  /** Saved case the comparison was run from: "Back to the case" reopens it. */
  caseId?: string | null;
}) {
  const [state, setState] = useState<State>({ kind: "waiting", status: null });
  const [confirming, setConfirming] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);

  // Poll the job like the classic compare flow (backoff to 8 s), then load the report.
  useEffect(() => {
    const ac = new AbortController();
    const stopped = () => ac.signal.aborted;
    void (async () => {
      try {
        let status = await api.getStatus(jobId);
        if (stopped()) return;
        setState({ kind: "waiting", status });
        let delay = 500;
        while (!TERMINAL_STATES.has(status.status)) {
          await new Promise((r) => setTimeout(r, delay));
          delay = Math.min(delay * 2, 8000);
          if (stopped()) return;
          status = await api.getStatus(jobId);
          if (stopped()) return;
          setState({ kind: "waiting", status });
        }
        if (!REPORT_STATES.has(status.status)) {
          setState({ kind: "error", message: `The comparison ended without a report (status ${status.status}).` });
          return;
        }
        const response = await api.getReport(jobId);
        if (!stopped()) setState({ kind: "ready", status, response });
      } catch (e) {
        if (!stopped()) setState({ kind: "error", message: errorText(e, "Could not load the report.") });
      }
    })();
    return () => {
      ac.abort();
    };
  }, [jobId]);

  useEffect(() => {
    if (state.kind === "deleted") heading.current?.focus();
  }, [state.kind]);

  async function onDelete() {
    setDeleteError(null);
    setDeleting(true);
    try {
      await api.deleteComparison(jobId);
      setState({ kind: "deleted" });
    } catch (e) {
      setDeleteError(errorText(e, "Delete failed. Please try again."));
    } finally {
      setDeleting(false);
    }
  }

  const back = (
    <Link href={caseId ? `${CASE_HREF}?case=${caseId}` : CASE_HREF} className={s.backLink}>
      <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <path d="M15 18l-6-6 6-6" />
      </svg>
      Back to the case
    </Link>
  );

  let body;
  if (state.kind === "waiting") {
    body = (
      <p className={s.notice} role="status">
        {state.status ? `Comparison ${state.status.status.toLowerCase()}…` : "Loading the report…"}
      </p>
    );
  } else if (state.kind === "error") {
    body = (
      <div className={ws.problem} role="alert">
        <strong>The report couldn’t be shown</strong>
        <p>{state.message}</p>
      </div>
    );
  } else if (state.kind === "deleted") {
    body = (
      <p className={s.notice} role="status">
        Report deleted. Nothing about this comparison is kept on the service any more.
      </p>
    );
  } else {
    const { response, status } = state;
    const r = response.report;
    const ev = response.evidence;
    const profile = status?.model_profile ?? UNAVAILABLE;
    const version = status?.model_version ?? r.model_versions.scorer ?? UNAVAILABLE;
    const fx = factMap(materialFacts(response));
    const pooledKeys = [...factKeys(fx, "evidence.known.pooled."), ...factKeys(fx, "evidence.questioned.pooled.")];
    body = (
      <>
        <section aria-labelledby="q-title" className={ws.question}>
          <div className={ws.questionHead}>
            <h2 id="q-title" className={ws.questionLabel}>
              The question
            </h2>
            <span className={ws.rulesSource}>Report generated {when(response.generated_at)}</span>
          </div>
          <p className={ws.sentence} data-testid="ws-question">
            <span>Is the writing style of</span>
            <ExhibitSide role="Questioned writing" side="questioned" exhibit={questionedExhibit} file={ev?.file_b} fx={fx} />
            <span>consistent with the writer of</span>
            <ExhibitSide role="Known writing" side="known" exhibit={knownExhibit} file={ev?.file_a} fx={fx} />
            <span>or with someone else?</span>
          </p>
          <ul className={s.propositions} data-testid="ws-propositions">
            <F fx={fx} k="propositions.h1" as="li" />
            <F fx={fx} k="propositions.h2" as="li" />
          </ul>
          <p className={ws.questionNote}>Ryuzaki compares writing style. It doesn’t identify who wrote something.</p>
          <PooledSides ev={ev} />
        </section>

        <Verdict r={r} fx={fx} />

        <div className={s.columns}>
          <Strength fx={fx} pooled={pooledSides(ev)} />
          <ChecksAndWarnings r={r} fx={fx} status={status} />
        </div>

        <EligibilityCard r={r} fx={fx} />

        <SampleSizes r={r} response={response} fx={fx} />

        <EvidenceRecord fx={fx} />

        <section className={s.card} aria-labelledby="limits-h">
          <h2 id="limits-h" className={s.cardLabel}>
            Limits of this method
          </h2>
          <ul className={s.list}>
            {r.limitations.map((l, i) =>
              CHECK_NOTE.test(l) ? null : <F key={`limitation.${i}`} fx={fx} k={`limitation.${i}`} as="li" />,
            )}
          </ul>
        </section>

        <div className={s.columns}>
          <section className={s.card} aria-labelledby="record-h">
            <h2 id="record-h" className={s.cardLabel}>
              Model and record
            </h2>
            <dl className={ws.facts} data-testid="ws-record">
              <dt>Model profile</dt>
              <dd>{profile}</dd>
              <dt>Model version</dt>
              <dd>{version}</dd>
              {factKeys(fx, "version.").map((k) => {
                const name = k.slice("version.".length);
                return (
                  <div key={k} className={s.factPair}>
                    <dt>{name.charAt(0).toUpperCase() + name.slice(1)} version</dt>
                    <F fx={fx} k={k} as="dd" />
                  </div>
                );
              })}
              <dt>Report format</dt>
              <dd>
                version <F fx={fx} k="schema_version" />
              </dd>
              <dt>Code version</dt>
              <dd>{response.code_version ?? UNAVAILABLE}</dd>
              <dt>Known file SHA-256</dt>
              <dd className={ws.hash}>{ev ? <F fx={fx} k="evidence.known.sha256" /> : UNAVAILABLE}</dd>
              <dt>Questioned file SHA-256</dt>
              <dd className={ws.hash}>{ev ? <F fx={fx} k="evidence.questioned.sha256" /> : UNAVAILABLE}</dd>
              {pooledKeys.map((k) => (
                <div key={k} className={s.factPair}>
                  <dt>{k.includes(".known.") ? "Known" : "Questioned"} side, linked account</dt>
                  <F fx={fx} k={k} as="dd" />
                </div>
              ))}
              <MappingFacts side="Known" file={ev?.file_a} />
              <MappingFacts side="Questioned" file={ev?.file_b} />
              <dt>Report SHA-256</dt>
              <dd className={ws.hash}>{response.report_sha256 ?? UNAVAILABLE}</dd>
              <dt>Audit entry</dt>
              <dd className={ws.hash}>{response.audit_entry_sha256 ?? UNAVAILABLE}</dd>
              <dt>Job</dt>
              <dd>{response.job_id}</dd>
            </dl>
            <p className={s.small}>
              <a
                className={s.link}
                href={`${apiBaseUrl()}/v1/comparisons/${encodeURIComponent(response.job_id)}/report/document`}
                target="_blank"
                rel="noreferrer"
              >
                Open the printable report for signature
              </a>{" "}
              (each export is recorded in the audit trail).{" "}
              <Link className={s.link} href={`/compare/report/${encodeURIComponent(response.job_id)}`}>
                Full technical report
              </Link>
            </p>
          </section>

          <section className={s.card} aria-labelledby="delete-h">
            <h2 id="delete-h" className={s.cardLabel}>
              Keeping this report
            </h2>
            <p data-testid="ws-deadline">
              Deleted automatically on <strong>{when(response.deletion_deadline)}</strong>. The comparison service did not keep
              your files; a saved case keeps its own copy until the case is deleted.
            </p>
            {!confirming ? (
              <div>
                <button type="button" className={ws.secondary} onClick={() => setConfirming(true)}>
                  Delete report now
                </button>
              </div>
            ) : (
              <div role="group" aria-label="Confirm deletion" className={s.confirm}>
                <p>This permanently deletes the report from the service. Continue?</p>
                <div className={ws.actionButtons}>
                  <button type="button" className={s.danger} onClick={onDelete} disabled={deleting} autoFocus>
                    {deleting ? "Deleting…" : "Yes, delete permanently"}
                  </button>
                  <button type="button" className={ws.secondary} onClick={() => setConfirming(false)}>
                    Keep report
                  </button>
                </div>
              </div>
            )}
            {deleteError && (
              <p role="alert" className={s.error}>
                {deleteError}
              </p>
            )}
          </section>
        </div>
      </>
    );
  }

  return (
    <div className={ws.root}>
      <SiteNav />
      <header className={ws.header}>
        <div className={ws.headerLeft}>
          <h1 className={`${ws.caseTitle} ${s.title}`} ref={heading} tabIndex={-1}>
            Comparison report
          </h1>
        </div>
        <div className={ws.headerRight}>{back}</div>
      </header>
      <main id="main" className={ws.body}>
        {body}
      </main>
    </div>
  );
}
