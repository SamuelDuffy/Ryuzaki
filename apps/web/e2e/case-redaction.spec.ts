// RP10: redacted copies and leakage checks in the Evidence detail pane, against the REAL API
// (scripts/e2e_live_api.py). The case is the synthetic harbour_mixed fixture (E7 PNG with its
// OCR sidecar, approved; E8 device log; E10 chat). The planted secrets are read from the
// fixture: a phrase of one E10 message, the badge of one E8 record, one OCR word's box on E7.
// Each is redacted in Redact mode; the copy, its export and search must not hold it. A
// deliberately incomplete image region fails its checks and can't be approved; revoking a copy
// deletes it. With RP_GALLERY=<dir> it also writes review screenshots.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 1000 } });
test.describe.configure({ mode: "serial", timeout: 240_000 });

type Exhibit = { filename: string; media_type: string; reader: string; intended_type: string; declaration?: object };
const MIXED = join(FIX, "harbour_mixed");
const EXP = JSON.parse(readFileSync(join(MIXED, "expected.json"), "utf8")) as { exhibits: Record<string, Exhibit> };
const OCR_BYTES = readFileSync(join(MIXED, "E7-ocr.json"));
const OCR = JSON.parse(OCR_BYTES.toString("utf8")) as { words: { text: string; polygon: { x: number; y: number }[] }[] };
const CHAT = JSON.parse(readFileSync(join(MIXED, "E10-dispatch-notes.json"), "utf8")) as { messages: { content: string }[] };
const CSV = readFileSync(join(MIXED, "E8-door-controller.csv"), "utf8").trim().split("\n").map((l) => l.split(","));

const TEXT_SECRET = "Skerrin berth";
const TEXT_ROW = CHAT.messages.findIndex((m) => m.content.includes(TEXT_SECRET));
const RECORD = 2; // DC-0003
const RECORD_SECRET = CSV[1 + RECORD]![CSV[0]!.indexOf("badge")]!;
const WORD = OCR.words[0]!;
const IMAGE_SECRET = WORD.text;
const xs = WORD.polygon.map((p) => p.x);
const ys = WORD.polygon.map((p) => p.y);
const BOX = { x0: Math.min(...xs), y0: Math.min(...ys), x1: Math.max(...xs), y1: Math.max(...ys) };
const GALLERY = process.env.RP_GALLERY;

async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  await page.getByTestId("leakage-verdict").scrollIntoViewIfNeeded();
  await page.waitForTimeout(200);
  await page.getByTestId("redact-panel").screenshot({ path: join(GALLERY, `${name}.png`) });
}

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Harbour redaction (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  for (const fileId of ["E7", "E8", "E10"]) {
    const ex = EXP.exhibits[fileId]!;
    const multipart: Record<string, string | { name: string; mimeType: string; buffer: Buffer }> = {
      file_id: fileId,
      file: { name: ex.filename, mimeType: ex.media_type, buffer: readFileSync(join(MIXED, ex.filename)) },
    };
    const message = ex.intended_type === "message";
    if (!message) multipart.reader = ex.reader;
    if (ex.declaration) multipart.declaration = JSON.stringify(ex.declaration);
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/${message ? "files" : "exhibits"}`, { multipart });
    expect(r.status()).toBe(201);
  }
  // E7's OCR sidecar, approved: its word boxes tell the checks what a region hides.
  const rows = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/artifacts?file_id=E7&limit=1`)).json();
  const ocr = await request.post(`${LIVE_API}/v1/cases/${caseId}/artifacts/derivatives`, {
    multipart: { file: { name: "sidecar.json", mimeType: "application/json", buffer: OCR_BYTES }, ref: JSON.stringify(rows.rows[0].ref) },
  });
  expect(ocr.status()).toBe(201);
  const did = (await ocr.json()).derivative_id as string;
  expect((await request.post(`${LIVE_API}/v1/cases/${caseId}/artifacts/derivatives/${did}/approve`)).status()).toBe(200);
  return caseId;
}

let caseId = "";

test.beforeAll(async ({ request }) => {
  caseId = await seed(request);
});

/** Open Redact mode for the selected item and return the panel. */
async function redactMode(page: Page, open: string) {
  const panel = page.getByTestId("redact-panel");
  await panel.getByRole("button", { name: "Redact", exact: true }).click();
  await panel.getByRole("button", { name: open }).click();
  return panel;
}

/** Make the copy; return the copy's detail. */
async function make(page: Page, passed: boolean) {
  const panel = page.getByTestId("redact-panel");
  await panel.getByRole("button", { name: "Make redacted copy" }).click();
  const copy = panel.getByTestId("redaction-copy");
  await expect(copy.getByTestId("leakage-verdict")).toHaveAttribute("data-passed", passed ? "true" : "false", { timeout: 30_000 });
  await expect(copy.getByRole("table", { name: "Leakage checks" })).toBeVisible();
  return copy;
}

/** Approve, check the status, export, and return the downloaded package's text. */
async function approveAndExport(page: Page, copy: ReturnType<Page["getByTestId"]>) {
  await copy.getByRole("button", { name: "Approve copy" }).click();
  await expect(copy.getByTestId("redaction-status")).toHaveText("Approved", { timeout: 30_000 });
  const [download] = await Promise.all([page.waitForEvent("download"), copy.getByRole("button", { name: "Export copy" }).click()]);
  expect(download.suggestedFilename()).toMatch(/^E\d+-redacted-[0-9a-f]{12}\.json$/);
  return readFileSync((await download.path())!, "utf8");
}

async function searchHits(request: APIRequestContext, query: string) {
  const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/search`, { data: { query: `"${query}"` } });
  expect(r.status()).toBe(200);
  return (await r.json()).hits as { ref: { derivative?: { kind: string } | null }; derivative?: { kind: string } | null }[];
}

async function drag(page: Page, box: { x0: number; y0: number; x1: number; y1: number }, w: number, h: number) {
  const svg = page.getByTestId("redact-draw");
  // The editor sits in the inspector, which scrolls on its own: bring the image into view first.
  await svg.evaluate((el) => el.scrollIntoView({ block: "center" }));
  const r = (await svg.boundingBox())!;
  const at = (px: number, py: number) => [r.x + (px / w) * r.width, r.y + (py / h) * r.height] as const;
  await page.mouse.move(...at(box.x0, box.y0));
  await page.mouse.down();
  await page.mouse.move(...at((box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2), { steps: 4 });
  await page.mouse.move(...at(box.x1, box.y1), { steps: 4 });
  await page.mouse.up();
}

test("text: a selected phrase is absent from the copy, its export and search", async ({ page, request }) => {
  await page.goto(`/case/${caseId}#evidence`);
  await page.locator(`[data-ref="E10:${TEXT_ROW}"]`).click({ timeout: 30_000 });
  await redactMode(page, "Open text to redact");
  const text = page.getByTestId("redact-text");
  await expect(text).toContainText(TEXT_SECRET);
  // Select the phrase the way a mouse does, then add it.
  await text.evaluate((el, secret) => {
    const node = el.firstChild!.firstChild!;
    const at = (node.textContent ?? "").indexOf(secret);
    const range = document.createRange();
    range.setStart(node, at);
    range.setEnd(node, at + secret.length);
    const s = window.getSelection()!;
    s.removeAllRanges();
    s.addRange(range);
  }, TEXT_SECRET);
  await page.getByRole("button", { name: "Add selected text" }).click();
  await expect(text.locator("mark")).toHaveText(TEXT_SECRET);
  await expect(page.getByRole("table", { name: "Text to redact" })).toContainText("Characters");
  const copy = await make(page, true);
  await expect(copy.locator('tr[data-check="search_words"]')).toHaveAttribute("data-status", "pass");
  await shot(page, "RP10-text-checks");

  await copy.getByRole("button", { name: "Show redacted copy" }).click();
  const shown = copy.getByTestId("redacted-content");
  await expect(shown).toContainText("[REDACTED]");
  await expect(shown).not.toContainText(TEXT_SECRET);

  const pkg = await approveAndExport(page, copy);
  expect(pkg.toLowerCase()).not.toContain(TEXT_SECRET.toLowerCase());
  expect(JSON.parse(pkg).leakage_report.passed).toBe(true);
  // Search finds the original (and its OCR text) only; no hit points into a redacted copy.
  const hits = await searchHits(request, TEXT_SECRET);
  expect(hits.length).toBeGreaterThan(0);
  for (const h of hits) {
    expect(h.ref.derivative?.kind).not.toBe("redacted");
    expect(h.derivative?.kind ?? "original").not.toBe("redacted");
  }
  // The secret never reaches the URL.
  expect(decodeURIComponent(page.url()).toLowerCase()).not.toContain("skerrin");
});

test("record: a ticked field is absent from the copy and its export", async ({ page }) => {
  await page.goto(`/case/${caseId}#evidence`);
  await page.locator(`[data-artifact="E8:r${RECORD}"]`).click({ timeout: 30_000 });
  await redactMode(page, "Open record to redact");
  await page.getByRole("checkbox", { name: "Redact badge" }).check();
  const copy = await make(page, true);
  await copy.getByRole("button", { name: "Show redacted copy" }).click();
  const shown = copy.getByRole("table", { name: "Redacted record" });
  await expect(shown).toContainText("[REDACTED]");
  await expect(shown).not.toContainText(RECORD_SECRET);
  const pkg = await approveAndExport(page, copy);
  expect(pkg).not.toContain(RECORD_SECRET);
});

// Regression: a whole drag can reach the page before React renders in between (input outranks
// rendering on a busy main thread). The gesture is dispatched in one task here, so nothing can
// render mid-drag; the region must still be the one drawn, start to end.
test("image: a region drawn faster than the page renders is kept whole", async ({ page }) => {
  await page.goto(`/case/${caseId}#evidence`);
  await page.locator('[data-artifact="E7:i"]').click({ timeout: 30_000 });
  await redactMode(page, "Open image to redact");
  const svg = page.getByTestId("redact-draw");
  await expect(svg).toBeVisible({ timeout: 30_000 });
  await svg.evaluate((el) => {
    const [, , w, h] = el.getAttribute("viewBox")!.split(" ").map(Number) as [number, number, number, number];
    const r = el.getBoundingClientRect();
    const fire = (type: string, px: number, py: number) =>
      el.dispatchEvent(
        new PointerEvent(type, {
          bubbles: true,
          cancelable: true,
          pointerId: 1,
          pointerType: "mouse",
          isPrimary: true,
          buttons: type === "pointerup" ? 0 : 1,
          clientX: r.left + (px / w) * r.width,
          clientY: r.top + (py / h) * r.height,
        }),
      );
    fire("pointerdown", 10.5, 10.5);
    fire("pointermove", 20.5, 15.5);
    fire("pointermove", 30.5, 20.5);
    fire("pointerup", 30.5, 20.5);
  });
  const rows = page.getByRole("table", { name: "Regions to redact" }).getByRole("row");
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText("Region x 10–31, y 10–21 px");
});

test("image: an incomplete region fails and can't be approved; a full one passes; revoke removes it", async ({ page, request }) => {
  await page.goto(`/case/${caseId}#evidence`);
  await page.locator('[data-artifact="E7:i"]').click({ timeout: 30_000 });
  await redactMode(page, "Open image to redact");
  const svg = page.getByTestId("redact-draw");
  await expect(svg).toBeVisible({ timeout: 30_000 });
  const [w, h] = (await svg.getAttribute("viewBox"))!.split(" ").slice(2).map(Number) as [number, number];

  // Only the left half of the word: still partly legible.
  await drag(page, { x0: BOX.x0 + 2, y0: BOX.y0 + 2, x1: (BOX.x0 + BOX.x1) / 2, y1: BOX.y1 - 2 }, w, h);
  await expect(page.getByRole("table", { name: "Regions to redact" }).getByRole("row")).toHaveCount(1);
  let copy = await make(page, false);
  await expect(copy.locator('tr[data-check="ocr_words"]')).toHaveAttribute("data-status", "fail");
  await expect(copy.getByRole("button", { name: "Approve copy" })).toBeDisabled();
  await expect(copy.getByText("Approval is blocked")).toBeVisible();
  await shot(page, "RP10-image-failed");
  const failedId = (await copy.locator("dd").first().textContent())!.trim();
  const refused = await request.post(`${LIVE_API}/v1/cases/${caseId}/artifacts/derivatives/${failedId}/approve`);
  expect(refused.status()).toBe(409);
  expect((await refused.json()).code).toBe("leakage_check_failed");

  // The whole word, with a margin.
  await redactMode(page, "Open image to redact");
  await expect(svg).toBeVisible({ timeout: 30_000 });
  await drag(page, { x0: BOX.x0 - 4, y0: BOX.y0 - 4, x1: BOX.x1 + 4, y1: BOX.y1 + 4 }, w, h);
  copy = await make(page, true);
  await expect(copy.locator('tr[data-check="pixels"]')).toHaveAttribute("data-status", "pass");
  await expect(copy.locator('tr[data-check="png_chunks"]')).toHaveAttribute("data-status", "pass");
  await expect(page.getByRole("table", { name: "Redacted copies of this item" }).getByRole("row")).toHaveCount(3);
  await copy.getByRole("button", { name: "Show redacted copy" }).click();
  await expect(copy.getByTestId("redacted-content").locator("img")).toHaveAttribute("alt", "Redacted copy of image in E7");
  await shot(page, "RP10-image-passed");
  const pkg = JSON.parse(await approveAndExport(page, copy));
  const png = Buffer.from(pkg.content.png_base64, "base64");
  expect(png.includes(Buffer.from("eXIf"))).toBe(false);
  delete pkg.content.png_base64;
  expect(JSON.stringify(pkg).toLowerCase()).not.toContain(IMAGE_SECRET.toLowerCase());

  // Revoke: the copy's file is deleted; it can't be shown or exported any more.
  const id = (await copy.locator("dd").first().textContent())!.trim();
  page.once("dialog", (d) => void d.accept());
  await copy.getByRole("button", { name: "Revoke copy" }).click();
  await expect(copy.getByTestId("redaction-status")).toHaveText("Revoked", { timeout: 30_000 });
  await expect(copy.getByRole("button", { name: "Show redacted copy" })).toHaveCount(0);
  await expect(copy.getByRole("button", { name: "Export copy" })).toHaveCount(0);
  expect((await request.post(`${LIVE_API}/v1/cases/${caseId}/redactions/${id}/export`)).status()).toBe(409);
  expect((await request.post(`${LIVE_API}/v1/cases/${caseId}/redactions/${id}/image`)).status()).toBe(409);
  const listed = (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/redactions`)).json()).redactions as {
    derivative: { derivative_id: string };
    available: boolean;
  }[];
  expect(listed.find((x) => x.derivative.derivative_id === id)?.available).toBe(false);

  // The history says what happened, without what was redacted.
  const events = (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json()).events as Record<string, unknown>[];
  const red = events.filter((x) => x.derivative_kind === "redacted").map((x) => x.event);
  expect(red).toEqual(expect.arrayContaining(["derivative_added", "derivative_approved", "derivative_revoked", "case_exported", "content_viewed"]));
  expect(JSON.stringify(events).toLowerCase()).not.toContain(IMAGE_SECRET.toLowerCase());

  await page.setViewportSize({ width: 1280, height: 900 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});
