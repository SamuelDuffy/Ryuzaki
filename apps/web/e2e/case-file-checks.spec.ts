// file-triage against the REAL API (scripts/e2e_live_api.py): type discrepancies and known-file
// hash sets in the Evidence tab (sidebar filters, the table's column, the detail pane), on the
// synthetic fixture tests/fixtures/synthetic_only/file_checks (files with wrong extensions, an
// mbox whose attachment claims JPEG but is a PDF). Expectations come from the fixture's
// hand-written expected.json, never from the app. With RP_GALLERY=<dir> it writes screenshots.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, facet } from "./caseWorkspace";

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
  await facet(page, "file-checks");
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

  // The labels: the PNG named .jpg, the ZIP named .pdf and the message whose attachment lies.
  // Short labels (in the Notes cell at 1280 px, in their own column wider); the full note is the
  // labels' title (and in the detail pane).
  const cell = (row: string) => page.locator(`${row} [data-file-check]:visible`);
  await expect(cell('[data-artifact="E2:i"]')).toHaveText("Type mismatch");
  await expect(cell('[data-artifact="E2:i"]')).toHaveAttribute("title", "claims .jpg, content PNG image");
  await expect(cell('[data-artifact="E3:w"]')).toHaveAttribute("title", "claims .pdf, content ZIP archive");
  await expect(cell('[data-ref="E1:0"]')).toHaveText("Attachment type mismatch");
  await expect(cell('[data-ref="E1:0"]')).toHaveAttribute("title", "attachment gate-photo.jpg: claims .jpg, content PDF document");
  await expect(page.locator('[data-artifact="E5:w"] [data-file-check]')).toHaveCount(0);

  // The filter narrows the table (server side) and is kept in the URL.
  await facet(page, "file-checks");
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
  await facet(page, "file-checks");
  await facets(page).getByTestId("hash-sets").locator("summary").click();
  await importSet(page, "flag.csv");
  await importSet(page, "known-good.csv");
  await expect(facets(page).getByRole("list", { name: "Hash sets" }).locator("li")).toHaveCount(2);
  await expect(count(page, "hash_flagged")).toHaveText("2");
  await expect(count(page, "hide_known_good")).toHaveText("1");
  await shot(page, "hash-sets");

  await facet(page, "file-checks");
  await facets(page).getByLabel("Flag-set match").check();
  await expect.poll(() => listed(page)).toEqual(EXP.filters.hash_flagged);
  await page.keyboard.press("Escape"); // close the File checks menu above the list
  await page.locator('[data-ref="E1:1"]').click();
  const att = page.getByTestId("file-check-detail").locator('[data-testid="file-check"][data-target="attachment"]');
  await expect(att.locator('[data-cell="hash-sets"]')).toHaveText("Flag: Synthetic watch list v3 (as berth-map.png)");

  await facet(page, "file-checks");
  await facets(page).getByLabel("Flag-set match").uncheck();
  await facet(page, "file-checks");
  await facets(page).getByLabel("Hide known good").check();
  await expect.poll(() => listed(page)).toEqual(EXP.filters.hide_known_good);
  await facet(page, "file-checks");
  await facets(page).getByLabel("Hide known good").uncheck();
  await expect(page.locator('[data-artifact="E4:w"] [data-file-check]:visible')).toHaveText("Known good");
  await page.keyboard.press("Escape"); // close the File checks menu above the list
  await page.locator('[data-artifact="E4:w"]').click();
  await expect(page.getByTestId("file-check-detail").locator('[data-cell="hash-sets"]')).toHaveText("Known good: Synthetic reference set 2026.01 (as readme.txt)");
  await shot(page, "known-good");

  // Removing a set takes its matches away.
  await facet(page, "file-checks");
  await facets(page).getByRole("list", { name: "Hash sets" }).locator("li").filter({ hasText: "Synthetic watch list" }).getByRole("button", { name: "Remove" }).click();
  await expect(count(page, "hash_flagged")).toHaveText("0");

  // Every request stayed on this machine (the app and the local API).
  expect([...hosts].every((h) => h.startsWith("127.0.0.1:"))).toBe(true);
  const history = (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json()).events as { event: string }[];
  expect(history.map((e) => e.event).filter((e) => e.startsWith("hash_set_"))).toEqual(["hash_set_imported", "hash_set_imported", "hash_set_removed"]);
});

// Owner decision: nothing may hide evidence. Where the Evidence list itself is 1020 px wide or
// less (a container query: the section nav, filters column and inspector take their share), the
// "File checks" column is hidden and the labels sit in the Notes cell; wider, the column shows. Either way, with the
// detail pane open, the table has no sideways scroll and the labels are seen and heard. Runs
// after the hash-set test, so the known-good set is still imported and the flag set removed.
for (const width of [1280, 1440, 1920]) {
  test(`file-check labels stay in view at ${width} px with the detail pane open`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`/case/${caseId}#evidence`);
    await expect(page.locator('[data-ref="E1:0"]')).toBeVisible({ timeout: 30_000 });
    await page.locator('[data-artifact="E2:i"]').click();
    await expect(page.getByTestId("file-check-detail")).toBeVisible();

    const head = page.getByRole("columnheader", { name: "File checks" });
    const listWidth = await page.locator("[data-view]").evaluate((el) => el.getBoundingClientRect().width);
    if (listWidth <= 1020) await expect(head).toHaveCount(0);
    else await expect(head.first()).toBeVisible();

    const labels: [string, string, string][] = [
      ['[data-artifact="E2:i"]', "Type mismatch", "claims .jpg, content PNG image"],
      ['[data-artifact="E3:w"]', "Type mismatch", "claims .pdf, content ZIP archive"],
      ['[data-artifact="E4:w"]', "Known good", "known good: Synthetic reference set 2026.01"],
      ['[data-ref="E1:0"]', "Attachment type mismatch", "attachment gate-photo.jpg: claims .jpg, content PDF document"],
    ];
    for (const [row, text, title] of labels) {
      const label = page.locator(`${row} [data-file-check]:visible`);
      await expect(label).toHaveText(text);
      await expect(label).toHaveAttribute("title", title);
      // Screen readers: exactly one cell of the row exposes the label (the hidden copy is not in
      // the accessibility tree).
      await expect(page.locator(row).getByRole("cell", { name: text })).toHaveCount(1);
      // Inside the table's box, not past its right edge.
      const scroll = page.locator("[data-scroll]").filter({ has: page.locator(row) });
      const [lb, sb] = [await label.boundingBox(), await scroll.boundingBox()];
      expect(lb!.x + lb!.width).toBeLessThanOrEqual(sb!.x + sb!.width);
    }

    // No sideways overflow: the page, and every table scroll box.
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    const over = await page.locator("[data-scroll]").evaluateAll((els) => els.map((el) => el.scrollWidth - el.clientWidth));
    expect(over.length).toBeGreaterThan(0);
    expect(over.every((d) => d <= 0)).toBe(true);
    await shot(page, `labels-${width}`);
  });
}
