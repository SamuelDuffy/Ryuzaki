// The comparison bench (home page): pick a questioned account and a known person from the evidence
// pool, compare, and read the summary. The API is mocked; the demo files are synthetic.
import { expect, test, type Page } from "@playwright/test";

const SPEAKERS: Record<string, [string, number][]> = {
  "harbour-crew-discord.json": [["Bob", 70], ["Alice", 60]],
  "texts-bob25.txt": [["bob25", 55], ["Jo", 40]],
  "harbour-tips-telegram.json": [["bobby_tides", 40], ["nightjar", 40]],
};
const rate = (v: number) => ({ value: v, ci_lower: null, ci_upper: null, numerator: 0, denominator: 0 });
const outcome = (s: number, n: number, x: number) => ({
  n_authors: 50, n_pairs: 60, supports: rate(s), inconclusive: rate(n), inconsistent: rate(x), misleading_lr: rate(0),
});

async function mockApi(
  page: Page,
  sent: string[],
  decision: "SUPPORTS" | "INCONCLUSIVE" = "SUPPORTS",
  extra: Record<string, unknown> = {},
) {
  await page.route("**/v1/**", async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const ok = (body: unknown) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
    if (path === "/v1/models") return ok({ models: [{ model_profile: "luar", is_mock: false, calibrated: true }] });
    if (path === "/v1/parse-preview") {
      if ((req.postData() ?? "").includes("broken.txt"))
        return route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ code: "internal_error", message: "x" }) });
      const name = Object.keys(SPEAKERS).find((n) => (req.postData() ?? "").includes(n)) ?? "";
      const format = name.endsWith(".txt") ? "whatsapp" : (["discord", "telegram"].find((f) => name.includes(f)) ?? "telegram");
      return ok({
        format, parser_version: "t", sha256: "ab".repeat(32), n_bytes: 10, n_messages: 100, n_unparsed_lines: 0,
        excluded_reason_counts: {}, warnings: [],
        speakers: SPEAKERS[name]!.map(([speaker, n]) => ({ speaker, n_messages: n, n_tokens: n * 8, first_message_utc: "2024-03-02T09:00:00Z", last_message_utc: "2024-04-04T09:00:00Z" })),
      });
    }
    if (path === "/v1/comparisons" && req.method() === "POST") {
      sent.push(req.postData() ?? "");
      return ok({ job_id: "job-b", status: "COMPLETED", stages_completed: [], model_profile: "luar", warnings: [] });
    }
    if (path === "/v1/comparisons/job-b") return ok({ job_id: "job-b", status: "COMPLETED", stages_completed: [], model_profile: "luar", warnings: [] });
    if (path === "/v1/comparisons/job-b/report")
      return ok({
        job_id: "job-b", status: "COMPLETED",
        report: {
          decision, abstention_reason: decision === "INCONCLUSIVE" ? "evidence_between_thresholds" : null,
          log10_likelihood_ratio: decision === "INCONCLUSIVE" ? 0.3 : 2.8, calibration_population: "synthetic",
          case_validation: {
            writing_register: "forum", calibration_population: "synthetic", validated_run: "r",
            condition_known_messages: 25, condition_questioned_messages: 25, case_known_messages: 25, case_questioned_messages: 25,
            same_author: outcome(0.98, 0.02, 0), different_author: outcome(0.06, 0.1, 0.84), cllr: 0.2, note: "",
          },
          style_features: {
            writing_register: "forum", source_analysis: "s", note: "",
            features: [{ name: "f1", label: "ends messages with no punctuation", units: "fraction", value_known: 0.9, value_questioned: 0.8, percentile_known: 98, percentile_questioned: 96, difference: "similar", shared_unusual: true, validated_auc: 0.68, validated_auc_ci_lower: null, validated_auc_ci_upper: null, validated_n_authors: 50 }],
          },
          ...extra,
        },
      });
    return route.fulfill({ status: 404, contentType: "application/json", body: "{}" });
  });
}

test("bench: questioned on the left, a linked known person on the right, summary with charts", async ({ page }) => {
  const sent: string[] = [];
  await mockApi(page, sent);
  await page.goto("/");
  await expect(page.getByRole("navigation", { name: "Site" }).getByRole("link", { name: "Compare", exact: true })).toHaveAttribute("aria-current", "page");
  await page.getByRole("button", { name: "Load demo case" }).click();
  await expect(page.getByText("6 accounts in 3 files").first()).toBeVisible();

  const q = page.getByRole("region", { name: "Questioned writing" });
  await q.getByRole("searchbox").fill("tide");
  await q.getByRole("button", { name: /^bobby_tides / }).click();
  const k = page.getByRole("region", { name: "Known writer" });
  await k.getByRole("searchbox").fill("bob");
  await k.getByRole("button", { name: /^Bob E1/ }).click();
  await k.getByRole("button", { name: "Add another account of the same person" }).click();
  // Files are told apart by exhibit and name, not only by app.
  await k.getByRole("button", { name: "E2 · texts-bob25.txt" }).click();
  await k.getByRole("button", { name: /^bob25 / }).click();
  await expect(k.getByText("Linked as one person: your assumption", { exact: false })).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("bobby_tides");

  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page.getByText("Supports", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("98 in 100")).toBeVisible();
  await expect(page.getByRole("img", { name: /for the same writer/ })).toBeVisible();
  await expect(page.getByText("Each habit is weak evidence on its own", { exact: false })).toBeVisible();
  // Known = Bob (file_a), questioned = bobby_tides (file_b), bob25 pooled into the known side.
  expect(sent[0]).toContain('name="speaker_a"\r\n\r\nBob');
  expect(sent[0]).toContain('name="speaker_b"\r\n\r\nbobby_tides');
  expect(sent[0]).toContain('"speaker":"bob25"');
});

async function pickPair(page: Page) {
  await page.getByRole("button", { name: "Load demo case" }).click();
  await expect(page.getByText("6 accounts in 3 files").first()).toBeVisible();
  const q = page.getByRole("region", { name: "Questioned writing" });
  await q.getByRole("searchbox").fill("tide");
  await q.getByRole("button", { name: /^bobby_tides / }).click();
  const k = page.getByRole("region", { name: "Known writer" });
  await k.getByRole("searchbox").fill("bob");
  await k.getByRole("button", { name: /^Bob E1/ }).click();
  return { q, k };
}

test("bench: nicknames label the question and result, the full report link opens the job", async ({ page }) => {
  const sent: string[] = [];
  await mockApi(page, sent);
  await page.goto("/");
  const { q, k } = await pickPair(page);
  await q.getByLabel("Nickname").fill("Anon");
  await k.getByLabel("Nickname").fill("Bobby");
  const h1 = page.getByRole("heading", { level: 1 });
  await expect(h1).toContainText("Anon");
  await expect(h1).toContainText("Bobby");
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page.getByText("The writing of Anon is consistent with Bobby.")).toBeVisible();
  await expect(page.getByRole("link", { name: "Full report →" })).toHaveAttribute("href", "/report/job-b");
  // A nickname is a label only: the account names go to the API.
  expect(sent[0]).toContain('name="speaker_b"\r\n\r\nbobby_tides');
  // Removing the questioned account brings the search back and disables Compare.
  await q.getByRole("button", { name: "Remove bobby_tides" }).click();
  await expect(q.getByRole("searchbox")).toBeVisible();
  await expect(page.getByRole("button", { name: "Compare", exact: true })).toBeDisabled();
  await expect(page.getByText("Choose an account on each side.")).toBeVisible();
});

test("bench: an inconclusive result gives its reason, not a direction", async ({ page }) => {
  await mockApi(page, [], "INCONCLUSIVE");
  await page.goto("/");
  await pickPair(page);
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page.getByText("Inconclusive", { exact: true }).first()).toBeVisible();
  await expect(page.locator("p", { hasText: "consistent with" })).toHaveCount(0);
});

test("bench: an unreadable file says so in the pool and offers no accounts", async ({ page }) => {
  await mockApi(page, []);
  await page.goto("/");
  await page.locator('input[type="file"]').setInputFiles({ name: "broken.txt", mimeType: "text/plain", buffer: Buffer.from("x") });
  await expect(page.getByText("Couldn’t read this file. Is the Ryuzaki service running?")).toBeVisible();
  await expect(page.getByText("Add files to the evidence pool below, then pick an account here.").first()).toBeVisible();
});

test("bench: strength is stated at the supported bound, and an unvalidated condition says so", async ({ page }) => {
  // LR 2.8 (moderately strong on its own) is beyond the synthetic supported range [-1.5, 1.2].
  await mockApi(page, [], "SUPPORTS", {
    log10_lr_bounds: {
      method: "elub", lower: -1.5, upper: 1.2, source_run: "r", condition_known_messages: 25,
      condition_questioned_messages: 25, n_same_pairs: 40, n_diff_pairs: 60, n_authors: 30,
    },
    mismatch_conditions: [
      { axis: "time_gap", cell: "1 to 6 months", writing_register: "forum", source_analysis: "s", status: "no_data" },
      { axis: "short_questioned", cell: "5 to 9 questioned messages", writing_register: "forum", source_analysis: "s",
        status: "validated", same_author: null, different_author: null },
    ],
  });
  await page.goto("/");
  await pickPair(page);
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page.getByTestId("bench-bound")).toHaveText("log10 LR −1.50 to 1.20 (strength stated at the bound)");
  await expect(page.locator("dt:has-text('Strength') + dd")).toHaveText("moderate");
  const conds = page.getByTestId("bench-conditions");
  await expect(conds).toHaveText("Not validated for this condition: time gap 1 to 6 months (no data).");
  await expect(page.getByText("ENFSI Guideline for Evaluative Reporting in Forensic Science (2015)", { exact: false })).toBeVisible();
});
