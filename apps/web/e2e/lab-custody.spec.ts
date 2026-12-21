// LE01 custody, LE03 holds, LE04 jobs, against the REAL API (scripts/e2e_live_api.py), synthetic
// exhibits only:
// 1. An item is registered into custody from Processing > Custody, transferred (awaiting receipt
//    is visible), received, and its receipt corrected: the receipt stays in the log, marked
//    superseded. The evidence inspector's Custody section names the item and its holder.
// 2. A legal hold is placed from Processing > Holds: the exhibit cannot be deleted and the
//    inspector says so. The hold is released, the purge scope reviewed and the purge confirmed by
//    the case name; the purged case is restored after its manifest check.
// 3. Processing > Jobs lists an intake batch with its status and attempts.
// With CASE_SHOTS=<dir> it writes screenshots.
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { makeCase, shot } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 180_000 });

async function openFirstMessage(page: Page, request: APIRequestContext, caseId: string) {
  const events = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/evidence/events?file_id=E1&limit=1`)).json();
  const ev = events.events[0] as { ref: { row_index: number; parse_revision: string } };
  await page.goto(`/case/${caseId}#evidence?f=E1&m=E1.${ev.ref.parse_revision}.${ev.ref.row_index}`);
  return page.getByTestId("custody-section");
}

test("custody: register, transfer, receipt and a correction that keeps the original", async ({ page, request }) => {
  const name = `Custody flow ${Date.now()} (synthetic)`;
  const caseId = await makeCase(request, ["E1"], name);

  await page.goto("/lab/custody");
  await expect(page.getByRole("navigation", { name: "Processing" }).getByRole("link", { name: "Custody" })).toHaveAttribute("aria-current", "page");
  await page.getByRole("button", { name: "Register item" }).first().click();
  const form = page.getByRole("form", { name: "Register an item into custody" });
  await form.getByRole("combobox", { name: "Case", exact: true }).selectOption(caseId);
  await form.getByRole("textbox", { name: "Description", exact: true }).fill("Synthetic handset A");
  await form.getByRole("textbox", { name: "Received from", exact: true }).fill("Synthetic Unit 4");
  await form.getByRole("textbox", { name: "Holder", exact: true }).fill("Evidence store");
  await form.getByRole("textbox", { name: "Location", exact: true }).fill("Shelf 2");
  await form.getByRole("checkbox", { name: "E1" }).check();
  await form.getByRole("button", { name: "Register item" }).click();

  const insp = page.getByRole("complementary", { name: "Inspector" });
  await expect(insp.getByText("Item C1")).toBeVisible();
  const row = page.locator(`tr[data-item="${caseId}/C1"]`);
  await expect(row).toContainText("In custody");

  await insp.getByRole("button", { name: "Record transfer" }).click();
  const tf = insp.getByRole("form", { name: "Record transfer" });
  await tf.getByRole("textbox", { name: "To", exact: true }).fill("Examiner Synth");
  await tf.getByRole("textbox", { name: "Location", exact: true }).fill("Bench 1");
  await tf.getByRole("button", { name: "Record" }).click();
  await expect(row).toContainText("Awaiting receipt");
  await expect(insp.getByRole("status")).toContainText("Transfer K2 to Examiner Synth has no receipt yet");
  await shot(page, "custody-awaiting-receipt");

  await insp.getByRole("button", { name: "Record receipt" }).click();
  await insp.getByRole("form", { name: "Record receipt" }).getByRole("button", { name: "Record" }).click();
  await expect(row).toContainText("In custody");

  await insp.getByRole("button", { name: "Correct an entry" }).click();
  const cf = insp.getByRole("form", { name: "Correct an entry" });
  await cf.getByRole("combobox", { name: "Entry", exact: true }).selectOption("K3");
  await cf.getByRole("combobox", { name: "Condition", exact: true }).selectOption("seal_broken");
  await cf.getByRole("button", { name: "Record" }).click();
  const log = insp.getByRole("table", { name: "Custody log of C1" });
  await expect(log.locator('tr[data-event="K3"]')).toContainText("(superseded)");
  await expect(log.locator('tr[data-event="K4"]')).toContainText("Correction of K3");
  await expect(insp).toContainText("Seal broken");
  await shot(page, "custody-log");

  // The evidence inspector names the item, its holder and location.
  const section = await openFirstMessage(page, request, caseId);
  await expect(section).toContainText("C1", { timeout: 30_000 });
  await expect(section).toContainText("Examiner Synth, Bench 1");
});

test("holds: a held exhibit is not deleted; release, purge after review, restore", async ({ page, request }) => {
  const name = `Hold flow ${Date.now()} (synthetic)`;
  const caseId = await makeCase(request, ["E1"], name);

  await page.goto("/lab/holds");
  await page.locator(`tr[data-case="${caseId}"] td`).nth(1).click();
  const insp = page.getByRole("complementary", { name: "Inspector" });
  await insp.getByRole("button", { name: "Place hold" }).click();
  const hf = insp.getByRole("form", { name: "Place a legal hold" });
  await hf.getByRole("textbox", { name: "Reference", exact: true }).fill("Synthetic order 12");
  await hf.getByRole("button", { name: "Place hold" }).click();
  await expect(insp.locator('tr[data-hold="H1"]')).toContainText("Active");
  await expect(page.locator(`tr[data-case="${caseId}"]`)).toContainText("1 active hold");

  // Deleting the exhibit is refused, and the inspector in the case says why.
  const del = await request.delete(`${LIVE_API}/v1/cases/${caseId}/files/E1`);
  expect(del.status()).toBe(409);
  expect((await del.json()).code).toBe("legal_hold_active");
  const section = await openFirstMessage(page, request, caseId);
  await expect(section.getByTestId("hold-notice")).toContainText("cannot be deleted", { timeout: 30_000 });

  // The purge is refused while held; release, review again, confirm by name.
  await page.goto("/lab/holds");
  await page.locator(`tr[data-case="${caseId}"] td`).nth(1).click();
  await insp.getByRole("button", { name: "Review purge scope" }).click();
  await expect(insp.getByRole("status")).toContainText("Refused while H1 is active");
  await shot(page, "holds-purge-blocked");
  await insp.locator('tr[data-hold="H1"]').getByRole("button", { name: "Release" }).click();
  await insp.getByRole("form", { name: "Release hold H1" }).getByRole("button", { name: "Release H1" }).click();
  await expect(insp.locator('tr[data-hold="H1"]')).toContainText("Released");
  await insp.getByRole("button", { name: "Review purge scope" }).click();
  await expect(insp.getByRole("table", { name: "What a purge would remove" })).toContainText("Original exhibits");
  const pf = insp.getByRole("form", { name: "Purge the case" });
  await expect(pf.getByRole("button", { name: "Purge case" })).toBeDisabled();
  await pf.getByRole("textbox", { name: "Type the case name to confirm", exact: true }).fill(name);
  await pf.getByRole("button", { name: "Purge case" }).click();
  await expect(page.getByText(/purged: \d+ files? moved out of the store/)).toBeVisible();
  const purged = page.locator(`tr[data-purged="${caseId}"]`);
  await expect(purged).toBeVisible();
  expect((await request.get(`${LIVE_API}/v1/cases/${caseId}`)).status()).toBe(404);

  await purged.getByRole("button", { name: "Restore" }).click();
  const rf = page.getByRole("form", { name: "Restore the case" });
  await rf.getByRole("textbox", { name: "Type the case name to confirm", exact: true }).fill(name);
  await rf.getByRole("button", { name: "Restore case" }).click();
  await expect(page.getByText(/restored: every file matched its manifest/)).toBeVisible();
  await expect(purged).toHaveCount(0);
  expect((await request.get(`${LIVE_API}/v1/cases/${caseId}`)).status()).toBe(200);
  const hist = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json();
  const kinds = (hist.events as { event: string }[]).map((e) => e.event);
  for (const ev of ["legal_hold_placed", "deletion_blocked", "legal_hold_released", "case_purged", "case_restored"]) expect(kinds).toContain(ev);
});

test("jobs: one list of intake batches and lab runs with status and attempts", async ({ page, request }) => {
  const caseId = await makeCase(request, ["E1"], `Jobs flow ${Date.now()} (synthetic)`);
  const opened = await request.post(`${LIVE_API}/v1/cases/${caseId}/intake/batches`, { data: { items: [{ client_name: "later.json", size: 10 }] } });
  expect(opened.status()).toBe(201);
  const batch = (await opened.json()).batch_id as string;
  await page.goto("/lab/jobs");
  const row = page.locator(`tr[data-job="${batch}"]`);
  await expect(row).toContainText("Intake batch");
  await expect(row).toContainText("Awaiting input");
  await expect(row.locator("td").nth(4)).toHaveText("1");
  await shot(page, "jobs");
});
