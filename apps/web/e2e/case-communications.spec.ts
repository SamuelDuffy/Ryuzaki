// The Communications module against the REAL API on the synthetic Harbour Dispatch exhibits:
// focus account, edge types with their unavailable reasons, the one-hop view synchronised with the
// complete table, the edge evidence drawer (records open in the audited Evidence view), focus
// switching with Back, keyboard use, stale, error and empty states.
import { expect, test } from "@playwright/test";
import { accountRefs, addExhibit, makeCase, shot, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 180_000 });

test("communications: focus, edge table and one-hop view in sync, evidence drawer, focus switch and Back", async ({ page, request }) => {
  const caseId = await makeCase(request, ["E1", "E2"]);
  const refs = await accountRefs(request, caseId);
  await page.goto(`/case/${caseId}#communications`);
  await expect(page.locator('[data-state="no-focus"]')).toHaveText("Choose a focus account to see the edges observed around it.");
  await shot(page, "communications-empty");

  // The picker keeps same-label accounts apart (one per exhibit).
  const focus = page.getByLabel("Focus account");
  await expect(focus.locator("option", { hasText: "harbour-desk (E2" })).toHaveCount(1, { timeout: 30_000 });
  await focus.selectOption(refs["E1:harbour-desk"]!);
  await expect(page).toHaveURL(new RegExp(`focus=${refs["E1:harbour-desk"]}`));

  // Edge types: replies observed; direct is unavailable with its reason, never guessed.
  const status = page.getByRole("list", { name: "Edge types in this scope" });
  await expect(status).toContainText("Reply", { timeout: 30_000 });
  await expect(status.locator('[data-state="edge-unavailable"]')).toContainText("Direct");
  await expect(status.locator('[data-state="edge-unavailable"]')).toContainText("unavailable:");

  // The table and the view show the same edge.
  const table = page.getByRole("table", { name: "Observed edges" });
  await expect(table.locator('[data-edge="reply"]')).toHaveCount(1);
  await expect(table).toContainText("tide-replies");
  await expect(page.locator('[data-neighbor="tide-replies"]')).toHaveCount(1);
  await shot(page, "communications-loaded", page.getByTestId("communications"));

  // Keyboard: the table's Evidence button opens the drawer; the view names the selection.
  const evidence = table.getByRole("button", { name: /Evidence for Reply account → focus with tide-replies/ });
  await evidence.focus();
  await page.keyboard.press("Enter");
  await expect(evidence).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("ego-selected")).toContainText("Selected: Reply, account → focus, tide-replies (E1)");
  const drawer = page.getByTestId("edge-drawer");
  await expect(drawer.getByTestId("records-count")).toHaveText("2 records", { timeout: 30_000 });
  await expect(drawer.locator("[data-record]")).toHaveCount(2);
  await expect(drawer).toContainText("replied to");
  await expect(page).toHaveURL(/edge=[0-9a-f]{32}/);
  await shot(page, "communications-edge-drawer", page.getByTestId("communications"));

  // A record opens in Evidence; Back returns with the drawer open.
  await drawer.getByRole("button", { name: "Open E1 row 1 in Evidence" }).click();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-selected", "true");
  await expect(page.locator('[data-ref="E1:1"]')).toHaveAttribute("aria-selected", "true", { timeout: 30_000 });
  await page.goBack();
  await expect(page.getByTestId("edge-drawer")).toBeVisible();

  // Switch focus from the drawer; Back restores the previous focus and edge.
  await page.getByTestId("edge-drawer").getByRole("button", { name: "Make focus" }).click();
  await expect(focus).toHaveValue(refs["E1:tide-replies"]!);
  await expect(page.getByTestId("edge-drawer")).toHaveCount(0);
  await page.goBack();
  await expect(focus).toHaveValue(refs["E1:harbour-desk"]!);
  await expect(page.getByTestId("edge-drawer")).toBeVisible();

  // Co-posting is separate and opt-in; here it is unavailable, with its reason.
  await page.getByRole("group", { name: "Edge types" }).getByRole("button", { name: /Co-posting/ }).click();
  await expect(page).toHaveURL(/et=direct,reply,co_post/);
  await expect(status.locator('[data-state="edge-unavailable"]').filter({ hasText: "Co-posting" })).toContainText("unavailable:");

  // Search in the complete table.
  await page.getByLabel("Search the edge table").fill("zzz");
  await expect(page.getByTestId("edge-table").locator('[data-state="empty"]')).toHaveText("No edge matches this search.");
});

test("communications: stale snapshot and error states", async ({ page, request }) => {
  const caseId = await makeCase(request, ["E1", "E2"]);
  const refs = await accountRefs(request, caseId);
  await page.goto(`/case/${caseId}#communications?focus=${refs["E1:harbour-desk"]}`);
  await expect(page.getByRole("table", { name: "Observed edges" })).toBeVisible({ timeout: 30_000 });

  await addExhibit(request, caseId, "other");
  await page.getByRole("group", { name: "Edge types" }).getByRole("button", { name: /Co-posting/ }).click();
  const stale = page.getByTestId("communications").locator('[data-state="stale"]');
  await expect(stale).toContainText("The exhibits changed since this communications view was read.");
  await shot(page, "communications-stale");
  await stale.getByRole("button", { name: "Read the current exhibits" }).click();
  await expect(page.getByRole("table", { name: "Observed edges" })).toBeVisible({ timeout: 30_000 });

  const edges = (u: URL) => u.pathname.endsWith("/communications/edges");
  await page.route(edges, (route) =>
    route.fulfill({ status: 500, json: { code: "internal_error", message: "Synthetic failure.", request_id: "req-test" } }),
  );
  await page.reload();
  const err = page.getByTestId("edge-table").locator('[data-state="error"]');
  await expect(err).toContainText("The edge table could not be read.");
  await shot(page, "communications-error", page.getByTestId("edge-table"));
  await page.unroute(edges);
  await err.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("table", { name: "Observed edges" })).toBeVisible({ timeout: 30_000 });
});
