// The comparison bench (home page): pick a questioned account and a known person from the evidence
// pool, compare, and read the summary. The API is mocked; the demo files are synthetic.
import { expect, test, type Page } from "@playwright/test";

const SPEAKERS: Record<string, [string, number][]> = {
  "harbour-crew-discord.json": [["Bob", 70], ["Alice", 60]],
  "texts-bob25.txt": [["bob25", 55], ["Jo", 40]],
  "harbour-tips-telegram.json": [["booob43", 40], ["nightjar", 40]],
};
const rate = (v: number) => ({ value: v, ci_lower: null, ci_upper: null, numerator: 0, denominator: 0 });
const outcome = (s: number, n: number, x: number) => ({
  n_authors: 50, n_pairs: 60, supports: rate(s), inconclusive: rate(n), inconsistent: rate(x), misleading_lr: rate(0),
});

async function mockApi(page: Page, sent: string[]) {
  await page.route("**/v1/**", async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const ok = (body: unknown) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
    if (path === "/v1/models") return ok({ models: [{ model_profile: "luar", is_mock: false, calibrated: true }] });
    if (path === "/v1/parse-preview") {
      const name = Object.keys(SPEAKERS).find((n) => (req.postData() ?? "").includes(n)) ?? "";
      const format = name.endsWith(".txt") ? "whatsapp" : name.includes("discord") ? "discord" : "telegram";
      return ok({
        format, parser_version: "t", sha256: "ab".repeat(32), n_bytes: 10, n_messages: 100, n_unparsed_lines: 0,
        excluded_reason_counts: {}, warnings: [],
        speakers: SPEAKERS[name].map(([speaker, n]) => ({ speaker, n_messages: n, n_tokens: n * 8, first_message_utc: "2024-03-02T09:00:00Z", last_message_utc: "2024-04-04T09:00:00Z" })),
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
          decision: "SUPPORTS", abstention_reason: null, log10_likelihood_ratio: 2.8, calibration_population: "synthetic",
          case_validation: {
            writing_register: "forum", calibration_population: "synthetic", validated_run: "r",
            condition_known_messages: 25, condition_questioned_messages: 25, case_known_messages: 25, case_questioned_messages: 25,
            same_author: outcome(0.98, 0.02, 0), different_author: outcome(0.06, 0.1, 0.84), cllr: 0.2, note: "",
          },
          style_features: {
            writing_register: "forum", source_analysis: "s", note: "",
            features: [{ name: "f1", label: "ends messages with no punctuation", units: "fraction", value_known: 0.9, value_questioned: 0.8, percentile_known: 98, percentile_questioned: 96, difference: "similar", shared_unusual: true, validated_auc: 0.68, validated_auc_ci_lower: null, validated_auc_ci_upper: null, validated_n_authors: 50 }],
          },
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
  await q.getByRole("searchbox").fill("boo");
  await q.getByRole("button", { name: /^booob43 / }).click();
  const k = page.getByRole("region", { name: "Known writer" });
  await k.getByRole("searchbox").fill("bob");
  await k.getByRole("button", { name: /^Bob E1/ }).click();
  await k.getByRole("button", { name: "Add another account of the same person" }).click();
  // Files are told apart by exhibit and name, not only by app.
  await k.getByRole("button", { name: "E2 · texts-bob25.txt" }).click();
  await k.getByRole("button", { name: /^bob25 / }).click();
  await expect(k.getByText("Linked as one person: your assumption", { exact: false })).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("booob43");

  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page.getByText("Supports", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("98 in 100")).toBeVisible();
  await expect(page.getByRole("img", { name: /for the same writer/ })).toBeVisible();
  await expect(page.getByText("Each habit is weak evidence on its own", { exact: false })).toBeVisible();
  // Known = Bob (file_a), questioned = booob43 (file_b), bob25 pooled into the known side.
  expect(sent[0]).toContain('name="speaker_a"\r\n\r\nBob');
  expect(sent[0]).toContain('name="speaker_b"\r\n\r\nbooob43');
  expect(sent[0]).toContain('"speaker":"bob25"');
});
