// Full-site review: one cross-module walkthrough of the whole website against the REAL API
// (scripts/e2e_live_api.py), on one large synthetic case. The case is the Harbour Dispatch demo
// with its mixed exhibits (E1-E10, as `seed_demo_case.py --mixed`) plus the fixtures for
// locations (E11-E12), plane measurement (E13), cell sectors (E14-E15), clocks (E16-E18) and
// video timing (E19-E26), relabelled after E10. SYNTHETIC ONLY.
//   1. every page at 1280, 1440 and 1920 px: a heading, no sideways scroll, no console error;
//   2. every case tab at the three widths, with the layout regressions fixed in this review;
//   3. the flows: header search, review states and bookmarks, export, exhibit builder (offline
//      package), redaction, intake queue, keyboard-only tabs;
//   4. empty, error and gone states;
//   5. a blinded review session, last (it holds the case until it ends).
// With REVIEW_GALLERY=<folder> it also writes screenshots and merges them into manifest.json
// ([{file, page, state, caption}]).
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Locator, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, tab } from "./caseWorkspace";

test.describe.configure({ mode: "serial", timeout: 420_000 });
test.use({ viewport: { width: 1440, height: 900 } });

const WIDTHS = [1280, 1440, 1920] as const;
const NAME = "Harbour Dispatch review (synthetic)";
type Part = string | { name: string; mimeType: string; buffer: Buffer };
const json = (p: string) => JSON.parse(readFileSync(p, "utf8"));
const file = (dir: string, name: string, mimeType: string) => ({ name, mimeType, buffer: readFileSync(join(FIX, dir, name)) });

// ---- the gallery (REVIEW_GALLERY): screenshots and a merged manifest ----
const GALLERY = process.env.REVIEW_GALLERY;
type Shot = { file: string; page: string; state: string; caption: string };
const shots: Shot[] = [];
async function g(page: Page, slug: string, where: string, state: string, caption: string, at?: Locator) {
  if (!GALLERY) return;
  mkdirSync(GALLERY, { recursive: true });
  if (at)
    await at.evaluate((el) => {
      el.scrollIntoView({ block: "start" });
      window.scrollBy(0, -16);
    });
  else await page.evaluate(() => window.scrollTo(0, 0));
  await page.waitForTimeout(300);
  const name = `walk-${slug}.png`;
  await page.screenshot({ path: join(GALLERY, name) });
  shots.push({ file: name, page: where, state, caption });
}
test.afterAll(() => {
  if (!GALLERY) return;
  const path = join(GALLERY, "manifest.json");
  const old: Shot[] = existsSync(path) ? JSON.parse(readFileSync(path, "utf8")) : [];
  const mine = new Set(shots.map((s) => s.file));
  const all = [...old.filter((s) => !mine.has(s.file)), ...shots].sort((a, b) => a.file.localeCompare(b.file));
  writeFileSync(path, `${JSON.stringify(all, null, 2)}\n`);
});

/** Console errors and failed API calls, except those a step expects. */
function watch(page: Page) {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(`page error: ${e.message}`));
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(`console: ${m.text()}`);
  });
  return errors;
}
const noSideways = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);

// ---- seeding (the API routes the seed script and the module specs use) ----
async function post(request: APIRequestContext, caseId: string, route: string, multipart: Record<string, Part>) {
  const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/${route}`, { multipart });
  expect(r.status(), `${route} ${String(multipart.file_id)}`).toBe(201);
}

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: NAME } });
  const caseId: string = (await made.json()).case_id;
  const demo = json(join(FIX, "harbour_demo", "expected.json")).exhibits as Record<string, { filename: string; media_type: string; mapping: object | null }>;
  for (const [id, x] of Object.entries(demo)) {
    const m: Record<string, Part> = { file_id: id, file: file("harbour_demo", x.filename, x.media_type) };
    if (x.mapping) Object.assign(m, { mapping: JSON.stringify(x.mapping), mapping_source: "examiner" });
    await post(request, caseId, "files", m);
  }
  const mixed = json(join(FIX, "harbour_mixed", "expected.json")).exhibits as Record<string, { filename: string; media_type: string; intended_type: string; reader: string; declaration?: object }>;
  for (const [id, x] of Object.entries(mixed)) {
    const m: Record<string, Part> = { file_id: id, file: file("harbour_mixed", x.filename, x.media_type) };
    if (x.intended_type === "message") await post(request, caseId, "files", m);
    else await post(request, caseId, "exhibits", { ...m, reader: x.reader, ...(x.declaration ? { declaration: JSON.stringify(x.declaration) } : {}) });
  }
  const loc = json(join(FIX, "harbour_locations", "expected.json")).exhibits;
  await post(request, caseId, "exhibits", { file_id: "E11", reader: "location_csv", file: file("harbour_locations", loc.E11.filename, "text/csv") });
  await post(request, caseId, "exhibits", { file_id: "E12", reader: "image_png", file: file("harbour_locations", loc.E12.filename, "image/png") });
  const plane = json(join(FIX, "plane_measure", "expected.json")).image.filename as string;
  await post(request, caseId, "exhibits", { file_id: "E13", file: file("plane_measure", plane, "image/png") });
  const sec = json(join(FIX, "sectors_harbour", "declarations.json")).exhibits;
  for (const [from, to] of [["E1", "E14"], ["E2", "E15"]] as const)
    await post(request, caseId, "exhibits", { file_id: to, reader: "device_log_csv", declaration: JSON.stringify(sec[from].declaration), file: file("sectors_harbour", sec[from].filename, "text/csv") });
  const clk = json(join(FIX, "clocks_harbour", "declarations.json")).logs;
  for (const [from, to] of [["E7", "E16"], ["E8", "E17"], ["E9", "E18"]] as const)
    await post(request, caseId, "device-logs", { file_id: to, declaration: JSON.stringify(clk[from].declaration), file: file("clocks_harbour", clk[from].filename, "text/csv") });
  const relabel = (id: string) => `E${Number(id.slice(1)) + 18}`;
  for (const x of json(join(FIX, "video_timing", "expected.json")).exhibits as { file_id: string; filename: string; declaration: Record<string, string> | null }[]) {
    const m: Record<string, Part> = { file_id: relabel(x.file_id), file: file("video_timing", x.filename, "video/mp4") };
    if (x.declaration) Object.assign(m, { reader: "mp4_timing", declaration: JSON.stringify(Object.fromEntries(Object.entries(x.declaration).map(([k, v]) => [k, relabel(v)]))) });
    await post(request, caseId, "exhibits", m);
  }
  return caseId;
}

let caseId = "";
test.beforeAll(async ({ request }) => {
  caseId = await seed(request);
});

async function openCase(page: Page, hash = "") {
  await page.goto(`/case/${caseId}${hash}`);
  await expect(page.getByRole("heading", { level: 1, name: NAME })).toBeVisible({ timeout: 30_000 });
}

test("every page: a heading, one navigation, no sideways scroll and no console error", async ({ page }) => {
  const errors = watch(page);
  const pages: [string, string | RegExp][] = [
    ["/", "Cases"],
    ["/compare", /consistent with/],
    ["/settings", "Preferences"],
    ["/research", "Research workbench"],
    ["/research/compare", "Compare"],
    ["/research/errors", "Error explorer"],
    ["/research/failures", /Method failures/],
    ["/research/precedents", "Precedents"],
    ["/research/run", "Run dashboard"],
    ["/about", /compares writing style/],
  ];
  for (const w of WIDTHS) {
    await page.setViewportSize({ width: w, height: 900 });
    for (const [url, h1] of pages) {
      await page.goto(url);
      await expect(page.getByRole("heading", { level: 1 }).first(), url).toHaveText(h1, { timeout: 30_000 });
      const nav = page.getByRole("navigation", { name: "Global" });
      for (const n of ["Cases", "Processing", "Settings"]) await expect(nav.getByRole("link", { name: n, exact: true })).toBeVisible();
      expect(await noSideways(page), `${url} at ${w}`).toBe(true);
      if (w === 1440) await g(page, url === "/" ? "page-home" : `page${url.replace(/\//g, "-")}`, url, "loaded", `The ${url} page at 1440 px, loaded with the review case present.`);
    }
  }
  // Experimental research surfaces stay labelled.
  await page.goto("/research/failures");
  await expect(page.getByRole("heading", { level: 1 })).toContainText(/experimental/i);
  // The run dashboard without a run still names the page (it had no heading).
  await page.goto("/research/run");
  await expect(page.getByRole("heading", { level: 1, name: "Run dashboard" })).toBeVisible();
  // Method failures: sentence-case filter labels; a record id stays on one line.
  await page.goto("/research/failures");
  await expect(page.locator("label").filter({ hasText: /^Message length/ })).toHaveCount(1, { timeout: 30_000 });
  const id = page.locator("tbody th[scope=row]").first();
  await expect(id).toBeVisible();
  expect(await id.evaluate((el) => getComputedStyle(el).whiteSpace)).toBe("nowrap");
  // The case list counts every exhibit, message files as secondary detail (owner review). /case
  // now redirects to Cases on the home page.
  await page.goto("/case");
  await expect(page).toHaveURL(/\/$/);
  const caseRow = page.getByTestId("cases-table").getByRole("row", { name: new RegExp(NAME.replace(/[()]/g, "\\$&")) });
  await expect(page.getByTestId("cases-table").getByRole("columnheader", { name: /Exhibits/ })).toBeVisible();
  // Every exhibit (26), with the message files as secondary detail (7).
  await expect(caseRow.locator("td").nth(1)).toHaveText("267 message");
  expect(errors).toEqual([]);
});

test("every case tab at 1280, 1440 and 1920 px, with the layout fixes of this review", async ({ page }) => {
  const errors = watch(page);
  await openCase(page);
  // Overview counts every exhibit; the message files say what they are and where the rest are.
  const tiles = page.getByRole("list", { name: "Work done on this case" });
  await expect(tiles.getByText("Exhibits", { exact: true })).toBeVisible({ timeout: 30_000 });
  await expect(tiles.locator("li").first()).toContainText("26");
  // The overview lists every exhibit, message or not (the comparison map moved to Analysis >
  // Authorship).
  await expect(page.getByRole("heading", { name: "Exhibits", exact: true })).toBeVisible();
  await expect(page.getByTestId("overview-exhibits").locator("tbody tr")).toHaveCount(26);
  await g(page, "overview", "Case · Overview", "loaded", "The case overview counts all 26 exhibits and lists them.");
  await tab(page, "Authorship").click();
  await expect(page.getByRole("heading", { name: "Comparison map" })).toBeVisible();
  await tab(page, "Evidence").click();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");

  const tabs = ["Overview", "Evidence", "Timeline", "Communications", "Content reuse", "Writing characteristics", "Style change"];
  for (const w of WIDTHS) {
    await page.setViewportSize({ width: w, height: 900 });
    for (const t of tabs) {
      await tab(page, t).click();
      await expect(page.locator("main#main")).toBeVisible();
      await page.waitForTimeout(400);
      expect(await noSideways(page), `${t} at ${w}`).toBe(true);
    }
  }

  // Evidence at 1280: every column of the mixed table in view (Notes was behind a sideways scroll).
  await page.setViewportSize({ width: 1280, height: 900 });
  await tab(page, "Evidence").click();
  const scroll = page.locator("[data-scroll]").first();
  await expect(scroll.locator("tbody tr[data-artifact], tbody tr[data-ref]").first()).toBeVisible({ timeout: 30_000 });
  for (const s of await page.locator("[data-scroll]").all()) expect(await s.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  await g(page, "evidence-1280", "Case · Evidence", "1280 px", "The Evidence table at 1280 px keeps every column, Notes included, without a sideways scroll.", page.getByRole("heading", { name: "Scope" }));

  // The sidebar names every exhibit by its file, and every tag has one width.
  const exhibits = page.getByTestId("scope-bar").getByRole("group", { name: "Exhibits" });
  await expect(exhibits.getByRole("checkbox", { name: "E7 E7-gate-camera.png", exact: true })).toBeVisible({ timeout: 30_000 });
  await expect(exhibits).toContainText("PNG image · 320 × 240 px");
  await expect(exhibits.getByRole("checkbox", { name: "E19 original-vfr.mp4", exact: true })).toBeVisible();
  const tagLeft = async (id: string) => (await exhibits.locator("label", { has: page.getByRole("checkbox", { name: new RegExp(`^${id} `) }) }).locator("span").nth(0).boundingBox())!.x;
  const nameX = async (id: string) =>
    exhibits.locator("label", { has: page.getByRole("checkbox", { name: new RegExp(`^${id} `) }) }).locator("span").nth(2).evaluate((el) => el.getBoundingClientRect().x);
  expect(Math.abs((await nameX("E1")) - (await nameX("E10")))).toBeLessThan(1);
  expect(Math.abs((await tagLeft("E1")) - (await tagLeft("E10")))).toBeLessThan(1);

  // Map view at 1280: the point table keeps its tags and items whole.
  await page.getByRole("button", { name: "Map", exact: true }).click();
  const points = page.getByRole("table", { name: "Location points" });
  await expect(points).toBeVisible({ timeout: 30_000 });
  const first = points.locator("tbody tr").first().locator("td").first();
  // One line each for the tag and the item ("E1 / 1" and "reco / rd 0" before).
  for (const span of await first.locator("span").all()) expect((await span.boundingBox())!.height).toBeLessThan(24);
  expect(await points.evaluate((el) => el.parentElement!.scrollWidth <= el.parentElement!.clientWidth + 1)).toBe(true);
  await g(page, "map-1280", "Case · Evidence · Map", "1280 px", "The location point table at 1280 px with whole exhibit tags and coordinates wrapped at the comma.", points);
  await page.getByRole("button", { name: "Gallery", exact: true }).click();
  await expect(page.getByText(/^3 images/)).toBeVisible({ timeout: 30_000 });
  await g(page, "gallery", "Case · Evidence · Gallery", "loaded", "The media gallery with the three images of the review case.");
  await page.getByRole("button", { name: "Table", exact: true }).click();

  // Timeline at 1280: heatmap digits at their authored size; the event form inside its card.
  await tab(page, "Timeline").click();
  const cell = page.getByRole("table", { name: /^Records by weekday and hour/ }).locator("button").first();
  await expect(cell).toBeVisible({ timeout: 30_000 });
  expect(await cell.evaluate((el) => getComputedStyle(el).fontSize)).toBe("10.5px");
  const card = page.getByTestId("event-compare");
  const cardBox = (await card.boundingBox())!;
  for (const el of await card.locator("form input, form select, form button").all()) {
    const b = (await el.boundingBox())!;
    expect(b.x + b.width).toBeLessThanOrEqual(cardBox.x + cardBox.width + 0.5);
  }
  await expect(page.getByRole("table", { name: "Records in the selection" }).locator("tbody tr").first().locator("td").nth(1)).toHaveText(/^(Message|Record|Image|Video|File)$/);
  await g(page, "timeline-heatmap-1280", "Case · Timeline", "1280 px", "The weekday by hour heatmap and the event comparison form at 1280 px.", page.getByTestId("event-compare"));
  // Clock reconciliation is an Analysis module now; the Timeline links to it once.
  await expect(page.getByTestId("timeline").getByRole("link", { name: "Clock reconciliation" })).toBeVisible();

  // Writing features: an unavailable feature gives its reason, not "– → –".
  await page.setViewportSize({ width: 1440, height: 900 });
  await tab(page, "Writing characteristics").click();
  await expect(page.getByText("Descriptive only", { exact: true })).toBeVisible({ timeout: 30_000 });
  const fw = page.getByRole("row", { name: /fw pronoun/ });
  await expect(fw).toContainText("feature unavailable", { timeout: 60_000 });
  await expect(fw).not.toContainText("→");
  // Style change names the zone on every time field, and stays labelled experimental.
  await tab(page, "Style change").click();
  await expect(page.getByText("Experimental · exploratory", { exact: true })).toBeVisible({ timeout: 30_000 });
  for (const l of ["Scan from (UTC)", "Reference ends (UTC)", "Scan to (UTC)"]) await expect(page.getByLabel(l, { exact: true })).toBeVisible();
  await tab(page, "Content reuse").click();
  await expect(page.getByText("Algorithmic candidate", { exact: true })).toBeVisible({ timeout: 30_000 });
  await tab(page, "Communications").click();
  await expect(page.getByRole("heading", { name: "Contacts and calls" })).toBeVisible({ timeout: 30_000 });
  // Accounts keyed by display name only are marked, in the sidebar and in Contacts (E2 is a
  // Telegram export without user ids; E1's Discord accounts have native ids).
  const acc = page.getByTestId("scope-bar").getByRole("group", { name: "Accounts" });
  await expect(acc.locator("label", { has: page.getByRole("checkbox", { name: "harbour-desk in E2", exact: true }) })).toContainText("name only");
  await expect(acc.locator("label", { has: page.getByRole("checkbox", { name: "harbour-desk in E1", exact: true }) })).not.toContainText("name only");
  const contacts = page.getByTestId("contact");
  await expect(contacts.filter({ hasText: "harbour-desk" }).and(page.locator('[data-file="E2"]'))).toContainText("Display name only");
  await expect(contacts.filter({ hasText: "harbour-desk" }).and(page.locator('[data-file="E1"]'))).not.toContainText("Display name only");
  await g(page, "communications", "Case · Communications", "loaded", "Communications with one contact row per exhibit-scoped account, display-name-only accounts marked.");

  // One time rule for location points in every view: LP-01 (offset) is explicit, LP-04 (no
  // offset) assumed, LP-07 (no time) undated, in the table, the detail pane and the Map.
  await page.goto(`/case/${caseId}#evidence?f=E11`);
  await page.reload();
  const dated = page.getByRole("table", { name: "Evidence in time order" });
  await expect(dated.locator('[data-artifact="E11:r0"]')).toContainText("time with offset", { timeout: 30_000 });
  await expect(dated.locator('[data-artifact="E11:r3"]')).toContainText("no offset: read as UTC (assumed)");
  await expect(dated.locator('[data-artifact="E11:r6"]')).toHaveCount(0);
  await dated.locator('[data-artifact="E11:r3"]').click();
  await expect(page.getByTestId("evidence-detail")).toContainText("read as UTC (assumed)");
  await page.getByRole("button", { name: "Map", exact: true }).click();
  const mapRows = page.getByRole("table", { name: "Location points" });
  await expect(mapRows.locator('tr[data-point="E11:r0"]')).toContainText("13 Mar, 01:36:05", { timeout: 30_000 });
  await expect(mapRows.locator('tr[data-point="E11:r3"]')).toContainText("12 Mar, 21:47:10 (assumed)");
  await expect(mapRows.locator('tr[data-point="E11:r6"]')).toContainText("no UTC time");
  await page.getByRole("button", { name: "Table", exact: true }).click();
  expect(errors).toEqual([]);
});

test("flows: search, review states and bookmarks, export, exhibit package, redaction, intake, keyboard", async ({ page }) => {
  const errors = watch(page);
  await openCase(page, "#evidence");
  // Header search narrows the workspace and leaves a breadcrumb.
  const box = page.getByRole("searchbox", { name: "Search this case" });
  await box.fill("gate");
  await box.press("Enter");
  await expect(page.getByTestId("search-breadcrumb")).toContainText(/\d+ matches in \d+ items/, { timeout: 60_000 });
  await g(page, "search", "Case · header search", "results", "A header search for one word, with its breadcrumb and the narrowed Evidence table.");
  await page.getByRole("button", { name: "Clear", exact: true }).click();
  await expect(page.getByTestId("search-breadcrumb")).toHaveCount(0);

  // Review states and bookmarks on three E1 messages.
  await page.goto(`/case/${caseId}#evidence?f=E1`);
  await page.reload();
  const boxes = page.getByRole("checkbox", { name: /^Select E1 / });
  await expect(boxes.first()).toBeVisible({ timeout: 30_000 });
  for (let i = 0; i < 3; i++) await boxes.nth(i).check();
  const bar = page.getByRole("group", { name: "Review selection" });
  await expect(page.getByTestId("review-count")).toHaveText("3 selected");
  await bar.getByRole("button", { name: "Reviewed", exact: true }).click();
  await expect(page.getByTestId("review-status")).toContainText("marked reviewed", { timeout: 30_000 });
  await bar.getByRole("button", { name: "Bookmark", exact: true }).click();
  await expect(page.getByTestId("review-status")).toContainText("3 of 3 bookmarked", { timeout: 30_000 });
  await g(page, "review-states", "Case · Evidence · review", "3 bookmarked", "Three messages marked reviewed and bookmarked from the review toolbar.");

  // Export selected exports the ticked rows (metadata only), from a panel in the page flow.
  const toggle = page.getByRole("button", { name: "Export selected" });
  await toggle.click();
  const exp = page.getByRole("group", { name: "Export" });
  const listHead = page.getByText("Evidence in time order", { exact: true });
  const expBox = (await exp.boundingBox())!;
  expect(expBox.y + expBox.height).toBeLessThanOrEqual((await listHead.boundingBox())!.y); // pushes the list down
  await exp.getByLabel("Ticked rows (3), metadata only").check();
  await g(page, "export", "Case · Evidence · export", "3 ticked", "The Export panel in the page flow, offering the three ticked rows as metadata.");
  const [dl] = await Promise.all([page.waitForEvent("download"), exp.getByRole("button", { name: "Download" }).click()]);
  const raw = readFileSync((await dl.path())!, "utf8");
  const doc = JSON.parse(raw);
  expect(doc.document.contains_message_text).toBe(false);
  const ticked = doc.document.items[0];
  expect(ticked.kind).toBe("selection");
  expect(ticked.artifacts.map((a: { ref: { file_id: string } }) => a.ref.file_id)).toEqual(["E1", "E1", "E1"]);
  for (const a of ticked.artifacts) expect(a.event?.account_label).toBeUndefined();
  // A Shift-range is exported as the server resolves it.
  await page.getByRole("group", { name: "Review selection" }).getByRole("button", { name: "Clear", exact: true }).click();
  await expect(page.getByTestId("review-count")).toHaveText("Nothing selected");
  await boxes.nth(0).click();
  await boxes.nth(5).click({ modifiers: ["Shift"] });
  await expect(page.getByTestId("review-count")).toHaveText("6 selected");
  await toggle.click();
  await exp.getByLabel("Ticked rows (6), metadata only").check();
  const [dl2] = await Promise.all([page.waitForEvent("download"), exp.getByRole("button", { name: "Download" }).click()]);
  const doc2 = JSON.parse(readFileSync((await dl2.path())!, "utf8"));
  expect(doc2.document.items[0].selection.range).toBeTruthy();
  expect(doc2.document.items[0].artifacts).toHaveLength(6);
  // Nothing ticked and nothing open: the choice is disabled with its reason.
  await page.goto(`/case/${caseId}#evidence?f=E1`);
  await page.reload();
  await expect(boxes.first()).toBeVisible({ timeout: 30_000 });
  await toggle.click();
  await expect(exp.getByLabel("Ticked rows", { exact: true })).toBeDisabled();
  await expect(exp).toContainText("Nothing ticked: tick rows in the table, or open an item, to export it.");
  await toggle.click();
  // Re-tick the three bookmarked messages for the exhibit builder.
  for (let i = 0; i < 3; i++) await boxes.nth(i).check();

  // Exhibit builder: an offline package of the three, checked offline.
  await bar.getByRole("button", { name: "Build exhibit" }).click();
  const builder = page.getByTestId("exhibit-builder");
  await expect(builder.getByRole("table", { name: "Exhibit items" }).locator("tbody tr")).toHaveCount(3, { timeout: 30_000 });
  await g(page, "exhibit-builder", "Case · Evidence · exhibit builder", "3 items", "The exhibit builder with three bookmarked messages and what the package leaves out.", builder);
  const pkg = page.waitForEvent("download");
  await builder.getByRole("button", { name: "Create package" }).click();
  expect((await pkg).suggestedFilename()).toMatch(/^ryuzaki-exhibit-.*\.zip$/);
  await expect(page.getByRole("status").filter({ hasText: "Exhibit package created" })).toContainText("Offline check passed", { timeout: 60_000 });

  // Notes are plain text, one after another (no chips); each stays a separate phrase.
  const notes = page.locator("[data-scroll] tbody tr[data-ref]").first().locator("td").last();
  await expect(notes.locator("[class*=flag]")).toHaveCount(0);

  // Redaction opens on an image, beside the untouched original.
  await page.goto(`/case/${caseId}#evidence?f=E7`);
  await page.reload();
  await page.locator('[data-artifact^="E7:"]').first().click({ timeout: 30_000 });
  const redact = page.getByTestId("redact-panel");
  await redact.getByRole("button", { name: "Redact", exact: true }).click();
  await expect(redact.getByText("The original is never changed.")).toBeVisible();

  // Intake: a duplicate upload is held in the queue, not added twice.
  await page.goto(`/case/${caseId}#evidence`);
  await page.getByLabel("Add an exhibit").setInputFiles(join(FIX, "harbour_mixed", "E10-dispatch-notes.json"));
  const queue = page.getByTestId("intake-queue");
  await expect(queue.getByRole("table", { name: "Intake queue" })).toBeVisible({ timeout: 30_000 });
  await expect(queue.locator("tbody tr").first()).toContainText("duplicate of E10", { timeout: 30_000 });
  await g(page, "intake", "Case · intake queue", "duplicate", "The intake queue holding a duplicate upload with its digest and the way to add it anyway.", queue);

  // Keyboard only: section navigation by arrow keys (focus), Enter opens; Home and End.
  await tab(page, "Evidence").focus();
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("ArrowDown");
  await expect(tab(page, "Timeline")).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(tab(page, "Timeline")).toHaveAttribute("aria-current", "page");
  await tab(page, "Timeline").focus();
  await page.keyboard.press("End");
  await expect(tab(page, "Reports")).toBeFocused();
  await page.keyboard.press("Home");
  await expect(tab(page, "Overview")).toBeFocused();
  expect(errors).toEqual([]);
});

test("empty, error and gone states", async ({ page }) => {
  const made = await page.request.post(`${LIVE_API}/v1/cases`, { data: { name: "Empty review case (synthetic)" } });
  const empty: string = (await made.json()).case_id;
  await page.goto(`/case/${empty}#evidence`);
  await expect(page.getByText("No accounts yet.")).toBeVisible({ timeout: 30_000 });
  await g(page, "empty-case", "Case · Evidence", "empty", "An empty case: the Evidence tab and sidebar say there is nothing yet.");

  // A case that cannot be read offers a retry and a way back (it was a dead end).
  let fail = true;
  await page.route(`${LIVE_API}/v1/cases/${caseId}`, (r) => (fail ? r.abort() : r.continue()));
  await page.goto(`/case/${caseId}`);
  await expect(page.getByRole("alert").filter({ hasText: "could not be opened" })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("link", { name: "Back to cases" })).toBeVisible();
  await g(page, "case-unreachable", "Case", "API unreachable", "The case page when the API cannot be reached, with Try again and Back to cases.");
  fail = false;
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("heading", { level: 1, name: NAME })).toBeVisible({ timeout: 30_000 });
  await page.unroute(`${LIVE_API}/v1/cases/${caseId}`);

  // A module error keeps its retry.
  // The case holds more than messages, so the Timeline may read the combined route: fail both.
  const timeline = (u: URL) => u.pathname === `/v1/cases/${caseId}/timeline` || u.pathname === `/v1/cases/${caseId}/timeline/mixed`;
  await page.route(timeline, (r) => r.fulfill({ status: 500, body: "{}" }));
  await tab(page, "Timeline").click();
  await expect(page.getByText("The timeline could not be read.")).toBeVisible({ timeout: 30_000 });
  await g(page, "timeline-error", "Case · Timeline", "API error", "The Timeline when its API call fails, with Try again.");
  await page.unroute(timeline);

  // A deleted case says so and offers no retry.
  await page.goto("/case/00000000000000000000000000000000");
  await expect(page.getByRole("alert").filter({ hasText: "no longer available" })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("button", { name: "Try again" })).toHaveCount(0);
  await page.getByRole("link", { name: "Back to cases" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Cases" })).toBeVisible();
});

test("review leftovers: transcodes, unrelated exhibits, file names and the Communications time policy", async ({ page, request }) => {
  const errors = watch(page);
  await openCase(page);
  // Sources and derivatives: the intake transcode declarations are declared derived-from links
  // (E20 and E21 from E19, E26 from E23); an exhibit with no relation is listed, not drawn.
  // (Connections > Sources and derivatives since the redesign; it was on the Overview.)
  await tab(page, "Sources and derivatives").click();
  const deps = page.getByTestId("dependencies");
  await expect(page.locator('[data-testid="dependency-row"][data-node="E20"]')).toContainText("transcode of E19", { timeout: 60_000 });
  await expect(page.locator('[data-testid="dependency-row"][data-node="E26"]')).toContainText("transcode of E23");
  await expect(page.locator('[data-testid="dependency-row"][data-node="E20"]')).toContainText("Declared by you when the video was added");
  await expect(page.locator('[data-testid="dependency-row"][data-node="E20"]').getByRole("button", { name: "Withdraw" })).toHaveCount(0);
  await expect(page.getByTestId("dependency-counts")).toContainText("with your 3 declared links");
  const graph = page.getByTestId("dependency-graph");
  await expect(graph.locator('[data-node="E20"]')).toHaveCount(1);
  await expect(graph.locator('[data-node="E22"]')).toHaveCount(0);
  const loose = page.getByTestId("dependency-unrelated");
  await expect(loose.locator('a[data-node="E22"]')).toBeVisible();
  await expect(loose.locator('a[data-node="E20"]')).toHaveCount(0);
  await g(page, "dependencies", "Case · Overview · Sources and derivatives", "loaded", "Transcodes drawn as declared links; exhibits with no relation listed in one line.", deps);

  // The review-session plan names every exhibit by its file (the manifest's exhibit_files).
  await page.getByRole("button", { name: "Review session" }).click();
  const plan = page.getByRole("region", { name: "Plan a review session" });
  await expect(plan.getByRole("rowheader", { name: "E19 original-vfr.mp4" })).toBeVisible({ timeout: 30_000 });
  await expect(plan.getByRole("rowheader", { name: "E7 E7-gate-camera.png" })).toBeVisible();
  await g(page, "session-plan-names", "Case · review session", "plan", "The session plan names each exhibit by its file.", plan);
  await page.getByRole("button", { name: "Review session", exact: true }).click();

  // Communications follows the case time policy in a dated range, like the Timeline.
  const accounts = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/manifest`)).json();
  const snapshot: string = accounts.snapshot.snapshot_id;
  const page1 = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/communications/accounts?snapshot_id=${snapshot}&limit=200`)).json();
  const focus: string = page1.accounts.find((a: { account: { file_id: string; label: string } }) => a.account.file_id === "E1" && a.account.label === "harbour-desk").account.account.account_ref;
  await page.goto(`/case/${caseId}#communications?focus=${focus}&from=2000-01-01&to=2099-12-31`);
  const comms = page.getByTestId("communications");
  await expect(comms.getByTestId("policy")).toHaveText("Explicit times only", { timeout: 30_000 });
  await page.getByTestId("scope-bar").getByRole("button", { name: "Explicit + assumed" }).click();
  await expect(comms.getByTestId("policy")).toHaveText("Explicit + assumed times", { timeout: 30_000 });
  await page.goto(`/case/${caseId}#communications?focus=${focus}`);
  await expect(comms.getByText(/all records, undated included/)).toBeVisible({ timeout: 30_000 });
  await expect(comms.getByTestId("policy")).toHaveCount(0);

  // 1280 px: Evidence notes keep a readable width, and no Map time cell is the tallest cell of
  // its row any more (the placed time on one line, the written time broken at date and offset).
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(`/case/${caseId}#evidence`);
  const ev = page.getByRole("table", { name: "Evidence in time order" });
  await expect(ev.locator("tbody tr[data-artifact]").first()).toBeVisible({ timeout: 30_000 });
  const notesW = await ev.locator("thead th").last().evaluate((el) => el.getBoundingClientRect().width);
  expect(notesW).toBeGreaterThanOrEqual(120);
  for (const s of await page.locator("[data-scroll]").all()) expect(await s.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  await page.getByRole("button", { name: "Map", exact: true }).click();
  const pts = page.getByRole("table", { name: "Location points" });
  await expect(pts.locator("tbody tr").first()).toBeVisible({ timeout: 30_000 });
  const tallest = await pts.evaluate((el) =>
    [...el.querySelectorAll("tbody tr")].map((tr) => {
      // Each cell's content height (the row stretches every cell to the tallest).
      const h = [...tr.querySelectorAll("td")].map((td) => {
        const r = document.createRange();
        r.selectNodeContents(td);
        return r.getBoundingClientRect().height;
      });
      return `${tr.getAttribute("data-point")}: ${h.map(Math.round).join(",")}`;
    }),
  );
  // No time cell is taller than the tallest other cell of the table (it was 249 px, twice that).
  const heights = tallest.map((t) => t.split(": ")[1]!.split(",").map(Number));
  const others = Math.max(...heights.flatMap((h) => h.filter((_, i) => i !== 1)));
  expect(Math.max(...heights.map((h) => h[1]!)), tallest.join(" | ")).toBeLessThanOrEqual(others + 1);
  expect(await pts.evaluate((el) => el.parentElement!.scrollWidth <= el.parentElement!.clientWidth + 1)).toBe(true);
  await g(page, "map-1280-tidy", "Case · Evidence · Map", "1280 px", "The point table at 1280 px: no time cell is taller than the other cells.", pts);
  expect(errors).toEqual([]);
});

test("a blinded review session releases one stage at a time", async ({ page }) => {
  await openCase(page);
  await page.getByRole("button", { name: "Review session" }).click();
  const plan = page.getByRole("region", { name: "Plan a review session" });
  await plan.getByLabel("Stage 1 name").fill("Chats");
  await plan.getByLabel("Stage 2 name").fill("Everything else");
  await plan.getByLabel("E1 released at").selectOption("0");
  await plan.getByLabel("E2 released at").selectOption("0");
  await plan.getByLabel("E7 released at").selectOption("1");
  await g(page, "session-plan", "Case · review session", "plan", "Planning a two-stage blinded review over the 26 exhibits.", plan);
  await plan.getByRole("button", { name: "Start review session" }).click();
  const bar = page.getByRole("region", { name: "Review session", exact: true });
  await expect(bar).toContainText("Stage 1 of 2: Chats", { timeout: 30_000 });
  await tab(page, "Evidence").click();
  const exhibits = page.getByTestId("scope-bar").getByRole("group", { name: "Exhibits" });
  await expect(exhibits.getByRole("checkbox", { name: /^E1 / })).toBeVisible({ timeout: 30_000 });
  for (const f of ["E3", "E7", "E19"]) await expect(exhibits.getByRole("checkbox", { name: new RegExp(`^${f} `) })).toHaveCount(0);
  await g(page, "session-stage1", "Case · review session", "stage 1", "During stage 1 only E1 and E2 are listed; every other exhibit is withheld.");
  await bar.getByLabel(/Decision on stage 1/).fill("Stage 1 decision (synthetic).");
  await bar.getByRole("button", { name: "Record decision and release next" }).click();
  await expect(bar).toContainText("Stage 2 of 2", { timeout: 30_000 });
  await expect(exhibits.getByRole("checkbox", { name: /^E7 / })).toBeVisible({ timeout: 30_000 });
  await bar.getByLabel(/Decision on stage 2/).fill("Final decision (synthetic).");
  await bar.getByRole("button", { name: "Record final decision and end session" }).click();
  await expect(bar).toHaveCount(0, { timeout: 30_000 });
  await expect(exhibits.getByRole("checkbox", { name: /^E19 / })).toBeVisible({ timeout: 30_000 });
});
