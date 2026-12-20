// Findings and Reports (case-first redesign), against the REAL API (scripts/e2e_live_api.py), on
// the synthetic Harbour Dispatch exhibits. Two records are bookmarked through the API; the
// investigator records a finding from them in Findings (list beside the draft), the selection
// survives reload, the report preview lists what is included and left out, a citation opens the
// exact record in Evidence, and the structured download is canonical JSON recorded in the case
// history. The finding text is written here (synthetic); no fixture message text is read.
import { expect, test, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { makeCase, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 180_000 });

const STATEMENT = "Synthetic statement: the dispatch log and the chat agree on the handover.";
const RATIONALE = "Synthetic rationale: both bookmarked records name the same handover.";
const UNCERTAINTY = "Synthetic uncertainty: the chat export's clock is not declared.";
const SHOTS = process.env.REDESIGN_SHOTS;

async function shot(page: Page, name: string) {
  if (!SHOTS) return;
  await page.waitForTimeout(250);
  await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: false });
}

let caseId = "";
let refs: { file_id: string; locator: { kind: string; row_index?: number } }[] = [];

test.beforeAll(async ({ request }) => {
  caseId = await makeCase(request, ["E1", "E2"], "Findings walkthrough (synthetic)");
  const page = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/artifacts?limit=5`)).json();
  refs = page.rows.slice(0, 2).map((r: { ref: (typeof refs)[number] }) => r.ref);
  const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/review/bulk`, {
    data: { action: "bookmark", items: refs.map((ref) => ({ ref, expected_rev: 0 })) },
  });
  expect(r.status(), await r.text()).toBe(200);
});

test("record a finding from bookmarks; it survives reload and opens its records", async ({ page }) => {
  await page.goto(`/case/${caseId}#findings`);
  await expect(tab(page, "Findings")).toHaveAttribute("aria-current", "page");
  const list = page.getByRole("region", { name: "Findings", exact: true });
  await expect(list.getByText("No finding yet")).toBeVisible({ timeout: 30_000 });

  await page.getByRole("button", { name: "New finding" }).click();
  const form = page.getByRole("form", { name: "New finding" });
  await form.getByLabel("Statement").fill(STATEMENT);
  await form.getByLabel(/^Rationale/).fill(RATIONALE);
  await form.getByLabel(/^Uncertainty/).fill(UNCERTAINTY);
  await expect(form.getByRole("button", { name: "Record finding" })).toBeDisabled();
  await form.getByRole("button", { name: "Add from bookmarks" }).click();
  const picks = form.getByRole("list", { name: "Bookmarked records" });
  await expect(picks.getByRole("button", { name: /^Add / })).toHaveCount(2);
  await picks.getByRole("button", { name: /^Add / }).first().click();
  await picks.getByRole("button", { name: /^Add / }).first().click();
  await expect(form.getByRole("list", { name: "Supporting references" }).getByRole("listitem")).toHaveCount(2);
  await shot(page, "findings-draft");
  await form.getByRole("button", { name: "Record finding" }).click();

  const table = page.getByTestId("findings-table");
  await expect(table.locator("tbody tr")).toHaveCount(1);
  await expect(page).toHaveURL(/[#&?]fd=[0-9a-f]{32}/);
  await expect(page.getByTestId("finding-detail")).toContainText(STATEMENT);
  await shot(page, "findings-list");

  // The finding's text is never in the URL; reload keeps the selection.
  expect(page.url()).not.toContain("Synthetic");
  await page.reload();
  await expect(page.getByTestId("finding-detail")).toContainText(UNCERTAINTY, { timeout: 30_000 });

  // A reference opens the exact record in Evidence; Back returns to the finding.
  const detail = page.getByTestId("finding-detail");
  await detail.getByRole("link", { name: /^Open original/ }).first().click();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
  await expect(page).toHaveURL(new RegExp(`[#&?]f=${refs[0]!.file_id}`));
  await expect(page).toHaveURL(/[#&?](m|x)=E\d+\./);
  await page.goBack();
  await expect(page.getByTestId("finding-detail")).toContainText(STATEMENT);
});

test("the report preview lists inclusions, a citation resolves, and the download is recorded", async ({ page, request }) => {
  await page.goto(`/case/${caseId}#reports`);
  const preview = page.getByTestId("report-preview");
  await expect(preview).toContainText(STATEMENT, { timeout: 30_000 });
  await expect(page.getByRole("list", { name: "What the report leaves out" })).toContainText("Originals and message text");
  await expect(page.getByRole("list", { name: "What the report includes" })).toContainText("Source references");
  await shot(page, "reports-preview");

  const [file] = await Promise.all([page.waitForEvent("download"), page.getByRole("button", { name: "Download structured report" }).click()]);
  expect(file.suggestedFilename()).toMatch(/^ryuzaki-findings-[0-9a-f]{8}-[0-9a-f]{12}\.json$/);
  await expect(page.getByRole("status").filter({ hasText: "Recorded in the case history" })).toBeVisible();
  const history = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json();
  const ev = (history.events as { event: string; n_items?: number }[]).filter((e) => e.event === "findings_report_exported");
  expect(ev).toHaveLength(1);
  expect(ev[0]!.n_items).toBe(1);

  // Following a citation from the report opens the exact record.
  await preview.getByRole("link").first().click();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
  await expect(page).toHaveURL(/[#&?](m|x)=E\d+\./);

  const wide = await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth);
  expect(wide).toBe(false);
});
