// Settings > Methods and validation > Multiple authors (Phase 06 research view) against the real
// API (LIVE_API), which serves the FICTIONAL fixture tests/fixtures/synthetic_only/
// forensic_research_fictional: every number shown is the file's, the HANDOFF Withhold gate sits
// beside them, and an absent file is "unavailable" with no number.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "@playwright/test";

const FIX = join(__dirname, "..", "..", "..", "tests", "fixtures", "synthetic_only", "forensic_research_fictional");
const RESULTS = JSON.parse(readFileSync(join(FIX, "phase06_followup", "results.json"), "utf8"));

test("multiple authors: file values with the release gate; unavailable without the file", async ({ page }) => {
  await page.goto("/research/multiple-authors");
  const view = page.getByTestId("multiple-authors");
  await expect(page.getByRole("link", { name: "Multiple authors" })).toBeVisible();
  await expect(view).toContainText("Experimental");
  await expect(view.getByTestId("withhold")).toContainText("Fictional withhold sentence");

  const pooled = view.locator('tr[data-slice="pooled"]');
  const p = RESULTS.evaluation.pooled;
  await expect(pooled).toContainText(p.metrics.context.f1.toFixed(4), { timeout: 30_000 });
  await expect(pooled).toContainText(p.metrics.logistic.f1.toFixed(4));
  await expect(pooled).toContainText(p.context_minus_logistic_ci95[0].toFixed(4));
  await expect(view.locator('tr[data-slice="medium"]')).toContainText(RESULTS.evaluation.medium.context_minus_all_boundary_ci95[0].toFixed(4));
  await expect(view).toContainText(`evaluation ${RESULTS.duplicate_exclusions.evaluation}`);
  await expect(view).toContainText("No-boundary control");

  // Without the file: unavailable, no table, the gate still shown.
  await page.route(/\/v1\/research\/phase06$/, (route) =>
    route.fulfill({
      json: { status: "unavailable", reason: "not_found", source: "phase06_followup/results.json", slices: [], gate: { status: "unavailable", source: "HANDOFF.md" } },
    }),
  );
  await page.reload();
  await expect(view.getByTestId("results-unavailable")).toContainText("Phase 06 results: unavailable");
  await expect(view.getByTestId("gate-unavailable")).toBeVisible();
  await expect(view.locator("table")).toHaveCount(0);
});
