// Workspace report view against a stubbed API (Playwright route interception).
// Every body here is synthetic test data shaped like the API contract, not a result.
import { expect, test, type Page, type Route } from "@playwright/test";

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
  file_a: { sha256: "ab".repeat(32), n_bytes: 900, format: "whatsapp", speaker: "Dee", n_messages_used: 40 },
  file_b: { sha256: "cd".repeat(32), n_bytes: 400, format: "whatsapp", speaker: "M", n_messages_used: 12 },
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
  await page.goto("/mock/workspace/report/job-sup?known=E7&questioned=E8");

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
  await expect(page.getByRole("link", { name: "Back to the case" })).toHaveAttribute("href", "/mock/workspace");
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
  await page.goto("/mock/workspace/report/job-inc?known=E7&questioned=not-an-exhibit");

  const decision = page.getByTestId("ws-decision");
  await expect(decision).toContainText("Inconclusive: no decision is made");
  await expect(decision).not.toContainText("supports common authorship");
  const reasons = page.getByTestId("ws-reasons");
  await expect(reasons).toContainText("different kinds of writing");
  await expect(reasons).toContainText("Questioned side: not enough usable writing.");
  await expect(reasons).toContainText("Very few messages");

  await expect(page.getByTestId("ws-lr")).toContainText("Likelihood ratio: unavailable.");
  await expect(page.getByTestId("ws-population")).toHaveText("not named in the report");
  await expect(page.getByTestId("ws-validation")).toContainText("Unavailable");
  // An exhibit id that isn't one is dropped, never echoed.
  await expect(page.getByTestId("ws-question")).not.toContainText("not-an-exhibit");
  await expect(page.getByTestId("ws-question")).toContainText("E7");
});

test("workspace report: a job that ended without a report says so", async ({ page }) => {
  await stubJob(page, "job-fail", "FAILED_PERMANENT", {});
  await page.goto("/mock/workspace/report/job-fail");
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
  await page.goto("/mock/workspace/report/job-map?known=E7&questioned=E8");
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
  await page.goto("/mock/workspace/report/job-plain?known=E7&questioned=E8");
  const record = page.getByTestId("ws-record");
  await expect(record.locator("dt:has-text('Model profile')")).toBeVisible();
  await expect(record.getByText("fields used")).toHaveCount(0);
});
