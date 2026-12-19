// RP04: the header search against the REAL API (scripts/e2e_live_api.py). The case is the
// synthetic Harbour Dispatch demo (harbour_demo E1-E6) plus harbour_mixed (E7 PNG, E8 door log,
// E9 unsupported, E10 chat), with the E7 OCR sidecar uploaded and approved through the
// derivative store. Queries, result sets and spans come from the fixture's search_expected.json
// (never written here). With RP_GALLERY=<dir> it also writes review screenshots.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 240_000 });

type Exhibit = { filename: string; media_type: string; mapping?: Record<string, string> | null; reader?: string; intended_type?: string; declaration?: object };
type Loc = { native_id?: string; row_index?: number; record_index?: number; source_line?: number; native_record_id?: string; kind?: string };
type Pt = { x: number; y: number };
type ExpHit = { file_id: string; match_source: string; locator: Loc; matched: string; char_start: number; char_end: number; word_indexes?: number[]; regions?: Pt[][] };
type ExpQuery = { query: string; n_hits: number; n_artifacts_hit: number; artifacts: { file_id: string; locator: Loc }[]; excluded_by_not: { file_id: string; locator: Loc }[]; hits: ExpHit[] };

const DEMO = join(FIX, "harbour_demo");
const MIXED = join(FIX, "harbour_mixed");
const DEMO_EXP = JSON.parse(readFileSync(join(DEMO, "expected.json"), "utf8")) as { exhibits: Record<string, Exhibit> };
const MIXED_EXP = JSON.parse(readFileSync(join(MIXED, "expected.json"), "utf8")) as { exhibits: Record<string, Exhibit> };
const SX = JSON.parse(readFileSync(join(MIXED, "search_expected.json"), "utf8")) as {
  derivative_text: { file_id: string; match_source: string; text: string };
  queries: Record<string, ExpQuery>;
};
const OCR = readFileSync(join(MIXED, "E7-ocr.json"));
const OCR_ENGINE = (JSON.parse(OCR.toString("utf8")) as { engine: string }).engine;
const Q = SX.queries;
const PHRASE = Object.values(Q).find((q) => q.query.startsWith('"'))!;
const BOOLEAN = Object.values(Q).find((q) => q.excluded_by_not.length > 0)!;
const GLOB = Object.values(Q).find((q) => q.query.startsWith("~"))!;
const OCR_SOURCE = SX.derivative_text.match_source;
/** Every planted word (lower case), read from the fixture, for the URL and storage checks. */
const PLANTED = [
  ...new Set(
    [...Object.values(Q).map((q) => q.query), SX.derivative_text.text]
      .flatMap((t) => t.toLowerCase().split(/[^a-z0-9]+/))
      .filter((w) => w.length > 3 && !["and", "not"].includes(w)),
  ),
];
const GALLERY = process.env.RP_GALLERY;

async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  await page.waitForTimeout(250);
  await page.screenshot({ path: join(GALLERY, `${name}.png`), fullPage: false });
}

type Part = string | { name: string; mimeType: string; buffer: Buffer };

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Harbour search (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  for (const [fileId, ex] of Object.entries(DEMO_EXP.exhibits)) {
    const multipart: Record<string, Part> = { file_id: fileId, file: { name: ex.filename, mimeType: ex.media_type, buffer: readFileSync(join(DEMO, ex.filename)) } };
    if (ex.mapping) {
      multipart.mapping = JSON.stringify(ex.mapping);
      multipart.mapping_source = "examiner";
    }
    expect((await request.post(`${LIVE_API}/v1/cases/${caseId}/files`, { multipart })).status()).toBe(201);
  }
  for (const [fileId, ex] of Object.entries(MIXED_EXP.exhibits)) {
    const multipart: Record<string, Part> = { file_id: fileId, file: { name: ex.filename, mimeType: ex.media_type, buffer: readFileSync(join(MIXED, ex.filename)) } };
    const message = ex.intended_type === "message";
    if (!message && ex.reader) multipart.reader = ex.reader;
    if (ex.declaration) multipart.declaration = JSON.stringify(ex.declaration);
    expect((await request.post(`${LIVE_API}/v1/cases/${caseId}/${message ? "files" : "exhibits"}`, { multipart })).status()).toBe(201);
  }
  // The OCR sidecar: uploaded against the image's ref, then approved (audited).
  const page = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/artifacts?file_id=${SX.derivative_text.file_id}`)).json();
  const up = await request.post(`${LIVE_API}/v1/cases/${caseId}/artifacts/derivatives`, {
    multipart: { file: { name: "sidecar.json", mimeType: "application/json", buffer: OCR }, ref: JSON.stringify(page.rows[0].ref) },
  });
  expect(up.status()).toBe(201);
  const d = await up.json();
  expect((await request.post(`${LIVE_API}/v1/cases/${caseId}/artifacts/derivatives/${d.derivative_id}/approve`)).status()).toBe(200);
  return caseId;
}

/** The row selector of an expected artifact (message `data-ref`, others `data-artifact`). */
function rowOf(a: { file_id: string; locator: Loc }): string {
  if (a.locator.row_index !== undefined) return `[data-ref="${a.file_id}:${a.locator.row_index}"]`;
  if (a.locator.record_index !== undefined) return `[data-artifact="${a.file_id}:r${a.locator.record_index}"]`;
  return `[data-artifact="${a.file_id}:i"]`;
}

const rows = (page: Page) => page.locator("[data-ref], [data-artifact]");
const box = (page: Page) => page.getByRole("searchbox", { name: "Search this case" });

async function search(page: Page, query: string) {
  await box(page).fill(query);
  await box(page).press("Enter");
}

/** No planted word in the URL, the browser's storage or its cookies. */
async function noTextOutsideTheCase(page: Page) {
  const url = decodeURIComponent(page.url()).toLowerCase();
  const stored = (
    await page.evaluate(() => JSON.stringify([{ ...localStorage }, { ...sessionStorage }, document.cookie]))
  ).toLowerCase();
  for (const w of PLANTED) {
    expect(url).not.toContain(w);
    expect(stored).not.toContain(w);
  }
}

let caseId = "";

test.beforeAll(async ({ request }) => {
  caseId = await seed(request);
});

test("phrase hits across message, record and OCR, with spans, provenance and the region", async ({ page }) => {
  await page.goto(`/case/${caseId}#overview`);
  await expect(box(page)).toBeVisible({ timeout: 30_000 });
  await search(page, PHRASE.query);
  await expect(page).toHaveURL(/#evidence\?.*s=[0-9a-f]{32}/);
  await expect(rows(page)).toHaveCount(PHRASE.artifacts.length, { timeout: 30_000 });
  for (const a of PHRASE.artifacts) await expect(page.locator(rowOf(a))).toHaveCount(1);
  await expect(page.getByTestId("search-breadcrumb")).toContainText(`${PHRASE.n_hits} matches in ${PHRASE.n_artifacts_hit} items`);
  const facets = page.getByTestId("search-facets");
  for (const src of new Set(PHRASE.hits.map((h) => h.match_source))) {
    await expect(facets.locator(`[data-source-count="${src}"]`)).toHaveText(String(PHRASE.hits.filter((h) => h.match_source === src).length));
  }
  await expect(page.getByRole("columnheader", { name: "Hits" }).first()).toBeVisible();
  await shot(page, "rp04-01-search-results");
  await noTextOutsideTheCase(page);

  // Each non-OCR hit: its context (audited) marks exactly the expected span.
  for (const h of PHRASE.hits.filter((x) => x.match_source !== OCR_SOURCE)) {
    await page.locator(rowOf(h)).click();
    const detail = page.getByTestId("search-hit-detail");
    await expect(detail.locator(`[data-match-source="${h.match_source}"]`)).toContainText(`characters ${h.char_start + 1}–${h.char_end}`);
    await detail.getByRole("button", { name: "Show matches in context" }).click();
    await expect(detail.getByTestId("search-context").locator("mark")).toHaveText([h.matched], { ignoreCase: true });
  }

  // The OCR hit: provenance, the matched words, and the region on the image.
  const ocr = PHRASE.hits.find((x) => x.match_source === OCR_SOURCE)!;
  await page.locator(rowOf(ocr)).click();
  const detail = page.getByTestId("search-hit-detail");
  await expect(detail.getByTestId("ocr-provenance")).toContainText(OCR_ENGINE);
  await expect(detail.getByTestId("ocr-provenance")).toContainText("OCR derivative, not the original pixels");
  await expect(detail.getByTestId("ocr-span")).toHaveText(`words ${ocr.word_indexes!.map((i) => i + 1).join(", ")}`);
  await page.getByRole("button", { name: "Show image" }).click();
  await expect(page.getByTestId("artifact-image").locator("img")).toBeVisible();
  const pts = ocr.regions!.flat();
  const [x0, x1, y0, y1] = [Math.min(...pts.map((p) => p.x)), Math.max(...pts.map((p) => p.x)), Math.min(...pts.map((p) => p.y)), Math.max(...pts.map((p) => p.y))];
  await expect(page.getByTestId("region-overlay").locator("polygon")).toHaveAttribute("points", `${x0},${y0} ${x1},${y0} ${x1},${y1} ${x0},${y1}`);
  await detail.getByRole("button", { name: "Show matches in context" }).click();
  await expect(detail.getByTestId("search-context").locator("mark")).toHaveText([ocr.matched], { ignoreCase: true });
  await shot(page, "rp04-02-ocr-hit-provenance");
  await noTextOutsideTheCase(page);
});

test("Boolean with NOT, a bounded glob, and a refused pattern", async ({ page }) => {
  await page.goto(`/case/${caseId}#evidence`);
  await expect(box(page)).toBeVisible({ timeout: 30_000 });
  await search(page, BOOLEAN.query);
  await expect(rows(page)).toHaveCount(BOOLEAN.artifacts.length, { timeout: 30_000 });
  for (const a of BOOLEAN.artifacts) await expect(page.locator(rowOf(a))).toHaveCount(1);
  for (const x of BOOLEAN.excluded_by_not) await expect(page.locator(rowOf(x))).toHaveCount(0);

  await search(page, GLOB.query);
  await expect(rows(page)).toHaveCount(GLOB.artifacts.length, { timeout: 30_000 });
  for (const a of GLOB.artifacts) await expect(page.locator(rowOf(a))).toHaveCount(1);
  const before = page.url();

  // A pathological pattern (too many wildcards, too few letters): refused with a position.
  const bad = `~${"*a".repeat(5)}`;
  await search(page, bad);
  const refused = page.getByTestId("search-refused");
  await expect(refused).toContainText("at character");
  await expect(refused).not.toContainText(bad);
  expect(page.url()).toBe(before);
  await shot(page, "rp04-03-syntax-refusal");
});

test("save, reload with s=, breadcrumb; revoke the OCR derivative; another case's run; no text kept", async ({ page, request }) => {
  await page.goto(`/case/${caseId}#evidence`);
  await expect(box(page)).toBeVisible({ timeout: 30_000 });
  await search(page, PHRASE.query);
  await expect(rows(page)).toHaveCount(PHRASE.artifacts.length, { timeout: 30_000 });
  await page.getByRole("button", { name: "Saved", exact: true }).click();
  await page.getByRole("button", { name: "Save this search" }).click();
  await expect(page).toHaveURL(/sq=[0-9a-f]{32}/);

  // Reload: the run is read back from case storage by its id; the box shows its query again.
  await page.reload();
  await expect(page.getByTestId("search-breadcrumb")).toContainText(`${PHRASE.n_hits} matches`, { timeout: 30_000 });
  await expect(box(page)).toHaveValue(PHRASE.query);
  await expect(rows(page)).toHaveCount(PHRASE.artifacts.length, { timeout: 30_000 });
  await page.getByRole("button", { name: "Saved", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "Saved queries" }).getByRole("button", { name: PHRASE.query })).toBeVisible();
  await page.keyboard.press("Escape");

  // Other tabs say the search applies to Evidence.
  await page.getByRole("tab", { name: "Timeline", exact: true }).click();
  await expect(page.getByTestId("search-applies")).toBeVisible();
  await page.getByRole("button", { name: "Show the results" }).click();

  // Revoke the OCR derivative from its hit: the image hit leaves the list.
  const ocr = PHRASE.hits.find((x) => x.match_source === OCR_SOURCE)!;
  await page.locator(rowOf(ocr)).click();
  await page.getByRole("button", { name: "Revoke this OCR derivative" }).click();
  await page.getByRole("button", { name: "Revoke", exact: true }).click();
  await expect(page.locator(rowOf(ocr))).toHaveCount(0, { timeout: 30_000 });
  await expect(rows(page)).toHaveCount(PHRASE.artifacts.length - 1);
  const history = (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json()).events as { event: string }[];
  expect(history.some((x) => x.event === "derivative_revoked")).toBe(true);

  // A second case's run id in this case's URL is refused.
  const other = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Other (synthetic)" } });
  const otherId: string = (await other.json()).case_id;
  const e1 = DEMO_EXP.exhibits.E1!;
  await request.post(`${LIVE_API}/v1/cases/${otherId}/files`, {
    multipart: { file_id: "E1", file: { name: e1.filename, mimeType: e1.media_type, buffer: readFileSync(join(DEMO, e1.filename)) } },
  });
  const theirs = (await (await request.post(`${LIVE_API}/v1/cases/${otherId}/search`, { data: { query: GLOB.query } })).json()).search_id as string;
  await page.goto(`/case/${caseId}#evidence?s=${theirs}`);
  await expect(page.getByTestId("search-run-refused")).toContainText("belongs to another case", { timeout: 30_000 });
  await expect(page.locator('[data-state="search"]')).toContainText("This search belongs to another case.");

  // No query text in the URL, the browser's storage, or any history entry.
  await noTextOutsideTheCase(page);
  for (let i = 0; i < 6; i++) {
    const back = await page.goBack().catch(() => null);
    if (!back) break;
    await noTextOutsideTheCase(page);
  }
});
