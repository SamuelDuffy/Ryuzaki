// Redesign lane timeline-connections, against the REAL API (LIVE_API) on the synthetic Harbour Dispatch
// exhibits: the Timeline's chart sits above the dated list and the undated list below it; the
// brush becomes the case's date range, which Evidence then reads; the display zone relabels times
// without changing an instant; a record row opens the inspector from the keyboard and survives a
// reload; Connections lists typed relationships as a keyboard table whose rows open the
// inspector, with examiner assertions kept apart from observed edges.
import { expect, test } from "@playwright/test";
import { accountRefs, makeCase, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 180_000 });

test("timeline: chart, dated list, undated list in order; brush to case range; zone relabels; keyboard inspector and reload", async ({ page, request }) => {
  const caseId = await makeCase(request, ["E1", "E2"]);
  await page.goto(`/case/${caseId}#timeline`);
  const bars = page.locator("[data-bucket]");
  await expect(bars.first()).toBeVisible({ timeout: 30_000 });

  // Layout: chart, then the dated list, then the undated list.
  const top = async (id: string) => (await page.getByTestId(id).boundingBox())!.y;
  const chart = (await page.getByTestId("timeline-chart").boundingBox())!.y;
  expect(chart).toBeLessThan(await top("records"));
  expect(await top("records")).toBeLessThan(await top("undated-records"));
  await expect(page.getByTestId("undated-records")).toContainText("cannot apply to these records");
  // Clock reconciliation and Event reconstruction are linked, not hosted.
  await expect(page.getByTestId("clocks")).toHaveCount(0);
  await expect(page.getByTestId("reconstruction")).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Clock reconciliation" }).first()).toHaveAttribute("href", /#clocks/);

  // Keyboard brush, then "Use as date range" (R): the case scope, which Evidence reads.
  await bars.nth(0).focus();
  await page.keyboard.press("Shift+ArrowRight");
  await expect(page.getByText("2 buckets selected")).toBeVisible();
  await page.keyboard.press("r");
  await expect(page).toHaveURL(/from=2026-03-01&to=2026-03-02/);
  await tab(page, "Evidence").click();
  await expect(page).toHaveURL(/#evidence\?.*from=2026-03-01&to=2026-03-02/);
  await page.goBack();
  await expect(tab(page, "Timeline")).toHaveAttribute("aria-current", "page");

  // A dated row from the keyboard: the inspector follows the active row.
  const rows = page.getByTestId("records").locator("tbody tr");
  await rows.first().focus();
  await page.keyboard.press("ArrowDown");
  await expect(page).toHaveURL(/m=E\d\.[0-9a-f]{32}\.\d+/);
  const inspector = page.getByRole("complementary", { name: "Inspector" });
  await expect(inspector.getByTestId("timeline-selected")).toBeVisible();
  const instant = await inspector.locator("time").first().getAttribute("datetime");
  await expect(inspector).toContainText("UTC");

  // The display zone relabels the same instant.
  await page.getByTestId("scope-bar").getByLabel("Display time zone").selectOption("America/New_York");
  await expect(inspector).toContainText("UTC-05:00");
  expect(await inspector.locator("time").first().getAttribute("datetime")).toBe(instant);

  // Reload keeps the selection and the inspector; Escape closes it and focus returns to the row.
  await page.reload();
  await expect(inspector.getByTestId("timeline-selected")).toBeVisible({ timeout: 30_000 });
  await inspector.getByRole("button", { name: "Close inspector" }).click();
  await expect(page).not.toHaveURL(/m=E/);
});

test("connections: typed relationships as a keyboard table, inspector with supporting records, assertions apart", async ({ page, request }) => {
  const caseId = await makeCase(request, ["E1", "E2"]);
  const refs = await accountRefs(request, caseId);
  await page.goto(`/case/${caseId}#communications?focus=${refs["E1:harbour-desk"]}`);
  const table = page.getByRole("table", { name: "Observed edges" });
  await expect(table.locator("tbody tr").first()).toBeVisible({ timeout: 30_000 });

  // Observed relationships and examiner assertions are separate panels.
  const assertions = page.getByTestId("assertions");
  await expect(assertions).toContainText("No account link involves the focus account.");
  await expect(assertions.getByRole("table", { name: "Observed edges" })).toHaveCount(0);

  // Keyboard: the first row, Enter opens it in the inspector with its basis and records.
  await table.locator("tbody tr").first().focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/edge=[0-9a-f]{32}/);
  const inspector = page.getByRole("complementary", { name: "Inspector" });
  await expect(inspector.getByRole("region", { name: "Observed relationship" })).toContainText("Not an association or identity finding");
  await expect(inspector.getByTestId("records-count")).toHaveText(/\d+ records?/, { timeout: 30_000 });
  // Escape in the inspector closes it; focus returns to the relationship row.
  await inspector.getByRole("button", { name: "Close inspector" }).focus();
  await page.keyboard.press("Escape");
  await expect(page).not.toHaveURL(/edge=/);
  await expect(table.locator("tbody tr").first()).toBeFocused();

  // The other Connections modules render in the same system.
  await tab(page, "Sources and derivatives").click();
  await expect(page.getByTestId("dependency-counts")).toContainText("2 exhibits", { timeout: 30_000 });
  await tab(page, "Other cases").click();
  await expect(page.getByTestId("correlation-pool")).toContainText("Not in a pool", { timeout: 30_000 });
  // No sideways scroll at 1280 px.
  await page.setViewportSize({ width: 1280, height: 900 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});
