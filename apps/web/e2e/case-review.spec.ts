// RP05: review state and annotations on the artifact table, against the REAL API
// (scripts/e2e_live_api.py). The case is the synthetic Harbour Dispatch demo (harbour_demo E1-E6)
// plus harbour_mixed (E7 PNG, E8 door-controller log, E9 unsupported, E10 chat). Expected sizes
// come from the fixtures' expected.json. With RP_GALLERY=<dir> it writes review screenshots.
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Locator, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, facet } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 240_000 });

type Exhibit = { filename: string; media_type: string; mapping?: Record<string, string> | null };
type MixedExhibit = Exhibit & { reader: string; intended_type: string; declaration?: object; image?: { width: number; height: number } };
const DEMO = join(FIX, "harbour_demo");
const MIXED = join(FIX, "harbour_mixed");
const DEMO_EXP = JSON.parse(readFileSync(join(DEMO, "expected.json"), "utf8")) as { exhibits: Record<string, Exhibit> };
const MIXED_EXP = JSON.parse(readFileSync(join(MIXED, "expected.json"), "utf8")) as { exhibits: Record<string, MixedExhibit> };
const E7 = MIXED_EXP.exhibits.E7!;
const GALLERY = process.env.RP_GALLERY;
const NOTE = "Synthetic note: the van outline in this corner.";

async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  await page.waitForTimeout(200);
  await page.screenshot({ path: join(GALLERY, `${name}.png`), fullPage: false });
}

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Harbour review (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  const add = async (dir: string, fileId: string, ex: Exhibit & Partial<MixedExhibit>) => {
    const multipart: Record<string, string | { name: string; mimeType: string; buffer: Buffer }> = {
      file_id: fileId,
      file: { name: ex.filename, mimeType: ex.media_type, buffer: readFileSync(join(dir, ex.filename)) },
    };
    if (ex.mapping) {
      multipart.mapping = JSON.stringify(ex.mapping);
      multipart.mapping_source = "examiner";
    }
    const message = !ex.intended_type || ex.intended_type === "message";
    if (!message && ex.reader) multipart.reader = ex.reader;
    if (ex.declaration) multipart.declaration = JSON.stringify(ex.declaration);
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/${message ? "files" : "exhibits"}`, { multipart });
    expect(r.status()).toBe(201);
  };
  for (const [id, ex] of Object.entries(DEMO_EXP.exhibits)) await add(DEMO, id, ex);
  for (const [id, ex] of Object.entries(MIXED_EXP.exhibits)) await add(MIXED, id, ex);
  return caseId;
}

const sha = (b: Buffer) => createHash("sha256").update(b).digest("hex");
const manifestHashes = async (request: APIRequestContext, caseId: string) =>
  Object.fromEntries(
    ((await (await request.get(`${LIVE_API}/v1/cases/${caseId}/manifest`)).json()).exhibits as { source: { file_id: string; file_sha256: string } }[]).map(
      (x) => [x.source.file_id, x.source.file_sha256],
    ),
  );

let caseId = "";
let hashes: Record<string, string> = {};

const datedRows = (page: Page) => page.getByRole("table", { name: "Evidence in time order" }).locator("tbody tr[data-ref]");
const toolbar = (page: Page) => page.getByRole("group", { name: "Review selection" });
const count = (page: Page) => page.getByTestId("review-count");
const status = (page: Page) => page.getByTestId("review-status");
const checked = (rows: Locator) => rows.locator('input[type="checkbox"]:checked');

async function open(page: Page, hash = "evidence") {
  await page.goto(`/case/${caseId}#${hash}`);
  await expect(datedRows(page).first()).toBeVisible({ timeout: 30_000 });
}

test.beforeAll(async ({ request }) => {
  caseId = await seed(request);
  hashes = await manifestHashes(request, caseId);
  // The manifest's hashes are the fixture files' own.
  expect(hashes.E7).toBe(sha(readFileSync(join(MIXED, E7.filename))));
});

test("Shift-range across Show more, Reviewed, reopen the operation and its history", async ({ page, request }) => {
  await open(page);
  const rows = datedRows(page);
  await rows.nth(2).click();
  await page.getByRole("button", { name: /^Show more \(/ }).click();
  await expect(rows).toHaveCount(100);
  await rows.nth(39).click({ modifiers: ["Shift"] });
  await expect(count(page)).toHaveText("38 selected");
  await expect(checked(rows)).toHaveCount(38);
  await toolbar(page).getByRole("button", { name: "Reviewed", exact: true }).click();
  await expect(status(page)).toHaveText("38 of 38 marked reviewed.");
  await expect(page).toHaveURL(/op=[0-9a-f]{32}/);
  await expect(rows.locator('[data-review-state="reviewed"]')).toHaveCount(38);
  await rows.nth(39).evaluate((x) => x.scrollIntoView({ block: "end" }));
  await shot(page, "05-range-selection-toolbar");
  // At 1440 px the review columns keep every table inside its box; at 1280 px the page itself
  // never scrolls sideways (the table may scroll inside its box while the sidebar is open, as in
  // RP03).
  for (const box of await page.locator("[data-scroll]").all())
    expect(await box.evaluate((x) => x.scrollWidth - x.clientWidth)).toBeLessThanOrEqual(1);
  await page.setViewportSize({ width: 1280, height: 900 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.setViewportSize({ width: 1440, height: 900 });
  const op = /op=([0-9a-f]{32})/.exec(page.url())![1]!;

  // Reopen the operation from the URL: the same selection.
  await page.reload();
  await expect(status(page)).toContainText("Reopened the selection of an earlier review", { timeout: 30_000 });
  await expect(count(page)).toHaveText("38 selected");
  const sel = await rows.evaluateAll((els) => els.map((x, i) => [i, (x.querySelector("input[type=checkbox]") as HTMLInputElement).checked] as const).filter(([, c]) => c).map(([i]) => i));
  expect(sel).toEqual(Array.from({ length: 38 }, (_, i) => i + 2));

  // The history lists the operation (ids and counts only).
  const hist = (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/review/history`)).json()).entries as Record<string, unknown>[];
  expect(hist[0]).toMatchObject({ event: "review_bulk_applied", op_id: op, action: "reviewed", n_requested: 38, n_applied: 38 });
  const events = (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json()).events as Record<string, unknown>[];
  expect(events.filter((e) => e.event === "review_bulk_applied")).toHaveLength(1);
});

test("a stale tab: one conflict, the rest applied", async ({ page, browser }) => {
  await open(page);
  const rows = datedRows(page);
  await rows.nth(2).click();
  await rows.nth(9).click({ modifiers: ["Shift"] });
  await expect(count(page)).toHaveText("8 selected");

  // A second window changes row 5.
  const other = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const b = await other.newPage();
  await open(b);
  await datedRows(b).nth(4).click();
  await b.keyboard.press("u");
  await expect(status(b)).toContainText("marked for follow-up");
  await other.close();

  await toolbar(page).getByRole("button", { name: "Not relevant", exact: true }).click();
  await expect(status(page)).toContainText("7 of 8 marked not relevant; 1 changed in another tab or window");
  // The conflicting row shows its current review, not ours.
  await expect(rows.nth(4).locator("[data-review-state]")).toHaveAttribute("data-review-state", "needs_follow_up");
  await expect(rows.nth(3).locator("[data-review-state]")).toHaveAttribute("data-review-state", "not_relevant");
});

test("a note on an E7 region and a bookmark", async ({ page, request }) => {
  await page.goto(`/case/${caseId}#evidence?f=E7`);
  await page.locator('[data-artifact="E7:i"]').click({ timeout: 30_000 });
  const detail = page.getByTestId("evidence-detail");
  await detail.getByRole("button", { name: "Show image" }).click();
  await expect(page.getByTestId("artifact-image").locator("img")).toBeVisible();
  const review = page.getByTestId("review-detail");
  await review.getByRole("radio", { name: "This region" }).check();
  await review.getByLabel("Left (px)").fill("10");
  await review.getByLabel("Top (px)").fill("12");
  await review.getByLabel("Width (px)").fill("80");
  await review.getByLabel("Height (px)").fill("40");
  await review.getByRole("textbox", { name: "New note" }).fill(NOTE);
  await review.getByRole("button", { name: "Add note" }).click();
  const note = review.getByTestId("review-note");
  await expect(note).toContainText("Region x 10–90, y 12–52 px");
  await expect(note).toContainText(NOTE);
  await expect(note.getByTestId("note-region-plan")).toHaveAttribute("viewBox", `0 0 ${E7.image!.width} ${E7.image!.height}`);
  await review.getByRole("button", { name: "Bookmark", exact: true }).click();
  await expect(review.getByRole("button", { name: "Bookmarked" })).toHaveAttribute("aria-pressed", "true");
  await page.setViewportSize({ width: 1440, height: 1500 });
  await page.evaluate(() => window.scrollTo(0, 0));
  await shot(page, "06-note-on-image-region");
  await page.setViewportSize({ width: 1440, height: 900 });

  const row = (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/artifacts?file_id=E7&limit=1`)).json()).rows[0];
  const item = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/review/items/${row.artifact_id}`)).json();
  expect(item.item.bookmarked).toBe(true);
  expect(item.notes[0].anchor.ref.locator.region.points).toEqual([
    { x: 10, y: 12 },
    { x: 90, y: 12 },
    { x: 90, y: 52 },
    { x: 10, y: 52 },
  ]);
  // A bookmark made from search results keeps the run's breadcrumb (RP04), with the hit's rank.
  const SX = JSON.parse(readFileSync(join(MIXED, "search_expected.json"), "utf8")) as { queries: Record<string, { query: string }> };
  const query = SX.queries["S1-literal"]!.query;
  const sid = (await (await request.post(`${LIVE_API}/v1/cases/${caseId}/search`, { data: { query } })).json()).search_id as string;
  await page.goto(`/case/${caseId}#evidence?s=${sid}`);
  const hit = page.locator('[data-artifact="E8:r3"]');
  await hit.click({ timeout: 30_000 });
  await page.getByTestId("review-detail").getByRole("button", { name: "Bookmark", exact: true }).click();
  await expect(page.getByTestId("bookmark-breadcrumb")).toContainText(/Found by search, result \d+/);
  // Find E8 record 3 by its locator: RP11 sorts dated records by time, so list position differs.
  const e8rows = (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/artifacts?file_id=E8&kind=record&limit=200`)).json()).rows as { artifact_id: string; ref: { locator: { record_index?: number } } }[];
  const hitRow = e8rows.find((r) => r.ref.locator.record_index === 3)!;
  const crumb = (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/review/items/${hitRow.artifact_id}`)).json()).breadcrumb;
  expect(crumb).toMatchObject({ search_id: sid, artifact_id: hitRow.artifact_id });
  expect(crumb.rank).toBeGreaterThanOrEqual(1);
  expect(decodeURIComponent(page.url())).not.toContain(query);

  // The note text is never in the URL or the case history.
  expect(decodeURIComponent(page.url())).not.toContain("van outline");
  expect(await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).text()).not.toContain("van outline");
});

test("keyboard only: Space, Shift+Arrow, r, j, ? and shortcuts inactive in fields", async ({ page }) => {
  await open(page);
  const rows = datedRows(page);
  await rows.nth(0).focus();
  await page.keyboard.press("Space");
  await expect(count(page)).toHaveText("1 selected");
  await page.keyboard.press("Shift+ArrowDown");
  await page.keyboard.press("Shift+ArrowDown");
  await expect(count(page)).toHaveText("3 selected");
  await expect(rows.nth(2)).toBeFocused();
  await page.keyboard.press("r");
  await expect(status(page)).toHaveText("3 of 3 marked reviewed.");
  // ] moves to the next unreviewed row (rows 1-40 are reviewed or marked now).
  await page.keyboard.press("j");
  await expect(rows.nth(40)).toHaveAttribute("aria-selected", "true");
  await expect(rows.nth(40)).toBeFocused();
  await page.keyboard.press("k");
  await expect(status(page)).toContainText("No unreviewed item before this one");
  // The review keys are listed in the shell's shortcut overlay (j / k: ] and [ belong to the layout).
  await page.keyboard.press("?");
  const keys = page.getByRole("dialog", { name: "Keyboard shortcuts" });
  await expect(keys).toBeVisible();
  await expect(keys).toContainText("Next unreviewed item");
  await page.keyboard.press("Escape");
  await expect(keys).toHaveCount(0);
  // Typing in a field is never a shortcut.
  await rows.nth(40).focus();
  await page.keyboard.press("t");
  await expect(page.locator("#review-tag-input")).toBeFocused();
  await page.keyboard.type("rux");
  await expect(page.locator("#review-tag-input")).toHaveValue("rux");
  await expect(rows.nth(40).locator("[data-review-state]")).toHaveAttribute("data-review-state", "unreviewed");
});

test("review facets filter by state, bookmark and tag id; bytes and manifest unchanged", async ({ page, request }) => {
  await open(page);
  const rows = datedRows(page);
  await rows.nth(0).click();
  await rows.nth(1).click({ modifiers: ["Shift"] });
  await toolbar(page).getByRole("button", { name: "Tag…" }).click();
  await page.locator("#review-tag-input").fill("Gate sequence");
  await page.getByRole("button", { name: "Add tag" }).click();
  await expect(status(page)).toHaveText("2 of 2 tagged.");

  const facets = page.getByTestId("review-facets");
  await expect(facets.locator('[data-review-count="reviewed"]')).toHaveText("33");
  await expect(facets.locator('[data-review-count="needs_follow_up"]')).toHaveText("1");
  await expect(facets.locator('[data-review-count="not_relevant"]')).toHaveText("6");
  await expect(facets.locator('[data-review-count="bookmarked"]')).toHaveText("2");
  await facet(page, "review");
  await facets.getByRole("checkbox", { name: "Reviewed", exact: true }).check();
  await expect(page).toHaveURL(/rv=reviewed/);
  await expect(rows).toHaveCount(33);
  await expect(rows.locator('[data-review-state="reviewed"]')).toHaveCount(33);
  await facet(page, "review");
  await facets.getByRole("radio", { name: "Gate sequence" }).check();
  await expect(page).toHaveURL(/tg=[0-9a-f]{32}/);
  expect(decodeURIComponent(page.url())).not.toMatch(/Gate|sequence/i);
  await expect(rows).toHaveCount(2);
  await facet(page, "review");
  await facets.evaluate((x) => x.scrollIntoView({ block: "center" }));
  await shot(page, "07-review-facets");
  await facet(page, "review");
  await facets.getByRole("checkbox", { name: "Reviewed", exact: true }).uncheck();
  await facet(page, "review");
  await facets.getByRole("radio", { name: "Any tag or none" }).check();
  await facet(page, "review");
  await facets.getByRole("checkbox", { name: "Bookmarked only" }).check();
  await expect(page.locator("[data-artifact]")).toHaveCount(2);
  await expect(page.locator('[data-artifact="E7:i"]')).toHaveCount(1);
  await expect(page.locator('[data-artifact="E8:r3"]')).toHaveCount(1);

  // No sideways page scroll at 1280 px with the review columns.
  await page.setViewportSize({ width: 1280, height: 900 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  // Review never changes an exhibit: the manifest hashes are as seeded.
  expect(await manifestHashes(request, caseId)).toEqual(hashes);
});
