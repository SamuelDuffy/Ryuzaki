"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { REPORT_STATES, TERMINAL_STATES, apiBaseUrl, errorText } from "@/lib/api/client";
import type {
  CaseValidation,
  ComparisonReport,
  ConditionEligibility,
  ErrorRate,
  JobStatus,
  QualityReport,
  ReportResponse,
  ValidatedRate,
} from "@/lib/api/types";
import { api } from "@/lib/api/client";
import { SiteNav } from "@/components/site/SiteNav";
import { BASIS_TEXT } from "@/lib/aliases";
import {
  CELL_AXIS,
  CELL_SHORTFALL,
  DECISION_DISPLAY,
  SEMANTICS_LABEL,
  STRENGTH_BANDS,
  VERBAL_SCALE_SOURCE,
  enfsiSentence,
  verbalStrength,
  warningText,
} from "@/lib/semantics";
import ws from "./workspace.module.css";
import s from "./WorkspaceReport.module.css";

type EvidenceFile = NonNullable<ReportResponse["evidence"]>["file_a"];

/** Every number on this page comes from the job status or report response; nulls say "unavailable". */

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

/** Plain wording for the API's abstention reasons; unknown codes are shown as sent. */
export const REASON_TEXT: Record<string, string> = {
  insufficient_input: "One or both sides have too little usable writing.",
  insufficient_known_text: "The known side has fewer messages than the calibration needs.",
  insufficient_questioned_text: "The questioned side has fewer messages than the calibration needs.",
  register_mismatch: "The two sides are different kinds of writing, so their styles can’t be compared fairly.",
  possible_ai_assisted_text:
    "One side may be written or polished by AI, which can make different people look alike.",
  no_calibration_population: "There is no calibration for this kind of writing.",
  no_score: "The model couldn’t produce a score for these messages.",
  evidence_between_thresholds:
    "The result falls between the thresholds set on validation data, so it is too close to call.",
  no_validated_decision_policy: "This model profile has no validated decision rule (it is the placeholder model).",
  not_validated_register:
    "This kind of writing has not been validated, so no decision is made. The likelihood ratio is shown with the range the validation data support.",
  time_gap_not_validated:
    "The two sides were written more than 18 months apart. Over gaps that long the method wrongly separated the same person too often in validation, so an “inconsistent” result is not given.",
  language_not_validated: "The writing is not in English. The method has not been validated on other languages.",
  time_gap_unknown:
    "The time between the two sides is not established (messages without dates). Over long gaps the method wrongly separated the same person in validation, so an “inconsistent” result is not given.",
  message_counts_not_validated:
    "The number of messages in this case is not validated for the result the method reached, so no decision is made.",
  genre_not_confirmed:
    "The automatic check reliably disagrees with the declared kind of writing. No likelihood ratio or decision is given until the declaration is confirmed.",
  coverage_metadata_missing:
    "This model profile does not record which conditions were validated, so no decision is made. The likelihood ratio is shown.",
  evidence_not_comparable:
    "The two sides are largely the same text, so comparing their style cannot test whether one person wrote both.",
};

function reasonText(code: string): string {
  return Object.hasOwn(REASON_TEXT, code) ? (REASON_TEXT[code] ?? code) : code;
}

/** Notes the pipeline adds about the checks it ran on this comparison (scoring_wiring.py). */
const CHECK_NOTE =
  /^(Register gate|AI-text gate|Genre detected|GENRE CHECK|Declared genre|Calibration band|Subsampled|Topic overlap|Not validated for this condition|Time gap|Evidence check)/;

function isMissing(v: number | null | undefined): v is null | undefined {
  return v === null || v === undefined;
}

function num(v: number | null | undefined): string {
  return isMissing(v) ? UNAVAILABLE : v.toLocaleString("en-GB");
}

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

function signed(v: number): string {
  return `${v < 0 ? "−" : ""}${Math.abs(v).toFixed(2)}`;
}

export function lrSentence(log10Lr: number): string {
  const ratio = Math.pow(10, Math.abs(log10Lr));
  const times = ratio >= 100 ? Math.round(ratio).toLocaleString("en-GB") : ratio.toFixed(1);
  return log10Lr >= 0
    ? `The writing is about ${times} times more likely if the same person wrote both sides than if someone else from the reference population wrote the questioned side.`
    : `The writing is about ${times} times more likely if different people wrote the two sides than if the same person wrote both.`;
}

function rate(r: ValidatedRate): string {
  if (isMissing(r.value)) return UNAVAILABLE;
  const ci =
    isMissing(r.ci_lower) || isMissing(r.ci_upper)
      ? "no interval"
      : `${(100 * r.ci_lower).toFixed(0)}–${(100 * r.ci_upper).toFixed(0)}%`;
  return `${(100 * r.value).toFixed(0)}% (${r.numerator} of ${r.denominator}; ${ci})`;
}

function ExhibitSide({
  role,
  exhibit,
  file,
}: {
  role: string;
  exhibit: string | null;
  file: EvidenceFile | undefined;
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
      <span className={ws.slotName}>{file ? file.speaker : "Account unavailable"}</span>
      <span className={ws.slotWhere}>
        {file
          ? `${file.n_messages_used.toLocaleString("en-GB")} messages used${
              file.pooled_with.length
                ? ` (pooled with ${file.pooled_with.length} linked account${file.pooled_with.length === 1 ? "" : "s"})`
                : ""
            }, ${file.format} file`
          : "The report has no evidence record"}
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

function Verdict({ r }: { r: ComparisonReport }) {
  const inconclusive = r.decision === "INCONCLUSIVE";
  const sides: [string, QualityReport][] = [
    ["Known side", r.quality_a],
    ["Questioned side", r.quality_b],
  ];
  const reasons = [
    ...(r.abstention_reason ? [reasonText(r.abstention_reason)] : []),
    ...sides
      .filter(([, q]) => !q.sufficient)
      .map(([label, q]) => {
        const w = (q.warnings ?? []).map(warningText).join(" ");
        return `${label}: not enough usable writing.${w ? ` ${w}` : ""}`;
      }),
  ];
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
          Inconclusive: no decision is made
        </p>
        <p className={s.verdictDetail}>
          This is not a result for or against the same writer. Read it as “no answer”, for the reasons below.
        </p>
        <div className={s.reasons}>
          <h3 className={ws.h3}>Why</h3>
          {reasons.length > 0 ? (
            <ul data-testid="ws-reasons">
              {reasons.map((t) => (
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
        {d.title}
      </p>
      <p className={s.verdictDetail}>{d.detail} Writing style is not identity: this never establishes who wrote a text.</p>
      {reasons.length > 0 && (
        <p className={s.verdictDetail}>
          <strong>Note:</strong> {reasons.join(" ")}
        </p>
      )}
    </section>
  );
}

type Bounds = NonNullable<ComparisonReport["log10_lr_bounds"]>;

/** The LR, its ENFSI verbal strength, and the range the validation data support (ELUB). Beyond
 * that range the verbal label is taken at the bound; the value is shown unchanged. */
function LrStatement({ lr, bounds, population }: { lr: number; bounds: Bounds | null; population: string }) {
  const v = verbalStrength(lr, bounds);
  const where =
    bounds?.condition_known_messages != null && bounds.condition_questioned_messages != null
      ? `${bounds.condition_known_messages} known and ${bounds.condition_questioned_messages} questioned messages`
      : "the sizes this calibration serves";
  return (
    <div data-testid="ws-lr" className={s.lr}>
      <p className={s.lrLead}>{lrSentence(lr)}</p>
      <p>
        {enfsiSentence(v.label, lr >= 0, population)} (log10 likelihood ratio {signed(lr)}.) It weighs the writing only;
        it is not the chance that the same person wrote both.
      </p>
      {bounds ? (
        <p className={s.bound} data-testid="ws-lr-bound">
          <span className={s.boundLabel}>Supported by validation data</span>
          log10 LR {signed(bounds.lower)} to {signed(bounds.upper)}
          <span className={s.boundNote}>
            {v.atBound
              ? ` This value is outside that range, so the strength is stated at the bound (${v.label} support); the value beyond it rests on extrapolation.`
              : " This value is inside it."}{" "}
            ELUB method, {bounds.n_same_pairs + bounds.n_diff_pairs} calibration pairs from {bounds.n_authors} authors,{" "}
            {where}.
          </span>
        </p>
      ) : (
        <p className={s.bound} data-testid="ws-lr-bound">
          <span className={s.boundLabel}>Supported by validation data</span>
          unavailable for this report
        </p>
      )}
      <p className={s.scaleSource} data-testid="ws-scale-source">
        Verbal scale: {VERBAL_SCALE_SOURCE}. Bands: {STRENGTH_BANDS.join(", ")}; below a ratio of 2, no support.
      </p>
    </div>
  );
}

function Strength({ r, pooled }: { r: ComparisonReport; pooled: string[] }) {
  const population = r.calibration_population ?? "not named in the report";
  return (
    <section className={s.card} aria-labelledby="strength-h">
      <h2 id="strength-h" className={s.cardLabel}>
        How strong is the evidence
      </h2>
      {isMissing(r.log10_likelihood_ratio) ? (
        <p data-testid="ws-lr">
          <strong>Likelihood ratio: unavailable.</strong>{" "}
          {r.eligibility?.conditions.find((c) => c.withholds?.includes("LIKELIHOOD_RATIO"))?.detail ??
            "No calibrated likelihood ratio was produced for this comparison."}
        </p>
      ) : (
        <LrStatement lr={r.log10_likelihood_ratio} bounds={r.log10_lr_bounds ?? null} population={population} />
      )}
      <dl className={ws.facts}>
        <dt>Calibrated on</dt>
        <dd data-testid="ws-population">{population}</dd>
        <dt>Calibrated score</dt>
        <dd data-testid="ws-calibrated">
          {isMissing(r.calibrated_score)
            ? UNAVAILABLE
            : `${r.calibrated_score.toFixed(3)} (calibrated on ${population})`}
          {pooled.length > 0 && (
            <span className={ws.factNote} data-testid="ws-calibrated-pooled">
              {" "}
              Outside calibrated conditions: the {pooled.join(" and ").toLowerCase()} side
              {pooled.length > 1 ? "s were" : " was"} pooled from linked accounts; the calibration was fitted on single
              accounts.
            </span>
          )}
        </dd>
        {r.components.map((c) => (
          <div key={`${c.name}@${c.version}`} className={s.factPair}>
            <dt>Raw score ({c.name})</dt>
            <dd>
              {c.raw_score === null ? UNAVAILABLE : c.raw_score.toFixed(3)}{" "}
              <span className={ws.factNote}>{SEMANTICS_LABEL[c.score_semantics]}</span>
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function ChecksAndWarnings({ r, status }: { r: ComparisonReport; status: JobStatus | null }) {
  const notes = r.limitations.filter((l) => CHECK_NOTE.test(l));
  const sides: [string, QualityReport][] = [
    ["Known side", r.quality_a],
    ["Questioned side", r.quality_b],
  ];
  const warnings = [
    ...(status?.warnings ?? []),
    ...sides.flatMap(([label, q]) => (q.warnings ?? []).map((w) => `${label}: ${warningText(w)}`)),
  ];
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
        {notes.map((n) => (
          <li key={n} className={ws.check}>
            <span className={ws.dot_todo} aria-hidden="true" />
            <span>{n}</span>
          </li>
        ))}
        {warnings.map((w) => (
          <li key={w} className={ws.check}>
            <span className={ws.dot_problem} aria-hidden="true" />
            <span>
              <span className={ws.srOnly}>Warning: </span>
              {w}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

type Cell = NonNullable<ComparisonReport["mismatch_conditions"]>[number];

function cellTitle(c: Cell): string {
  const axis = CELL_AXIS[c.axis] ?? c.axis;
  const what = c.axis === "register" ? `${axis} (${c.writing_register.replaceAll("_", " ")})` : `${axis}: ${c.cell}`;
  if (c.status === "validated") return `Validated for this condition: ${what}`;
  const why =
    c.status === "no_data" ? "no data" : c.reasons.map((x) => CELL_SHORTFALL[x] ?? x.replaceAll("_", " ")).join("; ");
  return `Not validated for this condition: ${what} (${why})`;
}

/** R7 validation cells this case falls in, each with its own measured rates (schema 1.4). */
function Conditions({ cells }: { cells: Cell[] }) {
  if (!cells.length) return null;
  return (
    <div data-testid="ws-conditions">
      <h3 className={ws.h3}>Conditions of this case</h3>
      <ul className={s.cells}>
        {cells.map((c) => (
          <li key={`${c.axis}-${c.cell}`} className={s.cellItem} data-status={c.status}>
            <p className={s.cellTitle}>{cellTitle(c)}</p>
            {c.status === "no_data" ? (
              <p className={s.small}>No validation pairs exist for this condition.</p>
            ) : (
              <div className={s.tableWrap} tabIndex={0} role="region" aria-label={`${cellTitle(c)}: rates`}>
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
                    {(
                      [
                        ["Same writer", c.same_author],
                        ["Different writers", c.different_author],
                      ] as const
                    ).map(([label, o]) => (
                      <tr key={label}>
                        <th scope="row">{label}</th>
                        {o ? (
                          <>
                            <td>{o.n_authors}</td>
                            <td>{rate(o.supports)}</td>
                            <td>{rate(o.inconclusive)}</td>
                            <td>{rate(o.inconsistent)}</td>
                          </>
                        ) : (
                          <td colSpan={4}>no data</td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </li>
        ))}
      </ul>
      <p className={s.small}>Rates and intervals are this condition’s own, from {cells[0]?.source_analysis}.</p>
    </div>
  );
}

/** T03 (schema 1.5): validation eligibility, one row per condition that applies to this case. */
const CONDITION_LABEL: Record<string, string> = {
  language: "Language",
  writing_register: "Kind of writing",
  genre_declaration: "Declared kind of writing",
  calibration_population: "Calibration population",
  message_counts: "Message counts",
  time_gap: "Time between the sides",
  evidence_quality: "Evidence",
};
export const STATE_LABEL: Record<string, string> = {
  validated: "Validated",
  outside_validated_scope: "Outside validated scope",
  insufficient_validation_data: "Insufficient validation data",
  unknown_case_conditions: "Unknown case conditions",
};
const WITHHELD_LABEL: Record<string, string> = {
  SUPPORTS: "SUPPORTS",
  INCONSISTENT: "INCONSISTENT",
  LIKELIHOOD_RATIO: "the likelihood ratio",
};

function errorRate(e: ErrorRate | null | undefined): string {
  if (!e) return "not measured";
  return `${rate(e.rate)}, ${e.n_authors.toLocaleString("en-GB")} authors`;
}

function EligibilityRow({ c }: { c: ConditionEligibility }) {
  const measured = c.false_supports || c.false_inconsistent;
  const withheld = c.withholds ?? [];
  return (
    <li className={s.cellItem} data-testid={`ws-elig-${c.condition}`} data-state={c.state}>
      <p className={s.cellTitle}>
        {CONDITION_LABEL[c.condition] ?? c.condition}: {STATE_LABEL[c.state] ?? c.state}
      </p>
      <p className={s.small}>
        {c.detail}
        {withheld.length > 0 && (
          <>
            {" "}
            <strong>Not given: {withheld.map((w) => WITHHELD_LABEL[w] ?? w).join(", ")}.</strong>
          </>
        )}
      </p>
      {measured && (
        <p className={s.small}>
          False SUPPORTS (different writers): {errorRate(c.false_supports)}. False INCONSISTENT (same writer):{" "}
          {errorRate(c.false_inconsistent)}.
        </p>
      )}
      <p className={s.small}>Source: {c.source ? <code>{c.source}</code> : "none recorded"}</p>
    </li>
  );
}

function EligibilityCard({ r }: { r: ComparisonReport }) {
  const el = r.eligibility;
  return (
    <section className={s.card} aria-labelledby="elig-h" data-testid="ws-eligibility">
      <h2 id="elig-h" className={s.cardLabel}>
        Validation eligibility
      </h2>
      {!el ? (
        <p className={s.small} data-testid="ws-eligibility-unrecorded">
          Not recorded: this report (format {r.schema_version}) predates the per-condition eligibility record, so which
          conditions of this case were validated is unknown.
        </p>
      ) : (
        <>
          {!el.coverage_metadata && (
            <p className={s.small} data-testid="ws-eligibility-legacy">
              <strong>Coverage unknown.</strong> The model profile was built before validation coverage by condition was
              recorded.
            </p>
          )}
          {el.conditions.length === 0 ? (
            <p className={s.small}>No condition was assessed: the input did not pass the quality gate.</p>
          ) : (
            <ul className={s.cells}>
              {el.conditions.map((c) => (
                <EligibilityRow key={`${c.condition}-${c.reason}`} c={c} />
              ))}
            </ul>
          )}
          <p className={s.small}>
            Rates are validation pairs with 95% intervals, counted by distinct authors. A condition that is not validated
            withholds the result it does not support.
          </p>
        </>
      )}
    </section>
  );
}

function SampleSizes({ r, response }: { r: ComparisonReport; response: ReportResponse }) {
  const ev = response.evidence;
  const pooled = pooledSides(ev);
  const cv: CaseValidation | null | undefined = r.case_validation;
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
                ["Known", ev?.file_a, r.quality_a],
                ["Questioned", ev?.file_b, r.quality_b],
              ] as const
            ).map(([label, f, q]) => (
              <tr key={label}>
                <th scope="row">{label}</th>
                <td>{num(f?.n_messages_used)}</td>
                <td>{num(q.eligible_messages)}</td>
                <td>{num(q.total_tokens)}</td>
                <td>{num(q.n_windows)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <h3 className={ws.h3}>How the method did on similar validation cases</h3>
      {cv ? (
        <div data-testid="ws-validation">
          <p className={s.small}>
            {cv.writing_register.replaceAll("_", " ")} validation pairs with {cv.condition_known_messages} known and{" "}
            {cv.condition_questioned_messages} questioned messages (this case: {cv.case_known_messages} and{" "}
            {cv.case_questioned_messages}). Calibrated on {cv.calibration_population}. Run{" "}
            <code>{cv.validated_run}</code>.
          </p>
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
                {(
                  [
                    ["Same writer", cv.same_author],
                    ["Different writers", cv.different_author],
                  ] as const
                ).map(([label, o]) => (
                  <tr key={label}>
                    <th scope="row">{label}</th>
                    <td>{o.n_authors}</td>
                    <td>{o.n_pairs}</td>
                    <td>{rate(o.supports)}</td>
                    <td>{rate(o.inconclusive)}</td>
                    <td>{rate(o.inconsistent)}</td>
                    <td>{rate(o.misleading_lr)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className={s.small} data-testid="ws-cllr">
            Intervals are 95%. Cllr {isMissing(cv.cllr) ? UNAVAILABLE : `${cv.cllr.toFixed(2)} bits`} (0 is perfect, 1
            tells you nothing)
            {!isMissing(cv.cllr_min) && !isMissing(cv.cllr_cal)
              ? `: ${cv.cllr_min.toFixed(2)} from discrimination (Cllr_min), ${cv.cllr_cal.toFixed(2)} from calibration (Cllr_cal).`
              : "."}{" "}
            {cv.note}
          </p>
        </div>
      ) : (
        <p className={s.small} data-testid="ws-validation">
          Unavailable: no validation results match this comparison’s conditions.
        </p>
      )}
      <Conditions cells={r.mismatch_conditions ?? []} />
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
            <ExhibitSide role="Questioned writing" exhibit={questionedExhibit} file={ev?.file_b} />
            <span>consistent with the writer of</span>
            <ExhibitSide role="Known writing" exhibit={knownExhibit} file={ev?.file_a} />
            <span>or with someone else?</span>
          </p>
          <p className={ws.questionNote}>Ryuzaki compares writing style. It doesn’t identify who wrote something.</p>
          <PooledSides ev={ev} />
        </section>

        <Verdict r={r} />

        <div className={s.columns}>
          <Strength r={r} pooled={pooledSides(ev)} />
          <ChecksAndWarnings r={r} status={status} />
        </div>

        <EligibilityCard r={r} />

        <SampleSizes r={r} response={response} />

        <section className={s.card} aria-labelledby="limits-h">
          <h2 id="limits-h" className={s.cardLabel}>
            Limits of this method
          </h2>
          <ul className={s.list}>
            {r.limitations
              .filter((l) => !CHECK_NOTE.test(l))
              .map((l) => (
                <li key={l}>{l}</li>
              ))}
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
              {Object.entries(r.model_versions)
                .filter(([k]) => k !== "scorer")
                .map(([k, v]) => (
                  <div key={k} className={s.factPair}>
                    <dt>{k.charAt(0).toUpperCase() + k.slice(1)} version</dt>
                    <dd>{v}</dd>
                  </div>
                ))}
              <dt>Report format</dt>
              <dd>version {r.schema_version}</dd>
              <dt>Code version</dt>
              <dd>{response.code_version ?? UNAVAILABLE}</dd>
              <dt>Known file SHA-256</dt>
              <dd className={ws.hash}>{ev?.file_a.sha256 ?? UNAVAILABLE}</dd>
              <dt>Questioned file SHA-256</dt>
              <dd className={ws.hash}>{ev?.file_b.sha256 ?? UNAVAILABLE}</dd>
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
