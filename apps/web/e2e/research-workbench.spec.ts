// W3-D research workbench. Registry, run files and comparison files are served from the REAL
// committed artifacts/ tree (Playwright route interception), so every asserted number exists in
// those files. The two derived API views (compatibility, score histograms) are stubbed: the
// compatibility answer from the real manifests' fields, the histogram with small SYNTHETIC counts
// (test data only; the endpoint itself is tested in tests/w1_g_api/test_research_artifacts.py).
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page, type Route } from "@playwright/test";

import { LIVE_API as API } from "./liveApi";
const CORS = { "Access-Control-Allow-Origin": `http://127.0.0.1:${process.env.E2E_PORT ?? 3107}` };
const ARTIFACTS = join(__dirname, "..", "..", "..", "artifacts");

const NEURAL = "r0_val_neural-1c1fdcc1-a64970ba";
const BASELINES = "r0_val_baselines-9408a591-a64970ba";
const ASF = "w6_asf_val-6e34fec6-fda8d9ec";
const CMP = "cmp-560643385c50";
const RUN_FILES = ["manifest.json", "metrics.json", "slices.json", "curves.json", "eval_population.json"];

const readJson = (...p: string[]) => JSON.parse(readFileSync(join(ARTIFACTS, ...p), "utf-8"));

function json(route: Route, status: number, body: unknown) {
  return route.fulfill({ status, contentType: "application/json", headers: CORS, body: JSON.stringify(body) });
}

function registryEntry(runId: string) {
  const m = readJson("runs", runId, "manifest.json");
  const p = readJson("runs", runId, "eval_population.json");
  return {
    run_id: runId,
    files: RUN_FILES,
    experiment_id: m.experiment_id,
    run_category: m.run_category,
    dataset_source: m.dataset_source,
    generated_at_utc: m.generated_at_utc,
    split: p.split,
    n_authors: p.n_distinct_authors,
    n_pairs: p.n_pairs,
    pair_manifest_hash: m.pair_manifest_hash,
    git_sha: m.git_sha,
    dirty_tree: m.dirty_tree,
  };
}

async function stub(page: Page) {
  await page.route(`${API}/v1/research/**`, async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    if (path === "/v1/research/runs")
      return json(route, 200, { root: "artifacts/runs", runs: [NEURAL, BASELINES, ASF].map(registryEntry) });
    if (path === "/v1/research/comparisons")
      return json(route, 200, {
        root: "artifacts/comparisons",
        comparisons: [{ comparison_id: CMP, files: ["comparison.json"], run_ids: ["x4_enron_snorm-05e25f80-b3a5cb51"], n_results: 60 }],
      });
    if (path === "/v1/research/compatibility") {
      const [a, b] = [url.searchParams.get("a")!, url.searchParams.get("b")!].map((id) => readJson("runs", id, "manifest.json"));
      const checks = ["pair_manifest_hash", "split_manifest_hash", "dataset_source"].map((f) => ({
        field: f,
        a: a[f],
        b: b[f],
        same: a[f] === b[f],
      }));
      const bad = checks.filter((c) => !c.same);
      return json(route, 200, {
        a: url.searchParams.get("a"),
        b: url.searchParams.get("b"),
        compatible: bad.length === 0,
        checks,
        warnings: bad.map((c) => `${c.field} differs: the runs did not score the same pairs`),
      });
    }
    if (path === "/v1/research/analyses") return json(route, 200, { root: "artifacts/analyses", analyses: [] });
    if (path.startsWith("/v1/research/score-histograms/"))
      return json(route, 200, {
        run_id: NEURAL,
        source: `artifacts/runs/${NEURAL}/predictions.parquet`,
        split: "val",
        statistic: "synthetic test counts",
        edges: { E2: [0, 0.25, 0.5, 0.75, 1] },
        score_semantics: { E2: "uncalibrated_similarity" },
        groups: [
          { comparator: "E2", messages_per_side: "10", stratum: "negative_same_topic", label: 0, counts: [5, 3, 1, 0], n_pairs: 9, n_authors: 7, n_unscored: 0 },
          { comparator: "E2", messages_per_side: "10", stratum: "positive_same_topic", label: 1, counts: [0, 1, 2, 6], n_pairs: 9, n_authors: 6, n_unscored: 0 },
        ],
      });
    let m = /^\/v1\/research\/comparisons\/([^/]+)\/comparison\.json$/.exec(path);
    if (m) return route.fulfill({ status: 200, contentType: "application/json", headers: CORS, body: readFileSync(join(ARTIFACTS, "comparisons", decodeURIComponent(m[1]!), "comparison.json"), "utf-8") });
    m = /^\/v1\/research\/runs\/([^/]+)\/([^/]+)$/.exec(path);
    if (m) {
      try {
        const body = readFileSync(join(ARTIFACTS, "runs", decodeURIComponent(m[1]!), decodeURIComponent(m[2]!)), "utf-8");
        return route.fulfill({ status: 200, contentType: "application/json", headers: CORS, body });
      } catch {
        /* fall through */
      }
    }
    return json(route, 404, { code: "not_found", message: "Resource not found.", request_id: "t" });
  });
}

test("registry lists runs with distinct authors from eval_population.json and filters", async ({ page }) => {
  await stub(page);
  await page.goto("/research");
  await expect(page.getByRole("heading", { name: "Research workbench" })).toBeVisible();
  const row = page.getByTestId(`run-${NEURAL}`);
  await expect(row.getByText("200", { exact: true })).toHaveAttribute("data-source", `artifacts/runs/${NEURAL}/eval_population.json`);
  await expect(row.getByText("1548", { exact: true })).toBeVisible();
  await page.getByLabel("Dataset").selectOption("asf_mailing_lists");
  await expect(page.getByTestId(`run-${NEURAL}`)).toHaveCount(0);
  await expect(page.getByTestId(`run-${ASF}`)).toBeVisible();
});

test("run dashboard: primary metric with CI and source, slices, histograms", async ({ page }) => {
  await stub(page);
  await page.goto(`/research/run?id=${NEURAL}`);
  await expect(page.getByRole("heading", { name: "Run dashboard" })).toBeVisible();
  const e2 = page.getByTestId("primary-E2");
  const src = `artifacts/runs/${NEURAL}/metrics.json · records[10]`;
  await expect(e2.getByText("0.734", { exact: true })).toHaveAttribute("data-source", src);
  await expect(e2.getByText("0.496", { exact: true })).toBeVisible(); // CI lower, same record
  await expect(page.getByTestId("slice-table")).toBeVisible();
  await page.getByText(/^Provenance/).click();
  await expect(page.getByText("convokit_subreddit-limited-2026-11-23")).toBeVisible();

  await page.getByRole("button", { name: /Load score histograms/ }).click();
  const neg = page.getByTestId("hist-negative_same_topic");
  await expect(neg).toContainText("different authors");
  await expect(neg.getByText("7", { exact: true })).toHaveAttribute("data-source", /predictions\.parquet/);

  await page.getByRole("button", { name: /Load ROC/ }).click();
  await expect(page.getByRole("img", { name: /zoomed to FPR 0 to 5%/ })).toBeVisible();
  await expect(page.getByRole("img", { name: /Precision–recall/ })).toBeVisible();
});

test("two runs on different pairs are flagged as not comparable", async ({ page }) => {
  await stub(page);
  await page.goto("/research");
  await page.getByLabel(`Tick ${NEURAL} for comparison`).check();
  await page.getByLabel(`Tick ${ASF} for comparison`).check();
  await page.getByRole("button", { name: "Compare the two ticked runs" }).click();
  await expect(page.getByTestId("compat-verdict")).toContainText("did not score the same pairs");
});

test("two runs on the same pair manifest are comparable", async ({ page }) => {
  await stub(page);
  await page.goto(`/research/compare?a=${NEURAL}&b=${BASELINES}`);
  await expect(page.getByTestId("compat-verdict")).toContainText("Yes: same pair manifest");
});

test("paired comparison shows A − B with CI and the file's verdict", async ({ page }) => {
  await stub(page);
  await page.goto(`/research/compare?cmp=${CMP}`);
  const table = page.getByTestId("paired-table");
  const src = `artifacts/comparisons/${CMP}/comparison.json · results[0]`;
  await expect(table.getByText("0.196", { exact: true })).toHaveAttribute("data-source", src);
  await expect(table.getByText("A better (CI above 0)").first()).toBeVisible();
});

test("API down shows an error, not numbers", async ({ page }) => {
  await page.route(`${API}/v1/research/**`, (route) => route.abort());
  await page.goto("/research");
  await expect(page.locator("p[role=alert]")).toContainText("Could not reach the API");
  await expect(page.locator("[data-source]")).toHaveCount(0);
});
