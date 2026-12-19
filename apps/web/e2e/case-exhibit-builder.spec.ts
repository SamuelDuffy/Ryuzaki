// RP09: exhibit builder and offline review package, against the REAL API
// (scripts/e2e_live_api.py). The case is the synthetic Harbour Dispatch demo (harbour_demo E1-E6)
// plus harbour_mixed (E7 PNG with its OCR sidecar, E8 door log, E9 unsupported, E10 chat).
// Planted terms and message text are read from the fixtures, never written here.
// The package is checked with the offline verifier (`python -m textstyle_api.exhibit_verify`) and
// its viewer is reopened from disk with the network off. With RP_GALLERY=<dir> it writes
// screenshots.
import { execFileSync } from "node:child_process";
import { cpSync, mkdtempSync, readFileSync, readdirSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API, LIVE_API_DIR } from "./liveApi";
import { FIX } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 240_000 });

type Exhibit = { filename: string; media_type: string; mapping?: Record<string, string> | null };
type MixedExhibit = Exhibit & { reader: string; intended_type: string; declaration?: object };
const ROOT = join(__dirname, "..", "..", "..");
const DEMO = join(FIX, "harbour_demo");
const MIXED = join(FIX, "harbour_mixed");
const DEMO_EXP = JSON.parse(readFileSync(join(DEMO, "expected.json"), "utf8")) as { exhibits: Record<string, Exhibit> };
const MIXED_EXP = JSON.parse(readFileSync(join(MIXED, "expected.json"), "utf8")) as { exhibits: Record<string, MixedExhibit> };
const SX = JSON.parse(readFileSync(join(MIXED, "search_expected.json"), "utf8")) as {
  queries: Record<string, { query: string; n_artifacts_hit: number }>;
  derivative_text: { text: string };
};
const QUERY = SX.queries["S1-literal"]!.query;
const N_HITS = SX.queries["S1-literal"]!.n_artifacts_hit;
const E10_TEXT = (JSON.parse(readFileSync(join(MIXED, "E10-dispatch-notes.json"), "utf8")) as { messages: { content: string }[] }).messages.map(
  (m) => m.content,
);
const NOTE = "Synthetic note: the door record matches the dispatch.";
const GALLERY = process.env.RP_GALLERY;

async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  await page.waitForTimeout(200);
  await page.screenshot({ path: join(GALLERY, `${name}.png`), fullPage: false });
}

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Harbour exhibit (synthetic)" } });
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
  // The E7 OCR derivative, approved, so the image is a search hit too.
  const e7 = (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/artifacts?file_id=E7&limit=10`)).json()).rows[0];
  const d = await request.post(`${LIVE_API}/v1/cases/${caseId}/artifacts/derivatives`, {
    multipart: { ref: JSON.stringify(e7.ref), file: { name: "sidecar.json", mimeType: "application/json", buffer: readFileSync(join(MIXED, "E7-ocr.json")) } },
  });
  expect(d.status()).toBe(201);
  expect((await request.post(`${LIVE_API}/v1/cases/${caseId}/artifacts/derivatives/${(await d.json()).derivative_id}/approve`)).status()).toBe(200);
  // A note on the E8 door record (examiner text: left out unless opted in).
  // E8 record 3 by its locator: RP11 sorts dated records by time, so list position differs.
  const e8 = ((await (await request.get(`${LIVE_API}/v1/cases/${caseId}/artifacts?file_id=E8&kind=record&limit=200`)).json()).rows as { ref: { locator: { record_index?: number } } }[]).find((r) => r.ref.locator.record_index === 3)!;
  expect((await request.post(`${LIVE_API}/v1/cases/${caseId}/review/notes`, { data: { anchor: { ref: e8.ref }, body: NOTE } })).ok()).toBe(true);
  return caseId;
}

const verify = (args: string[]) => {
  try {
    return { code: 0, out: execFileSync("uv", ["run", "--frozen", "--offline", "python", "-m", "textstyle_api.exhibit_verify", ...args], { cwd: ROOT, encoding: "utf8" }) };
  } catch (err) {
    const e = err as { status: number; stdout: string };
    return { code: e.status, out: e.stdout };
  }
};

function filesUnder(dir: string): string[] {
  return readdirSync(dir).flatMap((n) => (statSync(join(dir, n)).isDirectory() ? filesUnder(join(dir, n)).map((x) => `${n}/${x}`) : [n]));
}

let caseId = "";
let searchId = "";
const work = mkdtempSync(join(tmpdir(), "rp09-"));
let zip = "";
let manifestSha = "";

test.beforeAll(async ({ request }) => {
  caseId = await seed(request);
  searchId = (await (await request.post(`${LIVE_API}/v1/cases/${caseId}/search`, { data: { query: QUERY } })).json()).search_id as string;
});

test("build an exhibit from the selected search hits: bookmarks, toggles, exclusions, Create package", async ({ page, request }) => {
  await page.goto(`/case/${caseId}#evidence?s=${searchId}`);
  const boxes = page.getByRole("checkbox", { name: /^Select E\d+ / });
  await expect(boxes).toHaveCount(N_HITS, { timeout: 30_000 });
  for (const b of await boxes.all()) await b.check();
  const bar = page.getByRole("group", { name: "Review selection" });
  await expect(page.getByTestId("review-count")).toHaveText(`${N_HITS} selected`);
  // Bookmarks made here keep the run's breadcrumb (RP05), then the selection becomes an exhibit.
  await bar.getByRole("button", { name: "Bookmark", exact: true }).click();
  await expect(page.getByTestId("review-status")).toContainText("bookmarked");
  await bar.getByRole("button", { name: "Build exhibit" }).click();

  const builder = page.getByTestId("exhibit-builder");
  await expect(builder.getByRole("heading", { name: "Build exhibit" })).toBeFocused();
  const rows = builder.getByRole("table", { name: "Exhibit items" }).locator("tbody tr");
  await expect(rows).toHaveCount(N_HITS);
  await expect(rows.filter({ hasText: "E8" })).toContainText("Search");
  await expect(rows.filter({ hasText: "E8" })).toContainText("bookmarked");
  // Nothing beyond metadata is ticked by default; the excluded preview says what is left out.
  await expect(builder.getByRole("checkbox", { checked: true })).toHaveCount(0);
  const excluded = builder.getByRole("table", { name: "Excluded from this package" });
  await expect(excluded).toContainText("Message text");
  await expect(excluded).toContainText("Note text");
  await expect(excluded).toContainText("Search query text");
  await expect(excluded.locator("tr", { hasText: "Original bytes" })).toContainText(String(N_HITS));
  // Tick the image original and its preview; a message original warns that it holds text.
  await builder.getByRole("checkbox", { name: /Include the original of item \d+ \(E7\)/ }).check();
  await builder.getByRole("checkbox", { name: /Include the preview of item \d+ \(E7\)/ }).check();
  await expect(excluded.locator("tr", { hasText: "Original bytes" })).toContainText(String(N_HITS - 1));
  const e10 = builder.getByRole("checkbox", { name: /Include the original of item \d+ \(E10\)/ }).first();
  await e10.check();
  await expect(builder.getByRole("note")).toContainText("hold message text");
  await e10.uncheck();
  await expect(builder.getByRole("note")).toHaveCount(0);
  await builder.getByRole("checkbox", { name: "Coverage of this selection" }).check();
  await shot(page, "RP09-builder");
  // The page never scrolls sideways at 1280 px.
  await page.setViewportSize({ width: 1280, height: 900 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.setViewportSize({ width: 1440, height: 900 });

  const download = page.waitForEvent("download");
  await builder.getByRole("button", { name: "Create package" }).click();
  const file = await download;
  expect(file.suggestedFilename()).toMatch(new RegExp(`^ryuzaki-exhibit-${caseId.slice(0, 8)}-[0-9a-f]{12}\\.zip$`));
  zip = join(work, file.suggestedFilename());
  await file.saveAs(zip);
  await expect(page.getByRole("status").filter({ hasText: "Exhibit package created" })).toContainText(/Offline check passed \(\d+ of \d+\)\. No message text\./);
  await expect(builder).toHaveCount(0);

  // Recorded in the case history with the manifest hash (no text).
  const hist = (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json()).events as Record<string, unknown>[];
  const ev = hist.filter((e) => e.event === "exhibit_package_created").at(-1)!;
  expect(ev).toMatchObject({ n_items: N_HITS, n_originals: 1, n_previews: 1, contains_message_text: false, package_includes: [] });
  manifestSha = ev.export_sha256 as string;
  expect(file.suggestedFilename()).toContain(manifestSha.slice(0, 12));
  const raw = JSON.stringify(hist);
  expect(raw).not.toContain(QUERY);
  expect(raw).not.toContain(NOTE);
});

test("the package verifies offline, reopens with the network off, and a tampered file fails", async ({ browser }) => {
  expect(zip).not.toBe("");
  const dir = join(work, "open");
  const ok = verify([zip, "--expect-manifest-sha256", manifestSha, "--extract", dir]);
  expect(ok.code, ok.out).toBe(0);
  expect(JSON.parse(ok.out).ok).toBe(true);

  // No message text, note text or query text anywhere in the package (only E7 bytes were ticked).
  const files = filesUnder(dir);
  expect(files).toEqual(expect.arrayContaining(["manifest.json", "viewer.html", "SHA256SUMS"]));
  expect(files.some((f) => f.startsWith("originals/E7-"))).toBe(true);
  expect(files.some((f) => f.startsWith("derivatives/E7-preview-"))).toBe(true);
  const blob = files.map((f) => readFileSync(join(dir, f)).toString("utf8")).join("\n");
  for (const t of [...E10_TEXT, NOTE, QUERY, ...SX.derivative_text.text.split(" ")]) expect(blob).not.toContain(t);
  const manifest = JSON.parse(readFileSync(join(dir, "manifest.json"), "utf8")) as {
    items: { ref: { file_id: string }; review: { breadcrumb: { search_id: string; rank: number | null; query: string | null } | null } }[];
  };

  // Reopen the viewer from disk with the network off: identical content, no request leaves.
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  await ctx.setOffline(true);
  const requests: string[] = [];
  ctx.on("request", (r) => requests.push(r.url()));
  const v = await ctx.newPage();
  await v.goto(`file://${join(dir, "viewer.html")}`);
  await expect(v.getByRole("heading", { name: "Exhibit package", level: 1 })).toBeVisible();
  await expect(v.getByTestId("manifest-sha256")).toHaveText(manifestSha);
  await expect(v.getByRole("table", { name: "Exhibit items" }).locator("tbody tr")).toHaveCount(N_HITS);
  await expect(v.getByText("This package holds no message text.")).toBeVisible();
  const imgs = v.locator("figure img");
  await expect(imgs).toHaveCount(2);
  for (const img of await imgs.all()) expect(await img.evaluate((x) => (x as HTMLImageElement).naturalWidth)).toBeGreaterThan(0);
  await expect(v.locator("figcaption", { hasText: "preview (not the original)" })).toHaveCount(1);
  await expect(v.locator("figcaption", { hasText: "Original exhibit bytes" })).toHaveCount(1);
  await expect(v.locator("script")).toHaveCount(0);
  expect(v.url().startsWith("file://")).toBe(true);
  expect(requests.filter((u) => !u.startsWith("file://") && !u.startsWith("data:"))).toEqual([]);
  expect(await v.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
  if (GALLERY) {
    await v.screenshot({ path: join(GALLERY, "RP09-offline-viewer.png") });
    await v.locator("figure").first().scrollIntoViewIfNeeded();
    await v.screenshot({ path: join(GALLERY, "RP09-offline-viewer-image.png") });
  }
  // Reopened again: the same bytes give the same page text.
  const first = await v.locator("main").innerText();
  await v.reload();
  expect(await v.locator("main").innerText()).toBe(first);
  await ctx.close();

  // A changed derivative fails verification and is named.
  const bad = join(work, "tampered");
  cpSync(dir, bad, { recursive: true });
  const derivative = filesUnder(bad).find((f) => f.startsWith("derivatives/"))!;
  const bytes = readFileSync(join(bad, derivative));
  const mid = bytes.length >> 1;
  bytes.writeUInt8(bytes.readUInt8(mid) ^ 1, mid);
  writeFileSync(join(bad, derivative), bytes);
  const fail = verify([bad, "--expect-manifest-sha256", manifestSha]);
  expect(fail.code).toBe(1);
  expect(fail.out).toContain(`changed: ${derivative}`);

  // The breadcrumb (query left out) names the run that found each bookmarked hit.
  const crumbs = manifest.items.map((it) => it.review.breadcrumb);
  expect(crumbs.every((c) => c?.search_id === searchId && c.query === null && (c.rank ?? 0) >= 1)).toBe(true);
});

test("selections reproduce from breadcrumbs, and the Export area opens the builder for the current item", async ({ page, request }) => {
  const dir = join(work, "open");
  const manifest = JSON.parse(readFileSync(join(dir, "manifest.json"), "utf8")) as {
    items: { artifact_id: string; review: { breadcrumb: { search_id: string; rank: number } } }[];
  };
  // The run named by the breadcrumb lists every item again, each at its recorded rank.
  const run = (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/search/runs/${manifest.items[0]!.review.breadcrumb.search_id}`)).json()) as {
    status: string;
    hits: { artifact_id: string }[];
  };
  expect(run.status).toBe("current");
  const order = [...new Set(run.hits.map((h) => h.artifact_id))];
  for (const it of manifest.items) expect(order[it.review.breadcrumb.rank - 1]).toBe(it.artifact_id);
  await page.goto(`/case/${caseId}#evidence?s=${manifest.items[0]!.review.breadcrumb.search_id}`);
  await expect(page.getByRole("checkbox", { name: /^Select E\d+ / })).toHaveCount(manifest.items.length, { timeout: 30_000 });

  // The Export area: the current item (no selection) becomes a one-item exhibit.
  await page.locator('[data-artifact="E8:r3"]').click();
  await page.getByRole("button", { name: "Build exhibit" }).last().click();
  const builder = page.getByTestId("exhibit-builder");
  await expect(builder.getByRole("table", { name: "Exhibit items" }).locator("tbody tr")).toHaveCount(1);
  await expect(builder.getByRole("table", { name: "Exhibit items" })).toContainText("Record 3");
  await page.keyboard.press("Escape");
  await expect(builder).toHaveCount(0);

});

// RP09 with RP10: approved redacted copies are an include option beside Original and Preview.
test("redacted copies: offered when approved, checks re-run at build (a failure blocks), labelled, secret-free, verified, viewer shows them", async ({ page, request, browser }) => {
  const api = `${LIVE_API}/v1/cases/${caseId}`;
  const E7_OCR = JSON.parse(readFileSync(join(MIXED, "E7-ocr.json"), "utf8")) as { words: { polygon: { x: number; y: number }[] }[] };
  const rowOf = async (fileId: string, pick: (r: { kind: string; ref: { locator: Record<string, number> } }) => boolean) =>
    (await (await request.get(`${api}/artifacts?file_id=${fileId}&limit=200`)).json()).rows.find(pick) as { artifact_id: string; ref: object };
  const view = async (ref: object) => (await (await request.post(`${api}/artifacts/view`, { data: { ref } })).json()).message as { text: string; view_sha256: string };
  const make = async (body: object) => {
    const r = await request.post(`${api}/redactions`, { data: body });
    expect(r.status(), await r.text()).toBe(201);
    const red = await r.json();
    expect(red.report.passed).toBe(true);
    const id = red.derivative.derivative_id as string;
    expect((await request.post(`${api}/artifacts/derivatives/${id}/approve`)).status()).toBe(200);
    return id;
  };
  // The secret in each hit of the search: "Skerrin" in two E10 messages, the E8 note field, the E7 word.
  const m5 = await rowOf("E10", (r) => r.kind === "message" && r.ref.locator.row_index === 5);
  const m1 = await rowOf("E10", (r) => r.kind === "message" && r.ref.locator.row_index === 1);
  const rec = await rowOf("E8", (r) => r.kind === "record" && r.ref.locator.record_index === 3);
  const img = await rowOf("E7", () => true);
  const span = async (ref: object, start: number, end: number) => {
    const v = await view(ref);
    expect(v.text.slice(start, end).toLowerCase()).toBe(QUERY.toLowerCase());
    return { view_sha256: v.view_sha256, start, end };
  };
  await make({ ref: m5.ref, spans: [await span(m5.ref, 12, 19)] });
  const text1 = await make({ ref: m1.ref, spans: [await span(m1.ref, 38, 45)] });
  await make({ ref: rec.ref, fields: ["note"] });
  await make({ ref: img.ref, regions: [{ points: E7_OCR.words[0]!.polygon }] });
  // text1 is weakened after approval, so its checks fail again when the package is built.
  const meta = join(LIVE_API_DIR, "cases", caseId, "derivatives", `${text1}.redaction.json`);
  const raw = JSON.parse(readFileSync(meta, "utf8")) as { instructions: { spans: unknown[] } };
  raw.instructions.spans = [];
  writeFileSync(meta, JSON.stringify(raw));

  await page.goto(`/case/${caseId}#evidence?s=${searchId}`);
  const boxes = page.getByRole("checkbox", { name: /^Select E\d+ / });
  await expect(boxes).toHaveCount(N_HITS, { timeout: 30_000 });
  for (const b of await boxes.all()) await b.check();
  await page.getByRole("group", { name: "Review selection" }).getByRole("button", { name: "Build exhibit" }).click();
  const builder = page.getByTestId("exhibit-builder");
  const table = builder.getByRole("table", { name: "Exhibit items" });
  await expect(table.getByRole("columnheader", { name: "Redacted copy" })).toBeVisible();
  const offered = builder.getByTestId("include-redacted");
  await expect(offered).toHaveCount(4);
  await expect(builder.getByText("redacted copy — not the original")).toHaveCount(4);
  await expect(builder.getByRole("checkbox", { checked: true })).toHaveCount(0);
  for (const b of await offered.all()) await b.check();
  await expect(builder.getByRole("note").filter({ hasText: "4 redacted copies" })).toContainText("a failed check stops the build");
  await shot(page, "RP10-builder-redacted");

  // The checks run again at build: the weakened copy blocks the package, with its reason.
  await builder.getByRole("button", { name: "Create package" }).click();
  await expect(builder.getByRole("alert")).toContainText(`${text1.slice(0, 12)} was not included`);
  await expect(builder.getByRole("alert")).toContainText("leakage checks failed");
  const built = (await (await request.get(`${api}/history`)).json()).events.filter((e: { event: string }) => e.event === "exhibit_package_created");
  expect(built.length).toBe(1); // only the first package; the blocked build recorded nothing

  // Untick it: the other three copies go in, in place of their originals.
  await builder.getByRole("checkbox", { name: /Include the redacted copy of item \d+ \(E10, message\)/ }).first().uncheck();
  await expect(builder.getByRole("checkbox", { checked: true })).toHaveCount(3);
  const download = page.waitForEvent("download");
  await builder.getByRole("button", { name: "Create package" }).click();
  const file = await download;
  const redactedZip = join(work, `redacted-${file.suggestedFilename()}`);
  await file.saveAs(redactedZip);
  await expect(page.getByRole("status").filter({ hasText: "Exhibit package created" })).toContainText("Offline check passed");
  const ev = ((await (await request.get(`${api}/history`)).json()).events as Record<string, unknown>[]).filter((e) => e.event === "exhibit_package_created").at(-1)!;
  expect(ev).toMatchObject({ n_redacted: 3, n_originals: 0, contains_message_text: false });

  // Verified offline with the recorded hash; the planted secret is in no file.
  const dir = join(work, "redacted-open");
  const ok = verify([redactedZip, "--expect-manifest-sha256", ev.export_sha256 as string, "--extract", dir]);
  expect(ok.code, ok.out).toBe(0);
  const checks = (JSON.parse(ok.out) as { checks: { name: string; ok: boolean }[] }).checks;
  expect(checks.find((c) => c.name === "redacted")?.ok).toBe(true);
  const files = filesUnder(dir);
  expect(files.filter((f) => f.startsWith("originals/"))).toEqual([]);
  expect(files.filter((f) => f.startsWith("derivatives/") && f.includes("-redacted-"))).toHaveLength(6);
  for (const f of files) {
    const bytes = readFileSync(join(dir, f)).toString("latin1").toLowerCase();
    expect(bytes, f).not.toContain(QUERY.toLowerCase());
  }
  // The offline viewer shows the copies, labelled, and never the original.
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  await ctx.setOffline(true);
  const v = await ctx.newPage();
  await v.goto(`file://${join(dir, "viewer.html")}`);
  await expect(v.getByRole("heading", { name: "Redacted copy — not the original" })).toHaveCount(3);
  await expect(v.locator("pre", { hasText: "[REDACTED]" })).toHaveCount(2);
  await expect(v.locator("figure img")).toHaveCount(1);
  await expect(v.getByText("Made from")).toHaveCount(3);
  await expect(v.locator("figcaption", { hasText: "Original exhibit bytes" })).toHaveCount(0);
  await expect(v.locator("script")).toHaveCount(0);
  expect(await v.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
  if (GALLERY) await v.screenshot({ path: join(GALLERY, "RP10-viewer-redacted.png") });
  await ctx.close();
});
