// FF11 verified case backup and restore, against the REAL API (scripts/e2e_live_api.py), synthetic
// exhibits only:
// 1. On the shared API ("machine A") a case with a message exhibit, case notes and a saved search
//    is backed up from Processing > Backups: the case name typed again, the ZIP downloaded, the
//    manifest hash shown and recorded in the case history.
// 2. The offline verifier (stdlib only) passes the download with the recorded manifest hash.
// 3. A second API with its own, different storage path ("a clean machine", startOwnApi) receives
//    a deliberately altered copy: every check is shown, the copy is refused, and the store stays
//    empty. The untouched backup is checked, restored with the recorded hash and verified: same
//    case id, exhibit bytes, notes and saved search, the prior audit entries kept.
// With CASE_SHOTS=<dir> it writes screenshots at 1440 and 1920 px.
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { API_PORT, LIVE_API, startOwnApi } from "./liveApi";
import { makeCase, shot } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 300_000 });

const REPO = join(__dirname, "..", "..", "..");
const NOTES = "Backup e2e notes (synthetic)";

function py(args: string[]): { status: number; out: string } {
  try {
    const out = execFileSync("uv", ["run", "--frozen", "--offline", "python", ...args], { cwd: REPO, encoding: "utf8" });
    return { status: 0, out };
  } catch (e) {
    const err = e as { status: number; stdout: string };
    return { status: err.status, out: err.stdout };
  }
}

// Flip one byte of the first exhibit and rewrite SHA256SUMS consistently: only the manifest's
// file list can tell.
const ALTER = `
import hashlib, sys, zipfile
src, dst = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(src) as z:
    files = {i.filename: z.read(i) for i in z.infolist()}
b = bytearray(files["case/files/E1.bin"]); b[3] ^= 1; files["case/files/E1.bin"] = bytes(b)
files.pop("SHA256SUMS")
files["SHA256SUMS"] = "".join(f"{hashlib.sha256(v).hexdigest()}  {k}\\n" for k, v in sorted(files.items())).encode()
with zipfile.ZipFile(dst, "w") as z:
    for k, v in files.items():
        z.writestr(k, v)
`;

async function shots(page: Page, name: string) {
  await shot(page, `${name}-1440`);
  await page.setViewportSize({ width: 1920, height: 1080 });
  await shot(page, `${name}-1920`);
  await page.setViewportSize({ width: 1440, height: 900 });
}

test("backup a case, verify it offline, refuse an altered copy, restore on a clean store", async ({ page, request }) => {
  const name = `Backup flow ${Date.now()} (synthetic)`;
  const caseId = await makeCase(request, ["E1"], name);
  expect((await request.patch(`${LIVE_API}/v1/cases/${caseId}`, { data: { notes: NOTES } })).ok()).toBe(true);
  const run = await (await request.post(`${LIVE_API}/v1/cases/${caseId}/search`, { data: { query: "the" } })).json();
  expect((await request.post(`${LIVE_API}/v1/cases/${caseId}/search/saved`, { data: { search_id: run.search_id } })).status()).toBe(201);
  const e1 = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/files/E1/content`)).body();

  // 1. Make the backup from Processing > Backups.
  await page.goto("/lab/backups");
  await expect(page.getByRole("navigation", { name: "Processing" }).getByRole("link", { name: "Backups" })).toHaveAttribute("aria-current", "page");
  await page.locator(`tr[data-case="${caseId}"]`).click();
  const insp = page.getByRole("complementary", { name: "Inspector" });
  await expect(insp.getByRole("table", { name: "Case contents a backup carries" })).toContainText("Original exhibits");
  await expect(insp).toContainText("A backup is not encrypted");
  await insp.getByRole("button", { name: "Make backup" }).first().click();
  const form = insp.getByRole("form", { name: "Make a backup" });
  await form.getByRole("combobox", { name: "Reason" }).selectOption("before_transfer");
  await expect(form.getByRole("button", { name: "Make backup" })).toBeDisabled();
  await form.getByRole("textbox", { name: "Type the case name to confirm" }).fill(name);
  await shots(page, "FF11-make-backup");
  const dl = page.waitForEvent("download");
  await form.getByRole("button", { name: "Make backup" }).click();
  const download = await dl;
  const dir = mkdtempSync(join(tmpdir(), "ff11-"));
  const zip = join(dir, download.suggestedFilename());
  await download.saveAs(zip);
  const status = page.getByTestId("backups-status");
  await expect(status).toContainText("made and verified");
  const manifest = /Manifest SHA-256 ([0-9a-f]{64})/.exec((await status.textContent()) ?? "")![1]!;
  await expect(insp.getByRole("table", { name: "Backups of the case kept on this machine" })).toContainText(manifest.slice(0, 12));
  const hist = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json();
  const made = hist.events.find((e: { event: string }) => e.event === "case_backup_created");
  expect(made.export_sha256).toBe(manifest);

  // 2. Independent offline check with the recorded hash.
  const ok = py(["-m", "ryuzaki_api.backup_verify", zip, "--expect-manifest-sha256", manifest]);
  expect(ok.status).toBe(0);
  expect(JSON.parse(ok.out).ok).toBe(true);
  const altered = join(dir, "altered.zip");
  py(["-c", ALTER, zip, altered]);
  const bad = py(["-m", "ryuzaki_api.backup_verify", altered]);
  expect(bad.status).toBe(1);
  expect(JSON.stringify(JSON.parse(bad.out).checks)).toContain("altered");

  // 3. A clean store with a different storage path.
  const api = await startOwnApi(API_PORT + 60);
  try {
    await api.forward(page);
    await page.goto("/lab/backups");
    await expect(page.getByText("No cases")).toBeVisible();
    const panel = page.getByRole("region", { name: "Restore a backup" });
    // The altered copy: every check listed, refused, nothing written.
    await panel.getByLabel("Backup file").setInputFiles(altered);
    await panel.getByRole("button", { name: "Check backup" }).click();
    await expect(page.getByTestId("backup-refused")).toContainText("altered");
    const checks = page.getByTestId("backup-checks");
    await expect(checks.locator('tr[data-check="files"]')).toHaveAttribute("data-ok", "false");
    await expect(checks.locator('tr[data-check="checksums"]')).toHaveAttribute("data-ok", "true");
    await expect(panel.getByRole("button", { name: "Restore case" })).toHaveCount(0);
    await shots(page, "FF11-refused");
    expect((await (await request.get(`${api.url}/v1/cases`)).json()).cases).toHaveLength(0);
    await panel.getByRole("button", { name: "Discard" }).click();

    // The real backup: checked, restored with the recorded hash, verified.
    await panel.getByLabel("Backup file").setInputFiles(zip);
    await panel.getByRole("button", { name: "Check backup" }).click();
    const check = page.getByTestId("backup-check");
    await expect(check).toContainText(name);
    await expect(check.locator('tr[data-ok="false"]')).toHaveCount(0);
    await panel.getByRole("textbox", { name: "Manifest SHA-256 recorded at export (optional)" }).fill(manifest);
    await panel.getByRole("textbox", { name: "Type the case name to confirm" }).fill(name);
    await panel.getByRole("button", { name: "Restore case" }).click();
    const verified = page.getByTestId("restore-verified");
    for (const c of ["files", "evidence_refs", "records", "chains", "audit_continuity"])
      await expect(verified.locator(`tr[data-check="${c}"]`)).toHaveAttribute("data-ok", "true");
    await expect(page.locator(`tr[data-case="${caseId}"]`)).toContainText("Restored from a backup");
    await shots(page, "FF11-restored");

    // The restored case on the clean store: same id, bytes, notes, saved search, prior trail.
    const got = await (await request.get(`${api.url}/v1/cases/${caseId}`)).json();
    expect(got.notes).toBe(NOTES);
    expect(Buffer.compare(await (await request.get(`${api.url}/v1/cases/${caseId}/files/E1/content`)).body(), e1)).toBe(0);
    expect((await (await request.get(`${api.url}/v1/cases/${caseId}/search/saved`)).json()).saved).toHaveLength(1);
    await page.locator(`tr[data-case="${caseId}"]`).click();
    await expect(insp.locator('tr[data-prior="1"]')).toContainText("Every entry checks out");
    await shots(page, "FF11-prior-trail");
    // The restore is in the new store's history; the case opens.
    const h2 = await (await request.get(`${api.url}/v1/cases/${caseId}/history`)).json();
    expect(h2.events.map((e: { event: string }) => e.event)).toContain("case_backup_restored");
    await page.goto(`/case/${caseId}`);
    await expect(page.getByText(name).first()).toBeVisible();
    expect(readFileSync(zip).length).toBeGreaterThan(0);
  } finally {
    api.kill();
  }
});
