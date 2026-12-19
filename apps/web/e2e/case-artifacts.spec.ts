// RP03: the Evidence tab as the universal artifact table, against the REAL API
// (scripts/e2e_live_api.py). The case is the synthetic Harbour Dispatch demo (harbour_demo
// E1-E6) plus harbour_mixed (E7 PNG, E8 door-controller log, E9 unsupported, E10 chat). Counts
// come from the fixtures' expected.json files, never from the app. With RP_GALLERY=<dir> it also
// writes review screenshots.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 240_000 });

type Exhibit = { filename: string; media_type: string; mapping?: Record<string, string> | null };
type MixedExhibit = Exhibit & {
  reader: string;
  intended_type: string;
  declaration?: object;
  image?: { width: number; height: number };
  n_records?: number;
  timestamps: { status: string; native_record_id?: string }[];
};
const DEMO = join(FIX, "harbour_demo");
const MIXED = join(FIX, "harbour_mixed");
const DEMO_EXP = JSON.parse(readFileSync(join(DEMO, "expected.json"), "utf8")) as { exhibits: Record<string, Exhibit> };
const MIXED_EXP = JSON.parse(readFileSync(join(MIXED, "expected.json"), "utf8")) as { exhibits: Record<string, MixedExhibit> };
const E7 = MIXED_EXP.exhibits.E7!;
const E8 = MIXED_EXP.exhibits.E8!;
const N_RECORDS = E8.n_records!;
const UNTIMED = E8.timestamps.map((t, i) => [t.status, i] as const).filter(([st]) => st === "unknown").map(([, i]) => i);
const GALLERY = process.env.RP_GALLERY;

async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  await page.waitForTimeout(200);
  await page.screenshot({ path: join(GALLERY, `${name}.png`), fullPage: false });
}

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Harbour mixed (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  for (const [fileId, ex] of Object.entries(DEMO_EXP.exhibits)) {
    const multipart: Record<string, string | { name: string; mimeType: string; buffer: Buffer }> = {
      file_id: fileId,
      file: { name: ex.filename, mimeType: ex.media_type, buffer: readFileSync(join(DEMO, ex.filename)) },
    };
    if (ex.mapping) {
      multipart.mapping = JSON.stringify(ex.mapping);
      multipart.mapping_source = "examiner";
    }
    expect((await request.post(`${LIVE_API}/v1/cases/${caseId}/files`, { multipart })).status()).toBe(201);
  }
  for (const [fileId, ex] of Object.entries(MIXED_EXP.exhibits)) {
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
  return caseId;
}

const history = async (request: APIRequestContext, caseId: string, kind: string) =>
  ((await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json()).events as Record<string, unknown>[]).filter(
    (x) => x.event === "content_viewed" && x.kind === kind,
  );

const tile = (page: Page, name: string) =>
  page.getByRole("list", { name: "Coverage of this selection" }).locator("li").filter({ has: page.getByText(name, { exact: true }) }).locator("b");

let caseId = "";

test.beforeAll(async ({ request }) => {
  caseId = await seed(request);
});

test("evidence types, paging and reload, undated group, field counts, keyboard", async ({ page, request }) => {
  await page.goto(`/case/${caseId}#evidence`);
  const side = page.getByTestId("scope-bar");
  const types = side.getByRole("group", { name: "Evidence types" });
  await expect(types).toBeVisible({ timeout: 30_000 });
  // The exhibit list shows the non-message exhibits from the manifest.
  const exhibits = side.getByRole("group", { name: "Exhibits" });
  await expect(exhibits).toContainText(`${E7.image!.width} × ${E7.image!.height} px`);
  await expect(exhibits).toContainText(`${N_RECORDS} records`);
  // Named by its file, like a message exhibit; the reader follows in the row.
  await expect(exhibits.getByRole("checkbox", { name: "E9 E9-unknown.bin", exact: true })).toBeVisible();
  await expect(exhibits).toContainText("Unsupported file · not read");

  // 7. Message rows are the events route's, in order.
  await expect(page.locator("[data-ref]").first()).toBeVisible({ timeout: 30_000 });
  const events = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/evidence/events?undated=exclude&limit=50`)).json();
  const want = (events.events as { ref: { file_id: string; row_index: number } }[]).map((x) => `${x.ref.file_id}:${x.ref.row_index}`);
  const dated = page.getByRole("table", { name: "Evidence in time order" });
  expect(await dated.locator("[data-ref]").evaluateAll((els) => els.map((x) => x.getAttribute("data-ref")))).toEqual(want);
  await shot(page, "01-table-mixed-kinds");

  // 1. Tick Images and Records: counts from expected.json.
  await types.getByRole("checkbox", { name: "All evidence types" }).uncheck();
  await types.getByRole("checkbox", { name: "Images" }).check();
  await types.getByRole("checkbox", { name: "Records" }).check();
  await expect(page).toHaveURL(/k=image,record/);
  await expect(types.locator('[data-kind-count="image"]')).toHaveText("1");
  await expect(types.locator('[data-kind-count="record"]')).toHaveText(String(N_RECORDS));
  await expect(page.locator("[data-artifact]")).toHaveCount(1 + N_RECORDS, { timeout: 30_000 });
  await expect(page.locator("[data-ref]")).toHaveCount(0);
  await expect(tile(page, "Items")).toHaveText(String(1 + N_RECORDS));
  await expect(tile(page, "Exhibits")).toHaveText("2");

  // 3. The undated group holds the E8 rows with no usable time. E7's EXIF time has its offset,
  // so it is dated (RP11), and so are E8's device-local times (assumed, read as UTC).
  const undated = page.getByRole("table", { name: "Undated evidence" });
  await expect(undated.locator('[data-artifact="E7:i"]')).toHaveCount(0);
  await expect(dated.locator('[data-artifact="E7:i"]')).toHaveCount(1);
  for (const i of UNTIMED) await expect(undated.locator(`[data-artifact="E8:r${i}"]`)).toHaveCount(1);
  await expect(undated.locator("[data-artifact]")).toHaveCount(UNTIMED.length);

  // 4. Field counts: has + missing + not read = items, for every field.
  await page.getByText("Fields in this selection").click();
  const fields = page.getByRole("table", { name: "Fields in this selection" });
  const n = Number(await tile(page, "Items").textContent());
  for (const row of await fields.locator("tbody tr").all()) {
    const cells = (await row.locator("td").allTextContents()).slice(1).map(Number);
    expect(cells.reduce((x, y) => x + y, 0)).toBe(n);
  }
  await expect(fields.locator('[data-field="time"] td').nth(2)).toHaveText(String(UNTIMED.length));
  await types.evaluate((x) => x.scrollIntoView({ block: "center" }));
  await shot(page, "04-type-facets");

  // Message-only modules say why they show nothing; the Timeline places every type (RP11).
  await tab(page, "Communications").click();
  await expect(page.getByText("This view reads messages; the type filter excludes them")).toBeVisible();
  await tab(page, "Timeline").click();
  await expect(page.getByTestId("messages-only-note")).toBeVisible({ timeout: 30_000 });
  await tab(page, "Evidence").click();

  // 8. Keyboard: arrows move, Enter opens the record (audited).
  const r = UNTIMED[0]!;
  await page.locator(`[data-artifact="E8:r${r}"]`).click();
  await page.locator(`[data-artifact="E8:r${r}"]`).focus();
  await page.keyboard.press("ArrowDown");
  const next = page.locator(`[data-artifact="E8:r${r + 1}"]`);
  await expect(next).toBeFocused();
  await expect(next).toHaveAttribute("aria-selected", "true");
  expect(await history(request, caseId, "artifact_record")).toHaveLength(0);
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("artifact-record")).toBeVisible();
  await expect(page.getByTestId("evidence-detail")).toContainText(E8.timestamps[r + 1]!.native_record_id!);
  expect(await history(request, caseId, "artifact_record")).toHaveLength(1);
  await shot(page, "03-record-detail");

  // 2. All types again; "Show more", then reload: same rows, same totals, the x= selection back
  // without a content fetch.
  await types.getByRole("checkbox", { name: "All evidence types" }).check();
  await expect(page.locator("[data-ref]").first()).toBeVisible({ timeout: 30_000 });
  const totals = [await tile(page, "Items").textContent(), await tile(page, "Dated").textContent(), await tile(page, "Undated").textContent()];
  await page.getByRole("button", { name: /^Show more \(/ }).click();
  await expect(dated.locator("[data-ref]")).toHaveCount(100);
  const before = await dated.locator("[data-ref]").evaluateAll((els) => els.slice(0, 50).map((x) => x.getAttribute("data-ref")));
  await page.locator(`[data-artifact="E8:r${r}"]`).click();
  await expect(page).toHaveURL(/x=E8\.[0-9a-f]{32}\.r\d+/);
  await page.reload();
  await expect(page.locator(`[data-artifact="E8:r${r}"]`)).toHaveAttribute("aria-selected", "true", { timeout: 30_000 });
  expect(await dated.locator("[data-ref]").evaluateAll((els) => els.map((x) => x.getAttribute("data-ref")))).toEqual(before);
  expect([await tile(page, "Items").textContent(), await tile(page, "Dated").textContent(), await tile(page, "Undated").textContent()]).toEqual(totals);
  await expect(page.getByTestId("artifact-record")).toHaveCount(0);
  expect(await history(request, caseId, "artifact_record")).toHaveLength(1);

  // No record value or filename in the URL; no sideways scroll at 1280 px.
  expect(decodeURIComponent(page.url())).not.toMatch(/door-controller|gate-camera|DC-00/);
  await page.setViewportSize({ width: 1280, height: 900 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("image detail: audited bytes and the region overlay in original pixels", async ({ page, request }) => {
  const W = E7.image!.width;
  const H = E7.image!.height;
  const region = [
    { x: 20, y: 20 },
    { x: 110, y: 20 },
    { x: 110, y: 44 },
    { x: 20, y: 44 },
  ];
  // A ref with a region, as RP04 hits and RP05 notes hand it over: injected into the E7 row.
  await page.route(/\/artifacts\?/, async (route) => {
    const res = await route.fetch();
    const body = await res.json();
    for (const row of body.rows) if (row.ref.file_id === "E7") row.ref.locator = { kind: "image", region: { points: region } };
    await route.fulfill({ response: res, json: body });
  });
  await page.goto(`/case/${caseId}#evidence?f=E7`);
  const row = page.locator('[data-artifact="E7:i"]');
  await row.click({ timeout: 30_000 });
  const detail = page.getByTestId("evidence-detail");
  await expect(detail).toContainText(`${W} × ${H} px`);
  expect(await history(request, caseId, "artifact_image")).toHaveLength(0);
  await detail.getByRole("button", { name: "Show image" }).click();
  const img = page.getByTestId("artifact-image").locator("img");
  await expect(img).toBeVisible();
  expect(await img.evaluate((x: HTMLImageElement) => [x.naturalWidth, x.naturalHeight])).toEqual([W, H]);
  const views = await history(request, caseId, "artifact_image");
  expect(views).toHaveLength(1);
  expect(views[0]).toMatchObject({ file_id: "E7", n_shown: 1 });

  const svg = page.getByTestId("region-overlay");
  await expect(svg).toHaveAttribute("viewBox", `0 0 ${W} ${H}`);
  // The overlay covers the image exactly, and its user units are the original pixels: the
  // polygon's box in those units is the region's.
  const ib = (await img.boundingBox())!;
  const sb = (await svg.boundingBox())!;
  for (const k of ["x", "y", "width", "height"] as const) expect(Math.abs(sb[k] - ib[k])).toBeLessThan(1);
  const box = await svg.locator("polygon").evaluate((p: SVGPolygonElement) => {
    const b = p.getBBox();
    return [b.x, b.y, b.width, b.height];
  });
  expect(box).toEqual([20, 20, 90, 24]);
  await img.evaluate((x) => x.scrollIntoView({ block: "center" }));
  await shot(page, "02-image-detail-region");

  // Reselecting drops the shown bytes.
  await page.unroute(/\/artifacts\?/);
  await page.goto(`/case/${caseId}#evidence?f=E8`);
  await expect(page.getByTestId("artifact-image")).toHaveCount(0);
});

test("source pivot keeps the scope; a ref outside the filters says so", async ({ page, request }) => {
  const manifest = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/manifest`)).json();
  const e8 = manifest.exhibits.find((x: { source: { file_id: string } }) => x.source.file_id === "E8");
  const rev: string = e8.source.parse_revision;
  const events = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/evidence/events?file_id=E10&limit=1`)).json();
  const ev = events.events[0] as { ref: { file_id: string; row_index: number; parse_revision: string }; account: { account_ref: string }; timestamp: { utc: string } };
  const day = ev.timestamp.utc.slice(0, 10);

  // 6. A message with dates and an account set: "Show in source" narrows to its exhibit and keeps them.
  await page.goto(`/case/${caseId}#evidence?from=${day}&to=${day}&a=${ev.account.account_ref}&m=E10.${ev.ref.parse_revision}.${ev.ref.row_index}`);
  const picked = page.locator(`[data-ref="E10:${ev.ref.row_index}"]`);
  await expect(picked).toHaveAttribute("aria-selected", "true", { timeout: 30_000 });
  await page.getByTestId("evidence-detail").getByRole("button", { name: "Show in source" }).click();
  await expect(page).toHaveURL(new RegExp(`f=E10&a=${ev.account.account_ref}&from=${day}&to=${day}`));
  await expect(picked).toHaveAttribute("aria-selected", "true");
  await expect(page.locator("[data-ref]:not([data-ref^='E10:'])")).toHaveCount(0);

  // A record selected while the type filter leaves records out: outside the filters, then clear.
  await page.goto(`/case/${caseId}#evidence?k=message&x=E8.${rev}.r2`);
  await expect(page.locator('[data-state="outside"]')).toContainText("Outside the current filters", { timeout: 30_000 });
  await page.getByRole("button", { name: "Clear filters" }).click();
  await expect(page.locator('[data-artifact="E8:r2"]')).toHaveAttribute("aria-selected", "true", { timeout: 30_000 });
  await expect(page).not.toHaveURL(/k=/);
  // A record's "Show in source" keeps the type filter and narrows to E8.
  await page.getByTestId("evidence-detail").getByRole("button", { name: "Show in source" }).click();
  await expect(page).toHaveURL(/f=E8/);
  await expect(page.locator("[data-artifact]")).toHaveCount(N_RECORDS);
});
