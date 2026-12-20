// RP11: the combined Timeline against the REAL API on harbour_demo E1-E6 plus harbour_mixed (E7 PNG
// with an explicit EXIF time, E8 door-controller log with device-local times, E9 unsupported, E10
// chat), and the experimental lane of BT01-reconciled intervals on the clocks fixture. Expected
// kinds and statuses come from the fixtures' expected.json / declarations.json, never from the app.
// With RP_GALLERY=<dir> it writes review screenshots.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, makeCase, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 240_000 });

type Exhibit = { filename: string; media_type: string; mapping?: Record<string, string> | null; intended_type?: string; reader?: string; declaration?: object };
const DEMO = join(FIX, "harbour_demo");
const MIXED = join(FIX, "harbour_mixed");
const DEMO_EXP = JSON.parse(readFileSync(join(DEMO, "expected.json"), "utf8")) as { exhibits: Record<string, Exhibit> };
const MIXED_EXP = JSON.parse(readFileSync(join(MIXED, "expected.json"), "utf8")) as {
  exhibits: Record<string, Exhibit & { timestamps: { status: string; raw: string }[] }>;
};
const E7 = MIXED_EXP.exhibits.E7!;
const E8 = MIXED_EXP.exhibits.E8!;
const ASSUMED = E8.timestamps.map((x, i) => [x.status, i] as const).filter(([s]) => s === "assumed").map(([, i]) => i);
const UNTIMED = E8.timestamps.map((x, i) => [x.status, i] as const).filter(([s]) => s === "unknown").map(([, i]) => i);
const GALLERY = process.env.RP_GALLERY;

async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  await page.waitForTimeout(250);
  await page.screenshot({ path: join(GALLERY, `RP11-${name}.png`), fullPage: false });
}

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Harbour mixed timeline (synthetic)" } });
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
    if (!message) multipart.reader = ex.reader!;
    if (ex.declaration) multipart.declaration = JSON.stringify(ex.declaration);
    expect((await request.post(`${LIVE_API}/v1/cases/${caseId}/${message ? "files" : "exhibits"}`, { multipart })).status()).toBe(201);
  }
  return caseId;
}

const bars = (page: Page) => page.locator("[data-bucket]");
const marked = (page: Page) => page.locator("[data-bucket][data-marked]");
const recordsCount = (page: Page) => page.getByTestId("records-count");
const plural = (n: number) => `${n} record${n === 1 ? "" : "s"}`;
const selected = (page: Page) => page.getByTestId("timeline-selected");

test("combined timeline: kinds placed by evidence, lanes, drilldowns, shared selection with Evidence", async ({ page, request }) => {
  const caseId = await seed(request);
  await page.goto(`/case/${caseId}#timeline?tz=America/New_York`);
  await expect(bars(page).first()).toBeVisible({ timeout: 30_000 });
  const lanes = page.getByTestId("type-lanes");
  for (const k of ["message", "record", "image", "unsupported"]) await expect(lanes.locator(`[data-lane="${k}"]`)).toHaveCount(1);
  // Device-local times are assumed: reported, not counted under "Explicit times only".
  await expect(lanes.locator('[data-lane="record"]')).toContainText(`0 counted · ${ASSUMED.length} assumed, not counted`);
  await expect(lanes.locator('[data-lane="image"]')).toContainText("1 counted");
  await page.getByTestId("timeline").locator("summary", { hasText: "Counts by evidence type" }).click();
  const byKind = page.getByRole("table", { name: "Counts by evidence type" });
  await expect(byKind.locator("tr", { hasText: "Unsupported files" })).toBeVisible();
  await shot(page, "timeline-mixed");

  // Every bar's records equal its count.
  const counts = (await bars(page).evaluateAll((els) => els.map((x) => Number(x.getAttribute("data-count"))))) as number[];
  for (const i of [0, counts.length - 1]) {
    await bars(page).nth(i).click();
    await expect(recordsCount(page)).toHaveText(plural(counts[i]!));
  }
  await page.keyboard.press("Escape");

  // The undated list: the E8 rows with no usable time, E9 (no time read) and the undated messages.
  // It is its own table below the dated list; the status line jumps to it.
  await page.getByRole("button", { name: /undated records: list them/ }).click();
  const undated = page.getByTestId("undated-records");
  await expect(undated.getByTestId("undated-split")).toContainText(`${UNTIMED.length} device records`);
  await expect(undated.getByTestId("undated-split")).toContainText("1 file");
  for (const i of UNTIMED) await expect(undated.locator(`[data-item$=".r${i}"]`)).toHaveCount(1);

  // Evidence -> Timeline: the image's bucket is marked; its bucket lists it, selected.
  const manifest = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/manifest`)).json();
  const revOf = (f: string): string => manifest.exhibits.find((x: { source: { file_id: string } }) => x.source.file_id === f).source.parse_revision;
  await page.goto(`/case/${caseId}#evidence?tz=America/New_York&x=E7.${revOf("E7")}.i`);
  await expect(page.locator('[data-artifact="E7:i"]')).toHaveAttribute("aria-selected", "true", { timeout: 30_000 });
  await page.getByTestId("evidence-detail").getByRole("button", { name: "In Timeline" }).click();
  await expect(tab(page, "Timeline")).toHaveAttribute("aria-current", "page");
  await expect(selected(page)).toContainText("E7 image", { timeout: 30_000 });
  await expect(selected(page)).toContainText(`explicit (EXIF time with its offset: ${E7.timestamps[0]!.raw})`);
  await expect(selected(page)).toHaveAttribute("data-placement", "counted");
  await expect(marked(page)).toHaveCount(1);
  const imageBar = Number(await marked(page).getAttribute("data-bucket"));
  await selected(page).getByRole("button", { name: "Show its bucket" }).click();
  await expect(bars(page).nth(imageBar)).toHaveAttribute("aria-pressed", "true");
  await expect(recordsCount(page)).toHaveText(plural(counts[imageBar]!));
  await expect(page.getByTestId("records").locator('[data-kind="image"]')).toHaveAttribute("aria-current", "true");
  await shot(page, "timeline-linked-image");

  // A device record: assumed, not counted; counting assumed times places it in a bucket. The
  // selection made in the Timeline opens in Evidence, and Back keeps the Timeline's filters.
  const r = ASSUMED[0]!;
  const rev = revOf("E8");
  await page.goto(`/case/${caseId}#timeline?tz=America/New_York&x=E8.${rev}.r${r}`);
  await expect(selected(page)).toHaveAttribute("data-placement", "assumed_not_counted", { timeout: 30_000 });
  await expect(selected(page)).toContainText(`assumed: time without an offset, read as UTC: ${E8.timestamps[r]!.raw}`);
  await selected(page).getByRole("button", { name: "Count assumed times" }).click();
  await expect(page).toHaveURL(/tp=all/);
  await expect(selected(page)).toHaveAttribute("data-placement", "counted", { timeout: 30_000 });
  await selected(page).getByRole("button", { name: "Show its bucket" }).click();
  const row = page.locator(`[data-item="E8.${rev}.r${r}"]`);
  await expect(row).toHaveAttribute("aria-current", "true", { timeout: 30_000 });
  await expect(page.getByTestId("records-split")).toContainText("device record");
  const filters = new URL(page.url()).hash.split("?")[1]!.split("&").filter((x) => !x.startsWith("x=") && !x.startsWith("m="));
  await row.getByRole("button", { name: /^Open E8 record/ }).click();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
  await expect(page.locator(`[data-artifact="E8:r${r}"]`)).toHaveAttribute("aria-selected", "true", { timeout: 30_000 });
  await page.goBack();
  await expect(tab(page, "Timeline")).toHaveAttribute("aria-current", "page");
  for (const f of filters) expect(page.url()).toContain(f);
  await expect(row).toHaveAttribute("aria-current", "true", { timeout: 30_000 });

  // Picking another record in the Timeline moves the shared selection.
  const other = page.getByTestId("records").locator("[data-item][data-kind='message']").first();
  if (await other.count()) {
    await other.locator("td").first().click();
    await expect(page).toHaveURL(/m=E\d+\.[0-9a-f]{32}\.\d+/);
    await expect(other).toHaveAttribute("aria-current", "true");
  }

  // The evidence-type filter: only records and images; message-only cards say so.
  await page.goto(`/case/${caseId}#timeline?tz=America/New_York&k=image,record`);
  await expect(bars(page).first()).toBeVisible({ timeout: 30_000 });
  await expect(lanes.locator("[data-lane]")).toHaveCount(2);
  await expect(page.getByTestId("messages-only-note")).toBeVisible();
  await expect(page.getByTestId("heatmap")).toHaveCount(0);

  // No sideways scroll at 1280 px; no record value or filename in the URL.
  await page.setViewportSize({ width: 1280, height: 900 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  expect(decodeURIComponent(page.url())).not.toMatch(/door-controller|gate-camera|DC-00/);
});

type Row = { file_id: string; source_row: number };
const CLK = join(FIX, "clocks_harbour");
const DECL = JSON.parse(readFileSync(join(CLK, "declarations.json"), "utf8")) as {
  logs: Record<string, { filename: string; declaration: Record<string, unknown> }>;
  resets: { file_id: string; first_source_row: number }[];
  anchors: { anchor_id: string; role: string; records: Row[] }[];
  targets: Row[];
};
const rowName = (r: Row) => `${r.file_id} row ${r.source_row}`;

test("combined timeline: reconciled device times appear as an experimental interval lane only after a reconciliation", async ({
  page,
  request,
}) => {
  const caseId = await makeCase(request, ["E1"]);
  for (const [fid, x] of Object.entries(DECL.logs)) {
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/device-logs`, {
      multipart: {
        file_id: fid,
        declaration: JSON.stringify(x.declaration),
        file: { name: x.filename, mimeType: "text/csv", buffer: readFileSync(join(CLK, x.filename)) },
      },
    });
    expect(r.status()).toBe(201);
  }
  await page.goto(`/case/${caseId}#timeline?g=hour&from=2026-03-14&to=2026-03-14`);
  await expect(bars(page).first()).toBeVisible({ timeout: 30_000 });
  // A device counter has no calendar basis: it is on the undated list, never in a bucket.
  await expect(page.getByRole("button", { name: /undated records: list them/ })).toContainText("device time only");
  await expect(page.getByTestId("reconciled")).toHaveCount(0);
  await expect(page.getByTestId("reconciled-lane")).toHaveCount(0);

  // Clock reconciliation is an Analysis module; its lane comes back to the Timeline.
  await tab(page, "Clock reconciliation").click();
  const panel = page.getByTestId("clocks");
  for (const a of DECL.anchors) for (const r of a.records) await panel.getByLabel(`Anchor for ${rowName(r)}`, { exact: true }).fill(a.anchor_id);
  await panel.getByLabel("Use of anchor H1").selectOption("held_out");
  for (const t of DECL.targets) await panel.getByLabel(`Place ${rowName(t)}`, { exact: true }).check();
  const reset = DECL.resets[0]!;
  await panel.getByLabel(`Reset starts at ${reset.file_id} row ${reset.first_source_row}`, { exact: true }).check();
  await panel.getByRole("button", { name: "Reconcile" }).click();
  // Placed or on the reference clock: the records that have an interval.
  const placedInPanel = panel.getByRole("table", { name: "Reconciled records" }).locator("tbody tr", { hasText: /placed|reference clock/ });
  await expect(placedInPanel.first()).toBeVisible({ timeout: 30_000 });

  const n = await placedInPanel.count();
  await tab(page, "Timeline").click();
  await expect(bars(page).first()).toBeVisible({ timeout: 30_000 });
  const card = page.getByTestId("reconciled");
  await expect(card.getByText("Experimental", { exact: true })).toBeVisible({ timeout: 30_000 });
  await expect(card).toContainText("never counted");
  const table = card.getByRole("table", { name: "Reconciled device times (experimental)" });
  await expect(table.locator("tbody tr")).toHaveCount(n);
  const segs = page.getByTestId("reconciled-lane").getByRole("button");
  await expect(segs).toHaveCount(n);
  // Counts did not change: intervals are never added to the buckets.
  const before = await bars(page).evaluateAll((els) => els.map((x) => x.getAttribute("data-count")));
  // Intervals seconds apart overlap at this scale: pick one from the keyboard.
  await segs.first().focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/x=E\d+\.[0-9a-f]{32}\.r\d+/);
  await expect(segs.first()).toHaveAttribute("aria-pressed", "true");
  await expect(selected(page)).toBeVisible({ timeout: 30_000 });
  expect(await bars(page).evaluateAll((els) => els.map((x) => x.getAttribute("data-count")))).toEqual(before);
  await shot(page, "timeline-reconciled-lane");
});
