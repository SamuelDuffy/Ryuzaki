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
  await expect(page.locator('[data-state="no-focus"]')).toContainText("Choose a focus account to see the edges observed around it.");
  await shot(page, "communications-empty");

  // The picker keeps same-label accounts apart (one per exhibit).
  const focus = page.getByLabel("Focus account");
  await expect(focus.locator("option", { hasText: "harbour-desk (E2" })).toHaveCount(1, { timeout: 30_000 });
  await focus.selectOption(refs["E1:harbour-desk"]!);
  await expect(page).toHaveURL(new RegExp(`focus=${refs["E1:harbour-desk"]}`));

  // Edge types: replies observed; direct is unavailable with its reason, never guessed.
  const status = page.getByRole("list", { name: "Edge types in this scope" });
  await expect(status).toContainText("Reply", { timeout: 30_000 });
  const unavailable = status.locator('[data-state="edge-unavailable"]');
  await expect(unavailable.filter({ hasText: "Direct" })).toContainText("unavailable:");
  // A Discord export records no recipients: reported as unavailable, in the same words.
  await expect(unavailable.filter({ hasText: "Recipient" })).toContainText("the export format doesn’t record recipients");
  await expect(page.getByTestId("communications").locator('[data-state="recipients-unavailable"]')).toContainText("unavailable:");

  // The table and the view show the same edge.
  const table = page.getByRole("table", { name: "Observed edges" });
  await expect(table.locator('[data-edge="reply"]')).toHaveCount(1);
  await expect(table).toContainText("tide-replies");
  await expect(page.locator('[data-neighbor="tide-replies"]')).toHaveCount(1);
  await shot(page, "communications-loaded", page.getByTestId("communications"));

  // Keyboard: moving to a relationship row opens it in the inspector; the view names the selection.
  const evidence = table.getByRole("row", { name: /Evidence for Reply account → focus with tide-replies/ });
  await evidence.focus();
  await page.keyboard.press("Enter");
  await expect(evidence).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("ego-selected")).toContainText("Selected: Reply, account → focus, tide-replies (E1)");
  const drawer = page.getByTestId("edge-drawer");
  await expect(drawer.getByTestId("records-count")).toHaveText("2 records", { timeout: 30_000 });
  await expect(drawer.locator("[data-record]")).toHaveCount(2);
  await expect(drawer).toContainText("replied to");
  await expect(page).toHaveURL(/edge=[0-9a-f]{32}/);
  await shot(page, "communications-edge-drawer", page.getByTestId("communications"));

  // A record opens in Evidence; Back returns with the drawer open.
  await drawer.getByRole("button", { name: "Open E1 row 1 in Evidence" }).click();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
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
  await expect(page).toHaveURL(/et=direct,recipient,reply,co_post/);
  await expect(status.locator('[data-state="edge-unavailable"]').filter({ hasText: "Co-posting" })).toContainText("unavailable:");

  // Search in the complete table.
  await page.getByRole("searchbox", { name: "Search the edge table" }).fill("zzz");
  await expect(page.getByTestId("edge-table").locator('[data-state="empty"]')).toHaveText("No edge matches this search.");
});

test("communications: email recipients as an edge type with provenance, in the legend, filters, table and drawer", async ({ page, request }) => {
  const caseId = await makeCase(request, ["mail"]);
  const refs = await accountRefs(request, caseId);
  const desk = "desk@harbour-demo.example";
  await page.goto(`/case/${caseId}#communications?focus=${refs[`E1:${desk}`]}`);

  // Filters and legend carry the new type.
  const types = page.getByRole("group", { name: "Edge types" });
  await expect(types.getByRole("button", { name: "Recipient" })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("ego").getByText("recipient", { exact: true })).toHaveCount(1, { timeout: 30_000 });
  const status = page.getByRole("list", { name: "Edge types in this scope" });
  await expect(status).toContainText("Recipient");
  await expect(status.locator('[data-state="edge-unavailable"]').filter({ hasText: "Recipient" })).toHaveCount(0);

  // The focus counts: groups and malformed headers are counted, never read as recipients.
  const facts = page.getByTestId("communications").locator("dl").first();
  await expect(facts).toContainText("3 of 3 focus messages list a readable recipient");
  await expect(facts).toContainText("2 unreadable entries");

  // The table: four outgoing recipients and one incoming; the view draws the same neighbours.
  const table = page.getByRole("table", { name: "Observed edges" });
  await expect(table.locator('[data-edge="recipient"]')).toHaveCount(5, { timeout: 30_000 });
  await expect(page.locator('[data-neighbor="audit@harbour-demo.example"]')).toHaveCount(1);
  await shot(page, "communications-recipients", page.getByTestId("communications"));

  // The drawer names the header field and each record's field.
  await table.getByRole("row", { name: "Evidence for Recipient focus → account with pilots@harbour-demo.example" }).click();
  const drawer = page.getByTestId("edge-drawer");
  await expect(drawer).toContainText("Header field");
  await expect(drawer).toContainText("To, Cc");
  await expect(drawer.getByTestId("records-count")).toHaveText("2 records", { timeout: 30_000 });
  await expect(drawer.locator("[data-record]")).toHaveCount(2);
  await expect(drawer).toContainText("listed in To");
  await expect(drawer).toContainText("listed in Cc");
  await shot(page, "communications-recipients-drawer", page.getByTestId("communications"));

  // Switching the type off removes its rows and keeps the others.
  await types.getByRole("button", { name: "Recipient" }).click();
  await expect(page).not.toHaveURL(/et=direct,recipient/);
  await expect(table.locator('[data-edge="recipient"]')).toHaveCount(0);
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
