// W3-E error explorer. The API's /v1/research routes are stubbed (Playwright route interception)
// with the REAL committed files read from artifacts/, so the page is checked against the actual
// artifact shapes and every asserted number exists in those files.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page, type Route } from "@playwright/test";

const API = "http://localhost:8000";
const CORS = { "Access-Control-Allow-Origin": `http://127.0.0.1:${process.env.E2E_PORT ?? 3107}` };
const ARTIFACTS = join(__dirname, "..", "..", "..", "artifacts");

const RUNS = {
  "w3a_reddit_luar_q5_slicemax_auth-621179ac": ["manifest.json", "metrics.json", "slices.json", "curves.json"],
  "w3a_nus_luar_q5_slicemax-e912aa73": ["manifest.json", "metrics.json", "slices.json"],
  "w3a_ubuntu_luar_q5_slicemax_auth-2c2ccc16": ["manifest.json", "metrics.json", "slices.json"],
} as const;
const ANALYSES = ["w3e_failures-forum-238bb3a1", "w3e_failures-irc-c241c0b8", "x17_size_scaling-irc-7b355e98"];

function json(route: Route, status: number, body: unknown) {
  return route.fulfill({ status, contentType: "application/json", headers: CORS, body: JSON.stringify(body) });
}

async function stubResearch(page: Page) {
  await page.route(`${API}/v1/research/**`, async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/v1/research/runs") {
      return json(route, 200, {
        root: "artifacts/runs",
        runs: Object.entries(RUNS).map(([run_id, files]) => ({ run_id, files, run_category: "VALIDATE" })),
      });
    }
    if (path === "/v1/research/analyses") {
      return json(route, 200, {
        root: "artifacts/analyses",
        analyses: ANALYSES.map((analysis_id) => ({ analysis_id, files: ["report.json"] })),
      });
    }
    const m = /^\/v1\/research\/(runs|analyses)\/([^/]+)\/([^/]+)$/.exec(path);
    if (!m) return json(route, 404, { code: "not_found", message: "Resource not found.", request_id: "t" });
    const body = readFileSync(join(ARTIFACTS, m[1], decodeURIComponent(m[2]), decodeURIComponent(m[3])), "utf-8");
    return route.fulfill({ status: 200, contentType: "application/json", headers: CORS, body });
  });
}

test("primary metric, slices and failure findings come from committed files", async ({ page }) => {
  await stubResearch(page);
  await page.goto("/research/errors");
  await expect(page.getByRole("heading", { name: "Error explorer" })).toBeVisible();

  // Default run: the reference run of the first W3-E analysis (forum -> reddit run).
  const runSelect = page.getByLabel("Run (artifacts/runs/…)");
  await expect(runSelect).toHaveValue("w3a_reddit_luar_q5_slicemax_auth-621179ac");

  const primary = page.getByTestId("primary-F-tpr_at_fpr_0p05");
  const src = "artifacts/runs/w3a_reddit_luar_q5_slicemax_auth-621179ac/metrics.json · records[10]";
  await expect(primary.getByText("0.890", { exact: true })).toHaveAttribute("data-source", src);
  await expect(primary.getByText("0.705", { exact: true })).toHaveAttribute("title", `Source: ${src}`);
  await expect(primary.getByText("100", { exact: true })).toBeVisible(); // distinct authors
  // The 1% row is insufficient in the file: "unavailable", never a number.
  const exploratory = page.getByTestId("primary-F-tpr_at_fpr_0p01");
  await expect(exploratory.getByText("unavailable").first()).toBeVisible();
  await expect(exploratory.getByText("insufficient")).toBeVisible();

  // Slice table: rows are messages per side, columns negative strata.
  const table = page.getByTestId("slice-table");
  await expect(table.getByRole("columnheader", { name: "Same topic" })).toBeVisible();
  await expect(table.getByRole("rowheader", { name: "10 known × 5 questioned" })).toBeVisible();

  // Every number on the page names a committed file.
  const sources = await page.locator("[data-source]").evaluateAll((els) => els.map((e) => e.getAttribute("data-source") ?? ""));
  expect(sources.length).toBeGreaterThan(50);
  for (const s of sources) expect(s).toMatch(/^artifacts\/(runs|analyses)\/[^/]+\/[a-z_]+\.json/);

  // W3-E findings: both registers, numbers sourced from report.json; non-W3-E analyses skipped.
  const forum = page.getByTestId("failures-w3e_failures-forum-238bb3a1");
  await expect(forum.getByRole("heading", { name: "Failure analysis: forum" })).toBeVisible();
  await expect(forum.locator('[data-source$="false_supports.stratum_base.negative_same_topic"]')).toHaveText("188");
  await expect(page.getByTestId("failures-w3e_failures-irc-c241c0b8")).toBeVisible();
  await expect(page.getByTestId("failures-x17_size_scaling-irc-7b355e98")).toHaveCount(0);

  // ROC loads on demand from curves.json.
  await page.getByRole("button", { name: "Load ROC curve" }).click();
  await expect(page.getByRole("img", { name: /ROC curve for F/ })).toBeVisible();
});

test("an unmeasurable primary slice reads 'unavailable' and the run is kept in the URL", async ({ page }) => {
  await stubResearch(page);
  await page.goto("/research/errors");
  await page.getByLabel("Run (artifacts/runs/…)").selectOption("w3a_nus_luar_q5_slicemax-e912aa73");
  await expect(page).toHaveURL(/run=w3a_nus_luar_q5_slicemax-e912aa73/);
  const primary = page.getByTestId("primary-F-tpr_at_fpr_0p05");
  const cell = primary.getByText("unavailable").first();
  await expect(cell).toHaveAttribute("title", /metrics\.json · records\[10\] \(insufficient: negative pairs 0/);
  await expect(primary.getByText("22", { exact: true })).toBeVisible(); // authors still reported

  // Reference-run button in the IRC findings switches the run.
  await page.getByTestId("failures-w3e_failures-irc-c241c0b8").getByRole("button", { name: /Open w3a_ubuntu/ }).click();
  await expect(page.getByLabel("Run (artifacts/runs/…)")).toHaveValue("w3a_ubuntu_luar_q5_slicemax_auth-2c2ccc16");
});

test("API down shows an error, not numbers", async ({ page }) => {
  await page.route(`${API}/v1/research/**`, (route) => route.abort());
  await page.goto("/research/errors");
  await expect(page.locator("p[role=alert]")).toContainText("Could not reach the API");
  await expect(page.locator("[data-source]")).toHaveCount(0);
});

test("linked from the classic header, not from the case workspace", async ({ page }) => {
  await stubResearch(page);
  await page.goto("/classic");
  await page.getByRole("navigation", { name: "Site" }).getByRole("link", { name: "Research: errors" }).click();
  await expect(page).toHaveURL(/\/research\/errors/);
  await page.goto("/");
  await expect(page.locator('a[href="/research/errors"]')).toHaveCount(0);
});
