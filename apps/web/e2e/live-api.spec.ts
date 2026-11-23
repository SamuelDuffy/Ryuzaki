// Live mode against a stubbed API (Playwright route interception), checking the wire contract
// from apps/api/openapi.json: multipart bodies, credentials, 201 status, ErrorResponse display.
// Stub bodies are synthetic test data, not results.
import { expect, test, type Page, type Route } from "@playwright/test";

const API = "http://localhost:8000";
const CORS = {
  "Access-Control-Allow-Origin": "http://127.0.0.1:3107",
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
  expect(seen.filter((r) => r.path === "/v1/parse-preview")).toHaveLength(2);
});

test("live API errors show ErrorResponse.message and request_id", async ({ page }) => {
  await page.route(`${API}/**`, (route) =>
    json(route, 422, { code: "unusable_content", message: "file: no messages could be read.", request_id: "req-123" }),
  );
  await fillInputs(page);
  await expect(page.locator("p.error[role=alert]")).toContainText("file: no messages could be read. (request ID: req-123)");
});
