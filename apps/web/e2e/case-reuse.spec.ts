// The Reuse module (algorithmic candidate) against the REAL API on the synthetic Harbour Dispatch
// exhibits: the search runs on request with a progress state, the one exact pair (E1 row 4 and
// E2 row 0) opens side by side only through the audited message view with the verified span
// marked, class and template filters, error state.
import { expect, test } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { makeCase, shot, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 180_000 });

test("reuse: find repeats with progress, compare a pair through the audited view, filters, error", async ({ page, request }) => {
  const caseId = await makeCase(request, ["E1", "E2"]);
  await page.goto(`/case/${caseId}#reuse`);
  const panel = page.getByTestId("reuse");
  await expect(panel).toContainText("Algorithmic candidate");

  // A slow search shows progress, not a blank page.
  const reuse = (u: URL) => u.pathname.endsWith("/reuse");
  await page.route(reuse, async (route) => {
    await new Promise((r) => setTimeout(r, 2500));
    await route.continue();
  });
  await panel.getByRole("button", { name: "Find repeats" }).click();
  await expect(panel.locator('[data-state="loading"]')).toContainText("Reading the exhibits…");
  await expect(panel.locator('[data-state="loading"]')).toContainText(/\d+ s/);
  await shot(page, "reuse-progress");
  const pairs = panel.getByRole("table", { name: "Reuse pairs" });
  await expect(pairs.locator("[data-pair]")).toHaveCount(1, { timeout: 30_000 });
  await page.unroute(reuse);
  await expect(pairs.locator('[data-pair="exact"]')).toContainText("whole message");
  await expect(panel.getByRole("list", { name: "What the search covered" })).toContainText("1Pairs");
  await shot(page, "reuse-loaded");

  // Compare: metadata and the alignment summary first; text only on request (audited).
  await pairs.getByRole("button", { name: "Compare E1 row 4 with E2 row 0" }).click();
  await expect(page).toHaveURL(/rr=1&rp=[0-9a-f]{32}/);
  const drawer = page.getByTestId("reuse-pair");
  await expect(drawer.getByTestId("alignment-summary")).toContainText("0 token edits");
  await expect(drawer.locator("mark")).toHaveCount(0);
  await drawer.getByRole("button", { name: "Open both messages" }).click();
  await expect(drawer.locator("mark")).toHaveCount(2);
  const marks = await drawer.locator("mark").allTextContents();
  expect(marks[0]).toBe(marks[1]);
  await shot(page, "reuse-pair-drilldown", page.getByTestId("reuse-pair"));
  const history = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json();
  const views = (history.events as Record<string, unknown>[]).filter((x) => x.event === "content_viewed");
  expect(views).toHaveLength(2);

  // Source context opens in Evidence; Back returns to the pair (its text is not kept).
  await drawer.getByRole("button", { name: "Open in Evidence" }).first().click();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-selected", "true");
  await expect(page.locator('[data-ref="E1:4"]')).toHaveAttribute("aria-selected", "true", { timeout: 30_000 });
  await page.goBack();
  await expect(page.getByTestId("reuse-pair")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("reuse-pair").locator("mark")).toHaveCount(0);

  // Filters: without the exact class, or templates only, nothing is listed.
  await panel.getByRole("group", { name: "Match class" }).getByRole("button", { name: "Exact" }).click();
  await expect(page).toHaveURL(/rc=normalized,near_copy/);
  await expect(panel.locator('[data-state="empty"]')).toHaveText("No reuse of the chosen classes found in this scope.", { timeout: 30_000 });
  await shot(page, "reuse-empty");
  await panel.getByRole("group", { name: "Match class" }).getByRole("button", { name: "Exact" }).click();
  await panel.getByRole("group", { name: "Templates" }).getByRole("button", { name: "Templates only" }).click();
  await expect(panel.locator('[data-state="empty"]')).toBeVisible({ timeout: 30_000 });

  // A failing search is an error with a retry.
  await page.route(reuse, (route) =>
    route.fulfill({ status: 500, json: { code: "internal_error", message: "Synthetic failure.", request_id: "req-test" } }),
  );
  await page.reload();
  await expect(panel.locator('[data-state="error"]')).toContainText("The reuse search could not be read.");
  await shot(page, "reuse-error");
  await page.unroute(reuse);
});
