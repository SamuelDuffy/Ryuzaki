// file-triage against the REAL API (scripts/e2e_live_api.py): type discrepancies and known-file
// hash sets in the Evidence tab (sidebar filters, the table's column, the detail pane), on the
// synthetic fixture tests/fixtures/synthetic_only/file_checks (files with wrong extensions, an
// mbox whose attachment claims JPEG but is a PDF). Expectations come from the fixture's
// hand-written expected.json, never from the app. With RP_GALLERY=<dir> it writes screenshots.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX } from "./caseWorkspace";

test.use({ viewport: { width: 1280, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 180_000 });

const DIR = join(FIX, "file_checks");
const EXP = JSON.parse(readFileSync(join(DIR, "expected.json"), "utf8")) as {
  exhibits: Record<string, { filename: string; upload: "files" | "exhibits"; mime?: string }>;
  hash_sets: Record<string, { name: string; version: string; disposition: "known_good" | "flag"; n_hashes: number }>;
  filters: Record<string, string[]>;
};
const GALLERY = process.env.RP_GALLERY;

async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  await page.waitForTimeout(200);
  await page.screenshot({ path: join(GALLERY, `file-triage-${name}.png`), fullPage: false });
}

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "File triage (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  for (const [fileId, ex] of Object.entries(EXP.exhibits)) {
    const file = { name: ex.filename, mimeType: ex.mime ?? "application/octet-stream", buffer: readFileSync(join(DIR, ex.filename)) };
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/${ex.upload}`, { multipart: { file_id: fileId, file } });
    expect(r.status()).toBe(201);
  }
  return caseId;
}

/** The listed rows as `E1:m0` / `E2:i` / `E3:w`, sorted. */
async function listed(page: Page): Promise<string[]> {
  const keys = await page
    .locator("tbody tr[data-ref], tbody tr[data-artifact]")
    .evaluateAll((rows) => rows.map((r) => (r.getAttribute("data-ref") ? `${r.getAttribute("data-ref")!.replace(":", ":m")}` : r.getAttribute("data-artifact")!)));
  return keys.sort();
}

const facets = (page: Page) => page.getByTestId("file-check-facets");
const count = (page: Page, key: string) => facets(page).locator(`[data-file-check-count="${key}"]`);

async function importSet(page: Page, csv: string) {
  const meta = EXP.hash_sets[csv]!;
  const form = page.getByTestId("hash-set-form");
  await form.locator('input[type="file"]').setInputFiles(join(DIR, csv));
  await form.getByLabel("Set name").fill(meta.name);
  await form.getByLabel("Version").fill(meta.version);
  await form.getByLabel("Use").selectOption(meta.disposition);
  await form.getByRole("button", { name: "Import" }).click();
  await expect(facets(page).getByRole("status")).toHaveText(`Imported ${meta.name} ${meta.version}: ${meta.n_hashes} hashes.`);
}

let caseId = "";

test.beforeAll(async ({ request }) => {
  caseId = await seed(request);
});

test("type mismatches show as a column, a filter and in the detail pane", async ({ page }) => {
  await page.goto(`/case/${caseId}#evidence`);
  await expect(page.locator('[data-ref="E1:0"]')).toBeVisible({ timeout: 30_000 });
  await expect(count(page, "type_mismatch")).toHaveText("3");
  await expect(count(page, "hash_flagged")).toHaveText("0");

  // The column: the PNG named .jpg, the ZIP named .pdf and the message whose attachment lies.
  // Short labels in the cell; the full note is the cell's title (and in the detail pane).
  const cell = (row: string) => page.locator(`${row} td`).filter({ has: page.locator("[data-file-check]") });
  await expect(cell('[data-artifact="E2:i"]')).toHaveText("Type mismatch");
  await expect(cell('[data-artifact="E2:i"]')).toHaveAttribute("title", "claims .jpg, content PNG image");
  await expect(cell('[data-artifact="E3:w"]')).toHaveAttribute("title", "claims .pdf, content ZIP archive");
  await expect(cell('[data-ref="E1:0"]')).toHaveText("Attachment type mismatch");
  await expect(cell('[data-ref="E1:0"]')).toHaveAttribute("title", "attachment gate-photo.jpg: claims .jpg, content PDF document");
  await expect(page.locator('[data-artifact="E5:w"] [data-file-check]')).toHaveCount(0);

  // The filter narrows the table (server side) and is kept in the URL.
  await facets(page).getByLabel("Type mismatch").check();
  await expect.poll(() => listed(page)).toEqual(EXP.filters.type_mismatch);
  expect(page.url()).toContain("fc=type_mismatch");

  // The detail pane: detected type, claimed type, method and detector version.
  await page.locator('[data-artifact="E2:i"]').click();
  const detail = page.getByTestId("file-check-detail");
  const ex = detail.locator('[data-testid="file-check"][data-target="exhibit"]');
  await expect(ex.locator('[data-cell="detected"]')).toHaveText("PNG image (image/png)");
  await expect(ex.locator('[data-cell="claimed"]')).toHaveText(".jpg");
  await expect(ex.locator('[data-cell="result"]')).toHaveText("Mismatch");
  await expect(ex.locator('[data-cell="method"]')).toHaveText("signature png · ryuzaki-signatures v1");
  await shot(page, "mismatch");

  await page.locator('[data-ref="E1:0"]').click();
  const att = page.getByTestId("file-check-detail").locator('[data-testid="file-check"][data-target="attachment"]');
  await expect(att).toHaveCount(2);
  await expect(att.first().locator('[data-cell="detected"]')).toHaveText("PDF document (application/pdf)");
  await expect(att.first().locator('[data-cell="claimed"]')).toHaveText(".jpg, image/jpeg (declared)");
  await expect(att.first().locator('[data-cell="result"]')).toHaveText("Mismatch");
  await expect(att.nth(1).locator('[data-cell="result"]')).toHaveText("Consistent");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("hash sets: import in the sidebar, flag and hide known good, matches in the detail pane", async ({ page, request }) => {
  const hosts = new Set<string>();
  page.on("request", (r) => hosts.add(new URL(r.url()).host));
  await page.goto(`/case/${caseId}#evidence`);
  await expect(page.locator('[data-ref="E1:0"]')).toBeVisible({ timeout: 30_000 });
  await facets(page).getByTestId("hash-sets").locator("summary").click();
  await importSet(page, "flag.csv");
  await importSet(page, "known-good.csv");
  await expect(facets(page).getByRole("list", { name: "Hash sets" }).locator("li")).toHaveCount(2);
  await expect(count(page, "hash_flagged")).toHaveText("2");
  await expect(count(page, "hide_known_good")).toHaveText("1");
  await shot(page, "hash-sets");

  await facets(page).getByLabel("Flag-set match").check();
  await expect.poll(() => listed(page)).toEqual(EXP.filters.hash_flagged);
  await page.locator('[data-ref="E1:1"]').click();
  const att = page.getByTestId("file-check-detail").locator('[data-testid="file-check"][data-target="attachment"]');
  await expect(att.locator('[data-cell="hash-sets"]')).toHaveText("Flag: Synthetic watch list v3 (as berth-map.png)");

  await facets(page).getByLabel("Flag-set match").uncheck();
  await facets(page).getByLabel("Hide known good").check();
  await expect.poll(() => listed(page)).toEqual(EXP.filters.hide_known_good);
  await facets(page).getByLabel("Hide known good").uncheck();
  await expect(page.locator('[data-artifact="E4:w"] [data-file-check]')).toHaveText("Known good");
  await page.locator('[data-artifact="E4:w"]').click();
  await expect(page.getByTestId("file-check-detail").locator('[data-cell="hash-sets"]')).toHaveText("Known good: Synthetic reference set 2026.01 (as readme.txt)");
  await shot(page, "known-good");

  // Removing a set takes its matches away.
  await facets(page).getByRole("list", { name: "Hash sets" }).locator("li").filter({ hasText: "Synthetic watch list" }).getByRole("button", { name: "Remove" }).click();
  await expect(count(page, "hash_flagged")).toHaveText("0");

  // Every request stayed on this machine (the app and the local API).
  expect([...hosts].every((h) => h.startsWith("127.0.0.1:"))).toBe(true);
  const history = (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json()).events as { event: string }[];
  expect(history.map((e) => e.event).filter((e) => e.startsWith("hash_set_"))).toEqual(["hash_set_imported", "hash_set_imported", "hash_set_removed"]);
});
