// RP-integrated demo (docs/notes/RP-architecture.md section 7): the RP01-RP05 workflow end to
// end on the synthetic Harbour Dispatch case against the REAL API (scripts/e2e_live_api.py).
// harbour_demo E1-E6 are seeded; E7-E10 come in through the intake queue (RP02), the E8 device
// log through the exhibit route (the queue has no declaration form), the E7 OCR sidecar through
// the derivative store. Every planted term, result set, span and time is read from the
// fixtures (search_expected.json, expected.json), never written here. The walkthrough is
// docs/demo/review-platform.md. With WAVE3_GALLERY=<dir> it saves one screenshot per step.
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API, LIVE_API_DIR } from "./liveApi";
import { FIX } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 300_000 });

type Exhibit = { filename: string; media_type: string; sha256: string; mapping?: Record<string, string> | null; reader?: string; declaration?: object; n_messages?: number };
type Loc = { row_index?: number; record_index?: number; native_record_id?: string; kind?: string };
type Pt = { x: number; y: number };
type Hit = { file_id: string; match_source: string; locator: Loc; matched: string; char_start: number; char_end: number; word_indexes?: number[]; regions?: Pt[][] };
type Query = { query: string; n_hits: number; n_artifacts_hit: number; artifacts: { file_id: string; locator: Loc }[]; hits: Hit[] };

const DEMO = join(FIX, "harbour_demo");
const MIXED = join(FIX, "harbour_mixed");
const DEMO_EXP = JSON.parse(readFileSync(join(DEMO, "expected.json"), "utf8")) as { exhibits: Record<string, Exhibit> };
const MIXED_EXP = JSON.parse(readFileSync(join(MIXED, "expected.json"), "utf8")) as {
  exhibits: Record<string, Exhibit & { image?: { width: number; height: number }; timestamps?: { raw: string | null; native_record_id?: string }[] }>;
  intake_cases: { filename: string }[];
};
const SX = JSON.parse(readFileSync(join(MIXED, "search_expected.json"), "utf8")) as { derivative_text: { file_id: string; match_source: string; text: string }; queries: Record<string, Query> };
const OCR = readFileSync(join(MIXED, "E7-ocr.json"));
const OCR_ENGINE = (JSON.parse(OCR.toString("utf8")) as { engine: string }).engine;
const PHRASE = Object.values(SX.queries).find((q) => q.query.startsWith('"'))!;
const hitOf = (file: string) => PHRASE.hits.find((h) => h.file_id === file)!;
const E10_HIT = hitOf("E10");
const E7_HIT = hitOf("E7");
const E8_HIT = hitOf("E8");
const E8_TIME = MIXED_EXP.exhibits.E8!.timestamps!.find((t) => t.native_record_id === E8_HIT.locator.native_record_id)!.raw!;
const BAD = MIXED_EXP.intake_cases.find((c) => c.filename.includes("truncated"))!.filename;
/** Every planted word (lower case), read from the fixtures, for the "no text outside the case" checks. */
const PLANTED = [
  ...new Set(
    [...Object.values(SX.queries).map((q) => q.query), SX.derivative_text.text]
      .flatMap((t) => t.toLowerCase().split(/[^a-z0-9]+/))
      .filter((w) => w.length > 3 && !["and", "not"].includes(w)),
  ),
];

const NOTE = "Synthetic note: the van outline in this corner.";
const GALLERY = process.env.WAVE3_GALLERY;
async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  await page.waitForTimeout(250);
  await page.screenshot({ path: join(GALLERY, `${name}.png`), fullPage: false });
}

function rowSel(a: { file_id: string; locator: Loc }): string {
  if (a.locator.row_index !== undefined) return `[data-ref="${a.file_id}:${a.locator.row_index}"]`;
  if (a.locator.record_index !== undefined) return `[data-artifact="${a.file_id}:r${a.locator.record_index}"]`;
  return `[data-artifact="${a.file_id}:i"]`;
}
const rows = (page: Page) => page.locator("[data-ref], [data-artifact]");
const box = (page: Page) => page.getByRole("searchbox", { name: "Search this case" });
const queue = (page: Page) => page.getByTestId("intake-queue");
const detail = (page: Page) => page.getByTestId("search-hit-detail");
const tab = (page: Page, name: string) => page.getByRole("navigation", { name: "Case sections" }).getByRole("link", { name, exact: true });
const part = (dir: string, ex: Exhibit, fileId: string) => ({
  file_id: fileId,
  file: { name: ex.filename, mimeType: ex.media_type, buffer: readFileSync(join(dir, ex.filename)) },
});

async function noTextOutsideTheCase(page: Page) {
  const url = decodeURIComponent(page.url()).toLowerCase();
  const stored = (await page.evaluate(() => JSON.stringify([{ ...localStorage }, { ...sessionStorage }, document.cookie]))).toLowerCase();
  for (const w of PLANTED) {
    expect(url).not.toContain(w);
    expect(stored).not.toContain(w);
  }
}

let caseId = "";
let events: Record<string, unknown>[] = [];
const history = async (request: APIRequestContext) =>
  ((await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json()).events as Record<string, unknown>[]);

test("1. intake E7-E10 through the queue, with one bad file", async ({ page, request }) => {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Harbour review demo (synthetic)" } });
  expect(made.status()).toBe(201);
  caseId = (await made.json()).case_id;
  for (const [id, ex] of Object.entries(DEMO_EXP.exhibits)) {
    const multipart: Record<string, string | { name: string; mimeType: string; buffer: Buffer }> = part(DEMO, ex, id);
    if (ex.mapping) Object.assign(multipart, { mapping: JSON.stringify(ex.mapping), mapping_source: "examiner" });
    expect((await request.post(`${LIVE_API}/v1/cases/${caseId}/files`, { multipart })).status()).toBe(201);
  }
  await page.goto(`/case/${caseId}#evidence`);
  const side = page.getByTestId("scope-bar");
  await expect(side.getByRole("checkbox", { name: /^E6 / })).toBeVisible({ timeout: 30_000 });

  // The queue takes the next free label (E7), so the image goes first together with the file
  // that cannot be read; the door log (its declaration is an API call) takes E8; the unsupported
  // file and the chat then take E9 and E10.
  const E7 = MIXED_EXP.exhibits.E7!;
  const E9 = MIXED_EXP.exhibits.E9!;
  const E10 = MIXED_EXP.exhibits.E10!;
  await page.getByLabel("Add an exhibit").setInputFiles([join(MIXED, E7.filename), join(MIXED, BAD)]);
  const q = queue(page);
  await expect(q.getByRole("table", { name: "Intake queue" })).toBeVisible({ timeout: 30_000 });
  await expect(q.locator("tbody tr").filter({ hasText: E7.sha256.slice(0, 12) })).toContainText("added as E7", { timeout: 30_000 });
  await expect(q.locator("tbody tr").filter({ hasText: "invalid JSON" })).toContainText("failed: invalid JSON", { timeout: 30_000 });
  await expect(q.locator("tbody tr").filter({ hasText: "invalid JSON" }).getByRole("button", { name: "Retry" })).toBeVisible();

  const E8 = MIXED_EXP.exhibits.E8!;
  const door = { ...part(MIXED, E8, "E8"), reader: E8.reader!, declaration: JSON.stringify(E8.declaration) };
  expect((await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, { multipart: door })).status()).toBe(201);

  await page.getByLabel("Add an exhibit").setInputFiles([join(MIXED, E9.filename), join(MIXED, E10.filename)]);
  // A finished batch leaves the queue, so E9 and E10 are read from the exhibit list.
  await expect(side.getByRole("checkbox", { name: /^E9 / })).toBeVisible({ timeout: 30_000 });
  await expect(side.getByRole("checkbox", { name: /^E10 / })).toBeVisible({ timeout: 30_000 });

  // The OCR sidecar for the image: uploaded against its artifact, then approved (audited).
  const art = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/artifacts?file_id=${SX.derivative_text.file_id}`)).json();
  const up = await request.post(`${LIVE_API}/v1/cases/${caseId}/artifacts/derivatives`, {
    multipart: { file: { name: "sidecar.json", mimeType: "application/json", buffer: OCR }, ref: JSON.stringify(art.rows[0].ref) },
  });
  expect(up.status()).toBe(201);
  const d = await up.json();
  expect((await request.post(`${LIVE_API}/v1/cases/${caseId}/artifacts/derivatives/${d.derivative_id}/approve`)).status()).toBe(200);

  // The manifest holds every exhibit with the fixture's own digest; the bad file is not in it.
  const sha = Object.fromEntries(
    ((await (await request.get(`${LIVE_API}/v1/cases/${caseId}/manifest`)).json()).exhibits as { source: { file_id: string; file_sha256: string } }[]).map((x) => [x.source.file_id, x.source.file_sha256]),
  );
  for (const [id, ex] of Object.entries({ ...DEMO_EXP.exhibits, ...MIXED_EXP.exhibits })) expect(sha[id]).toBe(ex.sha256);
  expect(Object.keys(sha)).toHaveLength(Object.keys({ ...DEMO_EXP.exhibits, ...MIXED_EXP.exhibits }).length);
  await shot(page, "01-intake-queue");
});

test("2-5. search, the E10 audited view, the E7 region with OCR provenance, the E8 native time", async ({ page }) => {
  await page.goto(`/case/${caseId}#evidence`);
  await expect(box(page)).toBeVisible({ timeout: 30_000 });
  await box(page).fill(PHRASE.query);
  await box(page).press("Enter");
  await expect(page).toHaveURL(/#evidence\?.*s=[0-9a-f]{32}/);
  await expect(rows(page)).toHaveCount(PHRASE.artifacts.length, { timeout: 30_000 });
  for (const a of PHRASE.artifacts) await expect(page.locator(rowSel(a))).toHaveCount(1);
  await expect(page.getByTestId("search-breadcrumb")).toContainText(`${PHRASE.n_hits} matches in ${PHRASE.n_artifacts_hit} items`);
  const facets = page.getByTestId("search-facets");
  for (const src of new Set(PHRASE.hits.map((h) => h.match_source)))
    await expect(facets.locator(`[data-source-count="${src}"]`)).toHaveText(String(PHRASE.hits.filter((h) => h.match_source === src).length));
  await shot(page, "02-search-facets");
  await noTextOutsideTheCase(page);

  // 3. The chat hit: its context is the audited view, and marks exactly the expected span.
  await page.locator(rowSel(E10_HIT)).click();
  await expect(detail(page).locator(`[data-match-source="${E10_HIT.match_source}"]`)).toContainText(`characters ${E10_HIT.char_start + 1}–${E10_HIT.char_end}`);
  await detail(page).getByRole("button", { name: "Show matches in context" }).click();
  await expect(detail(page).getByTestId("search-context").locator("mark")).toHaveText([E10_HIT.matched], { ignoreCase: true });
  await shot(page, "03-chat-hit-audited-view");

  // 4. The image hit: OCR provenance, the matched words, and the region over the image.
  await page.locator(rowSel(E7_HIT)).click();
  await expect(detail(page).getByTestId("ocr-provenance")).toContainText(OCR_ENGINE);
  await expect(detail(page).getByTestId("ocr-provenance")).toContainText("OCR derivative, not the original pixels");
  await expect(detail(page).getByTestId("ocr-span")).toHaveText(`words ${E7_HIT.word_indexes!.map((i) => i + 1).join(", ")}`);
  await page.getByRole("button", { name: "Show image" }).click();
  await expect(page.getByTestId("artifact-image").locator("img")).toBeVisible();
  const pts = E7_HIT.regions!.flat();
  const [x0, x1, y0, y1] = [Math.min(...pts.map((p) => p.x)), Math.max(...pts.map((p) => p.x)), Math.min(...pts.map((p) => p.y)), Math.max(...pts.map((p) => p.y))];
  await expect(page.getByTestId("region-overlay").locator("polygon")).toHaveAttribute("points", `${x0},${y0} ${x1},${y0} ${x1},${y1} ${x0},${y1}`);
  await shot(page, "04-image-region-ocr-provenance");

  // 5. The door record: the match in its note field, and its time exactly as the device wrote it.
  await page.locator(rowSel(E8_HIT)).click();
  await expect(detail(page).locator(`[data-match-source="${E8_HIT.match_source}"]`)).toContainText(`characters ${E8_HIT.char_start + 1}–${E8_HIT.char_end}`);
  await expect(page.getByTestId("evidence-detail")).toContainText(E8_TIME);
  await shot(page, "05-door-record-native-time");
  await noTextOutsideTheCase(page);
});

test("6-8. Timeline and back, Shift-select and review, reload restores it from the URL", async ({ page }) => {
  await page.goto(`/case/${caseId}#evidence`);
  await expect(box(page)).toBeVisible({ timeout: 30_000 });
  await box(page).fill(PHRASE.query);
  await box(page).press("Enter");
  await expect(page).toHaveURL(/s=[0-9a-f]{32}/);
  await expect(rows(page)).toHaveCount(PHRASE.artifacts.length, { timeout: 30_000 });

  // 6. Narrow the scope to the hit exhibits, pivot to Timeline with the same scope, come back.
  const side = page.getByTestId("scope-bar");
  const keep = new Set(PHRASE.artifacts.map((a) => a.file_id));
  for (const id of [...Object.keys(DEMO_EXP.exhibits), ...Object.keys(MIXED_EXP.exhibits)].filter((x) => !keep.has(x)))
    await side.getByRole("checkbox", { name: new RegExp(`^${id} `) }).uncheck();
  const scope = [...keep].sort().join(",");
  await expect(page).toHaveURL(new RegExp(`f=${scope}`));
  // The scope change runs the search again over it: a new run id, the same hits.
  await expect(rows(page)).toHaveCount(PHRASE.artifacts.length, { timeout: 30_000 });
  await tab(page, "Timeline").click();
  await expect(tab(page, "Timeline")).toHaveAttribute("aria-current", "page");
  await expect(page).toHaveURL(new RegExp(`#timeline\\?.*f=${scope}`));
  await expect(page.getByTestId("search-applies")).toBeVisible();
  await shot(page, "06-timeline-same-scope");
  await page.goBack();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
  await expect(page).toHaveURL(new RegExp(`f=${scope}`));
  await expect(page).toHaveURL(/s=[0-9a-f]{32}/);
  await expect(rows(page)).toHaveCount(PHRASE.artifacts.length, { timeout: 30_000 });
  await expect(box(page)).toHaveValue(PHRASE.query);

  // 7. Shift-select the supporting rows, mark them Reviewed, bookmark them (the breadcrumb is kept).
  await rows(page).first().click();
  await rows(page).last().click({ modifiers: ["Shift"] });
  const n = PHRASE.artifacts.length;
  const review = page.getByRole("group", { name: "Review selection" });
  await expect(page.getByTestId("review-count")).toHaveText(`${n} selected`);
  await review.getByRole("button", { name: "Reviewed", exact: true }).click();
  await expect(page.getByTestId("review-status")).toHaveText(`${n} of ${n} marked reviewed.`);
  await expect(page).toHaveURL(/op=[0-9a-f]{32}/);
  await expect(page.locator('[data-review-state="reviewed"]')).toHaveCount(n);
  await review.getByRole("button", { name: "Bookmark", exact: true }).click();
  await expect(page.getByTestId("review-status")).toContainText(`${n} of ${n}`);
  await shot(page, "07-shift-select-reviewed-bookmarked");

  // A note on the image region (E7), made in the review section of the detail.
  await page.locator(rowSel(E7_HIT)).click();
  await page.getByRole("button", { name: "Show image" }).click();
  await expect(page.getByTestId("artifact-image").locator("img")).toBeVisible();
  const rd = page.getByTestId("review-detail");
  await expect(rd.getByTestId("bookmark-breadcrumb")).toContainText(/Found by search, result \d+/);
  await rd.getByRole("radio", { name: "This region" }).check();
  await rd.getByLabel("Left (px)").fill("10");
  await rd.getByLabel("Top (px)").fill("12");
  await rd.getByLabel("Width (px)").fill("80");
  await rd.getByLabel("Height (px)").fill("40");
  await rd.getByRole("textbox", { name: "New note" }).fill(NOTE);
  await rd.getByRole("button", { name: "Add note" }).click();
  await expect(rd.getByTestId("review-note")).toContainText("Region x 10–90, y 12–52 px");
  await expect(rd.getByTestId("review-note")).toContainText(NOTE);
  await page.evaluate(() => window.scrollTo(0, 0));
  await shot(page, "07b-note-on-image-region");
  await noTextOutsideTheCase(page);
  expect(decodeURIComponent(page.url())).not.toContain(NOTE.slice(0, 20));

  // 8. Reload: the scope, the search, the selection and every review mark come back from the URL.
  const before = page.url();
  await page.reload();
  await expect(rows(page)).toHaveCount(n, { timeout: 30_000 });
  expect(page.url()).toBe(before);
  await expect(box(page)).toHaveValue(PHRASE.query);
  await expect(page.getByTestId("search-breadcrumb")).toContainText(`${PHRASE.n_hits} matches in ${PHRASE.n_artifacts_hit} items`);
  await expect(page.getByTestId("review-status")).toContainText("Reopened the selection of an earlier review", { timeout: 30_000 });
  await expect(page.getByTestId("review-count")).toHaveText(`${n} selected`);
  await expect(page.locator('[data-review-state="reviewed"]')).toHaveCount(n);
  await expect(page.getByTestId("review-detail").getByTestId("review-note")).toContainText(NOTE);
  await expect(page.getByTestId("review-detail").getByRole("button", { name: "Bookmarked" })).toHaveAttribute("aria-pressed", "true");
  await shot(page, "08-reload-restored");
  await noTextOutsideTheCase(page);
});

test("9. the case history lists intake, views, the search as a hash and review operations, with no text", async ({ page, request }) => {
  events = await history(request);
  const names = new Set(events.map((e) => e.event));
  for (const ev of ["intake_batch_opened", "intake_item_stored", "intake_item_failed", "case_file_added", "derivative_approved", "content_viewed", "search_run", "review_bulk_applied", "review_note_saved"])
    expect(names, ev).toContain(ev);
  const run = events.find((e) => e.event === "search_run")!;
  expect(String(run.query_sha256)).toMatch(/^[0-9a-f]{64}$/);
  expect(run).not.toHaveProperty("query");
  // The trail keeps ids, counts and hashes: none of the planted words, the note, or a file name.
  const text = JSON.stringify(events).toLowerCase();
  for (const w of PLANTED) expect(text).not.toContain(w);
  expect(text).not.toContain(NOTE.toLowerCase().slice(0, 20));
  for (const ex of Object.values({ ...DEMO_EXP.exhibits, ...MIXED_EXP.exhibits })) expect(text).not.toContain(ex.filename.toLowerCase().replace(/\.[a-z]+$/, ""));

  // The same events in plain words, in the saved-case history panel.
  await page.goto(`/workspace?case=${caseId}`);
  const bar = page.getByRole("region", { name: "Saved case" });
  await bar.getByRole("button", { name: "Case history" }).click({ timeout: 30_000 });
  const panel = page.getByRole("region", { name: "Case history" });
  await expect(panel.getByRole("listitem").first()).toBeVisible();
  const shown = (await panel.getByRole("listitem").allTextContents()).join("\n");
  expect(shown).toMatch(/Intake batch opened/);
  expect(shown).toMatch(/Intake I\d+ failed: invalid json/i);
  expect(shown).toContain(`Searched the case (query ${String(run.query_sha256).slice(0, 12)}, ${run.query_length} characters)`);
  expect(shown).toContain("Opened the matches of a search in context in E10");
  expect(shown).toContain("Viewed an image in E7");
  expect(shown).toContain(`Marked reviewed: ${PHRASE.artifacts.length} of ${PHRASE.artifacts.length} items`);
  expect(shown).toContain("Added a review note");
  expect(shown).not.toMatch(/Recorded event/);
  expect(shown).not.toMatch(/removed example/);
  for (const w of PLANTED) expect(shown.toLowerCase()).not.toContain(w);
  expect(shown.toLowerCase()).not.toContain(NOTE.toLowerCase().slice(0, 20));
  await shot(page, "09-case-history");
});

test("10. deleting the case removes the search index and the review database", async ({ page, request }) => {
  const dir = join(LIVE_API_DIR, "cases", caseId);
  expect(existsSync(join(dir, "index", "search.sqlite"))).toBe(true);
  expect(existsSync(join(dir, "review", "review.sqlite"))).toBe(true);
  await page.goto(`/workspace?case=${caseId}`);
  const bar = page.getByRole("region", { name: "Saved case" });
  await bar.getByRole("button", { name: "Delete case" }).click({ timeout: 30_000 });
  await shot(page, "10-delete-case");
  await bar.getByRole("button", { name: "Delete for good" }).click();
  await expect(bar.getByText(/Deleted .* and its files from this computer\./)).toBeVisible();
  expect(existsSync(dir)).toBe(false);
  expect((await request.get(`${LIVE_API}/v1/cases/${caseId}`)).status()).toBe(404);
  expect((await request.get(`${LIVE_API}/v1/cases/${caseId}/search/saved`)).status()).toBe(404);
  expect((await request.get(`${LIVE_API}/v1/cases/${caseId}/review/history`)).status()).toBe(404);
  expect(readdirSync(join(LIVE_API_DIR, "cases"))).not.toContain(caseId);
});
