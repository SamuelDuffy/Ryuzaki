// Analysis > Author boundaries (Phase 06, experimental, examiner-only) against the real API
// (LIVE_API) on the synthetic Harbour stream: the examiner marks possible boundaries between
// adjacent messages, segments follow with their coverage and the insufficient state, a style
// group is recorded separately and survives a removed mark as "no longer marked", messages open
// in the shared inspector, and the review persists across a reload. No model output appears.
import { expect, test, type Page } from "@playwright/test";
import { accountRefs, makeCase, shot } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 180_000 });

const row = (page: Page, pos: number) => page.getByTestId("boundaries").locator(`tr[data-position="${pos}"]`);

async function mark(page: Page, pos: number, reason: string) {
  await row(page, pos).click();
  await expect(page).toHaveURL(/[#&?]m=E1\./);
  const form = page.getByRole("form", { name: "Mark a possible boundary" });
  await expect(form).toContainText(`between positions ${pos - 1} and ${pos}`);
  await form.getByLabel("What changes").selectOption("punctuation");
  await form.getByLabel("Reason").fill(reason);
  await form.getByRole("button", { name: "Mark boundary" }).click();
  await expect(row(page, pos)).toHaveAttribute("data-boundary", "1");
}

test("author boundaries: examiner marks, segments with coverage, separate grouping, inspector", async ({ page, request }) => {
  const empty = await makeCase(request, [], "Empty (synthetic)");
  await page.goto(`/case/${empty}#boundaries`);
  await expect(page.locator('[data-state="empty"]')).toHaveText("No exhibits yet. Add one to review an account.");

  const caseId = await makeCase(request, ["E3"], "Harbour stream (synthetic)");
  const refs = await accountRefs(request, caseId);
  await page.goto(`/case/${caseId}#boundaries`);
  const view = page.getByTestId("boundaries");
  await expect(view.getByTestId("experimental-note")).toContainText("Experimental");
  await expect(view.getByTestId("experimental-note")).toContainText("never a multi-author conclusion");

  const setup = view.getByRole("form", { name: "Sequence selection" });
  await expect(setup.getByLabel("Account").locator("option", { hasText: "harbour-desk (E1)" })).toHaveCount(1, { timeout: 30_000 });
  await setup.getByLabel("Account").selectOption(refs["E1:harbour-desk"]!);
  await setup.getByRole("button", { name: "Review" }).click();
  await expect(page).toHaveURL(/ba=[0-9a-f]{32}/);
  await expect(view.getByRole("list", { name: "Coverage" })).toContainText("Account messages", { timeout: 60_000 });
  await expect(row(page, 1)).toBeVisible();
  await expect(view.locator("text=/score|probability|predicted/i")).toHaveCount(0);

  // Two examiner marks cut three segments; the selected message is in the shared inspector.
  await mark(page, 60, "Synthetic reason one.");
  await mark(page, 120, "Synthetic reason two.");
  const segs = view.getByRole("table", { name: "Segments cut by your marks" });
  await expect(segs.locator("tbody tr")).toHaveCount(3);
  await shot(page, "boundaries-marked");

  // Grouping is a separate record: segment 3 resembles segment 1.
  const gform = view.getByRole("form", { name: "Record a style group" });
  await gform.getByLabel("Segment 1", { exact: true }).check();
  await gform.getByLabel("Segment 3", { exact: true }).check();
  await gform.getByLabel("Group reason").fill("Synthetic grouping reason.");
  await gform.getByRole("button", { name: "Record group" }).click();
  const groups = view.getByRole("table", { name: "Your style groups" });
  await expect(groups).toContainText("Style A");
  await expect(groups).toContainText("segment 1, segment 3");

  // Removing a mark changes segmentation only: the group stays and names the missing segment.
  const marks = view.getByRole("table", { name: "Your boundary marks" });
  await marks.locator("tbody tr").nth(1).click();
  const detail = page.getByTestId("mark-detail");
  await expect(detail).toContainText("Synthetic reason two.");
  await detail.getByRole("button", { name: "Remove mark" }).click();
  await expect(segs.locator("tbody tr")).toHaveCount(2);
  await expect(groups).toContainText("segment 1, a segment no longer marked");

  // A mark before position 2 leaves a one-message segment: Insufficient text, not groupable.
  await mark(page, 2, "Synthetic short segment.");
  await expect(segs.locator('tbody tr[data-status="insufficient_text"]')).toHaveCount(1);
  await expect(segs).toContainText("Insufficient text");
  await expect(gform.getByLabel("Segment 1", { exact: true })).toHaveCount(0);

  // A segment opens in the inspector; its first message opens in the shared inspector.
  await segs.locator("tbody tr").first().click();
  await expect(page.getByTestId("segment-detail")).toContainText("Insufficient text");
  await shot(page, "boundaries-segment");

  // The review is kept with the case.
  await page.reload();
  await expect(view.getByRole("table", { name: "Your boundary marks" }).locator("tbody tr")).toHaveCount(2, { timeout: 60_000 });
  await expect(view.getByRole("table", { name: "Your style groups" })).toContainText("Style A");
});
