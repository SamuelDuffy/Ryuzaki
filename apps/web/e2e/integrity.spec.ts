// FF13 integrity in the UI, against the REAL API (scripts/e2e_live_api.py), synthetic exhibits:
// 1. Case > Reports > Integrity on a case with a custody item: every check passes, the
//    persistence label, the signed checkpoint (unavailable) and what a pass does and does not
//    prove are shown. The report is saved and the verification package downloaded; the offline
//    verifier (python -m ryuzaki_api.integrity_verify) passes it.
// 2. The case's custody log is cut back on disk (truncated): the chain left is intact, but the
//    trail's custody entries show the cut, and checking against the saved report says
//    "Truncated or rolled back". The offline verifier fails a package made after the cut against
//    the saved report.
// 3. An entry is edited: the exact entry and line are named.
// 4. Settings > Integrity lists the audit trail and the case's logs, linked to the case.
// Only this spec's own case's logs are altered (the shared audit trail is never touched).
// With CASE_SHOTS=<dir> it writes screenshots at 1440 and 1920.
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API, LIVE_API_DIR } from "./liveApi";
import { makeCase } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 180_000, mode: "serial" });

const SHOTS = process.env.CASE_SHOTS;
const work = mkdtempSync(join(tmpdir(), "ryuzaki-ff13-"));

async function shots(page: Page, name: string) {
  if (!SHOTS) return;
  for (const width of [1440, 1920]) {
    await page.setViewportSize({ width, height: 1000 });
    await page.waitForTimeout(150);
    await page.screenshot({ path: join(SHOTS, `FF13-${name}-${width}.png`), fullPage: true });
  }
  await page.setViewportSize({ width: 1440, height: 900 });
}

function verify(args: string[]) {
  const r = spawnSync("uv", ["run", "--frozen", "--offline", "python", "-m", "ryuzaki_api.integrity_verify", ...args], { encoding: "utf8" });
  return { code: r.status, out: JSON.parse(r.stdout || "{}") as { ok: boolean; checks: { check: string; ok: boolean; detail: string }[] } };
}

async function register(request: APIRequestContext, caseId: string) {
  const reg = await request.post(`${LIVE_API}/v1/cases/${caseId}/custody/items`, {
    data: { base_seq: 0, actor_role: "custodian", description: "Synthetic handset", item_kind: "device", exhibit_ids: ["E1"], to_party: "Evidence store", location: "Shelf 1", condition: "sealed_intact" },
  });
  expect(reg.status()).toBe(201);
  const tf = await request.post(`${LIVE_API}/v1/cases/${caseId}/custody/items/C1/transfers`, {
    data: { base_seq: 1, actor_role: "custodian", from_party: "Evidence store", to_party: "Examiner Synth", location: "Bench 1", reason: "examination", condition: "sealed_intact" },
  });
  expect(tf.ok()).toBeTruthy();
}

let caseId = "";
let savedReport = "";
const custodyPath = () => join(LIVE_API_DIR, "cases", caseId, "lab", "custody.json");

test("a clean case passes; the report and package verify offline", async ({ page, request }) => {
  caseId = await makeCase(request, ["E1"], `Integrity ${Date.now()} (synthetic)`);
  await register(request, caseId);

  await page.goto(`/case/${caseId}#integrity`);
  const view = page.getByTestId("integrity-view");
  await expect(view.getByTestId("integrity-result")).toHaveText("Every check passed.", { timeout: 30_000 });
  await expect(page.getByRole("navigation", { name: /case sections/i }).getByRole("link", { name: "Integrity" })).toBeVisible();
  await expect(view.getByTestId("persistence-label")).toContainText("Durable");
  await expect(view.getByTestId("checkpoint")).toContainText("Unavailable");
  await expect(view.getByTestId("trust-boundaries")).toContainText("A hash chain is not a signature");
  await expect(view.getByTestId("trust-boundaries")).toContainText("chained but not anchored");
  const logs = view.getByRole("table", { name: "Logs checked" });
  await expect(logs.locator(`tr[data-log="${caseId}/custody"]`)).toContainText("Intact");
  await expect(logs.locator(`tr[data-log="${caseId}/custody"]`)).toContainText("1 to 2");
  await expect(logs.locator(`tr[data-log="${caseId}/custody"]`)).toContainText("Consistent");
  await expect(logs.locator('tr[data-log="audit_trail"]')).toContainText("Intact");
  await expect(view.getByRole("table", { name: "Originals checked" }).locator('tr[data-exhibit="E1"]')).toContainText("Matches");
  await shots(page, "case-pass");

  // Save the report (recorded), keep it apart: it anchors the next check.
  const [rep] = await Promise.all([page.waitForEvent("download"), view.getByRole("button", { name: "Save report" }).click()]);
  savedReport = join(work, "saved-report.json");
  await rep.saveAs(savedReport);
  await expect(page.getByText(/Report saved and recorded/)).toBeAttached();

  const [pkg] = await Promise.all([page.waitForEvent("download"), view.getByRole("button", { name: "Download verification package" }).click()]);
  const zip = join(work, "case-pass.zip");
  await pkg.saveAs(zip);
  const ok = verify([zip, "--audit-log", join(LIVE_API_DIR, "audit.jsonl")]);
  expect(ok.code, JSON.stringify(ok.out)).toBe(0);
  expect(ok.out.checks.map((c) => c.check)).toEqual(expect.arrayContaining(["report", "custody", "custody_head", "case_trail"]));

  // The check is in the case history.
  const hist = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json();
  expect(hist.events.some((e: { event: string }) => e.event === "integrity_checked")).toBe(true);
});

test("a truncated custody log is found by the trail and the saved report", async ({ page }) => {
  const doc = JSON.parse(readFileSync(custodyPath(), "utf8"));
  doc.events = doc.events.slice(0, 1);
  writeFileSync(custodyPath(), JSON.stringify(doc));

  await page.goto(`/case/${caseId}#integrity`);
  const view = page.getByTestId("integrity-view");
  await expect(view.getByTestId("integrity-result")).toContainText("failed", { timeout: 30_000 });
  const row = view.getByRole("table", { name: "Logs checked" }).locator(`tr[data-log="${caseId}/custody"]`);
  await expect(row).toContainText("Intact");
  await expect(row).toContainText("Inconsistent");
  await expect(row).toContainText("K2");
  await expect(view.getByRole("list", { name: "Failed checks" })).toContainText("truncated or rolled back");

  await view.locator("#int-anchor-file").setInputFiles(savedReport);
  await view.getByRole("button", { name: "Check against saved report" }).click();
  const against = view.getByRole("table", { name: "Against the saved report" });
  await expect(against.locator(`tr[data-anchor="${caseId}/custody"]`)).toContainText("Truncated or rolled back");
  await expect(against.locator(`tr[data-anchor="${caseId}/custody"]`)).toContainText("ends at entry 1");
  await expect(against.locator('tr[data-anchor="audit_trail"]')).toContainText("Saved head held");
  await shots(page, "case-truncated");

  const [pkg] = await Promise.all([page.waitForEvent("download"), view.getByRole("button", { name: "Download verification package" }).click()]);
  const zip = join(work, "case-cut.zip");
  await pkg.saveAs(zip);
  const cut = verify([zip, "--anchor", savedReport]);
  expect(cut.code).toBe(1);
  expect(cut.out.checks.find((c) => c.check === `anchor_${caseId}/custody`)?.ok).toBe(false);
});

test("an edited entry names the exact entry and line", async ({ page }) => {
  const doc = JSON.parse(readFileSync(custodyPath(), "utf8"));
  doc.events[0].location = "Shelf 9";
  writeFileSync(custodyPath(), JSON.stringify(doc));

  await page.goto(`/case/${caseId}#integrity`);
  const view = page.getByTestId("integrity-view");
  const row = view.getByRole("table", { name: "Logs checked" }).locator(`tr[data-log="${caseId}/custody"]`);
  await expect(row).toContainText("Broken", { timeout: 30_000 });
  await expect(row).toContainText("No entry");
  const problems = view.getByRole("table", { name: "Problems in custody log" });
  await expect(problems).toContainText("Content changed");
  await expect(problems.getByRole("row").nth(1)).toContainText("1");
  await expect(view.getByRole("list", { name: "Failed checks" })).toContainText("chain broken at entry 1 (line 1)");
});

test("Settings > Integrity: the audit trail and every case's logs", async ({ page }) => {
  await page.goto("/settings/integrity");
  await expect(page.getByRole("navigation", { name: "Settings" }).getByRole("link", { name: "Integrity" })).toHaveAttribute("aria-current", "page");
  const view = page.getByTestId("integrity-view");
  const logs = view.getByRole("table", { name: "Logs checked" });
  await expect(logs.locator('tr[data-log="audit_trail"]')).toContainText("Intact", { timeout: 60_000 });
  await expect(logs.locator('tr[data-log="audit_trail"]')).toContainText("Consistent");
  const mine = logs.locator(`tr[data-log="${caseId}/custody"]`);
  await expect(mine).toContainText("Broken");
  await expect(mine.getByRole("link")).toHaveAttribute("href", `/case/${caseId}#integrity`);
  await expect(view.getByTestId("trail-head")).toContainText("Entry");
  await expect(view.getByTestId("checkpoint")).toContainText("separately authorized");
  await shots(page, "settings");

  const [pkg] = await Promise.all([page.waitForEvent("download"), view.getByRole("button", { name: "Download verification package" }).click()]);
  const zip = join(work, "deployment.zip");
  await pkg.saveAs(zip);
  const out = verify([zip]);
  expect(out.out.checks.find((c) => c.check === "audit_trail")?.ok).toBe(true);
  expect(out.out.checks.find((c) => c.check === "report")?.ok).toBe(true);
});
