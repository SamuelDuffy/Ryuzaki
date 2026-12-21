// Gap 11: reviewed number-to-alias links against the REAL API (scripts/e2e_live_api.py). Synthetic
// data only: the profile-A carrier export (tests/fixtures/synthetic_only/cdr_carrier/) and two
// Telegram chats built here, each with an account named "Sam Synth" (two different accounts). The
// examiner proposes a link from the cited call records, confirms it, exports it, then revokes it:
// the link leaves the current table but keeps both identities and its history, the earlier export
// is marked invalidated, and a new export leaves it out. The same-named account in the other
// exhibit is listed as a control and never covered.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, shot, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1360, height: 900 } });
test.describe.configure({ timeout: 180_000 });

const NUMBER = "+447700900202";

function telegram(rows: [string, string][], chat: number): Buffer {
  const messages = rows.flatMap(([name, id], j) =>
    [0, 1, 2].map((k) => ({ id: j * 3 + k + 1, type: "message", date: `2026-10-20T10:0${j}:0${k}`, from: name, from_id: id, text: `synthetic tide table note ${j}${k}` })),
  );
  return Buffer.from(JSON.stringify({ name: "synthetic", type: "private_group", id: chat, messages }));
}

async function add(request: APIRequestContext, caseId: string, fileId: string, buffer: Buffer) {
  const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/files`, {
    multipart: { file_id: fileId, file: { name: `${fileId}.json`, mimeType: "application/json", buffer } },
  });
  expect(r.status(), await r.text()).toBe(201);
}

test("propose, confirm, export, revoke: the revoked link leaves display and exports, its identities and history stay", async ({ page, request }) => {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Number links (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  const cdr = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, {
    multipart: {
      file_id: "E1",
      reader: "carrier_cdr_csv",
      declaration: JSON.stringify({ profile: "cdr_profile_a_v1" }),
      file: { name: "profile-a.csv", mimeType: "text/csv", buffer: readFileSync(join(FIX, "cdr_carrier", "profile-a.csv")) },
    },
  });
  expect(cdr.status(), await cdr.text()).toBe(201);
  await add(request, caseId, "E2", telegram([["Sam Synth", "user1001"], ["Ann", "user3"]], 7));
  await add(request, caseId, "E3", telegram([["Sam Synth", "user9009"]], 9));

  await page.goto(`/case/${caseId}#number-links`);
  await expect(tab(page, "Number links")).toBeVisible({ timeout: 30_000 });
  const view = page.getByTestId("number-links");

  // Propose from the cited call records.
  const form = view.getByRole("form", { name: "Propose a number-to-alias link" });
  await form.getByLabel("Number (as compared)").selectOption(`e164|${NUMBER}`, { timeout: 30_000 });
  const cited = form.getByRole("group", { name: /Cited call records/ });
  await expect(cited.getByRole("checkbox").first()).toBeChecked();
  await form.getByLabel("Alias (exhibit and account)").selectOption({ label: "E2 · Sam Synth" });
  await form.getByLabel("Basis").selectOption("subscriber_record");
  await form.getByLabel("Your confidence").selectOption("strong");
  await form.getByLabel(/Rationale note/).fill("synthetic rationale");
  await form.getByRole("button", { name: "Propose link" }).click();

  const current = view.getByRole("table", { name: "Number-to-alias links" });
  const row = current.locator("tbody tr");
  await expect(row).toHaveCount(1, { timeout: 30_000 });
  await expect(row).toHaveAttribute("data-status", "proposed");
  await expect(row).toContainText("Proposed: not an assertion");
  await expect(row).toContainText("Same name in another exhibit: another account, not covered (E3 Sam Synth)");
  const exportButton = view.getByRole("button", { name: "Export confirmed links" });
  await expect(exportButton).toBeDisabled(); // nothing confirmed: a proposal is never exported

  // Confirm in the inspector.
  await row.click();
  const insp = page.getByRole("complementary").filter({ hasText: "Scope and rationale" });
  await expect(insp.getByRole("table", { name: "Cited call records" }).locator("tbody tr")).not.toHaveCount(0);
  await insp.getByRole("button", { name: "Confirm link" }).click();
  await expect(row).toHaveAttribute("data-status", "confirmed", { timeout: 30_000 });
  await expect(row).toContainText("Confirmed: your assertion");
  await shot(page, "number-links-confirmed", view);

  // Export: one current export holding the link.
  const download = page.waitForEvent("download");
  await exportButton.click();
  expect((await download).suggestedFilename()).toMatch(/^number-links-[0-9a-f]{8}\.json$/);
  await expect(view.getByText("Exported 1 confirmed link.")).toBeVisible();
  const exportsTable = view.getByRole("table", { name: "Earlier exports" });
  await expect(exportsTable.locator('tbody tr[data-state="current"]')).toHaveCount(1);

  // Revoke with a reason.
  const revoke = insp.getByRole("form", { name: "Revoke this link" });
  await revoke.getByLabel("Reason").selectOption("number_recycled");
  await revoke.getByLabel("Revocation note").fill("synthetic revocation");
  await revoke.getByRole("button", { name: "Revoke link" }).click();

  // Display invalidated: out of the current table, kept with its identities and history.
  await expect(row).toHaveCount(0, { timeout: 30_000 });
  const withdrawn = view.getByRole("table", { name: "Rejected and revoked links" }).locator("tbody tr");
  await expect(withdrawn).toHaveCount(1);
  await expect(withdrawn).toHaveAttribute("data-status", "revoked");
  await expect(withdrawn).toContainText(NUMBER);
  await expect(withdrawn).toContainText("E2 · Sam Synth");
  await withdrawn.click();
  const history = page.getByRole("complementary").getByRole("table", { name: "Link history" }).locator("tbody tr");
  await expect(history).toHaveCount(3);
  await expect(history.nth(2)).toContainText("Revoked: Number recycled to another user");

  // Export invalidated: the earlier export is marked, and a new one leaves the link out.
  await expect(exportsTable.locator('tbody tr[data-state="invalidated"]')).toHaveCount(1);
  await expect(exportsTable).toContainText("Invalidated: link");
  await expect(exportButton).toBeDisabled();
  await shot(page, "number-links-revoked", view);
  const again = await request.post(`${LIVE_API}/v1/cases/${caseId}/number-links/export`, { data: {} });
  const doc = await again.json();
  expect(doc.links).toEqual([]);
  expect(doc.n_not_exported).toBe(1);

  // The trail holds ids and codes only: never the number, the account name or a note.
  const hist = await request.get(`${LIVE_API}/v1/cases/${caseId}/history`);
  const text = JSON.stringify((await hist.json()).events);
  expect(text).toContain("number_link_revoked");
  for (const secret of [NUMBER, "Sam Synth", "synthetic rationale", "synthetic revocation"]) expect(text).not.toContain(secret);
});
