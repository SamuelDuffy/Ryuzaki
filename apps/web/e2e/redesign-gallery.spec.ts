// The final redesign gallery: every screen and its main states at 1920x1080 and 1440x900, in
// walkthrough order, against the REAL API (scripts/e2e_live_api.py) on synthetic cases only.
// Skipped unless REDESIGN_FINAL names a folder; writes NN-<screen>-<width>.png and manifest.json
// (file, section, screen, caption, viewport) there.
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, accountRefs } from "./caseWorkspace";

const DIR = process.env.REDESIGN_FINAL;
test.skip(!DIR, "REDESIGN_FINAL not set");
test.describe.configure({ timeout: 1_800_000 });
// A step that cannot be reached is recorded in failures.txt; it never holds the whole gallery.
test.use({ actionTimeout: 15_000, navigationTimeout: 30_000 });

type Exhibit = { filename: string; media_type: string; mapping?: Record<string, string> | null; reader?: string; intended_type?: string; declaration?: object };
type Part = string | { name: string; mimeType: string; buffer: Buffer };
const exp = (dir: string) => JSON.parse(readFileSync(join(FIX, dir, "expected.json"), "utf8")) as { exhibits: Record<string, Exhibit> };

async function add(request: APIRequestContext, caseId: string, dir: string, fileId: string, ex: Exhibit) {
  const multipart: Record<string, Part> = { file_id: fileId, file: { name: ex.filename, mimeType: ex.media_type, buffer: readFileSync(join(FIX, dir, ex.filename)) } };
  if (ex.mapping) {
    multipart.mapping = JSON.stringify(ex.mapping);
    multipart.mapping_source = "examiner";
  }
  const message = !ex.intended_type || ex.intended_type === "message";
  if (!message && ex.reader) multipart.reader = ex.reader;
  if (ex.declaration) multipart.declaration = JSON.stringify(ex.declaration);
  const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/${message ? "files" : "exhibits"}`, { multipart });
  expect(r.status(), await r.text()).toBe(201);
}

async function newCase(request: APIRequestContext, name: string, description = "") {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name, description } });
  expect(made.status()).toBe(201);
  return (await made.json()).case_id as string;
}

/** Harbour Dispatch: chats, device records, images, an unsupported file and location records. */
async function seedHarbour(request: APIRequestContext) {
  const id = await newCase(request, "Harbour Dispatch (synthetic)", "Synthetic case: who coordinated the dock handover on 12 March?");
  for (const dir of ["harbour_demo", "harbour_mixed", "harbour_locations"]) for (const [f, ex] of Object.entries(exp(dir).exhibits)) await add(request, id, dir, f, ex);
  return id;
}

async function seedSample(request: APIRequestContext) {
  const id = await newCase(request, "Harbour tips (demo)", "Synthetic demo: who writes like the anonymous tipster bobby_tides?");
  const files = ["harbour-crew-discord.json", "harbour-tips-telegram.json", "texts-bob25.txt"];
  for (const [i, f] of files.entries()) {
    const r = await request.post(`${LIVE_API}/v1/cases/${id}/files`, {
      multipart: { file_id: `E${i + 1}`, file: { name: f, mimeType: f.endsWith(".txt") ? "text/plain" : "application/json", buffer: readFileSync(join(__dirname, "..", "public", "bench-demo", f)) } },
    });
    expect(r.status(), await r.text()).toBe(201);
  }
  return id;
}

async function seedMedia(request: APIRequestContext) {
  const id = await newCase(request, "Dock media (synthetic)");
  const plane = JSON.parse(readFileSync(join(FIX, "plane_measure", "expected.json"), "utf8")) as { image: { filename: string } };
  const video = (JSON.parse(readFileSync(join(FIX, "video_timing", "expected.json"), "utf8")) as { exhibits: { filename: string; declaration: unknown }[] }).exhibits.find((x) => !x.declaration)!;
  for (const [fid, dir, name, mime] of [
    ["E1", "plane_measure", plane.image.filename, "image/png"],
    ["E2", "video_timing", video.filename, "video/mp4"],
  ] as const) {
    const r = await request.post(`${LIVE_API}/v1/cases/${id}/exhibits`, { multipart: { file_id: fid, file: { name, mimeType: mime, buffer: readFileSync(join(FIX, dir, name)) } } });
    expect(r.status()).toBe(201);
  }
  const sq = JSON.parse(readFileSync(join(FIX, "sqlite_inspect", "expected.json"), "utf8")) as { db: string; wal_file: string };
  for (const [fid, name] of [
    ["E3", sq.db],
    ["E4", sq.wal_file],
  ] as const) {
    const r = await request.post(`${LIVE_API}/v1/cases/${id}/exhibits`, { multipart: { file_id: fid, file: { name, mimeType: "application/octet-stream", buffer: readFileSync(join(FIX, "sqlite_inspect", name)) } } });
    expect(r.status()).toBe(201);
  }
  return id;
}

async function seedReconstruction(request: APIRequestContext) {
  const rec = JSON.parse(readFileSync(join(FIX, "reconstruction", "expected.json"), "utf8")) as { files: Record<string, string> };
  const id = await newCase(request, "Export reconstruction (synthetic)");
  for (const [fileId, name] of Object.entries(rec.files))
    await request.post(`${LIVE_API}/v1/cases/${id}/files`, { multipart: { file_id: fileId, file: { name, mimeType: "application/json", buffer: readFileSync(join(FIX, "reconstruction", name)) } } });
  return id;
}

async function seedClocks(request: APIRequestContext) {
  const decl = JSON.parse(readFileSync(join(FIX, "clocks_drift", "declarations.json"), "utf8")) as { logs: Record<string, { filename: string; declaration: unknown }> };
  const id = await newCase(request, "Device clocks (synthetic)");
  for (const [fid, x] of Object.entries(decl.logs))
    await request.post(`${LIVE_API}/v1/cases/${id}/device-logs`, {
      multipart: { file_id: fid, declaration: JSON.stringify(x.declaration), file: { name: x.filename, mimeType: "text/csv", buffer: readFileSync(join(FIX, "clocks_drift", x.filename)) } },
    });
  return id;
}

type Shot = { section: string; screen: string; caption: string; url?: string; prep?: (p: Page) => Promise<void>; dark?: boolean };

/** Open the shot's screen and state; the first line of a failure, if any (the shot is still taken). */
async function capture(page: Page, s: Shot): Promise<string | null> {
  try {
    await page.goto(s.url ?? "/");
    await page.waitForLoadState("networkidle").catch(() => undefined);
    if (s.prep) await s.prep(page);
    await page.waitForTimeout(400);
    return null;
  } catch (e) {
    return String(e).split("\n")[0] ?? "failed";
  }
}

const insp = (p: Page) => p.getByRole("complementary", { name: "Inspector" });
const list = (p: Page) => p.getByTestId("evidence-list");

test("final redesign gallery", async ({ page, request }) => {
  const dir = DIR as string;
  mkdirSync(dir, { recursive: true });
  const sample = await seedSample(request);
  const harbour = await seedHarbour(request);
  const media = await seedMedia(request);
  const rc = await seedReconstruction(request);
  const ck = await seedClocks(request);
  const empty = await newCase(request, "New intake (synthetic)", "No exhibits yet.");
  const refs = await accountRefs(request, harbour);
  const desk = refs["E1:harbour-desk"] ?? Object.values(refs)[0]!;
  // Two bookmarks and one recorded finding on the Harbour case, and an investigation job.
  const arts = (await (await request.get(`${LIVE_API}/v1/cases/${harbour}/artifacts?limit=5`)).json()).rows as { ref: unknown }[];
  const bm = await request.post(`${LIVE_API}/v1/cases/${harbour}/review/bulk`, { data: { action: "bookmark", items: arts.slice(0, 2).map((r) => ({ ref: r.ref, expected_rev: 0 })) } });
  expect(bm.status()).toBe(200);
  const job = await request.post(`${LIVE_API}/v1/cases/${harbour}/investigations`, { data: { question: "Do the exhibits describe the same handover?", queries: ["handover"], exhibits: [] } });
  const jobId = (await job.json()).job.job_id as string;
  await request.post(`${LIVE_API}/v1/cases/${harbour}/investigations/${jobId}/run`);
  type Ev = { ref: { file_id: string; parse_revision: string; row_index: number }; account: { account_ref: string } };
  const evsOf = async (f: string) => (await (await request.get(`${LIVE_API}/v1/cases/${sample}/evidence/events?limit=50&file_id=${f}`)).json()).events as Ev[];
  const qa = (await evsOf("E2"))[0]!;
  const kn = (await evsOf("E1")).find((e) => e.account.account_ref !== qa.account.account_ref)!;
  const mref = (e: typeof qa) => `${e.ref.file_id}.${e.ref.parse_revision}.${e.ref.row_index}`;
  const draft = `/case/${sample}/compare?src=evidence&qm=${mref(qa)}&qa=${qa.account.account_ref}&km=${mref(kn)}&ka=${kn.account.account_ref}`;
  const H = `/case/${harbour}`;

  const shots: Shot[] = [
    // Global
    { section: "Cases", screen: "cases", caption: "Cases: the landing page, searchable case list with exhibits, status and last activity; Open sample case and New case", url: "/" },
    { section: "Cases", screen: "cases-new", caption: "Cases: the New case form", url: "/", prep: async (p) => { await p.getByRole("button", { name: "New case" }).click(); } },
    // Overview
    { section: "Overview", screen: "overview", caption: "Overview: case brief, progress, resume, exhibits and recent activity", url: `${H}#overview`, prep: async (p) => { await expect(p.getByTestId("case-overview")).toBeVisible({ timeout: 30_000 }); } },
    { section: "Overview", screen: "overview-exhibit", caption: "Overview: an exhibit in the inspector with its reference and source facts", url: `${H}#overview`, prep: async (p) => { await p.getByTestId("case-overview").locator("tbody tr").first().click({ timeout: 30_000 }); await expect(insp(p)).toBeVisible(); } },
    // Evidence
    { section: "Evidence", screen: "evidence-all", caption: "Evidence > All artifacts: facets above the list, day groups, one item per row", url: `${H}#evidence`, prep: async (p) => { await expect(list(p).locator("[data-ref], [data-artifact]").first()).toBeVisible({ timeout: 30_000 }); } },
    { section: "Evidence", screen: "evidence-search", caption: "Evidence: case search results with type, source, time and match location", url: `${H}#evidence`, prep: async (p) => { const box = p.getByRole("searchbox", { name: "Search this case" }); await box.fill("gate"); await box.press("Enter"); await expect(list(p).getByRole("heading", { name: "Search results" })).toBeVisible({ timeout: 30_000 }); } },
    { section: "Evidence", screen: "evidence-message", caption: "Evidence: a message opened through the audited view in the inspector (identity, text, thread, mentions, review)", url: `${H}#evidence`, prep: async (p) => { await list(p).locator("[data-ref]").first().click({ timeout: 30_000 }); await insp(p).getByRole("button", { name: "Open message" }).click(); await expect(insp(p).getByTestId("evidence-text")).toBeVisible({ timeout: 30_000 }); } },
    { section: "Evidence", screen: "evidence-selection", caption: "Evidence: two messages ticked, selection actions beside the count (review, tag, bookmark, export, exhibit, Compare selected, pivots)", url: `${H}#evidence`, prep: async (p) => { const m = list(p).locator("[data-ref]"); await m.nth(0).locator('input[type="checkbox"]').check({ timeout: 30_000 }); await m.nth(3).locator('input[type="checkbox"]').check(); } },
    { section: "Evidence", screen: "evidence-facet", caption: "Evidence: the Review facet menu open", url: `${H}#evidence`, prep: async (p) => { await p.locator('[data-facet="review"]').click({ timeout: 30_000 }); } },
    { section: "Evidence", screen: "evidence-conversations", caption: "Evidence > Conversations: each conversation as its source states it, with counts and first and last time", url: `${H}#evidence?vw=conv`, prep: async (p) => { await expect(p.getByTestId("evidence-list")).toBeVisible({ timeout: 30_000 }); await p.waitForTimeout(800); } },
    { section: "Evidence", screen: "evidence-conversation-open", caption: "Evidence > Conversations: one conversation's messages", url: `${H}#evidence?vw=conv`, prep: async (p) => { await p.getByTestId("conversations").locator("tbody tr").first().click({ timeout: 30_000 }); await p.waitForTimeout(800); } },
    { section: "Evidence", screen: "evidence-media", caption: "Evidence > Media: images from audited previews", url: `${H}#evidence?vw=gallery`, prep: async (p) => { await p.waitForTimeout(1500); } },
    { section: "Evidence", screen: "evidence-image", caption: "Evidence > Media: an image in the inspector", url: `${H}#evidence?vw=gallery`, prep: async (p) => { await p.locator("[data-artifact]").first().click({ timeout: 30_000 }); await p.waitForTimeout(800); } },
    { section: "Evidence", screen: "evidence-files", caption: "Evidence > Files: documents, video, audio and unsupported files, sortable", url: `${H}#evidence?vw=files`, prep: async (p) => { await p.waitForTimeout(1200); } },
    { section: "Evidence", screen: "evidence-unsupported", caption: "Evidence > Files: an unsupported file in the inspector, hash and size only", url: `${H}#evidence?vw=files`, prep: async (p) => { await list(p).locator('[data-artifact]').filter({ has: p.locator("td") }).last().click({ timeout: 30_000 }); await p.waitForTimeout(500); } },
    { section: "Evidence", screen: "evidence-locations", caption: "Evidence > Locations: points on the local plane with the table; unplottable rows with a reason", url: `${H}#evidence?vw=map`, prep: async (p) => { await p.waitForTimeout(1500); } },
    { section: "Evidence", screen: "evidence-record", caption: "Evidence: a device record in the inspector, with the examination tools", url: `${H}#evidence?k=record`, prep: async (p) => { await list(p).locator("[data-artifact]").first().click({ timeout: 30_000 }); await p.waitForTimeout(800); } },
    { section: "Evidence", screen: "shortcuts", caption: "Keyboard shortcut overlay on Evidence: every key that works on this screen, deduplicated", url: `${H}#evidence`, prep: async (p) => { await expect(list(p).locator("[data-ref]").first()).toBeVisible({ timeout: 30_000 }); await p.locator("body").click({ position: { x: 5, y: 5 } }); await p.keyboard.press("?"); await expect(p.getByRole("dialog", { name: "Keyboard shortcuts" })).toBeVisible(); } },
    // Timeline
    { section: "Timeline", screen: "timeline", caption: "Timeline: chart with type lanes, time status, dated records", url: `${H}#timeline`, prep: async (p) => { await expect(p.locator("[data-bucket]").first()).toBeVisible({ timeout: 30_000 }); } },
    { section: "Timeline", screen: "timeline-record", caption: "Timeline: a record in the shared ItemInspector with its placement first", url: `${H}#timeline`, prep: async (p) => { await p.getByTestId("records").locator("tbody tr").first().click({ timeout: 30_000 }); await expect(insp(p).getByTestId("timeline-selected")).toBeVisible({ timeout: 30_000 }); } },
    { section: "Timeline", screen: "timeline-brush", caption: "Timeline: two buckets brushed, their records listed, Use as date range", url: `${H}#timeline`, prep: async (p) => { const b = p.locator("[data-bucket]"); await b.first().focus({ timeout: 30_000 }); await p.keyboard.press("Shift+ArrowRight"); await p.waitForTimeout(600); } },
    { section: "Timeline", screen: "timeline-undated", caption: "Timeline: the undated records, a table of their own below the dated list", url: `${H}#timeline?ud=1`, prep: async (p) => { await expect(p.getByTestId("undated-records")).toBeVisible({ timeout: 30_000 }); await p.getByTestId("undated-records").scrollIntoViewIfNeeded(); } },
    { section: "Timeline", screen: "timeline-heatmap", caption: "Timeline: weekday by hour, event comparison and turn latency", url: `${H}#timeline`, prep: async (p) => { await p.getByTestId("heatmap").scrollIntoViewIfNeeded({ timeout: 30_000 }); await p.waitForTimeout(500); } },
    // Connections
    { section: "Connections", screen: "communications", caption: "Connections > Communications: focus account, edge types, relationships table and the one-hop view", url: `${H}#communications?focus=${desk}`, prep: async (p) => { await expect(p.getByRole("table", { name: "Observed edges" })).toBeVisible({ timeout: 30_000 }); } },
    { section: "Connections", screen: "communications-edge", caption: "Connections > Communications: a relationship in the inspector with its basis and supporting records", url: `${H}#communications?focus=${desk}`, prep: async (p) => { await p.getByRole("table", { name: "Observed edges" }).locator("tbody tr").first().click({ timeout: 30_000 }); await p.waitForTimeout(800); } },
    { section: "Connections", screen: "dependencies", caption: "Connections > Sources and derivatives: computed and declared relations", url: `${H}#dependencies`, prep: async (p) => { await p.waitForTimeout(1500); } },
    { section: "Connections", screen: "pool", caption: "Connections > Other cases: the correlation pool", url: `${H}#pool`, prep: async (p) => { await p.waitForTimeout(1200); } },
    // Analysis
    { section: "Analysis", screen: "analysis-index", caption: "Analysis: every method with status, inputs, model and where it opens", url: `${H}#analysis`, prep: async (p) => { await expect(p.getByTestId("analysis-index")).toBeVisible({ timeout: 30_000 }); } },
    { section: "Analysis", screen: "authorship", caption: "Analysis > Authorship: modes, run facts, comparisons, map and people", url: `/case/${sample}#authorship`, prep: async (p) => { await expect(p.getByTestId("authorship")).toBeVisible({ timeout: 30_000 }); } },
    { section: "Analysis", screen: "compare-draft", caption: "Analysis > Compare: a draft from Evidence > Compare selected awaiting role confirmation", url: draft, prep: async (p) => { await expect(p.getByTestId("compare-draft").getByRole("checkbox")).toBeVisible({ timeout: 30_000 }); } },
    { section: "Analysis", screen: "compare-checks", caption: "Analysis > Compare: roles confirmed, the evidence checks on the design system", url: draft, prep: async (p) => { await p.getByTestId("compare-draft").getByRole("checkbox").check({ timeout: 30_000 }); await expect(p.getByTestId("evidence-checks")).toBeVisible({ timeout: 30_000 }); await p.getByTestId("evidence-checks").scrollIntoViewIfNeeded(); } },
    { section: "Analysis", screen: "compare-no-model", caption: "Analysis > Compare with no comparison model installed: gated with the reason", url: `/case/${sample}/compare`, prep: async (p) => { await expect(p.getByText("None installed").first()).toBeVisible({ timeout: 30_000 }); } },
    { section: "Analysis", screen: "cross-compare", caption: "Analysis > Cross-compare: setup with run facts and the EXPERIMENTAL notice", url: `/case/${sample}/cross-compare`, prep: async (p) => { await p.waitForTimeout(1500); } },
    { section: "Analysis", screen: "writing", caption: "Analysis > Writing characteristics: setup, run facts and the descriptive ratios", url: `${H}#writing`, prep: async (p) => { await expect(p.getByRole("table", { name: "Writing features in registry order" })).toBeVisible({ timeout: 60_000 }); } },
    { section: "Analysis", screen: "style", caption: "Analysis > Style change: setup and the experimental notice", url: `${H}#style?sa=${refs["E6:dispatch-lead"] ?? desk}`, prep: async (p) => { await p.waitForTimeout(2000); } },
    { section: "Analysis", screen: "reuse", caption: "Analysis > Content reuse: candidates in the scope", url: `${H}#reuse?rr=1`, prep: async (p) => { await p.waitForTimeout(3000); } },
    { section: "Analysis", screen: "reconstruction", caption: "Analysis > Event reconstruction: exports, counts and the inferred sequence", url: `/case/${rc}#reconstruction`, prep: async (p) => { await expect(p.getByTestId("reconstruction-row").first()).toBeVisible({ timeout: 30_000 }); } },
    { section: "Analysis", screen: "reconstruction-record", caption: "Analysis > Event reconstruction: a conflict in the inspector", url: `/case/${rc}#reconstruction?rf=conflicts`, prep: async (p) => { await p.getByTestId("reconstruction-row").first().click({ timeout: 30_000 }); await expect(p.getByTestId("record-checks")).toBeVisible(); } },
    { section: "Analysis", screen: "clocks", caption: "Analysis > Clock reconciliation: device logs, setup and records", url: `/case/${ck}#clocks`, prep: async (p) => { await expect(p.getByRole("table", { name: "Device records" })).toBeVisible({ timeout: 30_000 }); } },
    { section: "Analysis", screen: "fragility", caption: "Analysis > Fragility: the timeline run form", url: `/case/${rc}#fragility`, prep: async (p) => { await p.getByRole("button", { name: "New timeline run" }).click({ timeout: 30_000 }); } },
    { section: "Analysis", screen: "media-video", caption: "Analysis > Multimedia examination: video timing with its inner tables on the design system", url: `/case/${media}#media`, prep: async (p) => { await p.locator('[data-item="E2"]').click({ timeout: 30_000 }); await expect(p.getByTestId("timing-notice")).toBeVisible({ timeout: 30_000 }); } },
    { section: "Analysis", screen: "media-plane", caption: "Analysis > Multimedia examination: image measurement", url: `/case/${media}#media?mt=plane`, prep: async (p) => { await p.locator('[data-item="E1"]').click({ timeout: 30_000 }); await p.getByRole("button", { name: "Show image" }).click(); await expect(p.getByTestId("measure-layer")).toBeVisible({ timeout: 30_000 }); } },
    { section: "Analysis", screen: "media-metadata", caption: "Analysis > Multimedia examination: image metadata (descriptive)", url: `/case/${media}#media?mt=metadata`, prep: async (p) => { await p.locator('[data-item="E1"]').click({ timeout: 30_000 }); await expect(p.getByTestId("preview-facts")).toBeVisible({ timeout: 30_000 }); } },
    { section: "Analysis", screen: "inspector-sqlite", caption: "Evidence inspector, wide: SQLite pages with the outlined EXPERIMENTAL notice", url: `/case/${media}#evidence`, prep: async (p) => { await p.locator('[data-artifact^="E3:"]').first().click({ timeout: 30_000 }); await p.getByTestId("sqlite-inspect").getByRole("button", { name: "Inspect", exact: true }).click(); await expect(p.getByTestId("sqlite-notice")).toBeVisible({ timeout: 30_000 }); const wide = p.locator('section[data-section="examination"]').getByRole("button", { name: "Widen", exact: true }); if (await wide.isVisible()) await wide.click(); } },
    // Findings and Reports
    { section: "Findings", screen: "findings-draft", caption: "Findings: the list beside a new finding draft with references from bookmarks", url: `${H}#findings`, prep: async (p) => { await p.getByRole("button", { name: "New finding" }).click({ timeout: 30_000 }); const f = p.getByRole("form", { name: "New finding" }); await f.getByLabel("Statement", { exact: true }).fill("Synthetic statement: the dispatch log and the chat agree on the handover."); await f.getByLabel(/^Rationale/).fill("Synthetic rationale: both bookmarked records name the same handover."); await f.getByLabel(/^Uncertainty/).fill("Synthetic uncertainty: the chat export's clock is not declared."); await f.getByRole("button", { name: "Add from bookmarks" }).click(); for (let i = 0; i < 2; i++) await f.getByRole("list", { name: "Bookmarked records" }).getByRole("button", { name: /^Add / }).first().click(); } },
    { section: "Findings", screen: "findings-detail", caption: "Findings: a recorded finding beside the list, references with Open original", url: `${H}#findings`, prep: async (p) => { await p.waitForTimeout(1500); const listed = p.getByTestId("findings-table").locator("tbody tr"); if ((await listed.count()) > 0) { await listed.first().click(); await expect(p.getByTestId("finding-detail")).toBeVisible({ timeout: 30_000 }); return; } await p.getByRole("button", { name: "New finding" }).click({ timeout: 30_000 }); const f = p.getByRole("form", { name: "New finding" }); await f.getByLabel("Statement", { exact: true }).fill("Synthetic statement: the dispatch log and the chat agree on the handover."); await f.getByLabel(/^Rationale/).fill("Synthetic rationale."); await f.getByLabel(/^Uncertainty/).fill("Synthetic uncertainty."); await f.getByRole("button", { name: "Add from bookmarks" }).click(); await f.getByRole("list", { name: "Bookmarked records" }).getByRole("button", { name: /^Add / }).first().click(); await f.getByRole("button", { name: "Record finding" }).click(); await expect(p.getByTestId("finding-detail")).toBeVisible({ timeout: 30_000 }); } },
    { section: "Findings", screen: "leads", caption: "Findings > Leads: jobs and drafted leads, no prose outside the review", url: `${H}#leads?lj=${jobId}`, prep: async (p) => { await expect(p.getByTestId("investigation")).toBeVisible({ timeout: 30_000 }); await p.waitForTimeout(800); } },
    { section: "Findings", screen: "hypotheses", caption: "Findings > Hypotheses", url: `${H}#hypotheses`, prep: async (p) => { await p.waitForTimeout(1500); } },
    { section: "Findings", screen: "objections", caption: "Findings > Objections", url: `${H}#objections`, prep: async (p) => { await p.waitForTimeout(1500); } },
    { section: "Findings", screen: "acquisitions", caption: "Findings > Acquisition planning", url: `${H}#acquisitions`, prep: async (p) => { await p.waitForTimeout(1500); } },
    { section: "Reports", screen: "reports", caption: "Reports: findings report choices and the printable preview, comparison reports, packages and exports", url: `${H}#reports`, prep: async (p) => { await expect(p.getByTestId("report-preview")).toBeVisible({ timeout: 30_000 }); } },
    // Processing and Settings
    { section: "Processing", screen: "processing-requests", caption: "Processing > Requests: the queue of every case", url: "/lab", prep: async (p) => { await p.waitForTimeout(1200); } },
    { section: "Processing", screen: "processing-new-request", caption: "Processing > New request form", url: "/lab", prep: async (p) => { await p.getByRole("button", { name: "New request" }).click(); await p.waitForTimeout(800); } },
    { section: "Processing", screen: "processing-runs", caption: "Processing > Runs", url: "/lab/runs", prep: async (p) => { await p.waitForTimeout(1200); } },
    { section: "Processing", screen: "processing-intake", caption: "Processing > Intake", url: "/lab/intake", prep: async (p) => { await p.waitForTimeout(1500); } },
    { section: "Settings", screen: "settings-preferences", caption: "Settings > Preferences: theme, density, display zone, keyboard", url: "/settings" },
    { section: "Settings", screen: "settings-storage", caption: "Settings > Storage and retention", url: "/settings/storage", prep: async (p) => { await p.waitForTimeout(800); } },
    { section: "Settings", screen: "settings-models", caption: "Settings > Models and tools: score semantics and calibration population", url: "/settings/models", prep: async (p) => { await p.waitForTimeout(800); } },
    { section: "Settings", screen: "settings-deployment", caption: "Settings > Deployment", url: "/settings/deployment", prep: async (p) => { await p.waitForTimeout(800); } },
    { section: "Settings", screen: "settings-methods", caption: "Settings > Methods and validation: the run registry", url: "/research", prep: async (p) => { await p.waitForTimeout(1200); } },
    { section: "Settings", screen: "settings-about", caption: "Settings > About", url: "/about" },
    // States
    { section: "States", screen: "state-empty-case", caption: "A case with no exhibits: Timeline says so and offers Add exhibit", url: `/case/${empty}#timeline`, prep: async (p) => { await expect(p.locator('[data-state="empty"]').first()).toBeVisible({ timeout: 30_000 }); } },
    { section: "States", screen: "state-expired", caption: "An old link to a case that no longer exists", url: `/case/${"f".repeat(32)}#evidence` , prep: async (p) => { await p.waitForTimeout(1500); } },
    { section: "States", screen: "state-legacy-workspace", caption: "Legacy /workspace?case= under its entry bar, leading back to the case", url: `/workspace?case=${harbour}`, prep: async (p) => { await p.waitForTimeout(1500); } },
    { section: "States", screen: "dark-evidence", caption: "Dark mode: Evidence with a message open in the inspector", url: `${H}#evidence`, dark: true, prep: async (p) => { await list(p).locator("[data-ref]").first().click({ timeout: 30_000 }); await p.waitForTimeout(600); } },
    { section: "States", screen: "dark-timeline", caption: "Dark mode: Timeline", url: `${H}#timeline`, dark: true, prep: async (p) => { await expect(p.locator("[data-bucket]").first()).toBeVisible({ timeout: 30_000 }); } },
    { section: "States", screen: "dark-analysis", caption: "Dark mode: the Analysis index", url: `${H}#analysis`, dark: true, prep: async (p) => { await expect(p.getByTestId("analysis-index")).toBeVisible({ timeout: 30_000 }); } },
  ];

  const manifest: { file: string; section: string; screen: string; caption: string; viewport: string }[] = [];
  const failures: string[] = [];
  for (const [i, s] of shots.entries()) {
    const n = String(i + 1).padStart(2, "0");
    for (const [w, h] of [
      [1920, 1080],
      [1440, 900],
    ] as const) {
      await page.unrouteAll({ behavior: "ignoreErrors" });
      if (s.screen === "compare-no-model") await page.route(`${LIVE_API}/v1/models`, (r) => r.fulfill({ status: 200, json: { models: [] } }));
      await page.setViewportSize({ width: w, height: h });
      await page.goto("/settings");
      const prefs = JSON.stringify({ theme: s.dark ? "dark" : "light", density: "compact", zone: "UTC" });
      await page.evaluate((v) => {
        window.localStorage.setItem("ryuzaki.prefs", v);
        window.localStorage.removeItem("ryuzaki.inspector.wide");
      }, prefs);
      const failed = await capture(page, s);
      if (failed) failures.push(`${s.screen} ${w}: ${failed}`);
      const file = `${n}-${s.screen}-${w}.png`;
      await page.screenshot({ path: join(dir, file) });
      manifest.push({ file, section: s.section, screen: s.screen, caption: s.caption, viewport: `${w}x${h}` });
    }
  }
  writeFileSync(join(dir, "manifest.json"), JSON.stringify(manifest, null, 2));
  writeFileSync(join(dir, "failures.txt"), failures.join("\n"));
});
