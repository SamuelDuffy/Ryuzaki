// Live mode against a stubbed API (Playwright route interception), checking the wire contract
// from apps/api/openapi.json: multipart bodies, credentials, 201 status, ErrorResponse display.
// Stub bodies are synthetic test data, not results.
import { expect, test, type Page, type Route } from "@playwright/test";

const API = "http://localhost:8000";
const CORS = {
  // The page origin follows E2E_PORT (playwright.config.ts), so parallel worktrees pass too.
  "Access-Control-Allow-Origin": `http://127.0.0.1:${process.env.E2E_PORT ?? 3107}`,
  "Access-Control-Allow-Credentials": "true",
};

const TXT = "[2026-01-05 09:00:00] synthetic_a: [synthetic] hello there\n[2026-01-05 09:01:00] synthetic_a: [synthetic] bye";
const JSON_B = JSON.stringify([
  { speaker: "synthetic_b", content: "[synthetic] hi" },
  { speaker: "synthetic_other", content: "[synthetic] yo" },
]);

function json(route: Route, status: number, body: unknown, headers: Record<string, string> = {}) {
  return route.fulfill({ status, contentType: "application/json", headers: { ...CORS, ...headers }, body: JSON.stringify(body) });
}

const quality = {
  eligible_messages: 2,
  total_tokens: 6,
  n_windows: 0,
  languages: {},
  excluded_reason_counts: {},
  warnings: ["too_few_tokens", "future_unknown_code"],
  sufficient: false,
  n_total_messages: 2,
  unique_words: null,
  n_conversations: 1,
  time_span_seconds: 60,
};

async function fillInputs(page: Page) {
  await page.goto("/compare");
  const panels = page.getByRole("group", { name: /^Collection [AB]$/ });
  await panels.nth(0).getByLabel("Messages for collection A").fill(TXT);
  await panels.nth(1).getByLabel("JSON").check();
  await panels.nth(1).getByLabel("Messages for collection B").fill(JSON_B);
  await page.getByLabel(/I have the right and permission/).check();
  await page.getByRole("button", { name: "Continue to speaker selection" }).click();
}

test("live flow sends multipart bodies and renders the wrapped report", async ({ page }) => {
  const seen: { path: string; body: string; contentType: string }[] = [];
  await page.route(`${API}/**`, async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    seen.push({ path, body: req.postData() ?? "", contentType: req.headers()["content-type"] ?? "" });
    if (path === "/v1/models") {
      return json(route, 200, {
        models: [
          { model_profile: "mock", model_version: "m", is_mock: true, description: "mock", score_semantics: "uncalibrated_similarity", calibrated: false, calibration_population: null },
          { model_profile: "luar", model_version: "l", is_mock: false, description: "real", score_semantics: "uncalibrated_similarity", calibrated: false, calibration_population: null },
        ],
      });
    }
    if (path === "/v1/parse-preview") {
      const isJson = (req.postData() ?? "").includes("collection_b.json");
      return json(route, 200, {
        format: isJson ? "json" : "txt",
        parser_version: "stub-parser",
        n_messages: 2,
        n_unparsed_lines: 0,
        excluded_reason_counts: {},
        speakers: isJson
          ? [
              { speaker: "synthetic_b", n_messages: 1, n_tokens: 2 },
              { speaker: "synthetic_other", n_messages: 1, n_tokens: 2 },
            ]
          : [{ speaker: "synthetic_a", n_messages: 2, n_tokens: 6 }],
        warnings: [],
      });
    }
    if (path === "/v1/comparisons") {
      return json(
        route,
        201,
        {
          job_id: "job-1",
          status: "INCONCLUSIVE",
          stages_completed: ["VALIDATED", "PREPROCESSED", "REPORTED"],
          model_profile: "mock",
          model_version: "stub",
          created_at: "2026-01-01T00:00:00Z",
          expires_at: "2026-01-01T01:00:00Z",
          warnings: [],
        },
        { Location: "/v1/comparisons/job-1" },
      );
    }
    if (path === "/v1/comparisons/job-1/report") {
      return json(route, 200, {
        job_id: "job-1",
        status: "INCONCLUSIVE",
        generated_at: "2026-01-01T00:00:00Z",
        deletion_deadline: "2026-01-01T01:00:00Z",
        report: {
          schema_version: "1",
          decision: "INCONCLUSIVE",
          abstention_reason: "insufficient_input",
          components: [],
          calibrated_score: null,
          calibration_population: null,
          quality_a: quality,
          quality_b: quality,
          model_versions: { scorer: "stub" },
          limitations: ["stub limitation"],
        },
      });
    }
    return route.fulfill({ status: 404, headers: CORS });
  });

  await fillInputs(page);
  await expect(page.getByRole("heading", { name: /Choose one speaker per collection/ })).toBeVisible();
  await page.getByLabel("Speaker to compare in collection B (required)").selectOption("synthetic_b");
  await page.getByRole("button", { name: "Start comparison" }).click();

  await expect(page).toHaveURL(/\/compare\/report\/job-1$/);
  await expect(page.getByTestId("decision")).toContainText("Inconclusive");
  await expect(page.getByTestId("decision")).not.toContainText("DEMO");
  const qa = page.getByRole("region", { name: "Collection A" });
  await expect(qa.locator("dt:has-text('Unique words') + dd")).toHaveText("unavailable");
  await expect(qa).toContainText("Very little text: the style estimate is uncertain.");
  await expect(qa).toContainText("future_unknown_code");
  await expect(qa.locator("dt:has-text('Conversations') + dd")).toHaveText("1");
  await expect(qa.locator("dt:has-text('Time span') + dd")).toHaveText("1 min");

  const create = seen.find((r) => r.path === "/v1/comparisons");
  expect(create?.contentType).toContain("multipart/form-data");
  for (const field of ["file_a", "file_b", "speaker_a", "speaker_b"]) {
    expect(create?.body).toContain(`name="${field}"`);
  }
  expect(create?.body).toContain("synthetic_b");
  // The calibrated profile is requested, not the API's mock default.
  expect(create?.body).toMatch(/name="model_profile"\r?\n\r?\nluar/);
  expect(seen.filter((r) => r.path === "/v1/parse-preview")).toHaveLength(2);
});

test("live API errors show ErrorResponse.message and request_id", async ({ page }) => {
  await page.route(`${API}/**`, (route) =>
    json(route, 422, { code: "unusable_content", message: "file: no messages could be read.", request_id: "req-123" }),
  );
  await fillInputs(page);
  await expect(page.locator("p.error[role=alert]")).toContainText("file: no messages could be read. (request ID: req-123)");
});

test("live flow sends genre and case fields and renders the schema 1.3 sections", async ({ page }) => {
  const rate = (n: number, d: number) => ({ value: n / d, ci_lower: 0, ci_upper: 0.15, numerator: n, denominator: d });
  const outcomes = (n: number) => ({ n_authors: 22, n_pairs: n, supports: rate(0, n), inconclusive: rate(n, n), inconsistent: rate(0, n), misleading_lr: rate(1, n) });
  const okQuality = { ...quality, eligible_messages: 25, total_tokens: 300, warnings: [], sufficient: true };
  const seen: { path: string; body: string }[] = [];
  await page.route(`${API}/**`, async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    seen.push({ path, body: req.postData() ?? "" });
    if (path === "/v1/models") {
      return json(route, 200, {
        models: [
          { model_profile: "mock", model_version: "m", is_mock: true, description: "mock", score_semantics: "uncalibrated_similarity", calibrated: false, calibration_population: null },
          { model_profile: "luar", model_version: "l", is_mock: false, description: "real", score_semantics: "uncalibrated_similarity", calibrated: false, calibration_population: null },
        ],
      });
    }
    if (path === "/v1/parse-preview") {
      const isJson = (req.postData() ?? "").includes("collection_b.json");
      return json(route, 200, {
        format: isJson ? "json" : "txt",
        parser_version: "stub-parser",
        n_messages: 2,
        n_unparsed_lines: 0,
        excluded_reason_counts: {},
        speakers: isJson ? [{ speaker: "synthetic_b", n_messages: 1, n_tokens: 2 }] : [{ speaker: "synthetic_a", n_messages: 2, n_tokens: 6 }],
        warnings: [],
      });
    }
    if (path === "/v1/comparisons") {
      return json(route, 201, {
        job_id: "job-13",
        status: "COMPLETED",
        stages_completed: ["VALIDATED", "PREPROCESSED", "SCORED", "REPORTED"],
        model_profile: "luar",
        model_version: "stub",
        created_at: "2026-01-01T00:00:00Z",
        expires_at: "2026-01-01T01:00:00Z",
        warnings: [],
      });
    }
    if (path === "/v1/comparisons/job-13/report") {
      return json(route, 200, {
        job_id: "job-13",
        status: "COMPLETED",
        generated_at: "2026-01-01T00:00:00Z",
        deletion_deadline: "2026-01-01T01:00:00Z",
        evidence: {
          file_a: { sha256: "a".repeat(64), n_bytes: 10, format: "txt", speaker: "synthetic_a", n_messages_used: 25 },
          file_b: { sha256: "b".repeat(64), n_bytes: 10, format: "json", speaker: "synthetic_b", n_messages_used: 25 },
          declared_register: "sms",
        },
        case_reference: "CASE-STUB",
        examiner: "Stub Examiner",
        report_sha256: "c".repeat(64),
        audit_entry_sha256: "d".repeat(64),
        code_version: "stub",
        report: {
          schema_version: "1.3",
          decision: "SUPPORTS",
          abstention_reason: null,
          components: [],
          calibrated_score: null,
          log10_likelihood_ratio: 1.6,
          calibration_population: "synthetic stub population",
          quality_a: okQuality,
          quality_b: okQuality,
          model_versions: { scorer: "stub" },
          limitations: ["stub limitation"],
          case_validation: {
            writing_register: "sms",
            calibration_population: "synthetic stub population",
            validated_run: "stub-run",
            condition_known_messages: 25,
            condition_questioned_messages: 25,
            case_known_messages: 25,
            case_questioned_messages: 25,
            same_author: outcomes(44),
            different_author: outcomes(36),
            cllr: 0.39,
            note: "stub note",
          },
          style_features: {
            writing_register: "sms",
            source_analysis: "stub-analysis",
            note: "stub habits note",
            features: [
              {
                name: "ellipsis_rate", label: "uses ellipses (...)", units: "count per word token",
                value_known: 0.03, value_questioned: 0.04, percentile_known: 94, percentile_questioned: 95,
                difference: "within_normal_variation", shared_unusual: true,
                validated_auc: 0.69, validated_auc_ci_lower: 0.58, validated_auc_ci_upper: 0.81, validated_n_authors: 47,
              },
            ],
          },
        },
      });
    }
    return route.fulfill({ status: 404, headers: CORS });
  });

  await fillInputs(page);
  await page.getByLabel("Kind of writing in both collections").selectOption("sms");
  await page.getByLabel(/Case reference/).fill("CASE-STUB");
  await page.getByLabel(/Examiner name/).fill("Stub Examiner");
  await page.getByRole("button", { name: "Start comparison" }).click();
  await expect(page).toHaveURL(/\/compare\/report\/job-13$/);

  const create = seen.find((r) => r.path === "/v1/comparisons");
  for (const field of ["writing_register", "case_reference", "examiner"]) {
    expect(create?.body).toContain(`name="${field}"`);
  }
  expect(create?.body).toContain("sms");

  await expect(page.getByTestId("likelihood-ratio")).toContainText("log10 LR = 1.60");
  const cv = page.getByTestId("case-validation");
  await expect(cv).toContainText("sms validation pairs with 25 known and 25 questioned");
  await expect(cv).toContainText("0% (0/36 pairs");
  const sf = page.getByTestId("style-features");
  await expect(sf).toContainText("uses ellipses (...)");
  await expect(sf).toContainText("shared unusual habit");
  await expect(page.getByRole("region", { name: "Evidence and integrity" })).toContainText("a".repeat(64));
  await expect(page.getByRole("link", { name: /printable report/ })).toHaveAttribute("href", /\/v1\/comparisons\/job-13\/report\/document$/);
});
