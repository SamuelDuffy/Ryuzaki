// RP07: the Evidence table's Gallery view, against the REAL API (scripts/e2e_live_api.py). The
// case is the synthetic harbour_mixed fixture (E7 PNG with an EXIF time, E8 device log, E9
// unsupported, E10 chat) plus E11, a PNG whose header is too large to decode safely, built here.
// Sizes and times come from expected.json, never from the app. With RP_GALLERY=<dir> it also
// writes review screenshots.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { crc32, deflateSync } from "node:zlib";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 240_000 });

type MixedExhibit = {
  filename: string;
  media_type: string;
  reader: string;
  intended_type: string;
  declaration?: object;
  image?: { width: number; height: number };
  timestamps: { raw: string; utc: string | null }[];
};
const MIXED = join(FIX, "harbour_mixed");
const EXP = JSON.parse(readFileSync(join(MIXED, "expected.json"), "utf8")) as { exhibits: Record<string, MixedExhibit> };
const E7 = EXP.exhibits.E7!;
const GALLERY = process.env.RP_GALLERY;
/** The EXIF time as written ("2026:03:12 21:40:12 -04:00"), shown as wall time with its offset. */
const [EXIF_DAY = "", EXIF_TIME = "", EXIF_OFFSET = ""] = E7.timestamps[0]!.raw.split(" ");
const CAPTURE = `${EXIF_DAY.replace(/:/g, "-")} ${EXIF_TIME} (UTC${EXIF_OFFSET})`;

async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  await page.waitForTimeout(200);
  await page.screenshot({ path: join(GALLERY, `${name}.png`), fullPage: false });
}

/** A valid PNG whose header claims 9000 x 1 pixels: past the decoder's side bound. */
function oversizedPng(): Buffer {
  const chunk = (kind: string, body: Buffer) => {
    const head = Buffer.alloc(4);
    head.writeUInt32BE(body.length);
    const tail = Buffer.alloc(4);
    tail.writeUInt32BE(crc32(Buffer.concat([Buffer.from(kind, "latin1"), body])));
    return Buffer.concat([head, Buffer.from(kind, "latin1"), body, tail]);
  };
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(9000, 0);
  ihdr.writeUInt32BE(1, 4);
  ihdr[8] = 8;
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk("IHDR", ihdr),
    chunk("IDAT", deflateSync(Buffer.alloc(9001))),
    chunk("IEND", Buffer.alloc(0)),
  ]);
}

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Harbour gallery (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  for (const [fileId, ex] of Object.entries(EXP.exhibits)) {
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
  const big = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, {
    multipart: { file_id: "E11", file: { name: "E11-oversized.png", mimeType: "image/png", buffer: oversizedPng() } },
  });
  expect(big.status()).toBe(201);
  return caseId;
}

const events = async (request: APIRequestContext, caseId: string) =>
  (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json()).events as Record<string, unknown>[];
const previewViews = async (request: APIRequestContext, caseId: string) =>
  (await events(request, caseId)).filter((x) => x.event === "content_viewed" && x.kind === "artifact_image" && x.derivative_kind === "preview");
const originalViews = async (request: APIRequestContext, caseId: string) =>
  (await events(request, caseId)).filter((x) => x.event === "content_viewed" && x.kind === "artifact_image" && !x.derivative_kind);

let caseId = "";

test.beforeAll(async ({ request }) => {
  caseId = await seed(request);
});

test("gallery: thumbnails, the unavailable reason, the audit and the EXIF time", async ({ page, request }) => {
  await page.goto(`/case/${caseId}#evidence`);
  await expect(page.locator("[data-artifact]").first()).toBeVisible({ timeout: 30_000 });
  expect(await previewViews(request, caseId)).toHaveLength(0);

  // The toggle is in the table's header and goes into the URL; no new tab.
  const view = page.getByRole("group", { name: "Evidence view" });
  await expect(view.getByRole("button", { name: "Table" })).toHaveAttribute("aria-pressed", "true");
  await view.getByRole("button", { name: "Gallery" }).click();
  await expect(page).toHaveURL(/vw=gallery/);
  // The gallery is the Evidence > Media view of the same scoped evidence.
  await expect(tab(page, "Media")).toHaveAttribute("aria-current", "page");

  const gallery = page.getByRole("listbox", { name: "Images in this selection" });
  await expect(gallery.getByRole("option")).toHaveCount(2, { timeout: 30_000 });
  const e7 = gallery.locator('[data-artifact="E7:i"]');
  const e11 = gallery.locator('[data-artifact="E11:i"]');

  // E7: a bounded preview of the original grid, fetched through the audited route.
  const thumb = e7.locator("img");
  await expect(thumb).toBeVisible({ timeout: 30_000 });
  const W = E7.image!.width;
  const H = E7.image!.height;
  const natural = await thumb.evaluate((x: HTMLImageElement) => [x.naturalWidth, x.naturalHeight]);
  expect(Math.max(...natural)).toBe(256);
  expect(natural[0]! / natural[1]!).toBeCloseTo(W / H, 2);
  await expect(e7).toContainText(`${W} × ${H} px`);
  await expect(e7.getByTestId("tile-capture-time")).toHaveText(CAPTURE);

  // E11: refused before decoding, with its reason; E7 is unaffected.
  await expect(e11).toHaveAttribute("data-preview", "unavailable");
  await expect(e11.getByTestId("preview-unavailable")).toContainText("Preview unavailable");
  await expect(e11.getByTestId("preview-unavailable")).toContainText("too large to preview safely");
  await expect(e11.locator("img")).toHaveCount(0);

  // The preview was made once (derivative_added) and each shown preview was recorded.
  const added = (await events(request, caseId)).filter((x) => x.event === "derivative_added");
  expect(added).toHaveLength(1);
  expect(added[0]).toMatchObject({ file_id: "E7", derivative_kind: "preview" });
  const views = await previewViews(request, caseId);
  expect(views.length).toBeGreaterThanOrEqual(1);
  expect(views[0]).toMatchObject({ file_id: "E7", derivative_id: added[0]!.derivative_id });
  expect(await originalViews(request, caseId)).toHaveLength(0);
  await shot(page, "RP07-gallery");

  // Only exhibit ids, refs and the view mode go into the URL.
  expect(decodeURIComponent(page.url())).not.toMatch(/gate-camera|oversized|21:40/);
  await page.setViewportSize({ width: 1280, height: 900 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("gallery selection is the shared selection: detail pane, table, reload and keyboard", async ({ page, request }) => {
  await page.goto(`/case/${caseId}#evidence?vw=gallery`);
  const gallery = page.getByRole("listbox", { name: "Images in this selection" });
  const e7 = gallery.locator('[data-artifact="E7:i"]');
  const e11 = gallery.locator('[data-artifact="E11:i"]');
  await e7.click({ timeout: 30_000 });
  await expect(e7).toHaveAttribute("aria-selected", "true");
  await expect(page).toHaveURL(/x=E7\.[0-9a-f]{32}\.i/);

  // The detail pane follows: the image, its EXIF time as metadata, the linked preview.
  const detail = page.getByTestId("evidence-detail");
  await expect(detail).toContainText("E7");
  await expect(detail.getByTestId("capture-time")).toContainText(CAPTURE);
  await expect(detail.getByTestId("capture-time")).toContainText("offset recorded in the file");
  await expect(detail.getByTestId("preview-facts")).toContainText("made from this original");
  await shot(page, "RP07-gallery-selected");

  // The table shows the same selection, and back.
  const view = page.getByRole("group", { name: "Evidence view" });
  await view.getByRole("button", { name: "Table" }).click();
  await expect(page).not.toHaveURL(/vw=gallery/);
  await expect(page.locator('[data-artifact="E7:i"]')).toHaveAttribute("aria-selected", "true", { timeout: 30_000 });
  await page.locator('[data-artifact="E11:i"]').click();
  await view.getByRole("button", { name: "Gallery" }).click();
  await expect(e11).toHaveAttribute("aria-selected", "true", { timeout: 30_000 });
  await expect(e7).toHaveAttribute("aria-selected", "false");
  await expect(detail.getByTestId("preview-unavailable")).toContainText("too large to preview safely");

  // A reload keeps the view and the selection, and opens no original.
  await page.reload();
  await expect(e11).toHaveAttribute("aria-selected", "true", { timeout: 30_000 });
  expect(await originalViews(request, caseId)).toHaveLength(0);

  // Keyboard: arrows move the selection, Enter opens the original in the detail pane (audited).
  await e11.focus();
  await page.keyboard.press("ArrowLeft");
  await expect(e7).toBeFocused();
  await expect(e7).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("artifact-image").locator("img")).toBeVisible({ timeout: 30_000 });
  const opened = await originalViews(request, caseId);
  expect(opened).toHaveLength(1);
  expect(opened[0]).toMatchObject({ file_id: "E7" });

  // A type filter without images says so, in the same place.
  await page.goto(`/case/${caseId}#evidence?k=record&vw=gallery`);
  await expect(page.getByText("The evidence types filter leaves out images.")).toBeVisible({ timeout: 30_000 });
});
