// FF02: JPEG, WebP, TIFF and HEIC images end to end against the REAL API (scripts/e2e_live_api.py).
// 1. The synthetic matrix (tests/fixtures/synthetic_only/ff02_images, ledger.json): thumbnails
//    turned upright by the declared orientation, the per-image unavailable reasons (HEIC on this
//    host, animated WebP, float TIFF, truncated JPEG), the host coverage table, the TIFF page
//    view and the original JPEG shown byte-identical on its stored grid, each viewing audited.
// 2. A 2,000-photo batch (scripts/ff02_image_fixtures.py --batch) on an API of this spec's own
//    with the case-file cap raised: the gallery pages through it 60 tiles at a time.
// Every expected size, orientation and reason comes from the ledger, never from the app. With
// FF02_SHOTS=<dir> it also writes screenshots at 1440 and 1920.
import { execFileSync } from "node:child_process";
import { mkdtempSync, readdirSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { API_PORT, LIVE_API, startOwnApi } from "./liveApi";
import { FIX, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 600_000 });

type Entry = {
  file: string;
  reader: string;
  sha256: string;
  width?: number;
  height?: number;
  preview?: "ready" | "unavailable";
  reason?: string;
  orientation?: number;
  pages?: number;
  page_sizes?: [number, number][];
  intake?: "failed";
};
const MATRIX = join(FIX, "ff02_images");
const LEDGER = (JSON.parse(readFileSync(join(MATRIX, "ledger.json"), "utf8")) as { files: Entry[] }).files;
const KEPT = LEDGER.filter((e) => e.intake !== "failed");
const SHOTS = process.env.FF02_SHOTS;
const entry = (name: string) => LEDGER.find((e) => e.file === name)!;

async function shot(page: Page, name: string) {
  if (!SHOTS) return;
  for (const width of [1440, 1920]) {
    await page.setViewportSize({ width, height: width === 1920 ? 1080 : 900 });
    await page.waitForTimeout(300);
    await page.screenshot({ path: join(SHOTS, `FF02-${name}-${width}.png`) });
  }
  await page.setViewportSize({ width: 1440, height: 900 });
}

async function newCase(request: APIRequestContext, api: string, name: string): Promise<string> {
  const made = await request.post(`${api}/v1/cases`, { data: { name } });
  expect(made.status()).toBe(201);
  return (await made.json()).case_id as string;
}

async function add(request: APIRequestContext, api: string, caseId: string, name: string, buffer: Buffer): Promise<string> {
  const r = await request.post(`${api}/v1/cases/${caseId}/exhibits`, {
    multipart: { file: { name, mimeType: "application/octet-stream", buffer } },
  });
  expect(r.status(), name).toBe(201);
  return (await r.json()).source.file_id as string;
}

const events = async (request: APIRequestContext, caseId: string) =>
  (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json()).events as Record<string, unknown>[];

let caseId = "";
const ids = new Map<string, string>();

test.beforeAll(async ({ request }) => {
  caseId = await newCase(request, LIVE_API, "FF02 image matrix (synthetic)");
  for (const e of LEDGER) {
    const buffer = readFileSync(join(MATRIX, e.file));
    if (e.intake === "failed") {
      const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, { multipart: { file: { name: e.file, mimeType: "application/octet-stream", buffer } } });
      expect(r.status(), e.file).toBe(422);
      continue;
    }
    ids.set(e.file, await add(request, LIVE_API, caseId, e.file, buffer));
  }
});

const tile = (page: Page, file: string) => page.getByRole("listbox", { name: "Images in this selection" }).locator(`[data-artifact="${ids.get(file)}:i"]`);

test("matrix: upright thumbnails, reasons, coverage table, TIFF pages and the stored-grid original", async ({ page, request }) => {
  await page.goto(`/case/${caseId}#evidence?vw=gallery`);
  await expect(tab(page, "Media")).toHaveAttribute("aria-current", "page", { timeout: 30_000 });
  const images = KEPT.filter((e) => e.reader !== "unsupported");
  await expect(page.getByRole("listbox", { name: "Images in this selection" }).getByRole("option")).toHaveCount(images.length, { timeout: 60_000 });

  // Thumbnails turned upright by the declared orientation (5-8 swap the sides); the tile says so.
  for (const o of [1, 6, 8, 3]) {
    const e = entry(`jpeg-orientation-${o}.jpg`);
    const t = tile(page, e.file);
    const img = t.locator("img");
    await expect(img).toBeVisible({ timeout: 60_000 });
    const natural = await img.evaluate((x: HTMLImageElement) => [x.naturalWidth, x.naturalHeight]);
    expect(natural).toEqual(o >= 5 ? [e.height, e.width] : [e.width, e.height]);
    await expect(t).toContainText(`${e.width} × ${e.height} px`);
    await expect(t.getByTestId("tile-format")).toContainText(o === 1 ? "JPEG · baseline dct" : "shown upright");
  }
  await expect(tile(page, "tiff-three-pages.tif").getByTestId("tile-format")).toContainText("TIFF · none · 3 pages");

  // Every unavailable image says why, and nothing else on the page is hidden by it.
  for (const e of images.filter((x) => x.preview === "unavailable")) {
    const t = tile(page, e.file);
    await expect(t).toHaveAttribute("data-preview", "unavailable", { timeout: 30_000 });
    await expect(t.getByTestId("preview-unavailable")).toContainText("Preview unavailable");
  }
  await expect(tile(page, "heic-rotated.heic").getByTestId("preview-unavailable")).toContainText("no decoder for this format on this computer");
  await expect(tile(page, "webp-animated.webp").getByTestId("preview-unavailable")).toContainText("animated image");
  await expect(tile(page, "tiff-float.tif").getByTestId("preview-unavailable")).toContainText("sample format");
  await expect(tile(page, "jpeg-truncated.jpg").getByTestId("preview-unavailable")).toContainText("damaged or incomplete");

  // The host coverage table: every profile, its pinned decoder or why there is none.
  const support = page.getByTestId("image-support");
  await support.locator("summary").click();
  await expect(support.locator('tr[data-format="heic"]')).toContainText("no decoder for this format on this computer");
  for (const f of ["jpeg", "webp", "tiff"]) await expect(support.locator(`tr[data-format="${f}"]`)).toContainText("pillow 13.0.0");
  await expect(support.locator('tr[data-format="png"]')).toContainText("stdlib");
  await shot(page, "gallery");
  await page.setViewportSize({ width: 1280, height: 900 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.setViewportSize({ width: 1440, height: 900 });

  // Orientation in the detail pane: declared, applied to the preview, not to the original grid.
  await tile(page, "jpeg-orientation-6.jpg").click();
  const detail = page.getByTestId("evidence-detail");
  await expect(detail.getByTestId("image-orientation")).toContainText("turned 90° clockwise (EXIF 6)", { timeout: 30_000 });
  await expect(detail.getByTestId("image-orientation")).toContainText("keep the stored grid");
  await expect(detail.getByTestId("image-format")).toContainText("JPEG");
  const before = (await events(request, caseId)).filter((x) => x.event === "content_viewed" && x.kind === "artifact_image" && !x.derivative_kind).length;
  await detail.getByRole("button", { name: "Show image" }).click();
  const original = page.getByTestId("artifact-image").locator("img");
  await expect(original).toBeVisible({ timeout: 30_000 });
  // The original bytes, unturned: the stored grid as the browser decodes it with orientation off.
  expect(await original.evaluate((x: HTMLImageElement) => getComputedStyle(x).imageOrientation)).toBe("none");
  const e6 = entry("jpeg-orientation-6.jpg");
  // Drawn on the stored grid: the box has the stored aspect and the red marker quadrant is
  // top-left, where it is stored (EXIF 6 would put it top-right). Pixels read from a screenshot.
  const box = await original.boundingBox();
  expect(box!.width / box!.height).toBeCloseTo(e6.width! / e6.height!, 1);
  const png = (await original.screenshot()).toString("base64");
  const red = await page.evaluate(async (b64) => {
    const im = new Image();
    im.src = `data:image/png;base64,${b64}`;
    await im.decode();
    const c = document.createElement("canvas");
    c.width = im.width;
    c.height = im.height;
    const ctx = c.getContext("2d")!;
    ctx.drawImage(im, 0, 0);
    const at = (fx: number, fy: number) => {
      const d = ctx.getImageData(Math.floor(im.width * fx), Math.floor(im.height * fy), 1, 1).data;
      return d[0]! > 150 && d[2]! < 120;
    };
    return [at(0.25, 0.25), at(0.75, 0.25), at(0.25, 0.75), at(0.75, 0.75)];
  }, png);
  expect(red).toEqual([true, false, false, false]);
  const blobSha = await original.evaluate(async (x: HTMLImageElement) => {
    const buf = await (await fetch(x.src)).arrayBuffer();
    const d = await crypto.subtle.digest("SHA-256", buf);
    return Array.from(new Uint8Array(d), (b) => b.toString(16).padStart(2, "0")).join("");
  });
  expect(blobSha).toBe(e6.sha256);
  await expect(page.getByTestId("artifact-image")).toContainText("orientation tag not applied");
  const after = (await events(request, caseId)).filter((x) => x.event === "content_viewed" && x.kind === "artifact_image" && !x.derivative_kind);
  expect(after).toHaveLength(before + 1);
  await shot(page, "orientation-detail");

  // A multi-page TIFF: page previews from the page itself, stepped through by page refs.
  const tif = entry("tiff-three-pages.tif");
  await tile(page, tif.file).click();
  await expect(detail.getByTestId("image-format")).toContainText("3 pages", { timeout: 30_000 });
  await detail.getByRole("button", { name: "Show preview" }).click();
  const view = page.getByTestId("artifact-preview-view");
  await expect(view.getByTestId("page-position")).toHaveText("Page 1 of 3", { timeout: 30_000 });
  const pageImg = view.locator("img");
  for (const [i, [w, h]] of tif.page_sizes!.entries()) {
    if (i > 0) await view.getByRole("button", { name: "Next page" }).click();
    await expect(view.getByTestId("page-position")).toHaveText(`Page ${i + 1} of 3`);
    await expect.poll(() => pageImg.evaluate((x: HTMLImageElement) => [x.naturalWidth, x.naturalHeight]), { timeout: 30_000 }).toEqual([w, h]);
    await expect(view).toContainText(`from ${w} × ${h} px`);
  }
  await shot(page, "tiff-pages");

  // A HEIC: metadata read, the view says why no picture.
  await tile(page, "heic-rotated.heic").click();
  await expect(detail.getByTestId("image-orientation")).toContainText("HEIF transform 6", { timeout: 30_000 });
  await detail.getByRole("button", { name: "Show preview" }).click();
  await expect(page.getByTestId("view-unavailable")).toContainText("no decoder for this format on this computer");

  // Every preview shown was recorded with its derivative; no raw name or time went into the URL.
  const previews = (await events(request, caseId)).filter((x) => x.event === "content_viewed" && x.derivative_kind === "preview");
  expect(previews.length).toBeGreaterThanOrEqual(4);
  expect(decodeURIComponent(page.url())).not.toMatch(/orientation|heic|tiff/i);
});

test("2,000-photo batch: metadata pages and thumbnails one page at a time", async ({ page, request }) => {
  const N = 2000;
  const api = await startOwnApi(API_PORT + 30, ["--max-case-files", String(N + 10)]);
  const dir = mkdtempSync(join(tmpdir(), "ff02-batch-"));
  try {
    execFileSync("uv", ["run", "--frozen", "--offline", "python", "../../scripts/ff02_image_fixtures.py", "--batch", String(N), "--out", dir]);
    const names = readdirSync(dir).sort();
    expect(names).toHaveLength(N);
    const big = await newCase(request, api.url, "FF02 2,000 photos (synthetic)");
    for (let i = 0; i < names.length; i += 8) {
      await Promise.all(names.slice(i, i + 8).map((n) => add(request, api.url, big, n, readFileSync(join(dir, n)))));
    }
    await api.forward(page);
    const t0 = Date.now();
    await page.goto(`/case/${big}#evidence?vw=gallery`);
    await expect(page.getByTestId("gallery-range").first()).toHaveText("1–60 of 2,000", { timeout: 120_000 });
    const firstPageMs = Date.now() - t0;
    const listbox = page.getByRole("listbox", { name: "Images in this selection" });
    await expect(listbox.getByRole("option")).toHaveCount(60);
    await expect(listbox.locator("img")).toHaveCount(60, { timeout: 120_000 });
    await shot(page, "batch-page-1");

    const pager = page.getByRole("group", { name: "Gallery pages" }).first();
    await pager.getByRole("button", { name: "Next" }).click();
    await expect(page.getByTestId("gallery-range").first()).toHaveText("61–120 of 2,000", { timeout: 60_000 });
    await expect(listbox.getByRole("option")).toHaveCount(60);
    await pager.getByRole("button", { name: "Next" }).click();
    await expect(page.getByTestId("gallery-range").first()).toHaveText("121–180 of 2,000", { timeout: 60_000 });
    await pager.getByRole("button", { name: "Previous" }).click();
    await expect(page.getByTestId("gallery-range").first()).toHaveText("61–120 of 2,000", { timeout: 60_000 });
    await expect(listbox.locator("img")).toHaveCount(60, { timeout: 120_000 });
    // Only previews of pages shown were made: never the whole batch.
    const hist = (await (await request.get(`${api.url}/v1/cases/${big}/history`)).json()).events as Record<string, unknown>[];
    const made = hist.filter((x) => x.event === "derivative_added").length;
    expect(made).toBeGreaterThanOrEqual(120);
    expect(made).toBeLessThanOrEqual(180);
    test.info().annotations.push({ type: "first gallery page (ms, this machine)", description: String(firstPageMs) });
  } finally {
    rmSync(dir, { recursive: true, force: true });
    api.kill();
  }
});
