// Report wording and number formatting for the web views (T04). This mirrors
// apps/api/textstyle_api/report_format.py line for line, which the printable report uses.
// `materialFacts` lists each piece of material information as [key, text]; the views mark the
// element holding a fact with data-fact="<key>". The parity tests check this module and the pages
// against tests/fixtures/synthetic_only/report_parity/ (generated from the Python side).
// Presentation only: nothing here computes or changes a number; a missing value says so.
import type { ComparisonReport, ReportResponse, ValidatedRate } from "./api/types";
import { BASIS_TEXT } from "./aliases";
import {
  CELL_AXIS,
  CELL_SHORTFALL,
  SEMANTICS_LABEL,
  STRENGTH_BANDS,
  VERBAL_SCALE_SOURCE,
  WARNING_TEXT,
  enfsiSentence,
  verbalStrength,
} from "./semantics";

export type Fact = [string, string];
type Evidence = NonNullable<ReportResponse["evidence"]>;
type EvidenceFile = Evidence["file_a"];
type PooledAccount = EvidenceFile["pooled_with"][number];
type Bounds = NonNullable<ComparisonReport["log10_lr_bounds"]>;
type Condition = NonNullable<ComparisonReport["eligibility"]>["conditions"][number];
type ErrorRate = Condition["false_supports"];
type Validation = NonNullable<ComparisonReport["case_validation"]>;
type Cell = NonNullable<ComparisonReport["mismatch_conditions"]>[number];

export const UNAVAILABLE = "unavailable";

export const DECISION_TITLE: Record<string, string> = {
  SUPPORTS: "Evidence supports common authorship",
  INCONSISTENT: "Evidence inconsistent with common authorship",
  INCONCLUSIVE: "Inconclusive: no decision is made",
};

/** Plain wording for the API's abstention reasons; unknown codes are shown as sent. */
export const REASON_TEXT: Record<string, string> = {
  insufficient_input: "One or both sides have too little usable writing.",
  insufficient_known_text: "The known side has fewer messages than the calibration needs.",
  insufficient_questioned_text: "The questioned side has fewer messages than the calibration needs.",
  register_mismatch: "The two sides are different kinds of writing, so their styles can’t be compared fairly.",
  possible_ai_assisted_text: "One side may be written or polished by AI, which can make different people look alike.",
  no_calibration_population: "There is no calibration for this kind of writing.",
  no_score: "The model couldn’t produce a score for these messages.",
  evidence_between_thresholds:
    "The result falls between the thresholds set on validation data, so it is too close to call.",
  no_validated_decision_policy: "This model profile has no validated decision rule (it is the placeholder model).",
  not_validated_register:
    "This kind of writing has not been validated, so no decision is made. The likelihood ratio is shown with the range the validation data support.",
  time_gap_not_validated:
    "The time between the two sides is not validated for an “inconsistent” result: at a gap like this one, validation either found the method wrongly separated the same person too often or had too little data to tell, so an “inconsistent” result is not given.",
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
  same_conversation_not_validated:
    "The known and questioned writing come from the same conversation. Different writers in one conversation were not validated for a “supports” result on this route, so no decision in that direction is given. The likelihood ratio is shown.",
  conversation_separation_unknown:
    "Whether the known and questioned writing come from separate conversations could not be checked. Different writers in one conversation were not validated for a “supports” result on this route, so no decision in that direction is given. The likelihood ratio is shown.",
};

export const CONDITION_LABEL: Record<string, string> = {
  language: "Language",
  writing_register: "Kind of writing",
  genre_declaration: "Declared kind of writing",
  calibration_population: "Calibration population",
  message_counts: "Message counts",
  time_gap: "Time between the sides",
  evidence_quality: "Evidence",
  conversation: "Conversation",
};
export const STATE_LABEL: Record<string, string> = {
  validated: "Validated",
  outside_validated_scope: "Outside validated scope",
  insufficient_validation_data: "Insufficient validation data",
  unknown_case_conditions: "Unknown case conditions",
};
export const WITHHELD_LABEL: Record<string, string> = {
  SUPPORTS: "SUPPORTS",
  INCONSISTENT: "INCONSISTENT",
  LIKELIHOOD_RATIO: "the likelihood ratio",
};
export const REVIEW_VIA: Record<string, string> = {
  workspace_review: "reviewed by the examiner before comparing",
  spec_confirmation: "reviewed by the examiner as part of the confirmed specification",
};
export const OUTCOME_ROWS = [
  ["same_author", "Same writer"],
  ["different_author", "Different writers"],
] as const;
export const OUTCOME_COLS = ["supports", "inconclusive", "inconsistent", "misleading_lr"] as const;

/** Every wording table, compared with the Python tables by the parity tests. */
export const LABEL_TABLES: Record<string, Record<string, string>> = {
  decision: DECISION_TITLE,
  reason: REASON_TEXT,
  semantics: SEMANTICS_LABEL,
  condition: CONDITION_LABEL,
  state: STATE_LABEL,
  withheld: WITHHELD_LABEL,
  cell_axis: CELL_AXIS,
  cell_shortfall: CELL_SHORTFALL,
  basis: BASIS_TEXT,
  review_via: REVIEW_VIA,
  warning: WARNING_TEXT,
};

const label = (table: Record<string, string>, code: string) =>
  Object.hasOwn(table, code) ? (table[code] ?? code) : code;

// --- numbers ---------------------------------------------------------------------------------

export const fixed = (v: number, digits: number) => v.toFixed(digits);
export const grouped = (n: number) => n.toLocaleString("en-GB", { maximumFractionDigits: 0 });
export const num = (v: number | null | undefined) => (v == null ? UNAVAILABLE : grouped(v));

/** Two decimals with a true minus sign and no plus sign, e.g. "−1.47" and "1.14". */
export const signed = (v: number) => `${v < 0 ? "−" : ""}${fixed(Math.abs(v), 2)}`;

/** From a ratio of 10^15 on, the ratio is written as "m × 10^e" (computed from the log, so it
 * never overflows); a float carries no more exact integer digits than that anyway. */
export const SCIENTIFIC_FROM = 15;

export function times(log10Lr: number): string {
  const a = Math.abs(log10Lr);
  if (a >= SCIENTIFIC_FROM) {
    let e = Math.floor(a);
    let m = fixed(Math.pow(10, a - e), 1);
    if (m === "10.0") [e, m] = [e + 1, "1.0"];
    return `${m} × 10^${grouped(e)}`;
  }
  const ratio = Math.pow(10, a);
  return ratio >= 100 ? grouped(Number(fixed(ratio, 0))) : fixed(ratio, 1);
}

export function rate(r: ValidatedRate): string {
  if (r.value == null) return UNAVAILABLE;
  const ci =
    r.ci_lower == null || r.ci_upper == null
      ? "no interval"
      : `95% CI ${fixed(100 * r.ci_lower, 0)}–${fixed(100 * r.ci_upper, 0)}%`;
  return `${fixed(100 * r.value, 0)}% (${grouped(r.numerator)} of ${grouped(r.denominator)}; ${ci})`;
}

export function errorRate(e: ErrorRate | undefined): string {
  if (!e) return "not measured";
  return `${rate(e.rate)}, ${grouped(e.n_authors)} distinct authors`;
}

// --- likelihood ratio ------------------------------------------------------------------------

export function lrSentence(log10Lr: number): string {
  const t = times(log10Lr);
  return log10Lr >= 0
    ? `The writing is about ${t} times more likely if the same person wrote both sides than if someone else from the reference population wrote the questioned side.`
    : `The writing is about ${t} times more likely if different people wrote the two sides than if the same person wrote both.`;
}

export const scaleText = () =>
  `Verbal scale: ${VERBAL_SCALE_SOURCE}. Bands: ${STRENGTH_BANDS.join(", ")}; below a ratio of 2, no support.`;

export function boundPosition(log10Lr: number, b: Bounds): string {
  const v = verbalStrength(log10Lr, b);
  return v.atBound
    ? `This value is outside that range, so the strength is stated at the bound (${v.label} support); the value beyond it rests on extrapolation.`
    : "This value is inside it.";
}

export function boundBasis(b: Bounds): string {
  const where =
    b.condition_known_messages != null && b.condition_questioned_messages != null
      ? `${b.condition_known_messages} known and ${b.condition_questioned_messages} questioned messages`
      : "the sizes this calibration serves";
  return (
    `ELUB method, ${grouped(b.n_same_pairs + b.n_diff_pairs)} calibration pairs ` +
    `(${grouped(b.n_same_pairs)} same-author, ${grouped(b.n_diff_pairs)} different-author) ` +
    `from ${grouped(b.n_authors)} distinct authors, ${where}; source ${b.source_run}.`
  );
}

export const boundsRange = (b: Bounds) => `log10 LR ${signed(b.lower)} to ${signed(b.upper)}`;

// --- sections --------------------------------------------------------------------------------

export const population = (r: ComparisonReport) => r.calibration_population || "not named (no calibrated result)";

function propositions(r: ComparisonReport): Fact[] {
  return [
    ["propositions.h1", "H1: the known writing (A) and the questioned writing (B) were written by the same person."],
    [
      "propositions.h2",
      r.calibration_population
        ? `H2: the questioned writing (B) was written by a different person from the reference population: ${r.calibration_population}.`
        : "H2: the questioned writing (B) was written by a different person; no reference population is named (no calibrated result).",
    ],
  ];
}

export function decisionFacts(r: ComparisonReport): Fact[] {
  const out: Fact[] = [["decision", label(DECISION_TITLE, r.decision)]];
  if (r.abstention_reason) out.push(["reason", label(REASON_TEXT, r.abstention_reason)]);
  return out;
}

export function lrFacts(r: ComparisonReport): Fact[] {
  const lr = r.log10_likelihood_ratio;
  if (lr == null) {
    const withheld =
      (r.eligibility?.conditions ?? []).find((c) => (c.withholds ?? []).includes("LIKELIHOOD_RATIO"))?.detail ??
      "No calibrated likelihood ratio was produced for this comparison.";
    return [
      ["lr", "Likelihood ratio: unavailable."],
      ["lr.withheld", withheld],
    ];
  }
  const b = r.log10_lr_bounds ?? null;
  const v = verbalStrength(lr, b);
  const out: Fact[] = [
    ["lr", `log10 likelihood ratio ${signed(lr)}`],
    ["lr.sentence", lrSentence(lr)],
    ["lr.verbal", enfsiSentence(v.label, lr >= 0, population(r))],
  ];
  if (!b) out.push(["lr.bounds", "unavailable for this report"]);
  else
    out.push(["lr.bounds", boundsRange(b)], ["lr.bounds.position", boundPosition(lr, b)], ["lr.bounds.basis", boundBasis(b)]);
  out.push(["lr.scale", scaleText()]);
  return out;
}

function scoreFacts(r: ComparisonReport): Fact[] {
  const cal = r.calibrated_score == null ? UNAVAILABLE : `${fixed(r.calibrated_score, 3)} (calibrated on ${population(r)})`;
  return [
    ["population", population(r)],
    ["calibrated_score", cal],
    ...r.components.map((c, i): Fact => {
      const raw = c.raw_score == null ? UNAVAILABLE : fixed(c.raw_score, 3);
      return [`component.${i}`, `${c.name} (${c.version}): raw ${raw}, ${label(SEMANTICS_LABEL, c.score_semantics)}`];
    }),
  ];
}

function conditionFacts(i: number, c: Condition): Fact[] {
  const k = `elig.${i}`;
  const withheld = c.withholds ?? [];
  const out: Fact[] = [
    [`${k}.state`, `${label(CONDITION_LABEL, c.condition)}: ${label(STATE_LABEL, c.state)}`],
    [`${k}.detail`, c.detail],
  ];
  if (withheld.length) out.push([`${k}.withheld`, `Not given: ${withheld.map((w) => label(WITHHELD_LABEL, w)).join(", ")}.`]);
  if (c.false_supports || c.false_inconsistent)
    out.push([
      `${k}.rates`,
      `False SUPPORTS (different writers): ${errorRate(c.false_supports)}. ` +
        `False INCONSISTENT (same writer): ${errorRate(c.false_inconsistent)}.`,
    ]);
  out.push([`${k}.source`, `Source: ${c.source || "none recorded"}`]);
  return out;
}

export function eligibilityFacts(r: ComparisonReport): Fact[] {
  const el = r.eligibility;
  if (!el)
    return [
      [
        "eligibility",
        `Not recorded: this report (format ${r.schema_version}) predates the per-condition eligibility record, so which conditions of this case were validated is unknown.`,
      ],
    ];
  const out: Fact[] = [];
  if (!el.coverage_metadata)
    out.push([
      "eligibility.coverage",
      "Coverage unknown. The model profile was built before validation coverage by condition was recorded.",
    ]);
  if (!el.conditions.length) out.push(["eligibility", "No condition was assessed: the input did not pass the quality gate."]);
  el.conditions.forEach((c, i) => out.push(...conditionFacts(i, c)));
  const g = el.genre_check;
  if (g)
    out.push([
      "genre_check",
      `Declared: ${g.declared || "not declared"}. Automatic check: ${g.detected_known} (known), ` +
        `${g.detected_questioned} (questioned). Challenged: ${g.challenged ? "yes" : "no"}. ` +
        `Confirmed by the examiner: ${g.confirmed ? "yes" : "no"}.`,
    ]);
  return out;
}

export function validationFacts(cv: Validation | null | undefined): Fact[] {
  if (!cv) return [["validation", "Unavailable: no validation results match this comparison’s conditions."]];
  const out: Fact[] = [
    [
      "validation.condition",
      `${cv.writing_register.replaceAll("_", " ")} validation pairs with ${cv.condition_known_messages} known and ` +
        `${cv.condition_questioned_messages} questioned messages (this case: ${cv.case_known_messages} and ` +
        `${cv.case_questioned_messages}). Calibrated on ${cv.calibration_population}. Run ${cv.validated_run}.`,
    ],
  ];
  for (const [side] of OUTCOME_ROWS) {
    const o = cv[side];
    out.push([`validation.${side}.n_authors`, grouped(o.n_authors)], [`validation.${side}.n_pairs`, grouped(o.n_pairs)]);
    for (const col of OUTCOME_COLS) out.push([`validation.${side}.${col}`, rate(o[col])]);
  }
  const cllr = cv.cllr == null ? UNAVAILABLE : `${fixed(cv.cllr, 2)} bits`;
  const split =
    cv.cllr_min != null && cv.cllr_cal != null
      ? `: ${fixed(cv.cllr_min, 2)} from discrimination (Cllr_min), ${fixed(cv.cllr_cal, 2)} from calibration (Cllr_cal).`
      : ".";
  out.push(["validation.cllr", `Cllr ${cllr} (0 is perfect, 1 tells you nothing)${split}`]);
  if (cv.note) out.push(["validation.note", cv.note]);
  return out;
}

/** True for a report format older than `than`; an unreadable version counts as older. */
export function schemaBefore(version: string, than: [number, number]): boolean {
  const m = /^(\d+)\.(\d+)(\.|$)/.exec(version);
  if (!m) return true;
  const major = Number(m[1]);
  const minor = Number(m[2]);
  return major < than[0] || (major === than[0] && minor < than[1]);
}

export function cellTitle(c: Cell): string {
  const axis = label(CELL_AXIS, c.axis);
  const what = c.axis === "register" ? `${axis} (${c.writing_register.replaceAll("_", " ")})` : `${axis}: ${c.cell}`;
  if (c.status === "validated") return `Validated for this condition: ${what}`;
  const why =
    c.status === "no_data"
      ? "no data"
      : c.reasons.map((x) => (Object.hasOwn(CELL_SHORTFALL, x) ? (CELL_SHORTFALL[x] ?? x) : x.replaceAll("_", " "))).join("; ");
  return `Not validated for this condition: ${what} (${why})`;
}

export function cellFacts(r: ComparisonReport): Fact[] {
  const cells = r.mismatch_conditions;
  if (cells == null) {
    if (!schemaBefore(r.schema_version, [1, 4])) return [];
    return [["cells", `Not recorded: this report (format ${r.schema_version}) predates the per-condition validation cells.`]];
  }
  const out: Fact[] = [];
  cells.forEach((c, i) => {
    const k = `cell.${i}`;
    out.push([`${k}.title`, cellTitle(c)]);
    if (c.status === "no_data") {
      out.push([`${k}.data`, "No validation pairs exist for this condition."], [`${k}.source`, `Source: ${c.source_analysis}`]);
      return;
    }
    for (const [side] of OUTCOME_ROWS) {
      const o = c[side];
      if (!o) {
        out.push([`${k}.${side}`, "no data"]);
        continue;
      }
      out.push([`${k}.${side}.n_authors`, grouped(o.n_authors)]);
      for (const col of ["supports", "inconclusive", "inconsistent"] as const) out.push([`${k}.${side}.${col}`, rate(o[col])]);
    }
    out.push([`${k}.source`, `Source: ${c.source_analysis}`]);
  });
  return out;
}

export function pooledText(p: PooledAccount): string {
  const dups = p.n_duplicates_removed;
  const removed = dups ? `; ${grouped(dups)} repeated message${dups === 1 ? "" : "s"} removed` : "";
  const where = p.file_id ? ` in ${p.file_id}` : "";
  const basis = p.link_basis ? BASIS_TEXT[p.link_basis] : "not recorded";
  return `${p.speaker}${where}: ${grouped(p.n_messages_used)} messages, file SHA-256 ${p.sha256}, link basis: ${basis}${removed}`;
}

function sideFacts(side: string, f: EvidenceFile): Fact[] {
  return [
    [`evidence.${side}.account`, f.speaker],
    [`evidence.${side}.sha256`, f.sha256],
    [`evidence.${side}.messages`, grouped(f.n_messages_used)],
    ...f.pooled_with.map((p, j): Fact => [`evidence.${side}.pooled.${j}`, pooledText(p)]),
  ];
}

function checksFacts(ev: Evidence): Fact[] {
  const q = ev.evidence_quality;
  const rv = ev.evidence_review ?? null;
  if (!q) return [["checks", "Evidence checks: not recorded for this comparison."]];
  const reviewText = rv == null ? "not reviewed by the examiner" : label(REVIEW_VIA, rv.via);
  const status = q.issues.length ? reviewText : "no issues found";
  const reviewed = new Set<string>(rv?.reviewed ?? []);
  const issueState = (code: string, severity: string) => {
    if (reviewed.has(code)) return "reviewed";
    return severity === "info" ? "for information" : "needs review, not reviewed";
  };
  return [
    ["checks", `Evidence checks (${q.checks_version}, SHA-256 ${q.checks_sha256}): ${status}.`],
    ...q.issues.map(
      (issue, i): Fact => [
        `checks.${i}`,
        `${issue.message} ${issue.effect_text} (${issue.code}; ${issueState(issue.code, issue.severity)})`,
      ],
    ),
    ["checks.limits", q.limits],
  ];
}

function evidenceFacts(ev: ReportResponse["evidence"]): Fact[] {
  if (!ev) return [["evidence", "Evidence identification unavailable for this report."]];
  const out = [...sideFacts("known", ev.file_a), ...sideFacts("questioned", ev.file_b)];
  const declared = ev.declared_register
    ? `declared by the examiner as ${ev.declared_register}`
    : "not declared (detected automatically)";
  out.push(["evidence.genre", `Kind of writing: ${declared}.`]);
  if (ev.genre_confirmed)
    out.push([
      "evidence.genre_confirmed",
      `The examiner confirmed the declared kind of writing (${ev.genre_confirmed}) for this comparison.`,
    ]);
  const spec = ev.spec_id
    ? `${ev.spec_id} (SHA-256 ${ev.spec_sha256 || UNAVAILABLE}), confirmed by the examiner`
    : "none recorded: a direct comparison of uploaded files, or a comparison from before specifications were recorded";
  out.push(["spec", `Comparison specification: ${spec}.`]);
  if (ev.screening_id) out.push(["spec.screening", `Pair picked from exploratory screen ${ev.screening_id}.`]);
  return [...out, ...checksFacts(ev)];
}

function sizeFacts(r: ComparisonReport): Fact[] {
  const out: Fact[] = [];
  for (const [side, sideLabel, q] of [
    ["known", "Known side", r.quality_a],
    ["questioned", "Questioned side", r.quality_b],
  ] as const) {
    out.push(
      [`sizes.${side}.usable`, grouped(q.eligible_messages)],
      [`sizes.${side}.words`, grouped(q.total_tokens)],
      [`sizes.${side}.windows`, grouped(q.n_windows)],
    );
    (q.warnings ?? []).forEach((w, i) => out.push([`warning.${side}.${i}`, `${sideLabel}: ${label(WARNING_TEXT, w)}`]));
  }
  return out;
}

function versionFacts(r: ComparisonReport): Fact[] {
  const entries = Object.entries(r.model_versions).sort(([a], [b]) => Number(a > b) - Number(a < b)); // code-point order, as Python's sorted()
  return [...entries.map(([k, v]): Fact => [`version.${k}`, v]), ["schema_version", r.schema_version]];
}

/** Every piece of material information in the report, as the views must show it. */
export function materialFacts(res: Pick<ReportResponse, "report" | "evidence">): Fact[] {
  const r = res.report;
  return [
    ...propositions(r),
    ...decisionFacts(r),
    ...lrFacts(r),
    ...scoreFacts(r),
    ...eligibilityFacts(r),
    ...validationFacts(r.case_validation),
    ...cellFacts(r),
    ...evidenceFacts(res.evidence ?? null),
    ...sizeFacts(r),
    ...versionFacts(r),
    ...r.limitations.map((x, i): Fact => [`limitation.${i}`, x]),
  ];
}

/** The part of the material facts the Bench summary shows (BenchResult): the same keys and
 * wording as the report, for the decision's reason, the LR and its bound, the population, the
 * conditions not validated and the validation error rates with their authors. */
export function benchFacts(r: ComparisonReport): Fact[] {
  return [
    ...decisionFacts(r),
    ...lrFacts(r),
    ["population", population(r)],
    ...(r.eligibility ? eligibilityFacts(r) : []),
    ...validationFacts(r.case_validation),
    ...(r.mismatch_conditions ? cellFacts(r) : []),
  ];
}
