import { expect, test, type Page } from "@playwright/test";

// Cross-compare against mocked /v1 routes. All names are synthetic.
const CASE_ID = "0123456789abcdef0123456789abcdef";
const verdict = { kind: "irc", score: 0.9, status: "ok" };
const sp = (speaker: string, n: number) => ({ speaker, n_messages: n, n_tokens: n * 10, register_check: verdict });
const preview = (format: string, speakers: ReturnType<typeof sp>[]) => ({
  format,
  parser_version: "t",
  sha256: "ab".repeat(32),
  n_bytes: 900,
  n_messages: 90,
  n_unparsed_lines: 0,
  excluded_reason_counts: {},
  speakers,
  register_check: verdict,
  warnings: [],
});
const FILES = [
  { file_id: "E1", filename: "tips.json", added_at: "2026-12-01T00:00:00Z", tags: [], preview: preview("telegram", [sp("Anon Q", 40), sp("Quiet Q", 30)]) },
  { file_id: "E2", filename: "crew.json", added_at: "2026-12-01T00:00:00Z", tags: [], preview: preview("discord", [sp("Cand A", 50), sp("Cand B", 45), sp("Tiny", 2)]) },
];
const CASE = {
  case_id: CASE_ID, name: "Synthetic inquiry", description: "", created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z",
  retention_days: 30, delete_after: "2026-12-31T00:00:00Z", n_files: 2, n_comparisons: 0, n_links: 0,
  choices: { known: null, questioned: null }, notes: "", notes_revision: 0, links: [], files: FILES, comparisons: [],
};
const acct = (side: string, account: string, n: number, usable = true) => ({ side, account, n_messages: n, usable, reason: usable ? null : "insufficient_input" });
const pair = (questioned: string, candidate: string, decision: string, llr: number | null, sim: number) => ({
  questioned, candidate, decision, abstention_reason: decision === "INCONCLUSIVE" ? "evidence_between_thresholds" : null,
  log10_likelihood_ratio: llr, calibration_population: "synthetic population", similarity: sim, n_questioned: 40, n_candidate: 50,
});

function response(all: boolean, planned: boolean, nPairs?: number, many = false) {
  const accounts = [
    acct("questioned", "Anon Q", 40),
    ...(all ? [acct("questioned", "Quiet Q", 30)] : []),
    acct("candidate", "Cand A", 50), acct("candidate", "Cand B", 45), acct("candidate", "Tiny", 2, false),
  ];
  const pairs = all
    ? [pair("Anon Q", "Cand B", "SUPPORTS", 2.6, 0.95), pair("Quiet Q", "Cand A", "INCONCLUSIVE", 0.2, 0.8), pair("Anon Q", "Cand A", "INCONSISTENT", -1.5, 0.7), pair("Quiet Q", "Cand B", "INCONSISTENT", -2.5, 0.6)]
    : [pair("Anon Q", "Cand B", "SUPPORTS", 2.6, 0.95), pair("Anon Q", "Cand A", "INCONSISTENT", -1.5, 0.7)];
  if (many && !all) for (let i = 0; i < 12; i++) pairs.push(pair("Anon Q", `Extra ${i}`, "INCONCLUSIVE", 0.1, 0.5 - i / 100));
  return {
    mode: all ? "all_vs_all" : "one_vs_all", model_profile: "luar", model_version: "v", is_mock: false, accounts,
    n_pairs: nPairs ?? pairs.length, n_messages_to_read: 135, max_pairs: 2500, planned_only: planned,
    pairs: planned ? [] : pairs, elapsed_ms: planned ? null : 1200, encoder_cache: null,
  };
}

async function mockApi(page: Page, opts: { tooMany?: boolean; many?: boolean } = {}) {
  const sent: Record<string, unknown>[] = [];
  await page.route("**/v1/**", async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const ok = (d: unknown, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(d) });
    if (path === "/v1/models") return ok({ models: [{ model_profile: "luar", model_version: "v", is_mock: false, description: "", score_semantics: "uncalibrated_similarity", calibrated: true, calibration_population: null }] });
    if (path === "/v1/cases") return ok({ cases: [{ case_id: CASE_ID, name: "Synthetic inquiry" }] });
    if (path === `/v1/cases/${CASE_ID}`) return ok(CASE);
    if (path === `/v1/cases/${CASE_ID}/cross-compare`) {
      const body = JSON.parse(req.postData() ?? "{}");
      sent.push(body);
      const all = !("account" in body);
      return ok(response(all, body.plan_only, opts.tooMany && all ? 9999 : undefined, opts.many));
    }
    return route.fulfill({ status: 404, contentType: "application/json", body: "{}" });
  });
  return sent;
}

test("one account against a file: plan, run, ranked list, bench hand-off", async ({ page }) => {
  const sent = await mockApi(page);
  await page.goto("/search");
  await expect(page.getByRole("heading", { name: "Cross-compare" })).toBeVisible();
  await expect(page.getByText("1 left out: too few messages")).toBeVisible();
  await expect(page.locator("p", { hasText: "pairs" }).first()).toContainText("1 × 2 accounts");
  await page.getByRole("button", { name: "Run" }).click();
  const rows = page.locator("ol li");
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(0)).toContainText("Cand B");
  await expect(rows.nth(0)).toContainText("Supports");
  await expect(rows.nth(1)).toContainText("Inconsistent");
  const href = await rows.nth(0).getByRole("link", { name: "Bench" }).getAttribute("href");
  expect(href).toBe(`/?case=${CASE_ID}&q=${encodeURIComponent("E1:Anon Q")}&k=${encodeURIComponent("E2:Cand B")}`);
  // Changing a picker afterwards doesn't re-point the result at other files.
  await page.getByLabel("Compare against", { exact: true }).selectOption("E1");
  expect(await rows.nth(0).getByRole("link", { name: "Bench" }).getAttribute("href")).toBe(href);
  const run = sent.find((b) => b.plan_only === false);
  expect(run).toMatchObject({ questioned_file_id: "E1", candidates_file_id: "E2", account: "Anon Q", model_profile: "luar" });
  await expect(page.getByText("A lead list, not a finding")).toBeVisible();
});

test("every account: matrix, top match ringed, a square opens its detail", async ({ page }) => {
  const sent = await mockApi(page);
  await page.goto(`/search?case=${CASE_ID}`);
  await page.getByLabel("Account", { exact: true }).selectOption({ label: "Every account (all against all)" });
  await expect(page.getByText("2 × 2 accounts")).toBeVisible();
  await page.getByRole("button", { name: "Run" }).click();
  await expect(page.getByRole("heading", { name: "All against all" })).toBeVisible();
  const cells = page.locator("table button");
  await expect(cells).toHaveCount(4);
  // Detail starts on the strongest pair, then follows a click.
  const detail = page.locator("aside");
  await expect(detail).toContainText("Cand B");
  await expect(detail).toContainText("Supports");
  await page.getByRole("button", { name: "Quiet Q against Cand B: Inconsistent" }).click();
  await expect(detail).toContainText("Quiet Q");
  await expect(detail).toContainText("Rank in its row");
  await expect(detail).toContainText("2 of 2");
  await page.getByRole("button", { name: "Similarity" }).click();
  await expect(page.getByText(/uncalibrated similarity, 0\.60 to 0\.95/)).toBeVisible();
  expect(sent.filter((b) => b.plan_only === false).every((b) => !("account" in b))).toBe(true);
});

test("too many pairs: run is disabled with a reason", async ({ page }) => {
  await mockApi(page, { tooMany: true });
  await page.goto("/search");
  await page.getByLabel("Account", { exact: true }).selectOption({ label: "Every account (all against all)" });
  await expect(page.getByText("More than 2,500 pairs: pick one account.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Run" })).toBeDisabled();
});

test("matrix detail: likelihood ratio in words, bench hand-off, strongest pairs pick a square", async ({ page }) => {
  await mockApi(page);
  await page.goto(`/search?case=${CASE_ID}`);
  await page.getByLabel("Account", { exact: true }).selectOption({ label: "Every account (all against all)" });
  await page.getByRole("button", { name: "Run" }).click();
  const detail = page.locator("aside");
  // 10^2.6 ≈ 398: shown as a ratio for the side it favours, never as a probability.
  await expect(detail).toContainText("398 : 1");
  await expect(detail).toContainText("for the same writer");
  await expect(detail).toContainText("Calibrated on synthetic population.");
  await expect(detail.getByRole("link", { name: "Open on the bench" })).toHaveAttribute(
    "href",
    `/?case=${CASE_ID}&q=${encodeURIComponent("E1:Anon Q")}&k=${encodeURIComponent("E2:Cand B")}`,
  );
  const strongest = page.locator("div", { has: page.getByRole("heading", { name: "Pairs that support a common writer" }) }).last();
  await expect(strongest.locator("li")).toHaveCount(1);
  await page.getByRole("button", { name: "Quiet Q against Cand A: Inconclusive" }).click();
  await expect(detail).toContainText("Why: between the thresholds");
  await strongest.getByRole("button", { name: /Anon Q/ }).click();
  await expect(detail).toContainText("Anon Q");
  await expect(detail).toContainText("Supports");
});

test("ranked list shows 12, then all on request", async ({ page }) => {
  await mockApi(page, { many: true });
  await page.goto("/search");
  await page.getByRole("button", { name: "Run" }).click();
  const rows = page.locator("section ol").first().locator("li");
  await expect(rows).toHaveCount(12);
  await page.getByRole("button", { name: "Show all 14" }).click();
  await expect(rows).toHaveCount(14);
});
