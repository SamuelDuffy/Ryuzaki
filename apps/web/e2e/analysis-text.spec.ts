// Redesign, Analysis lane (analysis-text) against the REAL API on the synthetic Harbour Dispatch
// exhibits: a Compare draft from Evidence > Compare selected (lib/modules/compareDraft.ts) lands
// with both slots filled and needs the examiner's role confirmation; a draft of one account is
// refused with its reason; every module shows its run facts (scope, inputs, status, model,
// validation); a writing feature opens in the inspector by keyboard and survives reload and Back.
import { expect, test, type APIRequestContext } from "@playwright/test";
import { compareDraftHref } from "../lib/modules/compareDraft";
import { LIVE_API } from "./liveApi";
import { makeCase, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 180_000 });

type Ev = { ref: { file_id: string; parse_revision: string; row_index: number }; account: { account_ref: string }; account_label: string };

async function events(request: APIRequestContext, caseId: string): Promise<Ev[]> {
  const r = await request.get(`${LIVE_API}/v1/cases/${caseId}/evidence/events?limit=200`);
  return (await r.json()).events as Ev[];
}
const mref = (e: Ev) => `${e.ref.file_id}.${e.ref.parse_revision}.${e.ref.row_index}`;

test("Compare draft from Evidence: both slots filled, roles confirmed before Compare, swap, refusal", async ({ page, request }) => {
  const caseId = await makeCase(request, ["E1", "E2"]);
  const evs = await events(request, caseId);
  const a = evs.find((e) => e.ref.file_id === "E1")!;
  const b = evs.find((e) => e.ref.file_id === "E2" && e.account.account_ref !== a.account.account_ref)!;
  await page.goto(compareDraftHref(caseId, { source: "evidence", questioned: { message: mref(a), account: a.account.account_ref }, known: { message: mref(b), account: b.account.account_ref } }));

  const draft = page.getByTestId("compare-draft");
  await expect(draft).toContainText(mref(a));
  await expect(page.getByRole("region", { name: "Questioned writing" })).toContainText(a.account_label, { timeout: 30_000 });
  await expect(page.getByRole("region", { name: "Known writer" })).toContainText(b.account_label);
  // No "Back to the case" bar: the shell keeps the case.
  await expect(page.getByRole("link", { name: "Back to the case" })).toHaveCount(0);
  const facts = page.getByTestId("run-facts");
  await expect(facts).toContainText("Validated");
  await expect(facts.getByTestId("run-model")).not.toContainText("Checking", { timeout: 30_000 });

  // Roles: Compare waits for the confirmation; Swap exchanges the sides and asks again.
  const confirm = draft.getByRole("checkbox");
  await expect(page.getByText("Confirm the roles of the draft to compare.").or(page.getByText(/evidence checks/).first())).toBeVisible({ timeout: 30_000 });
  await draft.getByRole("button", { name: "Swap roles" }).click();
  await expect(page.getByRole("region", { name: "Questioned writing" })).toContainText(b.account_label);
  await expect(confirm).not.toBeChecked();
  await confirm.check();
  await expect(page.getByText("Confirm the roles of the draft to compare.")).toHaveCount(0);

  // A draft of one account is refused with its reason; the examiner picks by hand.
  const same = evs.filter((e) => e.account.account_ref === a.account.account_ref);
  await page.goto(compareDraftHref(caseId, { source: "evidence", questioned: { message: mref(same[0]!), account: a.account.account_ref }, known: { message: mref(same[1] ?? same[0]!), account: a.account.account_ref } }));
  await expect(page.locator('[data-state="draft-refused"]')).toContainText("same account", { timeout: 30_000 });
  await expect(page.getByRole("button", { name: "Compare", exact: true })).toBeDisabled();
});

test("writing characteristics: run facts, a feature in the inspector by keyboard, reload and Back", async ({ page, request }) => {
  const caseId = await makeCase(request, ["E1", "E2"]);
  await page.goto(`/case/${caseId}#writing`);
  const view = page.getByTestId("writing-features");
  const facts = view.getByTestId("run-facts");
  await expect(facts.getByTestId("run-status")).toContainText(/Measured \d+ of \d+ messages/, { timeout: 30_000 });
  await expect(facts.getByTestId("run-model")).toContainText("None needed");
  await expect(facts).toContainText("Descriptive");

  // Click the first row, then Down: the inspector follows the row, the URL keeps the feature.
  const first = view.locator('[data-feature="char_count"]');
  await first.click();
  await expect(page).toHaveURL(/wf=char_count/);
  const inspector = page.getByRole("complementary", { name: "Inspector" });
  await expect(inspector.getByTestId("feature-records")).toContainText(/\d+ records/, { timeout: 30_000 });
  await page.keyboard.press("ArrowDown");
  await expect(page).not.toHaveURL(/wf=char_count/);
  const second = (await page.url()).match(/wf=([a-z0-9_]+)/)?.[1];
  expect(second).toBeTruthy();
  await page.reload();
  await expect(page.getByRole("complementary", { name: "Inspector" }).getByTestId("feature-records")).toBeVisible({ timeout: 30_000 });
  // A record opens in Evidence; Back returns to the same feature in the inspector.
  await page.getByRole("complementary", { name: "Inspector" }).getByRole("button", { name: /^Open E\d row \d+ in Evidence$/ }).first().click();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
  await page.goBack();
  await expect(page).toHaveURL(new RegExp(`wf=${second}`));
  await expect(page.getByRole("complementary", { name: "Inspector" }).getByTestId("feature-records")).toBeVisible({ timeout: 30_000 });
  // Closing the inspector clears the selection.
  await page.getByRole("complementary", { name: "Inspector" }).getByRole("button", { name: "Close inspector" }).click();
  await expect(page).not.toHaveURL(/wf=/);
});

test("analysis index lists the model each method needs; Authorship shows modes and run facts", async ({ page, request }) => {
  const caseId = await makeCase(request, ["E1"]);
  await page.goto(`/case/${caseId}#analysis`);
  const index = page.getByTestId("analysis-index");
  await expect(index.locator("tr", { hasText: "Writing characteristics" })).toContainText("None needed");
  await expect(index.locator("tr", { hasText: "Cross-compare" })).toContainText(/Comparison model: (available|unavailable)/, { timeout: 30_000 });
  await tab(page, "Authorship").click();
  const au = page.getByTestId("authorship");
  await expect(au.getByRole("table", { name: "Authorship modes" })).toContainText("Exploratory screening");
  await expect(au.getByTestId("run-facts")).toContainText("Validated");
  await expect(au).toContainText("No comparisons yet");
});
