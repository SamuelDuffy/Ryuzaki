// FF04: documents, previews and OCR against the REAL API (scripts/e2e_live_api.py). The case is
// the synthetic documents fixture (tests/fixtures/synthetic_only/documents): a PDF statement
// with a text page, a scanned page, a page whose font is not embedded and a page whose content
// stream is corrupt; a workbook; slides; a memo; an encrypted PDF; a malformed DOCX; and an
// encrypted Office file. The scanned page's OCR is the fixture's deterministic fake OCR sidecar,
// uploaded and approved through the derivative store (no OCR engine ships). Every expected value
// is read from the fixture's expected.json. With RP_GALLERY=<dir> it writes screenshots at 1440
// and 1920 wide.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX } from "./caseWorkspace";

test.describe.configure({ mode: "serial", timeout: 240_000 });

const DOCS = join(FIX, "documents");
type Page_ = { status: string; issues: string[]; lines?: string[]; fonts_missing?: string[] };
const EXP = JSON.parse(readFileSync(join(DOCS, "expected.json"), "utf8")) as {
  "statement.pdf": { status: string; pages: Page_[]; ocr_page_index: number; ocr_words: string[] };
  "ledger.xlsx": { cells: { sheet: number; address: string; text: string | number; formula: string | null }[] };
  "briefing.pptx": { slides: string[][] };
  "memo.docx": { paragraphs: [number, string][] };
  "malformed.docx": { failure: [string, string] };
};
const OCR = readFileSync(join(DOCS, "statement-ocr.json"));
const OCR_ENGINE = (JSON.parse(OCR.toString("utf8")) as { engine: string }).engine;
const FILES: Record<string, string> = {
  E1: "statement.pdf",
  E2: "ledger.xlsx",
  E3: "briefing.pptx",
  E4: "memo.docx",
  E5: "encrypted.pdf",
  E6: "malformed.docx",
  E7: "locked.docx",
};
const PDF = EXP["statement.pdf"];
const SCANNED = PDF.ocr_page_index;
const FAILED = PDF.pages.findIndex((p) => p.status === "failed");
const NO_FONT = PDF.pages.findIndex((p) => p.issues.includes("font_not_embedded"));
const TERM = "Marlow";
const CELL = EXP["ledger.xlsx"].cells.findIndex((c) => String(c.text).includes(TERM));
const PARA = EXP["memo.docx"].paragraphs.findIndex(([, t]) => t.includes(TERM));
const SLIDE = EXP["briefing.pptx"].slides.findIndex((s) => s.some((t) => t.includes(TERM)));
const GALLERY = process.env.RP_GALLERY;

async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  for (const width of [1440, 1920]) {
    await page.setViewportSize({ width, height: 960 });
    await page.waitForTimeout(250);
    await page.screenshot({ path: join(GALLERY, `ff04-${name}-${width}.png`), fullPage: false });
  }
  await page.setViewportSize({ width: 1440, height: 960 });
}

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Documents (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  for (const [fileId, name] of Object.entries(FILES)) {
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, {
      multipart: { file_id: fileId, file: { name, mimeType: "application/octet-stream", buffer: readFileSync(join(DOCS, name)) } },
    });
    expect(r.status(), name).toBe(201);
  }
  const rows = (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/artifacts?file_id=E1&limit=200`)).json()).rows;
  const up = await request.post(`${LIVE_API}/v1/cases/${caseId}/artifacts/derivatives`, {
    multipart: { file: { name: "ocr.json", mimeType: "application/json", buffer: OCR }, ref: JSON.stringify(rows[SCANNED].ref) },
  });
  expect(up.status()).toBe(201);
  const d = await up.json();
  expect((await request.post(`${LIVE_API}/v1/cases/${caseId}/artifacts/derivatives/${d.derivative_id}/approve`)).status()).toBe(200);
  return caseId;
}

const row = (page: Page, key: string) => page.locator(`[data-artifact="${key}"]`);
const view = (page: Page) => page.getByTestId("document-view");
const box = (page: Page) => page.getByRole("searchbox", { name: "Search this case" });

let caseId = "";

test.use({ viewport: { width: 1440, height: 960 } });

test.beforeAll(async ({ request }) => {
  caseId = await seed(request);
});

test("Files lists every page with its own status; text layer preview; failed page keeps its original", async ({ page }) => {
  await page.goto(`/case/${caseId}#evidence?vw=files`);
  for (let i = 0; i < PDF.pages.length; i++) await expect(row(page, `E1:p${i}`)).toHaveCount(1, { timeout: 30_000 });
  await expect(row(page, `E1:p${FAILED}`)).toContainText("processing failed");
  await expect(row(page, `E1:p${SCANNED}`)).toContainText("scanned: no text layer");
  await expect(row(page, `E1:p${NO_FONT}`)).toContainText("font not embedded");

  // Page 1: the original text layer, drawn at the positions the file states.
  await row(page, "E1:p0").click();
  await expect(view(page)).toHaveAttribute("data-unit-status", "text");
  await view(page).getByRole("button", { name: "Show text layer" }).click();
  const text = page.getByTestId("document-text");
  for (const line of PDF.pages[0]!.lines!) await expect(text).toContainText(line);
  await expect(text).toContainText("Original text layer");
  await expect(page.getByTestId("document-page")).toBeVisible();
  const units = page.getByTestId("document-units");
  await expect(units.locator("tbody tr")).toHaveCount(PDF.pages.length);
  await expect(units.locator(`[data-unit="${FAILED}"]`)).toHaveAttribute("data-unit-status", "failed");
  await shot(page, "01-text-page");

  // The page whose font is not embedded: the issue in words, the font named in the audited view.
  await row(page, `E1:p${NO_FONT}`).click();
  await expect(page.getByTestId("document-issues").locator('[data-issue="font_not_embedded"]')).toContainText("not embedded");
  await view(page).getByRole("button", { name: "Show text layer" }).click();
  await expect(page.getByTestId("document-text")).toContainText(`Fonts not embedded: ${PDF.pages[NO_FONT]!.fonts_missing!.join(", ")}`);

  // The failed page: listed with its reason, no text layer, its original still downloadable.
  await row(page, `E1:p${FAILED}`).click();
  await expect(view(page)).toHaveAttribute("data-unit-status", "failed");
  await expect(page.getByTestId("document-issues")).toContainText("be decompressed");
  await expect(view(page).getByRole("button", { name: "Show text layer" })).toHaveCount(0);
  const download = page.waitForEvent("download");
  await page.getByTestId("download-original").click();
  const got = await download;
  expect(got.suggestedFilename()).toBe("E1-original.pdf");
  const saved = await got.path();
  expect(readFileSync(saved!).equals(readFileSync(join(DOCS, FILES.E1!)))).toBe(true);
  await shot(page, "02-failed-page");
});

test("search opens the exact page, cell, slide and paragraph, and OCR stays a labelled derivative", async ({ page }) => {
  await page.goto(`/case/${caseId}#evidence`);
  await expect(box(page)).toBeVisible({ timeout: 30_000 });
  await box(page).fill(TERM);
  await box(page).press("Enter");
  await expect(page).toHaveURL(/#evidence\?.*s=[0-9a-f]{32}/);
  const textPages = PDF.pages.map((p, i) => (p.lines?.some((l) => l.includes(TERM)) ? i : -1)).filter((i) => i >= 0);
  const keys = [...textPages.map((i) => `E1:p${i}`), `E1:p${SCANNED}`, `E2:r${CELL}`, `E3:p${SLIDE}`, `E4:r${PARA}`];
  await expect(page.locator("[data-artifact]")).toHaveCount(keys.length, { timeout: 30_000 });
  for (const k of keys) await expect(row(page, k)).toHaveCount(1);

  // The scanned page: the OCR hit's provenance, the page image with the matched word's region.
  await row(page, `E1:p${SCANNED}`).click();
  const detail = page.getByTestId("search-hit-detail");
  await expect(detail.getByTestId("ocr-provenance")).toContainText(OCR_ENGINE);
  await expect(detail.locator('[data-match-source="derivative:text_ocr"]')).toHaveCount(1);
  await expect(view(page)).toHaveAttribute("data-unit-status", "image_only");
  await expect(view(page).getByRole("button", { name: "Show text layer" })).toHaveCount(0);
  await view(page).getByRole("button", { name: "Show page image" }).click();
  await expect(page.getByTestId("document-page-image")).toBeVisible();
  await expect(page.getByTestId("ocr-hit-region")).toHaveCount(1);
  await page.getByTestId("show-ocr").click();
  const ocr = page.getByTestId("document-ocr");
  await expect(ocr).toContainText("OCR derivative, not the original");
  await expect(ocr).toContainText(PDF.ocr_words.join(" "));
  await shot(page, "03-ocr-page");

  // The workbook cell: opened by its sheet and address, value and formula as written.
  await row(page, `E2:r${CELL}`).click();
  const cell = EXP["ledger.xlsx"].cells[CELL]!;
  await expect(page.getByTestId("evidence-detail")).toContainText(`sheet ${cell.sheet} ${cell.address}`);
  await expect(detail.locator('[data-match-source="original:text"]')).toHaveCount(1);
  await view(page).getByRole("button", { name: "Show text layer" }).click();
  await expect(page.getByTestId("document-text")).toContainText(String(cell.text));

  // The slide and the paragraph.
  await row(page, `E3:p${SLIDE}`).click();
  await view(page).getByRole("button", { name: "Show text layer" }).click();
  for (const t of EXP["briefing.pptx"].slides[SLIDE]!) await expect(page.getByTestId("document-text")).toContainText(t);
  await expect(page.getByTestId("document-page")).toBeVisible();
  await shot(page, "04-slide");
  await row(page, `E4:r${PARA}`).click();
  await view(page).getByRole("button", { name: "Show text layer" }).click();
  await expect(page.getByTestId("document-text")).toContainText(EXP["memo.docx"].paragraphs[PARA]![1]);
});

test("encrypted and malformed documents stay listed with their reason and their original", async ({ page }) => {
  await page.goto(`/case/${caseId}#evidence?vw=files`);
  await expect(row(page, "E5:p0")).toContainText("encrypted: not decrypted", { timeout: 30_000 });
  await expect(row(page, "E6:w")).toContainText("could not be read");
  await expect(row(page, "E7:w")).toContainText("encrypted: not decrypted");
  await row(page, "E6:w").click();
  const [part, code] = EXP["malformed.docx"].failure;
  await expect(page.getByTestId("document-failures")).toContainText(part);
  await expect(page.getByTestId("document-failures")).toContainText(code === "malformed_xml" ? "malformed XML" : code);
  const download = page.waitForEvent("download");
  await page.getByTestId("download-original").click();
  const saved = await (await download).path();
  expect(readFileSync(saved!).equals(readFileSync(join(DOCS, FILES.E6!)))).toBe(true);
  await shot(page, "05-malformed");
  await row(page, "E7:w").click();
  await expect(view(page)).toHaveAttribute("data-unit-status", "encrypted");
});
