// Declared export coverage in the scope sidebar, against the REAL API on the synthetic Harbour
// Dispatch exhibits: a full declaration compares event rates and gives heatmap covered hours, a
// partial one is incomplete coverage with no rates, removing them returns to "not declared", a
// reload keeps them (URL scope), and the form and the API refuse bad declarations inline.
import { expect, test, type Locator, type Page } from "@playwright/test";
import { join } from "node:path";
import { makeCase, shot, SHOTS } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 180_000 });

const EVENT = "#timeline?ev=2026-03-01T07:42:00+00:00&dur=3600";
const FULL_E1 = "E1/2026-03-01T00:00:00Z/2026-03-02T00:00:00Z";
const FULL_E2 = "E2/2026-03-01T00:00:00Z/2026-03-02T00:00:00Z";
const PART_E1 = "E1/2026-03-01T07:00:00Z/2026-03-01T08:00:00Z";

const cov = (page: Page) => page.getByTestId("coverage-declarations");
const perExhibit = (page: Page) => page.getByTestId("event-compare").getByRole("table", { name: "Per exhibit" });
const status = (page: Page, file: string) => page.getByTestId("event-compare").getByTestId(`coverage-${file}`);
const rowOf = (page: Page, file: string) => perExhibit(page).getByRole("row").filter({ has: page.getByTestId(`coverage-${file}`) });
const heatStatus = (page: Page) => page.getByTestId("heatmap-coverage");

/** Declare [from, to) for an exhibit; `offset` overrides the one filled from the display zone. */
async function declare(c: Locator, file: string, from: string, to: string, offset?: string) {
  if (await c.getByRole("button", { name: "Declare coverage" }).isVisible()) await c.getByRole("button", { name: "Declare coverage" }).click();
  await c.getByRole("combobox", { name: "Exhibit", exact: true }).selectOption(file);
  await c.getByLabel("From (UTC)", { exact: true }).fill(from);
  await c.getByLabel("To (UTC)", { exact: true }).fill(to);
  await expect(c.getByLabel("From UTC offset")).toHaveValue("+00:00");
  if (offset) {
    await c.getByLabel("From UTC offset").fill(offset);
    await c.getByLabel("To UTC offset").fill(offset);
  }
  await c.getByRole("button", { name: "Declare", exact: true }).click();
}

test("coverage: full declaration compares rates; partial is incomplete; remove returns to not declared; reload keeps it", async ({
  page,
  request,
}) => {
  const caseId = await makeCase(request, ["E1", "E2"]);
  await page.goto(`/case/${caseId}${EVENT}`);
  await expect(page.getByRole("table", { name: "Windows before and after the event" })).toBeVisible({ timeout: 30_000 });
  // Nothing declared: the per-exhibit table is folded and reads "not declared".
  await expect(status(page, "E1")).toHaveText("not declared");
  await expect(heatStatus(page)).toContainText("Coverage: not declared");
  await expect(cov(page)).toContainText("The export does not establish it.");

  // Full coverage for both exhibits: E1 in UTC, E2 typed with an explicit +01:00 offset.
  await declare(cov(page), "E1", "2026-03-01T00:00", "2026-03-02T00:00");
  await declare(cov(page), "E2", "2026-03-01T01:00", "2026-03-02T01:00", "+01:00");
  await expect(page).toHaveURL(new RegExp(`cov=${FULL_E1},${FULL_E2}`.replace(/\+/g, "\\+")));
  await expect(cov(page).locator(`[data-coverage="${FULL_E2}"]`)).toContainText("1 Mar 2026, 00:00 –");
  await expect(cov(page).locator(`[data-coverage="${FULL_E2}"]`)).toContainText("24 h");
  await expect(status(page, "E1")).toHaveText("declared, fully covered", { timeout: 30_000 });
  await expect(status(page, "E2")).toHaveText("declared, fully covered");
  await expect(rowOf(page, "E1")).toContainText("1 h / 1 h");
  await expect(rowOf(page, "E1")).toContainText("→");
  await expect(heatStatus(page)).toContainText("declared, common to every selected exhibit");
  await expect(heatStatus(page)).toContainText("Covered");
  await shot(page, "coverage-declared-full", page.getByTestId("heatmap"));
  await shot(page, "coverage-sidebar-full");

  // Reload keeps the declarations (they are URL scope) and the comparison.
  await page.reload();
  await expect(cov(page).locator("[data-coverage]")).toHaveCount(2);
  await expect(status(page, "E2")).toHaveText("declared, fully covered", { timeout: 30_000 });

  // Only E1 declared: the heatmap's sources differ, E2 has no declaration.
  await cov(page).getByRole("button", { name: /^Remove E2 coverage/ }).click();
  await expect(page).not.toHaveURL(/E2\//);
  await expect(status(page, "E2")).toHaveText("not declared", { timeout: 30_000 });
  await expect(heatStatus(page)).toContainText("differs across sources");

  // A partial declaration (07:00-08:00) does not cover the windows: counts stay, no rates.
  await cov(page).getByRole("button", { name: /^Remove E1 coverage/ }).click();
  await declare(cov(page), "E1", "2026-03-01T07:00", "2026-03-01T08:00");
  await expect(page).toHaveURL(new RegExp(`cov=${PART_E1}`));
  await expect(status(page, "E1")).toHaveText("incomplete coverage", { timeout: 30_000 });
  await expect(rowOf(page, "E1")).toContainText("no rates");
  await expect(rowOf(page, "E1")).not.toContainText("→");
  await shot(page, "coverage-incomplete", page.getByTestId("event-compare"));

  // Removing the last one: nothing declared anywhere.
  await cov(page).getByRole("button", { name: /^Remove E1 coverage/ }).click();
  await expect(page).not.toHaveURL(/cov=/);
  await expect(status(page, "E1")).toHaveText("not declared", { timeout: 30_000 });
  await expect(heatStatus(page)).toContainText("Coverage: not declared");
  await expect(cov(page).locator("[data-coverage]")).toHaveCount(0);
  await page.reload();
  await expect(status(page, "E1")).toHaveText("not declared", { timeout: 30_000 });
});

test("coverage: the form refuses a bad declaration; the API's 400 and 422 show inline", async ({ page, request }) => {
  const caseId = await makeCase(request, ["E1", "E2"]);
  await page.goto(`/case/${caseId}#timeline`);
  const c = cov(page);
  await c.getByRole("button", { name: "Declare coverage" }).click();

  // Start after the end.
  await c.getByLabel("From (UTC)", { exact: true }).fill("2026-03-02T00:00");
  await c.getByLabel("To (UTC)", { exact: true }).fill("2026-03-01T00:00");
  await c.getByRole("button", { name: "Declare", exact: true }).click();
  await expect(c.getByRole("alert")).toHaveText("The start must be before the end.");
  // An offset is required.
  await c.getByLabel("To (UTC)", { exact: true }).fill("2026-03-03T00:00");
  await c.getByLabel("From UTC offset").fill("");
  await c.getByRole("button", { name: "Declare", exact: true }).click();
  await expect(c.getByRole("alert")).toContainText("Enter the start's UTC offset");
  await expect(page).not.toHaveURL(/cov=/);

  // Only exhibits in scope are offered.
  await page.getByTestId("scope-bar").getByRole("checkbox", { name: /^E2 / }).click();
  await expect(c.getByRole("combobox", { name: "Exhibit", exact: true }).locator("option")).toHaveText([/^E1 /]);

  // An impossible date edited into the URL: the API's 400 is shown in the sidebar.
  await page.goto(`/case/${caseId}#timeline?cov=E1/2026-02-30T00:00:00Z/2026-03-02T00:00:00Z`);
  await page.reload();
  await expect(cov(page).getByTestId("coverage-refused")).toContainText("A coverage declaration is", { timeout: 30_000 });
  await shot(page, "coverage-refused", page.getByTestId("heatmap"));
  if (SHOTS) await cov(page).screenshot({ path: join(SHOTS, "coverage-refused-sidebar.png") });
  // An exhibit that is not in the case: the API's 422.
  await page.goto(`/case/${caseId}#timeline?cov=E9/2026-03-01T00:00:00Z/2026-03-02T00:00:00Z`);
  await page.reload();
  await expect(cov(page).getByTestId("coverage-refused")).toContainText("names an exhibit not in scope", { timeout: 30_000 });
  await expect(cov(page)).toContainText("not in this case");
  // Removing it clears the refusal and the module reads again.
  await cov(page).getByRole("button", { name: /^Remove E9 coverage/ }).click();
  await expect(cov(page).getByTestId("coverage-refused")).toHaveCount(0);
  await expect(heatStatus(page)).toContainText("Coverage: not declared", { timeout: 30_000 });
});
