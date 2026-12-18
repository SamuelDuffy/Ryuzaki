// Workspace report view against a stubbed API (Playwright route interception).
// Every body here is synthetic test data shaped like the API contract, not a result.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page, type Route } from "@playwright/test";
import type { ReportResponse } from "../lib/api/types";
import { LABEL_TABLES, materialFacts, times, type Fact } from "../lib/reportFormat";
import { STRENGTH_BANDS, VERBAL_SCALE_SOURCE } from "../lib/semantics";

/** CORS for the page's own origin (the app and the API run on different ports). */
function cors(route: Route) {
  return {
    "Access-Control-Allow-Origin": route.request().headers()["origin"] ?? "http://127.0.0.1:3107",
    "Access-Control-Allow-Credentials": "true",
    "Access-Control-Allow-Methods": "GET, POST, DELETE",
  };
}

function json(route: Route, status: number, body: unknown) {
  return route.fulfill({ status, contentType: "application/json", headers: cors(route), body: JSON.stringify(body) });
}

const quality = (sufficient: boolean, warnings: string[] = []) => ({
  eligible_messages: sufficient ? 40 : 3,
  total_tokens: sufficient ? 400 : 12,
  n_windows: sufficient ? 4 : 0,
  languages: {},
  excluded_reason_counts: {},
  warnings,
  sufficient,
  n_total_messages: 40,
  unique_words: null,
  n_conversations: 1,
  time_span_seconds: 600,
});

const rate = (numerator: number, denominator: number) => ({
  value: numerator / denominator,
  ci_lower: 0.1,
  ci_upper: 0.9,
  numerator,
  denominator,
});

const outcome = (n_authors: number) => ({
  n_authors,
  n_pairs: 20,
  supports: rate(10, 20),
  inconclusive: rate(6, 20),
  inconsistent: rate(4, 20),
  misleading_lr: rate(2, 20),
});

const evidence = {
  file_a: { sha256: "ab".repeat(32), n_bytes: 900, format: "whatsapp", speaker: "Dee", n_messages_used: 40, pooled_with: [] },
  file_b: { sha256: "cd".repeat(32), n_bytes: 400, format: "whatsapp", speaker: "M", n_messages_used: 12, pooled_with: [] },
  declared_register: null,
};

const status = (job_id: string, s: string) => ({
  job_id,
  status: s,
  stages_completed: [],
  model_profile: "luar",
  model_version: "profile-luar:profile-luar-test:luar@synthetic",
  created_at: "2026-11-29T10:00:00Z",
  expires_at: "2026-11-29T11:00:00Z",
  warnings: [],
});

function reportBody(job_id: string, s: string, report: Record<string, unknown>, ev: unknown = evidence) {
  return {
    job_id,
    status: s,
    generated_at: "2026-11-29T10:00:00Z",
    deletion_deadline: "2026-11-29T11:00:00Z",
    evidence: ev,
    report_sha256: "ef".repeat(32),
    audit_entry_sha256: "12".repeat(32),
    code_version: "synthetic-code",
    report: {
      schema_version: "1.3",
      components: [],
      quality_a: quality(true),
      quality_b: quality(true),
      model_versions: { scorer: "profile-luar:profile-luar-test:luar@synthetic", parser: "parser-synthetic" },
      ...report,
    },
  };
}

/** Stub one job: the status is SCORING on the first poll, then the terminal state. */
async function stubJob(
  page: Page,
  job_id: string,
  terminal: string,
  report: Record<string, unknown>,
  ev: unknown = evidence,
) {
  const seen: string[] = [];
  let polls = 0;
  await page.route("**/v1/**", (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    seen.push(`${req.method()} ${path}`);
    if (req.method() === "OPTIONS") return route.fulfill({ status: 204, headers: cors(route) });
    if (path === `/v1/comparisons/${job_id}` && req.method() === "GET")
      return json(route, 200, status(job_id, polls++ === 0 ? "SCORING" : terminal));
    if (path === `/v1/comparisons/${job_id}` && req.method() === "DELETE")
      return route.fulfill({ status: 204, headers: cors(route) });
    if (path === `/v1/comparisons/${job_id}/report`) return json(route, 200, reportBody(job_id, terminal, report, ev));
    return route.fulfill({ status: 404, headers: cors(route), body: "{}" });
  });
  return seen;
}

test("workspace report: SUPPORTS shows the question, plain-words LR, population and sizes", async ({ page }) => {
  const seen = await stubJob(page, "job-sup", "COMPLETED", {
    decision: "SUPPORTS",
    abstention_reason: null,
    components: [{ name: "luar", version: "synthetic", raw_score: 0.812, score_semantics: "uncalibrated_similarity", n_windows: 4, n_messages: 52 }],
    calibrated_score: null,
    log10_likelihood_ratio: 2.07,
    calibration_population: "synthetic SMS population",
    limitations: [
      "Writing-style consistency is not identity: a result never establishes who wrote a text.",
      "Register gate: known=sms, questioned=sms, distance=0.10 (mismatch at >= 0.5).",
    ],
    case_validation: {
      writing_register: "sms",
      calibration_population: "synthetic SMS population",
      validated_run: "run-synthetic",
      condition_known_messages: 40,
      condition_questioned_messages: 10,
      case_known_messages: 40,
      case_questioned_messages: 12,
      same_author: outcome(17),
      different_author: outcome(23),
      cllr: null,
      note: "Synthetic note.",
    },
  });
  await page.goto("/report/job-sup?known=E7&questioned=E8");

  const decision = page.getByTestId("ws-decision");
  await expect(decision).toContainText("Evidence supports common authorship");
  await expect(decision).not.toContainText("Inconclusive");

  const question = page.getByTestId("ws-question");
  await expect(question).toContainText("E8");
  await expect(question).toContainText("E7");
  await expect(question).toContainText("Dee");
  await expect(question).toContainText("12 messages used");

  // 10^2.07 = 117.49...; the wording, strength and population all come from the response.
  const lr = page.getByTestId("ws-lr");
  await expect(lr).toContainText("about 117 times more likely if the same person wrote both sides");
  await expect(lr).toContainText("moderately strong");
  await expect(lr).toContainText("2.07");
  await expect(page.getByTestId("ws-population")).toHaveText("synthetic SMS population");
  await expect(page.getByTestId("ws-calibrated")).toHaveText("unavailable");
  await expect(page.getByText("uncalibrated similarity (not a probability)")).toBeVisible();

  await expect(page.getByTestId("ws-checks")).toContainText("Register gate: known=sms");
  await expect(page.getByTestId("ws-validation")).toContainText("Cllr unavailable");
  const sameRow = page.getByTestId("ws-validation").getByRole("row", { name: /Same writer/ });
  await expect(sameRow.getByRole("cell").first()).toHaveText("17");
  await expect(page.getByTestId("ws-sizes").getByRole("row", { name: /Known/ })).toContainText("40");

  const record = page.getByTestId("ws-record");
  await expect(record.locator("dt:has-text('Model profile') + dd")).toHaveText("luar");
  await expect(record.locator("dt:has-text('Model version') + dd")).toHaveText("profile-luar:profile-luar-test:luar@synthetic");
  await expect(page.getByTestId("ws-deadline")).toContainText("Deleted automatically on");
  await expect(page.getByRole("link", { name: "Back to the case" })).toHaveAttribute("href", "/workspace");
  expect(seen.filter((x) => x === "GET /v1/comparisons/job-sup").length).toBeGreaterThanOrEqual(2);

  await page.getByRole("button", { name: "Delete report now" }).click();
  await page.getByRole("button", { name: "Yes, delete permanently" }).click();
  await expect(page.getByText("Report deleted.")).toBeVisible();
  expect(seen).toContain("DELETE /v1/comparisons/job-sup");
});

test("workspace report: INCONCLUSIVE looks different and gives its reasons", async ({ page }) => {
  await stubJob(page, "job-inc", "INCONCLUSIVE", {
    decision: "INCONCLUSIVE",
    abstention_reason: "register_mismatch",
    calibrated_score: null,
    log10_likelihood_ratio: null,
    calibration_population: null,
    quality_b: quality(false, ["very_few_messages"]),
    limitations: ["Writing-style consistency is not identity: a result never establishes who wrote a text."],
    case_validation: null,
  });
  await page.goto("/report/job-inc?known=E7&questioned=not-an-exhibit");

  const decision = page.getByTestId("ws-decision");
  await expect(decision).toContainText("Inconclusive: no decision is made");
  await expect(decision).not.toContainText("supports common authorship");
  const reasons = page.getByTestId("ws-reasons");
  await expect(reasons).toContainText("different kinds of writing");
  await expect(reasons).toContainText("Questioned side: not enough usable writing.");
  await expect(reasons).toContainText("Very few messages");

  await expect(page.getByTestId("ws-lr")).toContainText("Likelihood ratio: unavailable.");
  await expect(page.getByTestId("ws-population")).toHaveText("not named (no calibrated result)");
  await expect(page.getByTestId("ws-validation")).toContainText("Unavailable");
  // An exhibit id that isn't one is dropped, never echoed.
  await expect(page.getByTestId("ws-question")).not.toContainText("not-an-exhibit");
  await expect(page.getByTestId("ws-question")).toContainText("E7");
});

test("workspace report: a job that ended without a report says so", async ({ page }) => {
  await stubJob(page, "job-fail", "FAILED_PERMANENT", {});
  await page.goto("/report/job-fail");
  await expect(page.getByRole("main").getByRole("alert")).toContainText("ended without a report (status FAILED_PERMANENT)");
});

const INCONCLUSIVE = {
  decision: "INCONCLUSIVE",
  abstention_reason: "register_mismatch",
  calibrated_score: null,
  log10_likelihood_ratio: null,
  calibration_population: null,
  limitations: [],
  case_validation: null,
};

test("workspace report: a mapped file lists the fields used and where the mapping came from", async ({ page }) => {
  const mapped = {
    ...evidence,
    file_a: {
      ...evidence.file_a,
      format: "mapped",
      mapping: { speaker: "author.name", text: "body", timestamp: "created_at", conversation_id: null },
      mapping_source: "heuristic",
    },
    file_b: { ...evidence.file_b, format: "mapped", mapping: { speaker: "user", text: "message" } },
  };
  await stubJob(page, "job-map", "INCONCLUSIVE", INCONCLUSIVE, mapped);
  await page.goto("/report/job-map?known=E7&questioned=E8");
  const record = page.getByTestId("ws-record");
  const known = record.locator("dt:has-text('Known file fields used') + dd");
  await expect(known).toHaveText("Author (who wrote each message): author.nameMessage text: bodyTime: created_at");
  await expect(known.locator("code")).toHaveText(["author.name", "body", "created_at"]);
  await expect(record.locator("dt:has-text('Known file field mapping source') + dd")).toHaveText(
    "suggested by fixed rules, checked and approved by the examiner",
  );
  await expect(record.locator("dt:has-text('Questioned file fields used') + dd")).toHaveText(
    "Author (who wrote each message): userMessage text: message",
  );
  // The client didn't say where the questioned mapping came from.
  await expect(record.locator("dt:has-text('Questioned file field mapping source') + dd")).toHaveText("not recorded");
});

test("workspace report: files read directly have no field rows", async ({ page }) => {
  await stubJob(page, "job-plain", "INCONCLUSIVE", INCONCLUSIVE);
  await page.goto("/report/job-plain?known=E7&questioned=E8");
  const record = page.getByTestId("ws-record");
  await expect(record.locator("dt:has-text('Model profile')")).toBeVisible();
  await expect(record.getByText("fields used")).toHaveCount(0);
});

const cvWithSplit = {
  writing_register: "email",
  calibration_population: "synthetic email population",
  validated_run: "run-synthetic",
  condition_known_messages: 25,
  condition_questioned_messages: 25,
  case_known_messages: 30,
  case_questioned_messages: 25,
  same_author: outcome(18),
  different_author: outcome(18),
  cllr: 0.36,
  cllr_min: 0.1,
  cllr_cal: 0.26,
  note: "Synthetic note.",
};
const bounds = (lower: number, upper: number) => ({
  method: "elub",
  lower,
  upper,
  source_run: "run-synthetic-val",
  condition_known_messages: 25,
  condition_questioned_messages: 25,
  n_same_pairs: 40,
  n_diff_pairs: 60,
  n_authors: 23,
});
const side = (n_authors: number) => ({
  n_authors,
  n_pairs: 20,
  supports: rate(0, 20),
  inconclusive: rate(20, 20),
  inconsistent: rate(0, 20),
});

test("workspace report: an unvalidated kind of writing keeps its LR and bound but decides nothing", async ({ page }) => {
  await stubJob(page, "job-nv", "INCONCLUSIVE", {
    decision: "INCONCLUSIVE",
    abstention_reason: "not_validated_register",
    calibrated_score: null,
    log10_likelihood_ratio: 1.6,
    calibration_population: "synthetic email population",
    limitations: [
      "Not validated for this condition: email writing cannot be validated with the data available: synthetic reason.",
    ],
    case_validation: cvWithSplit,
    log10_lr_bounds: bounds(-1.47, 1.14),
    mismatch_conditions: [
      {
        axis: "register",
        cell: "this kind of writing",
        writing_register: "email",
        source_analysis: "artifacts/analyses/synthetic-r7",
        status: "not_validated",
        reasons: ["too_few_validation_authors", "support_threshold_above_lr_bound"],
        same_author: side(18),
        different_author: side(18),
      },
      {
        axis: "time_gap",
        cell: "more than 18 months",
        writing_register: "email",
        source_analysis: "artifacts/analyses/synthetic-r7",
        status: "no_data",
      },
    ],
  });
  await page.goto("/report/job-nv?known=E7&questioned=E8");

  await expect(page.getByTestId("ws-decision")).toContainText("Inconclusive: no decision is made");
  await expect(page.getByTestId("ws-reasons")).toContainText("This kind of writing has not been validated");
  await expect(page.getByTestId("ws-checks")).toContainText("Not validated for this condition: email writing");
  // The LR is shown unchanged; its strength is stated at the bound (1.14: moderate, not 1.6's value).
  const lr = page.getByTestId("ws-lr");
  await expect(lr).toContainText("log10 likelihood ratio 1.60");
  await expect(lr).toContainText("The findings provide moderate support for the proposition that the same person wrote both sides");
  await expect(page.getByTestId("ws-lr-bound")).toContainText("log10 LR −1.47 to 1.14");
  await expect(page.getByTestId("ws-lr-bound")).toContainText("outside that range");
  await expect(page.getByTestId("ws-lr-bound")).toContainText("100 calibration pairs (40 same-author, 60 different-author) from 23 distinct authors");
  await expect(page.getByTestId("ws-scale-source")).toContainText(
    "Verbal scale: ENFSI Guideline for Evaluative Reporting in Forensic Science (2015).",
  );
  await expect(page.getByTestId("ws-cllr")).toContainText(
    "Cllr 0.36 bits (0 is perfect, 1 tells you nothing): 0.10 from discrimination (Cllr_min), 0.26 from calibration (Cllr_cal).",
  );
  const conds = page.getByTestId("ws-conditions");
  await expect(conds).toContainText(
    "Not validated for this condition: kind of writing (email) (too few validation authors; its SUPPORTS threshold is above what the data support)",
  );
  await expect(conds).toContainText("Not validated for this condition: time gap: more than 18 months (no data)");
  await expect(conds).toContainText("No validation pairs exist for this condition.");
  const same = conds.getByRole("row", { name: /Same writer/ });
  await expect(same.getByRole("cell").first()).toHaveText("18");
  await expect(same).toContainText("0% (0 of 20; 95% CI 10–90%)");
});

test("workspace report: ENFSI verbal labels, inside the bound and at the scale's ends", async ({ page }) => {
  const report = (lr: number, b: unknown, reason: string | null = null) => ({
    decision: reason ? "INCONCLUSIVE" : "SUPPORTS",
    abstention_reason: reason,
    calibrated_score: null,
    log10_likelihood_ratio: lr,
    calibration_population: "synthetic forum population",
    limitations: [],
    case_validation: null,
    log10_lr_bounds: b,
  });
  await stubJob(page, "job-in", "COMPLETED", report(0.85, bounds(-2, 2)));
  await page.goto("/report/job-in");
  await expect(page.getByTestId("ws-lr")).toContainText("The findings provide weak support");
  await expect(page.getByTestId("ws-lr-bound")).toContainText("This value is inside it.");

  await page.unrouteAll();
  await stubJob(page, "job-none", "INCONCLUSIVE", report(0.2, bounds(-2, 2), "evidence_between_thresholds"));
  await page.goto("/report/job-none");
  await expect(page.getByTestId("ws-lr")).toContainText("The findings do not support one proposition over the other.");

  await page.unrouteAll();
  await stubJob(page, "job-ext", "COMPLETED", report(6.4, null));
  await page.goto("/report/job-ext");
  await expect(page.getByTestId("ws-lr")).toContainText("The findings provide extremely strong support");
  await expect(page.getByTestId("ws-lr-bound")).toContainText("unavailable for this report");
});

test("workspace report: a long time gap and non-English input explain themselves", async ({ page }) => {
  await stubJob(page, "job-gap", "INCONCLUSIVE", {
    decision: "INCONCLUSIVE",
    abstention_reason: "time_gap_not_validated",
    calibrated_score: null,
    log10_likelihood_ratio: -1.9,
    calibration_population: "synthetic IRC population",
    limitations: ["Time gap: the known and questioned writing are 24 months apart (synthetic)."],
    case_validation: null,
    log10_lr_bounds: bounds(-2.05, 1.72),
  });
  await page.goto("/report/job-gap");
  await expect(page.getByTestId("ws-reasons")).toContainText(
    "The time between the two sides is not validated for an “inconsistent” result",
  );
  await expect(page.getByTestId("ws-reasons")).not.toContainText("more than 18 months");
  await expect(page.getByTestId("ws-checks")).toContainText("Time gap: the known and questioned writing are 24 months apart");
  await expect(page.getByTestId("ws-lr")).toContainText(
    "The findings provide moderate support for the proposition that a different person from synthetic IRC population wrote the questioned side",
  );

  await page.unrouteAll();
  await stubJob(page, "job-lang", "INCONCLUSIVE", {
    ...INCONCLUSIVE,
    abstention_reason: "language_not_validated",
    mismatch_conditions: [
      { axis: "language", cell: "writing not in English", writing_register: "any", source_analysis: "s", status: "no_data" },
    ],
  });
  await page.goto("/report/job-lang");
  await expect(page.getByTestId("ws-reasons")).toContainText("The writing is not in English.");
  await expect(page.getByTestId("ws-conditions")).toContainText(
    "Not validated for this condition: language: writing not in English (no data)",
  );
});

// --- T03: validation eligibility (schema 1.5). Synthetic states, rates and sources. ----------

const errRate = (numerator: number, denominator: number, n_authors: number) => ({
  rate: { value: numerator / denominator, ci_lower: 0.0, ci_upper: 0.07, numerator, denominator },
  n_authors,
});

const cond = (condition: string, state: string, reason: string, detail: string, extra: Record<string, unknown> = {}) => ({
  condition,
  state,
  reason,
  detail,
  source: null,
  false_supports: null,
  false_inconsistent: null,
  withholds: [],
  ...extra,
});

test("workspace report: eligibility shows each state with reason, source and both error rates", async ({ page }) => {
  await stubJob(page, "job-elig", "INCONCLUSIVE", {
    schema_version: "1.5",
    decision: "INCONCLUSIVE",
    abstention_reason: "time_gap_unknown",
    log10_likelihood_ratio: -1.4,
    calibration_population: "synthetic forum population",
    limitations: ["Time gap: The time between the two sides is unknown."],
    case_validation: null,
    eligibility: {
      coverage_metadata: true,
      genre_check: null,
      conditions: [
        cond("writing_register", "validated", "validated", "Validated for forum writing.", {
          source: "artifacts/analyses/synthetic-r7",
          false_supports: errRate(3, 120, 41),
          false_inconsistent: errRate(2, 90, 38),
        }),
        cond("message_counts", "outside_validated_scope", "error_rate_above_ceiling", "Measured for 8 questioned messages.", {
          source: "artifacts/analyses/synthetic-r7",
          false_supports: errRate(11, 100, 40),
          false_inconsistent: errRate(1, 80, 40),
          withholds: ["SUPPORTS"],
        }),
        cond("time_gap", "unknown_case_conditions", "dates_missing", "The time between the two sides is unknown.", {
          withholds: ["INCONSISTENT"],
        }),
        cond("calibration_population", "insufficient_validation_data", "no_validation_pairs", "Synthetic shortfall."),
      ],
    },
  });
  await page.goto("/report/job-elig?known=E7&questioned=E8");

  await expect(page.getByTestId("ws-reasons")).toContainText("messages without dates");
  const card = page.getByTestId("ws-eligibility");
  const reg = card.getByTestId("ws-elig-writing_register");
  await expect(reg).toHaveAttribute("data-state", "validated");
  await expect(reg).toContainText("Kind of writing: Validated");
  await expect(reg).toContainText("False SUPPORTS (different writers): 3% (3 of 120; 95% CI 0–7%), 41 distinct authors");
  await expect(reg).toContainText("False INCONSISTENT (same writer): 2% (2 of 90; 95% CI 0–7%), 38 distinct authors");
  await expect(reg).toContainText("artifacts/analyses/synthetic-r7");
  const counts = card.getByTestId("ws-elig-message_counts");
  await expect(counts).toContainText("Message counts: Outside validated scope");
  await expect(counts).toContainText("Not given: SUPPORTS.");
  const gap = card.getByTestId("ws-elig-time_gap");
  await expect(gap).toContainText("Time between the sides: Unknown case conditions");
  await expect(gap).toContainText("Not given: INCONSISTENT.");
  await expect(gap).not.toContainText("False SUPPORTS");
  await expect(gap).toContainText("Source: none recorded");
  await expect(card.getByTestId("ws-elig-calibration_population")).toContainText("Insufficient validation data");
  // The LR's population still applies: it is shown.
  await expect(page.getByTestId("ws-lr")).toContainText("1.40");
});

test("workspace report: a shared forum conversation withholds SUPPORTS, keeps the LR and cites its source", async ({
  page,
}) => {
  await stubJob(page, "job-conv", "INCONCLUSIVE", {
    schema_version: "1.6",
    decision: "INCONCLUSIVE",
    abstention_reason: "same_conversation_not_validated",
    log10_likelihood_ratio: 1.3,
    calibration_population: "synthetic forum population",
    limitations: ["Not validated for this condition: The sides share 1 conversation (synthetic)."],
    case_validation: null,
    eligibility: {
      coverage_metadata: true,
      genre_check: null,
      conditions: [
        cond("writing_register", "validated", "validated", "Validated for forum writing."),
        cond("conversation", "outside_validated_scope", "same_conversation", "The sides share 1 conversation (synthetic).", {
          source: "artifacts/analyses/synthetic-forum-recheck/report.json",
          false_supports: errRate(9, 130, 130),
          withholds: ["SUPPORTS"],
        }),
      ],
    },
  });
  await page.goto("/report/job-conv?known=E7&questioned=E8");

  await expect(page.getByTestId("ws-reasons")).toContainText("come from the same conversation");
  const conv = page.getByTestId("ws-eligibility").getByTestId("ws-elig-conversation");
  await expect(conv).toHaveAttribute("data-state", "outside_validated_scope");
  await expect(conv).toContainText("Conversation: Outside validated scope");
  await expect(conv).toContainText("Not given: SUPPORTS.");
  await expect(conv).toContainText("False SUPPORTS (different writers): 7% (9 of 130; 95% CI 0–7%), 130 distinct authors");
  await expect(conv).toContainText("artifacts/analyses/synthetic-forum-recheck/report.json");
  await expect(page.getByTestId("ws-lr")).toContainText("1.30");
});

test("workspace report: unknown conversation separation says it could not be checked", async ({ page }) => {
  await stubJob(page, "job-conv-unknown", "INCONCLUSIVE", {
    schema_version: "1.6",
    decision: "INCONCLUSIVE",
    abstention_reason: "conversation_separation_unknown",
    log10_likelihood_ratio: 1.3,
    calibration_population: "synthetic forum population",
    limitations: [],
    case_validation: null,
    eligibility: {
      coverage_metadata: true,
      genre_check: null,
      conditions: [
        cond("conversation", "unknown_case_conditions", "conversation_ids_missing", "Conversation separation could not be checked (synthetic).", {
          withholds: ["SUPPORTS"],
        }),
      ],
    },
  });
  await page.goto("/report/job-conv-unknown?known=E7&questioned=E8");
  await expect(page.getByTestId("ws-reasons")).toContainText("separate conversations could not be checked");
  const conv = page.getByTestId("ws-elig-conversation");
  await expect(conv).toContainText("Conversation: Unknown case conditions");
  await expect(conv).toContainText("Not given: SUPPORTS.");
  await expect(page.getByTestId("ws-lr")).toContainText("1.30");
});

test("workspace report: a challenged genre withholds the LR and says why", async ({ page }) => {
  await stubJob(page, "job-genre", "INCONCLUSIVE", {
    schema_version: "1.5",
    decision: "INCONCLUSIVE",
    abstention_reason: "genre_not_confirmed",
    log10_likelihood_ratio: null,
    calibration_population: null,
    limitations: ["GENRE CHECK DISAGREES: the examiner declared 'forum', the automatic check suggests 'irc' on both sides."],
    case_validation: null,
    eligibility: {
      coverage_metadata: true,
      genre_check: { declared: "forum", detected_known: "irc", detected_questioned: "irc", challenged: true, confirmed: false },
      conditions: [
        cond("genre_declaration", "unknown_case_conditions", "genre_challenged", "The automatic check suggests 'irc'.", {
          withholds: ["SUPPORTS", "INCONSISTENT"],
        }),
        cond("calibration_population", "unknown_case_conditions", "genre_challenged", "The calibration population may not apply.", {
          withholds: ["LIKELIHOOD_RATIO"],
        }),
      ],
    },
  });
  await page.goto("/report/job-genre");
  await expect(page.getByTestId("ws-reasons")).toContainText("reliably disagrees with the declared kind of writing");
  await expect(page.getByTestId("ws-lr")).toContainText("The calibration population may not apply.");
  await expect(page.getByTestId("ws-elig-calibration_population")).toContainText("Not given: the likelihood ratio.");
  await expect(page.getByTestId("ws-elig-genre_declaration")).toContainText("Not given: SUPPORTS, INCONSISTENT.");
});

test("workspace report: legacy profiles and older reports show coverage as unknown", async ({ page }) => {
  await stubJob(page, "job-legacy", "INCONCLUSIVE", {
    schema_version: "1.5",
    decision: "INCONCLUSIVE",
    abstention_reason: "coverage_metadata_missing",
    log10_likelihood_ratio: 1.2,
    calibration_population: "synthetic forum population",
    limitations: [],
    case_validation: null,
    eligibility: {
      coverage_metadata: false,
      genre_check: null,
      conditions: [
        cond("writing_register", "insufficient_validation_data", "coverage_metadata_missing", "No coverage recorded.", {
          withholds: ["SUPPORTS", "INCONSISTENT"],
        }),
      ],
    },
  });
  await page.goto("/report/job-legacy");
  await expect(page.getByTestId("ws-eligibility-legacy")).toContainText("Coverage unknown.");
  await expect(page.getByTestId("ws-reasons")).toContainText("does not record which conditions were validated");
  await expect(page.getByTestId("ws-lr")).toContainText("1.20");
});

test("workspace report: a report from before eligibility says it is not recorded", async ({ page }) => {
  await stubJob(page, "job-old", "COMPLETED", {
    decision: "SUPPORTS",
    abstention_reason: null,
    log10_likelihood_ratio: 1.5,
    calibration_population: "synthetic forum population",
    limitations: [],
    case_validation: null,
  });
  await page.goto("/report/job-old");
  await expect(page.getByTestId("ws-eligibility-unrecorded")).toContainText("Not recorded: this report (format 1.3)");
});

// --- T04: web and printable report agree. The fixtures and expected wording are shared with
// tests/w1_g_api/test_audit_report.py, which checks the printable HTML against the same files. --

const PARITY = join(__dirname, "..", "..", "..", "tests", "fixtures", "synthetic_only", "report_parity");
const parity = <T>(name: string): T => JSON.parse(readFileSync(join(PARITY, name), "utf-8")) as T;

/** Every data-fact element on the page as [key, text], spaces folded as in the Python test. */
async function shownFacts(page: Page): Promise<Fact[]> {
  return page
    .locator("[data-fact]")
    .evaluateAll((els) =>
      els.map((e) => [e.getAttribute("data-fact") ?? "", e.textContent.replace(/\s+/g, " ").trim()]),
    ) as Promise<Fact[]>;
}

test("report parity: the web wording tables and formatter equal the printable report's", () => {
  expect({ ...LABEL_TABLES, strength_bands: [...STRENGTH_BANDS], scale_source: VERBAL_SCALE_SOURCE }).toEqual(
    parity("labels.json"),
  );
  for (const name of ["t04", "old"]) {
    expect(materialFacts(parity<ReportResponse>(`${name}_report.json`)), name).toEqual(parity(`${name}_facts.json`));
  }
});

test("report parity: large finite LRs are written the same, without overflow", () => {
  for (const [v, text] of parity<[number, string][]>("times.json")) expect(times(v), String(v)).toBe(text);
});

for (const [name, terminal] of [
  ["t04", "INCONCLUSIVE"],
  ["old", "COMPLETED"],
] as const) {
  test(`report parity: the workspace report shows every material fact of the ${name} fixture as printed`, async ({
    page,
  }) => {
    const body = parity<ReportResponse>(`${name}_report.json`);
    const expected = new Map(parity<Fact[]>(`${name}_facts.json`));
    await stubJob(page, body.job_id, terminal, body.report, body.evidence);
    await page.goto(`/report/${body.job_id}?known=E7&questioned=E8`);
    await expect(page.getByTestId("ws-decision")).toBeVisible();
    const shown = await shownFacts(page);
    // Every fact is on the page, and every marked element carries exactly the printed wording.
    expect(new Set(shown.map(([k]) => k))).toEqual(new Set(expected.keys()));
    for (const [k, text] of shown) expect(text, k).toBe(expected.get(k));
  });
}

test("report parity: an out-of-range LR, a mismatch warning and asymmetric error rates read the same", async ({
  page,
}) => {
  const body = parity<ReportResponse>("t04_report.json");
  await stubJob(page, body.job_id, "INCONCLUSIVE", body.report, body.evidence);
  await page.goto(`/report/${body.job_id}`);
  await expect(page.getByTestId("ws-lr")).toContainText("log10 likelihood ratio 2.60");
  await expect(page.getByTestId("ws-lr-bound")).toContainText(
    "log10 LR −1.47 to 1.14 This value is outside that range, so the strength is stated at the bound (moderate support)",
  );
  await expect(page.getByTestId("ws-conditions")).toContainText(
    "Not validated for this condition: kind of writing (email) (too few validation authors;",
  );
  const reg = page.getByTestId("ws-elig-writing_register");
  await expect(reg).toContainText("False SUPPORTS (different writers): 3% (3 of 120; 95% CI 1–7%), 41 distinct authors.");
  await expect(reg).toContainText("False INCONSISTENT (same writer): 12% (11 of 90; 95% CI 6–21%), 38 distinct authors.");
  await expect(page.getByTestId("ws-evidence-checks")).toContainText("reviewed by the examiner before comparing");
  await expect(page.getByTestId("ws-spec")).toContainText(`Comparison specification: ${"5e".repeat(16)}`);
  await expect(page.getByTestId("ws-propositions")).toContainText("synthetic email population");
});
