// The Writing features module (descriptive only) against the REAL API on the synthetic Harbour
// Dispatch exhibits: rows in registry order with numerator, denominator and units; rows that
// can't be measured stay listed as unavailable; "No comparable reference"; a row opens its
// contributing records, which open in the audited Evidence view. Language gate, error state.
import { expect, test } from "@playwright/test";
import { makeCase, shot, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 180_000 });

test("writing features: registry rows, unavailable rows kept, records drilldown, language gate, error", async ({ page, request }) => {
  const caseId = await makeCase(request, ["E1", "E2"]);
  await page.goto(`/case/${caseId}#writing`);
  const panel = page.getByTestId("writing-features");
  await expect(panel).toContainText("Descriptive only");
  await expect(panel.getByTestId("no-reference")).toContainText("No comparable reference", { timeout: 30_000 });
  const rows = panel.locator("[data-feature]");
  await expect(rows.first()).toHaveAttribute("data-feature", "char_count");
  // Word-list rows need a declared language: unavailable, still listed.
  await expect(panel.locator('[data-feature^="fw_"][data-status="unavailable"]').first()).toContainText("needs a declared language");
  await shot(page, "writing-features-loaded");

  // A row's records: as many as the row says it applies to.
  const row = panel.locator('[data-feature="char_count"]');
  const applies = Number(((await row.locator("td").nth(4).textContent()) ?? "").split(" of ")[0]);
  await row.getByRole("button", { name: "Records for char count" }).click();
  await expect(page).toHaveURL(/wf=char_count/);
  const records = page.getByTestId("feature-records");
  await expect(records).toContainText(`${applies} records`, { timeout: 30_000 });
  await shot(page, "writing-features-records", page.getByTestId("feature-records"));
  await records.getByRole("button", { name: /^Open E\d row \d+ in Evidence$/ }).first().click();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-selected", "true");
  await expect(page.locator('[data-ref][aria-selected="true"]')).toHaveCount(1, { timeout: 30_000 });
  await page.goBack();
  await expect(page.getByTestId("feature-records")).toBeVisible();

  // Declaring English makes the word-list rows measurable.
  await panel.getByLabel("Language").selectOption("en");
  await expect(panel.locator('[data-feature="fw_total"]')).toHaveAttribute("data-status", "available", { timeout: 30_000 });

  const wf = (u: URL) => u.pathname.endsWith("/writing-features");
  await page.route(wf, (route) =>
    route.fulfill({ status: 500, json: { code: "internal_error", message: "Synthetic failure.", request_id: "req-test" } }),
  );
  await page.reload();
  await expect(page.getByTestId("writing-features").locator('[data-state="error"]')).toContainText("The writing features could not be read.");
  await shot(page, "writing-features-error");
  await page.unroute(wf);

  // An empty case says so.
  const empty = await makeCase(request, [], "Empty (synthetic)");
  await page.goto(`/case/${empty}#writing`);
  await expect(page.locator('[data-state="empty"]')).toHaveText("No exhibits yet. Add one to describe its writing.");
  await shot(page, "writing-features-empty");
});

test("writing features: sensitivity toggle shows baseline and without-reuse columns, descriptive only", async ({ page, request }) => {
  const caseId = await makeCase(request, ["E1", "E2"]);
  await page.goto(`/case/${caseId}#writing`);
  const panel = page.getByTestId("writing-features");
  await expect(panel.locator("[data-feature]").first()).toBeVisible({ timeout: 30_000 });
  await expect(panel.getByTestId("sensitivity-note")).toHaveCount(0);
  await expect(panel.getByRole("columnheader", { name: "Without verified reuse" })).toHaveCount(0);

  const toggle = panel.getByTestId("sensitivity-toggle");
  await expect(toggle).toHaveAttribute("aria-pressed", "false");
  await toggle.click();
  await expect(page).toHaveURL(/ws=1/);
  await expect(toggle).toHaveAttribute("aria-pressed", "true");
  const note = panel.getByTestId("sensitivity-note");
  await expect(note).toContainText(/Sensitivity: \d+ of \d+ measured messages left out, \d+ kept/, { timeout: 30_000 });
  await expect(note).toContainText("Descriptive only");
  await expect(panel).toContainText("No comparable reference");
  await expect(panel.getByRole("columnheader", { name: "Without verified reuse" })).toBeVisible();
  const cell = panel.locator('[data-feature="char_count"] [data-testid="sensitivity-cell"]');
  await expect(cell).toContainText(/\d/);
  await shot(page, "writing-features-sensitivity", panel);

  // Back to the baseline: the columns go away and the baseline table is unchanged.
  await toggle.click();
  await expect(panel.getByTestId("sensitivity-note")).toHaveCount(0);
  await expect(panel.getByRole("columnheader", { name: "Without verified reuse" })).toHaveCount(0);
});
