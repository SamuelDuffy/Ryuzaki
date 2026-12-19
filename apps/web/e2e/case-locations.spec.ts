// RP08: the Evidence "Map" view, against the REAL API (scripts/e2e_live_api.py). The case is
// harbour_demo E1 (messages), harbour_mixed E7 (a PNG with no GPS) and harbour_locations E11
// (a location CSV with mixed precision) and E12 (a PNG with an EXIF GPS IFD). What each point
// says comes from harbour_locations/expected.json (written by hand in its generator), never from
// the app. Every request the page makes is checked to stay on the local app and API. With
// RP_GALLERY=<dir> it also writes review screenshots.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { API_PORT, E2E_PORT, LIVE_API } from "./liveApi";
import { FIX } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 240_000 });

type Point = {
  record_index: number;
  point_id: string;
  coordinate: string;
  accuracy: string;
  accuracy_m: number | null;
  time: string;
  utc: string | null;
  datum: string | null;
  source: string | null;
  conflict?: boolean;
};
type Exhibit = { filename: string; media_type: string; reader?: string; intended_type?: string };
const LOC = join(FIX, "harbour_locations");
const DEMO = join(FIX, "harbour_demo");
const MIXED = join(FIX, "harbour_mixed");
const EXP = JSON.parse(readFileSync(join(LOC, "expected.json"), "utf8")) as {
  exhibits: { E11: Exhibit & { points: Point[] }; E12: Exhibit & { point: { accuracy_m: number; datum: string } } };
};
const DEMO_E1 = (JSON.parse(readFileSync(join(DEMO, "expected.json"), "utf8")) as { exhibits: Record<string, Exhibit> }).exhibits.E1!;
const MIXED_E7 = (JSON.parse(readFileSync(join(MIXED, "expected.json"), "utf8")) as { exhibits: Record<string, Exhibit> }).exhibits.E7!;
const POINTS = EXP.exhibits.E11.points;
const PLOTTED = POINTS.filter((p) => p.coordinate === "read");
const N_POINTS = POINTS.length + 1; // + the E12 photo
// One time rule with every view (full-site review): a zoneless time is read as UTC and assumed
// (LP-04 is written "2026-03-12 21:47:10"); absent or unreadable is undated.
const ASSUMED: Record<string, string> = { "LP-04": "2026-03-12T21:47:10" };
const placed = (p: Point) => p.utc ?? ASSUMED[p.point_id] ?? null;
const N_PLOTTED = PLOTTED.length + 1;
const GALLERY = process.env.RP_GALLERY;
const LOCAL = new Set([`127.0.0.1:${E2E_PORT}`, `127.0.0.1:${API_PORT}`]);

async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  await page.waitForTimeout(200);
  await page.screenshot({ path: join(GALLERY, `${name}.png`), fullPage: false });
}

/** Every request the page makes; any that leaves the local app and API is a failure. */
function watchNetwork(page: Page): string[] {
  const away: string[] = [];
  page.on("request", (r) => {
    const u = new URL(r.url());
    if (u.protocol === "data:" || u.protocol === "blob:") return;
    if (!LOCAL.has(u.host)) away.push(u.origin);
  });
  return away;
}

async function add(request: APIRequestContext, caseId: string, dir: string, fileId: string, ex: Exhibit, route: "files" | "exhibits") {
  const multipart: Record<string, string | { name: string; mimeType: string; buffer: Buffer }> = {
    file_id: fileId,
    file: { name: ex.filename, mimeType: ex.media_type, buffer: readFileSync(join(dir, ex.filename)) },
  };
  if (ex.reader) multipart.reader = ex.reader;
  const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/${route}`, { multipart });
  expect(r.status()).toBe(201);
}

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Harbour locations (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  await add(request, caseId, DEMO, "E1", DEMO_E1, "files");
  await add(request, caseId, MIXED, "E7", MIXED_E7, "exhibits");
  await add(request, caseId, LOC, "E11", EXP.exhibits.E11, "exhibits");
  await add(request, caseId, LOC, "E12", EXP.exhibits.E12, "exhibits");
  return caseId;
}

const views = async (request: APIRequestContext, caseId: string, kind: string) =>
  ((await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json()).events as Record<string, unknown>[]).filter(
    (x) => x.event === "content_viewed" && x.kind === kind,
  );

const ACCURACY: Record<string, string> = { unreadable: "unreadable", not_stated: "not stated" };
const accuracyText = (p: Point) => (p.accuracy === "stated" ? `± ${p.accuracy_m?.toLocaleString("en-GB")} m` : ACCURACY[p.accuracy]!);

let caseId = "";

test.beforeAll(async ({ request }) => {
  caseId = await seed(request);
});

test("every point is listed with its precision; absent precision stays visible", async ({ page, request }) => {
  const away = watchNetwork(page);
  await page.goto(`/case/${caseId}#evidence`);
  const toggle = page.getByTestId("evidence-view");
  await expect(toggle).toBeVisible({ timeout: 30_000 });
  await toggle.getByRole("button", { name: "Map" }).click();
  await expect(page).toHaveURL(/vw=map/);
  await expect(toggle.getByRole("button", { name: "Map" })).toHaveAttribute("aria-pressed", "true");

  const view = page.getByTestId("location-view");
  await expect(view.getByTestId("location-summary")).toHaveText(`${N_POINTS} points · ${N_PLOTTED} plotted · ${N_POINTS - N_PLOTTED} not plotted`, {
    timeout: 30_000,
  });
  const table = view.getByRole("table", { name: "Location points" });
  await expect(table.locator("tbody tr")).toHaveCount(N_POINTS);

  // Each CSV point: its coordinate status, its accuracy as stated (or not), its datum.
  for (const p of POINTS) {
    const row = table.locator(`tr[data-point="E11:r${p.record_index}"]`);
    await expect(row).toHaveAttribute("data-coordinate", p.coordinate);
    await expect(row.getByTestId("accuracy")).toContainText(accuracyText(p));
    await expect(row).toContainText(`datum ${p.datum ?? "not stated"}`);
    if (p.conflict) await expect(row).toContainText("same id, other coordinates");
    if (placed(p) === null) await expect(row).toContainText("no UTC time");
    else if (p.utc === null) await expect(row).toContainText("(assumed)");
  }
  const photo = table.locator('tr[data-point="E12:i"]');
  await expect(photo).toContainText("EXIF GPS");
  await expect(photo).toContainText(`datum ${EXP.exhibits.E12.point.datum}`);
  await expect(photo.getByTestId("accuracy")).toContainText(`± ${EXP.exhibits.E12.point.accuracy_m} m`);
  await expect(photo).toContainText("decimal degrees converted from degrees, minutes, seconds");

  // The plane: a mark per plotted point; a circle per stated radius; a hollow mark (no circle)
  // where no accuracy is stated; nothing for points that can't be plotted.
  const plane = view.getByTestId("location-plane");
  await expect(plane.locator("[data-point]")).toHaveCount(N_PLOTTED);
  const radii = await plane
    .locator("circle[data-radius-m]")
    .evaluateAll((els) => els.map((x) => Number(x.getAttribute("data-radius-m"))).sort((a, b) => a - b));
  const stated = [...PLOTTED.filter((p) => p.accuracy === "stated").map((p) => p.accuracy_m as number), EXP.exhibits.E12.point.accuracy_m].sort(
    (a, b) => a - b,
  );
  expect(radii).toEqual(stated);
  for (const p of PLOTTED.filter((q) => q.accuracy !== "stated")) {
    const mark = plane.locator(`[data-point="E11:r${p.record_index}"]`);
    await expect(mark).toHaveAttribute("data-accuracy", p.accuracy);
    await expect(mark.locator("rect")).toHaveCount(1);
  }
  for (const p of POINTS.filter((q) => q.coordinate !== "read")) await expect(plane.locator(`[data-point="E11:r${p.record_index}"]`)).toHaveCount(0);
  await expect(view.getByTestId("location-datums")).toContainText("not stated");
  await expect(view.getByTestId("location-scale")).toHaveText(/^\d[\d,]* m$/);
  await expect(view).toContainText("E7: image with no GPS location in its metadata.");

  // The read is recorded per exhibit (hash and count only).
  const seen = await views(request, caseId, "artifact_locations");
  expect(seen.map((x) => [x.file_id, x.n_shown]).sort()).toEqual([
    ["E11", POINTS.length],
    ["E12", 1],
  ]);

  // No sideways scroll at 1280 px.
  await page.setViewportSize({ width: 1280, height: 900 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.setViewportSize({ width: 1440, height: 900 });
  await shot(page, "RP08-01-map-precision");
  expect(away).toEqual([]);
});

test("a point opens its source record; selection syncs with the table and the detail pane", async ({ page, request }) => {
  const away = watchNetwork(page);
  await page.goto(`/case/${caseId}#evidence?vw=map`);
  const view = page.getByTestId("location-view");
  const plane = view.getByTestId("location-plane");
  const table = view.getByRole("table", { name: "Location points" });
  const detail = page.getByTestId("evidence-detail");
  const first = PLOTTED[0]!;

  // Map -> table and detail.
  // E12 lies metres from this point, so their marks overlap on screen: click the mark itself.
  await plane.locator(`[data-point="E11:r${first.record_index}"]`).dispatchEvent("click");
  await expect(page).toHaveURL(new RegExp(`x=E11\\.[0-9a-f]{32}\\.r${first.record_index}(&|$)`));
  await expect(table.locator(`tr[data-point="E11:r${first.record_index}"]`)).toHaveAttribute("aria-selected", "true");
  await expect(plane.locator(`[data-point="E11:r${first.record_index}"]`)).toHaveAttribute("aria-selected", "true");
  await expect(detail).toContainText("E11", { timeout: 30_000 });
  await detail.getByRole("button", { name: "Show record" }).click();
  const cells = detail.getByRole("table", { name: "Record cells" });
  await expect(cells).toContainText(first.point_id);
  expect((await views(request, caseId, "artifact_record")).length).toBeGreaterThan(0);
  await shot(page, "RP08-02-point-opens-record");

  // Table (keyboard) -> map and detail.
  const row = table.locator(`tr[data-point="E11:r${first.record_index}"]`);
  await row.focus();
  await page.keyboard.press("ArrowDown");
  const second = POINTS[first.record_index + 1]!;
  await expect(page).toHaveURL(new RegExp(`x=E11\\.[0-9a-f]{32}\\.r${second.record_index}(&|$)`));
  await expect(table.locator(`tr[data-point="E11:r${second.record_index}"]`)).toHaveAttribute("aria-selected", "true");
  if (second.coordinate === "read") await expect(plane.locator(`[data-point="E11:r${second.record_index}"]`)).toHaveAttribute("aria-selected", "true");

  // A point that can't be plotted is still selectable from the table and opens its record.
  const unplotted = POINTS.find((p) => p.coordinate !== "read")!;
  await table.locator(`tr[data-point="E11:r${unplotted.record_index}"]`).click();
  await expect(page.getByTestId("location-selected")).toContainText("not plotted");
  await detail.getByRole("button", { name: "Show record" }).click();
  await expect(detail.getByRole("table", { name: "Record cells" })).toContainText(unplotted.point_id);

  // The photo opens the image detail; "Show in source" narrows the scope to its exhibit and the
  // map follows; the selection is kept.
  await table.locator('tr[data-point="E12:i"]').click();
  await expect(detail.getByRole("button", { name: "Show image" })).toBeVisible({ timeout: 30_000 });
  await detail.getByRole("button", { name: "Show in source" }).click();
  await expect(page).toHaveURL(/f=E12/);
  await expect(view.getByTestId("location-summary")).toHaveText("1 point · 1 plotted · 0 not plotted", { timeout: 30_000 });
  await expect(plane.locator('[data-point="E12:i"]')).toHaveAttribute("aria-selected", "true");

  // Back to the Table view: the same selection.
  await page.getByTestId("evidence-view").getByRole("button", { name: "Table" }).click();
  await expect(page).not.toHaveURL(/vw=map/);
  await expect(page.locator('[data-artifact="E12:i"]')).toHaveAttribute("aria-selected", "true");
  expect(away).toEqual([]);
});

test("dates and the case bound the points", async ({ page, request }) => {
  const away = watchNetwork(page);
  // The evening of 2026-03-12 in New York: points with a UTC time on the next morning drop out;
  // points with no UTC time stay listed, marked as such.
  await page.goto(`/case/${caseId}#evidence?from=2026-03-12&to=2026-03-12&tz=America/New_York&vw=map`);
  const view = page.getByTestId("location-view");
  const outside = POINTS.filter((p) => {
    const t = placed(p);
    return t !== null && !(t >= "2026-03-12T04:00" && t < "2026-03-13T04:00");
  });
  expect(outside.length).toBeGreaterThan(0);
  await expect(view.getByTestId("location-summary")).toContainText(`${outside.length} outside the dates`, { timeout: 30_000 });
  const table = view.getByRole("table", { name: "Location points" });
  await expect(table.locator("tbody tr")).toHaveCount(N_POINTS - outside.length);
  for (const p of outside) await expect(table.locator(`tr[data-point="E11:r${p.record_index}"]`)).toHaveCount(0);
  for (const p of POINTS.filter((q) => placed(q) === null)) await expect(table.locator(`tr[data-point="E11:r${p.record_index}"]`)).toContainText("no UTC time");
  await shot(page, "RP08-03-dates");

  // Another case's points never appear: a case with no location exhibit offers no Map view.
  const other = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "No locations (synthetic)" } });
  const otherId: string = (await other.json()).case_id;
  await add(request, otherId, DEMO, "E1", DEMO_E1, "files");
  await page.goto(`/case/${otherId}#evidence?vw=map`);
  await expect(page.locator("[data-ref]").first()).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("evidence-view")).toHaveCount(0);
  await expect(page.getByTestId("location-view")).toHaveCount(0);
  expect(away).toEqual([]);
});
