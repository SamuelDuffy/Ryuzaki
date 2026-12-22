// Gap 6 (experimental): "Exported artifact" in the inspector of a plist, registry hive and $MFT
// exhibit, against the REAL API (scripts/e2e_live_api.py). Fixtures:
// tests/fixtures/synthetic_only/exported_artifacts, written byte by byte by
// scripts/make_exported_artifacts.py; expected.json holds where the writer put every byte.
// Expected values come from that file, never from the app.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, shot, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1280, height: 900 } });
test.describe.configure({ timeout: 180_000 });

const DIR = join(FIX, "exported_artifacts");
type Want = { offset: number; length?: number; value?: unknown; decoded?: string; data_offset?: number; time?: { raw: number; utc: string } };
type Exp = { files: Record<string, { sha256: string; entries?: Record<string, Want>; errors: { code: string; offset?: number }[] }> };
const EXP = JSON.parse(readFileSync(join(DIR, "expected.json"), "utf8")) as Exp;
const FILES = [
  ["E1", "harbour-prefs.plist"],
  ["E2", "NTUSER-synthetic.DAT"],
  ["E3", "MFT-synthetic.bin"],
  ["E4", "bad-fixup-MFT.bin"],
] as const;

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Exported artifacts (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  for (const [fid, name] of FILES) {
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, {
      multipart: { file_id: fid, file: { name, mimeType: "application/octet-stream", buffer: readFileSync(join(DIR, name)) } },
    });
    expect(r.status()).toBe(201);
  }
  return caseId;
}

async function parseExhibit(page: Page, fid: string) {
  await page.locator(`[data-artifact^="${fid}:"]`).first().click({ timeout: 30_000 });
  const section = page.getByTestId("artifact-parse");
  await expect(section.getByText("Experimental", { exact: false }).first()).toBeVisible();
  await section.getByRole("button", { name: "Parse", exact: true }).click();
  await expect(section.getByTestId("artifact-notice")).toBeVisible({ timeout: 30_000 });
  return section;
}

test("plist and hive entries carry exact offsets, typed values and time basis; text opens only in the audited byte view", async ({ page, request }) => {
  const caseId = await seed(request);
  await page.goto(`/case/${caseId}#evidence`);
  await expect(tab(page, "Evidence")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("navigation", { name: "Case sections" }).getByRole("link", { name: /exported|plist|hive/i })).toHaveCount(0);

  // Binary plist.
  const plist = EXP.files["harbour-prefs.plist"]!.entries!;
  let section = await parseExhibit(page, "E1");
  await expect(section.locator('[data-field="format"]')).toHaveText("Apple property list (binary)");
  const entries = section.getByRole("table", { name: "Parsed entries with byte offsets" });
  const row = (p: string) => entries.locator(`tr[data-path="${p}"]`);
  await expect(row("/count").locator('[data-field="span"]')).toHaveText(`byte ${plist["/count"]!.offset}, 2 bytes`);
  await expect(row("/count").locator('[data-field="value"]')).toHaveText("42");
  await expect(row("/created").locator('[data-time="date"]')).toContainText(String(plist["/created"]!.time!.raw));
  await expect(row("/created").locator('[data-time="date"]')).toContainText("seconds since 2001-01-01 UTC");
  // Text is withheld in the listing and decoded only in the byte view.
  await expect(row("/name").locator('[data-field="withheld"]')).toBeVisible();
  await expect(section).not.toContainText(plist["/name"]!.decoded!);
  await row("/name").getByRole("button", { name: "Bytes of /name" }).click();
  const bytes = page.getByTestId("artifact-bytes");
  await expect(bytes.locator('[data-field="decoded"]')).toContainText(plist["/name"]!.decoded!, { timeout: 30_000 });
  await expect(bytes.locator('[data-field="highlight"]')).toContainText(`${plist["/name"]!.offset}–`);
  await expect(bytes.getByTestId("artifact-hex").locator("mark").first()).toBeVisible();
  await shot(page, "exported-artifact-plist");

  // Registry hive.
  const hive = EXP.files["NTUSER-synthetic.DAT"]!.entries!;
  section = await parseExhibit(page, "E2");
  await expect(section.locator('[data-field="format"]')).toHaveText("Windows registry hive");
  const count = section.locator('tr[data-path="ROOT\\\\Software\\\\Harbour:Count"]');
  await expect(count.locator('[data-field="value"]')).toHaveText("3");
  await expect(count.locator('[data-field="span"]')).toContainText(`byte ${hive["ROOT\\Software\\Harbour:Count"]!.offset}`);
  const root = section.locator('tr[data-path="ROOT"]');
  await expect(root.locator('[data-time="last_written"]')).toContainText("FILETIME, 100 ns since 1601-01-01 UTC");
  await expect(section.locator('tr[data-kind="unallocated_cell"]').first()).toHaveAttribute("data-state", "unallocated_status_unknown");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("$MFT export: states, both time sets and a fixup error located in the bytes", async ({ page, request }) => {
  const caseId = await seed(request);
  await page.goto(`/case/${caseId}#evidence`);
  await expect(tab(page, "Evidence")).toBeVisible({ timeout: 30_000 });
  let section = await parseExhibit(page, "E3");
  await expect(section.locator('[data-field="format"]')).toHaveText("NTFS $MFT export");
  await expect(section.locator('tr[data-path="#3"]')).toHaveAttribute("data-state", "not_in_use");
  await expect(section.locator('tr[data-path="#4"]')).toHaveAttribute("data-state", "bad_signature");
  await expect(section.locator('tr[data-path="#3/$STANDARD_INFORMATION[0]"] [data-time="created"]')).toBeVisible();
  await expect(section.locator('tr[data-path="#3/$FILE_NAME[0]"] [data-time="created"]')).toBeVisible();

  const bad = EXP.files["bad-fixup-MFT.bin"]!.errors[0]!;
  section = await parseExhibit(page, "E4");
  await expect(section.getByTestId("artifact-partial")).toBeVisible();
  const err = section.getByRole("table", { name: "Parse errors" }).locator(`tr[data-code="${bad.code}"]`);
  await expect(err).toHaveAttribute("data-offset", String(bad.offset));
  await err.getByRole("button").click();
  const bytes = page.getByTestId("artifact-bytes");
  await expect(bytes.locator('[data-field="highlight"]')).toContainText(`${bad.offset}–${bad.offset! + 1}`, { timeout: 30_000 });
  await expect(bytes.locator('[data-field="entry"]')).toHaveText("#2");
  await shot(page, "exported-artifact-mft-error");
});
