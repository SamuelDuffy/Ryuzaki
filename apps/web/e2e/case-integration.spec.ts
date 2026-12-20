// The whole case workspace on the six-exhibit Harbour Dispatch demonstration case
// (tests/fixtures/synthetic_only/harbour_demo, docs/demo/harbour-dispatch.md), against the REAL
// API (scripts/e2e_live_api.py). One examiner walkthrough:
//   1. import: six exhibits through "+ Add exhibit", the CSV through the field-mapping screen;
//   2. scope kept across every module, Back/Forward and reload;
//   3. drilldowns from every module down to the audited message view (Timeline bar, Communications
//      edge drawer, Reuse pair with the planted passage P1, Writing-feature records, Style-change
//      window), and Export selected without message text;
//   4. keyboard-only use of the key flows;
//   5. stale snapshot (409), API error, and the layout at 1280 and 1920 px.
// SYNTHETIC ONLY. With CASE_GALLERY=<folder> it also writes the numbered review gallery
// (1440x900) and its manifest.json.
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Locator, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, tab } from "./caseWorkspace";

const DEMO = join(FIX, "harbour_demo");
type Exhibit = { filename: string; media_type: string; mapping: Record<string, string> | null };
const EXP = JSON.parse(readFileSync(join(DEMO, "expected.json"), "utf8")) as {
  exhibits: Record<string, Exhibit>;
  stream: { start: string; reference_end: string; end: string; n_account_messages: number };
};
const IDS = ["E1", "E2", "E3", "E4", "E5", "E6"] as const;
/** Records per exhibit (media placeholders included), as every module counts them. */
const RECORDS: Record<string, number> = { E1: 131, E2: 40, E3: 14, E4: 48, E5: 36, E6: 204 };
const NY = "America/New_York";
/** The planted passage P1, read from the marked span in the walkthrough (never written here). */
let P1 = "";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 300_000 });

// ---- the review gallery (CASE_GALLERY): numbered shots in walkthrough order and a manifest ----
const GALLERY = process.env.CASE_GALLERY;
const manifest: { file: string; module: string; state: string; caption: string }[] = [];
async function g(page: Page, n: number, slug: string, module: string, state: string, caption: string, at?: Locator) {
  if (!GALLERY) return;
  mkdirSync(GALLERY, { recursive: true });
  if (at)
    await at.evaluate((el) => {
      el.scrollIntoView({ block: "start" });
      window.scrollBy(0, -16);
    });
  else await page.evaluate(() => window.scrollTo(0, 0));
  await page.waitForTimeout(250);
  const file = `${String(n).padStart(2, "0")}-${slug}.png`;
  await page.screenshot({ path: join(GALLERY, file) });
  manifest.push({ file, module, state, caption });
}
test.afterAll(() => {
  if (!GALLERY) return;
  manifest.sort((a, b) => a.file.localeCompare(b.file));
  writeFileSync(join(GALLERY, "manifest.json"), `${JSON.stringify(manifest, null, 2)}\n`);
});

/** The demo case made through the API (the seed script's path): six exhibits, E5 mapped. */
async function seedDemo(page: Page): Promise<string> {
  const made = await page.request.post(`${LIVE_API}/v1/cases`, { data: { name: "Harbour Dispatch demo (synthetic)" } });
  const caseId: string = (await made.json()).case_id;
  for (const id of IDS) {
    const ex = EXP.exhibits[id]!;
    const multipart: Record<string, string | { name: string; mimeType: string; buffer: Buffer }> = {
      file: { name: ex.filename, mimeType: ex.media_type, buffer: readFileSync(join(DEMO, ex.filename)) },
      file_id: id,
    };
    if (ex.mapping) {
      multipart.mapping = JSON.stringify(ex.mapping);
      multipart.mapping_source = "examiner";
    }
    expect((await page.request.post(`${LIVE_API}/v1/cases/${caseId}/files`, { multipart })).status()).toBe(201);
  }
  return caseId;
}

async function refsOf(page: Page, caseId: string): Promise<Record<string, string>> {
  const out: Record<string, string> = {};
  let cursor = "";
  do {
    const r = await (await page.request.get(`${LIVE_API}/v1/cases/${caseId}/evidence/events?limit=200${cursor && `&cursor=${cursor}`}`)).json();
    for (const ev of r.events as { ref: { file_id: string }; account_label: string; account: { account_ref: string } }[])
      out[`${ev.ref.file_id}:${ev.account_label}`] = ev.account.account_ref;
    cursor = r.next_cursor ?? "";
  } while (cursor);
  return out;
}

async function views(page: Page, caseId: string): Promise<number> {
  const h = await (await page.request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json();
  return (h.events as { event: string }[]).filter((x) => x.event === "content_viewed").length;
}

/** The element's box is inside the window (the examiner can see it without scrolling). */
async function inView(el: Locator) {
  const box = await el.boundingBox();
  const vh = el.page().viewportSize()!.height;
  expect(box, "element has a box").not.toBeNull();
  expect(box!.y).toBeGreaterThanOrEqual(0);
  expect(box!.y + box!.height).toBeLessThanOrEqual(vh);
}

const side = (page: Page) => page.getByTestId("scope-bar");

test("import: six exhibits through + Add exhibit, the CSV through its field mapping; empty states", async ({ page }) => {
  const made = await page.request.post(`${LIVE_API}/v1/cases`, { data: { name: "Harbour Dispatch import (synthetic)" } });
  const caseId: string = (await made.json()).case_id;
  await page.goto(`/case/${caseId}#evidence`);
  await expect(page.locator('[data-state="empty"]')).toHaveText("No exhibits yet. Add one to list its messages.");
  await expect(side(page)).toContainText("No exhibits yet.");
  await expect(side(page)).toContainText("No accounts yet.");

  const add = page.getByLabel("Add an exhibit");
  for (const id of IDS) {
    const ex = EXP.exhibits[id]!;
    await add.setInputFiles(join(DEMO, ex.filename));
    if (ex.mapping) {
      // A records file: its fields are chosen before it is added; values stay hidden.
      const mapping = page.getByTestId("field-mapping");
      await expect(mapping).toBeVisible({ timeout: 30_000 });
      await expect(page.getByText(`${ex.filename} is a records file`)).toBeVisible();
      await mapping.getByLabel("Author (who wrote each message)", { exact: true }).selectOption(ex.mapping.speaker!);
      await mapping.getByLabel("Message text").selectOption(ex.mapping.text!);
      await mapping.getByLabel("Time (optional)").selectOption(ex.mapping.timestamp!);
      await mapping.getByLabel("Conversation (optional)").selectOption(ex.mapping.conversation_id!);
      await mapping.getByRole("button", { name: "Preview" }).click();
      await g(page, 23, "evidence-csv-mapping", "Evidence", "add exhibit: field mapping", "A CSV exhibit is mapped field by field before it is added, with its values hidden.", mapping.locator("xpath=.."));
      await mapping.getByRole("button", { name: "Use this mapping" }).click();
      await expect(mapping).toHaveCount(0, { timeout: 30_000 });
    }
    await expect(side(page).getByLabel(`${id} ${ex.filename}`)).toBeVisible({ timeout: 30_000 });
  }
  // Every exhibit is listed once, with the records the modules count, and its 16 accounts.
  for (const id of IDS) await expect(side(page).getByRole("group", { name: "Exhibits" })).toContainText(`${RECORDS[id]} messages`);
  await expect(side(page).getByRole("group", { name: "Accounts" })).toContainText("16");
  await expect(page.getByRole("list", { name: "Coverage of this selection" })).toContainText("463Dated");
  const files = (await (await page.request.get(`${LIVE_API}/v1/cases/${caseId}`)).json()).files as { file_id: string; preview: { format: string } }[];
  expect(files.map((f) => [f.file_id, f.preview.format])).toEqual([
    ["E1", "discord"],
    ["E2", "telegram"],
    ["E3", "email"],
    ["E4", "whatsapp"],
    ["E5", "mapped"],
    ["E6", "discord"],
  ]);
  // The Overview counts the same records as the sidebar (its exhibits table: items, accounts).
  await tab(page, "Overview").click();
  const e6 = page.getByTestId("overview-exhibits").locator("tbody tr", { hasText: "E6-" });
  await expect(e6.locator("td").nth(3)).toHaveText(String(RECORDS.E6));
  await expect(e6.locator("td").nth(4)).toHaveText("2");
});

test("walkthrough: scope across modules, drilldowns to the audited view, export, keyboard", async ({ page }) => {
  const caseId = await seedDemo(page);
  const refs = await refsOf(page, caseId);
  await page.goto(`/case/${caseId}`);
  await expect(page.getByRole("heading", { name: "Harbour Dispatch demo (synthetic)" })).toBeVisible();
  await g(page, 1, "overview", "Overview", "loaded", "The case overview lists the six exhibits with their accounts and message counts.");

  // ---- Evidence, and the scope kept across modules, Back/Forward and reload ----
  await tab(page, "Evidence").click();
  await expect(page.getByRole("list", { name: "Coverage of this selection" })).toContainText("463Dated");
  await g(page, 2, "evidence", "Evidence", "loaded", "Evidence lists every message in time order as metadata, with the undated ones apart.");
  await side(page).getByLabel("Display time zone").selectOption(NY);
  await expect(page).toHaveURL(/#evidence\?tz=America\/New_York/);
  for (const name of ["Timeline", "Communications", "Content reuse", "Writing characteristics", "Style change"]) {
    await tab(page, name).click();
    await expect(page).toHaveURL(/tz=America\/New_York/);
    await expect(side(page).getByLabel("Display time zone")).toHaveValue(NY);
  }
  await page.goBack();
  await expect(tab(page, "Writing characteristics")).toHaveAttribute("aria-current", "page");
  await page.goForward();
  await expect(tab(page, "Style change")).toHaveAttribute("aria-current", "page");
  await page.reload();
  await expect(tab(page, "Style change")).toHaveAttribute("aria-current", "page");
  await expect(side(page).getByLabel("Display time zone")).toHaveValue(NY);

  // ---- Timeline: the 23-hour day of the US clock change, its records, the audited view ----
  await tab(page, "Timeline").click();
  const bar = page.locator("[data-bucket]").nth(6);
  await expect(bar).toHaveAttribute("aria-label", /8 Mar 2026/, { timeout: 30_000 });
  await g(page, 3, "timeline", "Timeline", "loaded", "The timeline counts explicit times per day in New York time, with assumed and undated times kept apart.");
  const n = Number(await bar.getAttribute("data-count"));
  await bar.click();
  await expect(page.getByTestId("records-count")).toHaveText(`${n} records`);
  await g(page, 4, "timeline-bar-records", "Timeline", "bar drilldown", "Clicking the day of the clock change lists exactly the records counted in that bar.", page.getByTestId("timeline"));
  const heat = page.getByTestId("heatmap");
  await g(page, 5, "timeline-heatmap", "Timeline", "heatmap and event comparison", "The weekday by hour grid and the event comparison sit below the records.", heat);
  await g(page, 6, "timeline-latency", "Timeline", "turn latency", "Turn latency is measured per conversation and withheld where a time is missing or assumed.", page.getByTestId("latency"));
  // A record past the first page of Evidence: the list reads on and shows the selected row.
  const last = page.getByTestId("records").locator("[data-record]").last();
  const ref = (await last.getAttribute("data-record"))!;
  await last.getByRole("button", { name: /^Open E\d row \d+ in Evidence$/ }).click();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
  const row = page.locator(`[data-ref="${ref}"]`);
  await expect(row).toHaveAttribute("aria-selected", "true", { timeout: 30_000 });
  await inView(row);
  expect(await views(page, caseId)).toBe(0); // selecting is not reading
  await page.getByTestId("evidence-detail").getByRole("button", { name: "Open message" }).click();
  await expect(page.getByTestId("evidence-text")).toBeVisible();
  expect(await views(page, caseId)).toBe(1);
  await g(page, 7, "evidence-message-open", "Evidence", "audited message view", "A record opened from the timeline shows its text only through the audited message view.");
  await page.goBack();
  await expect(tab(page, "Timeline")).toHaveAttribute("aria-current", "page");
  await expect(page.getByTestId("records-count")).toHaveText(`${n} records`);

  // ---- Communications: focus, co-posting, the edge drawer, a record in Evidence ----
  await tab(page, "Communications").click();
  await page.getByLabel("Focus account").selectOption(refs["E1:harbour-desk"]!);
  await page.getByRole("group", { name: "Edge types" }).getByRole("button", { name: /Co-posting/ }).click();
  const table = page.getByRole("table", { name: "Observed edges" });
  await expect(table.locator("[data-edge]")).toHaveCount(9, { timeout: 30_000 });
  await g(page, 8, "communications", "Communications", "focus harbour-desk", "Communications shows the one-hop view around harbour-desk with its reply and co-posting edges.");
  await g(page, 9, "communications-edge-table", "Communications", "edge table", "The complete edge table lists every observed edge with its count, records and time notes.", page.getByTestId("edge-table"));
  const evidence = table.getByRole("row", { name: "Evidence for Reply focus → account with pilot-line" });
  await evidence.click();
  const drawer = page.getByTestId("edge-drawer");
  await expect(drawer.getByTestId("records-count")).toHaveText("6 records", { timeout: 30_000 });
  await inView(drawer.getByRole("region", { name: "Observed relationship" })); // opened from the table, in the inspector
  await g(page, 10, "communications-edge-drawer", "Communications", "edge drawer", "The edge drawer lists the six records behind three replies, each with its role.", drawer);
  await drawer.getByRole("button", { name: "Open E1 row 21 in Evidence" }).click();
  await expect(page.locator('[data-ref="E1:21"]')).toHaveAttribute("aria-selected", "true", { timeout: 30_000 });
  await page.goBack();
  await expect(page.getByTestId("edge-drawer")).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: "Close inspector" }).click();
  await expect(page.getByTestId("edge-drawer")).toHaveCount(0);
  await expect(table.getByRole("row", { name: "Evidence for Reply focus → account with pilot-line" })).toBeFocused();

  // ---- Reuse: the planted passage P1, side by side through the audited view ----
  await tab(page, "Content reuse").click();
  const reuse = page.getByTestId("reuse");
  await reuse.getByRole("button", { name: "Find repeats" }).click();
  const pairs = reuse.getByRole("table", { name: "Reuse pairs" });
  await expect(pairs.locator("[data-pair]").first()).toBeVisible({ timeout: 60_000 });
  await reuse.getByRole("group", { name: "Match class" }).getByRole("button", { name: "Near copy" }).click();
  await reuse.getByRole("group", { name: "Match class" }).getByRole("button", { name: "Normalized" }).click();
  await expect(page).toHaveURL(/rc=exact/);
  await expect(pairs.locator('[data-pair="near_copy"]')).toHaveCount(0, { timeout: 30_000 });
  await expect(reuse.locator('[data-state="updating"]')).toHaveCount(0);
  await g(page, 11, "reuse", "Reuse", "exact pairs", "Reuse lists verified exact repeats across exhibits as algorithmic candidates, without text.");
  const compare = pairs.getByRole("button", { name: "Compare E1 row 119 with E3 row 4" });
  await expect(compare).toBeVisible({ timeout: 30_000 });
  await compare.click();
  const pair = page.getByTestId("reuse-pair");
  await expect(pair.getByTestId("alignment-summary")).toContainText("0 token edits");
  await inView(pair.getByTestId("alignment-summary")); // opened from the table, shown (in the inspector)
  const before = await views(page, caseId);
  await pair.getByRole("button", { name: "Open both messages" }).click();
  await expect(pair.locator("mark")).toHaveCount(2);
  const marks = await pair.locator("mark").allTextContents();
  expect(marks[0]).toBe(marks[1]);
  // The marked span is the planted passage P1: in the E1, E3 and E5 files (expected.json "reuse").
  P1 = marks[0]!;
  for (const id of ["E1", "E3", "E5"]) expect(readFileSync(join(DEMO, EXP.exhibits[id]!.filename), "utf8")).toContain(P1);
  expect(await views(page, caseId)).toBe(before + 2);
  await g(page, 12, "reuse-pair", "Reuse", "pair opened", "The planted passage P1 is marked in both messages after an audited view of each.", pair);
  // The pair is in the shell's inspector: closing it returns focus to the pair's button.
  await page.getByRole("complementary", { name: "Inspector" }).getByRole("button", { name: "Close inspector" }).click();
  await expect(pair).toHaveCount(0);
  await expect(compare).toBeFocused();

  // ---- Writing features: a feature's records, one opened in Evidence ----
  await tab(page, "Writing characteristics").click();
  const wf = page.getByTestId("writing-features");
  await expect(wf.getByRole("table", { name: "Writing features in registry order" })).toBeVisible({ timeout: 60_000 });
  await g(page, 13, "writing-features", "Writing features", "loaded", "Writing features describe the scope feature by feature, labelled descriptive only.");
  const applies = wf.getByRole("row").filter({ has: page.getByRole("button", { name: "Records for uppercase ratio" }) });
  const appliesTo = Number((await applies.locator("td").nth(4).innerText()).split(" ")[0]);
  await wf.getByRole("button", { name: "Records for uppercase ratio" }).click();
  const records = page.getByTestId("feature-records");
  await expect(records).toContainText(`${appliesTo} records`, { timeout: 30_000 });
  await expect(records.getByRole("columnheader", { name: "Numerator" })).toBeVisible();
  await g(page, 14, "writing-feature-records", "Writing features", "feature records", "The records behind the uppercase ratio show each message's numerator and denominator.", records);
  await records.getByRole("button", { name: /^Open E\d row \d+ in Evidence$/ }).first().click();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
  await expect(page.locator('[data-ref][aria-selected="true"]')).toHaveCount(1, { timeout: 30_000 });
  await page.goBack();
  await expect(page.getByTestId("feature-records")).toBeVisible({ timeout: 30_000 });

  // ---- Style change: the planted shift in E6, abstaining; a window opens its source rows ----
  await tab(page, "Style change").click();
  const sc = page.getByTestId("style-change");
  const form = sc.getByRole("form", { name: "Scan selection" });
  await expect(form.getByLabel("Account").locator("option", { hasText: "dispatch-lead (E6)" })).toHaveCount(1, { timeout: 30_000 });
  await form.getByLabel("Account").selectOption(refs["E6:dispatch-lead"]!);
  // The stream's bounds in New York wall time (EST before 8 March, EDT after).
  await form.getByLabel(`Scan from (America/New York)`).fill("2026-03-06T06:00");
  await form.getByLabel("Reference ends").fill("2026-03-08T08:08");
  await form.getByLabel("Scan to").fill("2026-03-12T13:24");
  await form.getByRole("button", { name: "Run scan" }).click();
  await expect(page).toHaveURL(/ss=2026-03-06T11:00:00Z&sr=2026-03-08T12:08:00Z&se=2026-03-12T17:24:00Z/);
  const outcome = sc.getByTestId("style-outcome");
  await expect(outcome).toHaveAttribute("data-outcome", "abstain", { timeout: 60_000 });
  await expect(sc.getByRole("list", { name: "What the scan used" })).toContainText(`${EXP.stream.n_account_messages}Account messages`);
  await g(page, 15, "style-change", "Style change", "scan abstained", "The experimental style-change scan abstains first and shows its candidate region as uncalibrated.");
  await sc.locator('[data-window="15"]').click();
  const detail = page.getByTestId("window-detail"); // in the shell's inspector
  await expect(detail).toContainText("15 · scan");
  await g(page, 16, "style-change-window", "Style change", "window detail", "A window shows its dates, counts and descriptive deviations, and opens its source rows.", outcome);
  await detail.getByRole("button", { name: /^first: E6 row \d+$/ }).click();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
  await expect(page.locator('[data-ref][aria-selected="true"]')).toHaveCount(1, { timeout: 30_000 });
  await page.goBack();
  await expect(page.getByTestId("window-detail")).toContainText("15 · scan");

  // ---- Export selected: coverage and the message, no text in the file ----
  await tab(page, "Evidence").click();
  const firstRow = page.locator('[data-ref="E1:119"]');
  await page.getByTestId("scope-bar").getByLabel("All exhibits").uncheck(); // pick rows now
  await page.getByTestId("scope-bar").getByLabel("E1 E1-ops-room-discord.json").check();
  await expect(page).toHaveURL(/f=E1(&|$)/);
  await page.getByRole("button", { name: /Show more/ }).click();
  await page.getByRole("button", { name: /Show more/ }).click();
  await firstRow.click();
  await page.getByTestId("evidence-detail").getByRole("button", { name: "Open message" }).click();
  const text = await page.getByTestId("evidence-text").innerText();
  expect(text).toContain(P1);
  await page.getByRole("button", { name: "Export selected" }).click();
  const box = page.getByRole("group", { name: "Export" });
  await box.getByLabel("Coverage of this selection").check();
  await box.getByLabel("The open message, E1 row 119").check();
  await g(page, 17, "evidence-export", "Evidence", "export selected", "Export selected writes only the ticked results, and the message is exported as a reference without text.");
  const [file] = await Promise.all([page.waitForEvent("download"), box.getByRole("button", { name: "Download" }).click()]);
  const doc = readFileSync((await file.path())!, "utf8");
  const out = JSON.parse(doc) as { document: { contains_message_text: boolean; items: { kind: string; status: string }[] } };
  expect(out.document.contains_message_text).toBe(false);
  expect(out.document.items.map((i) => [i.kind, i.status])).toEqual([
    ["coverage", "available"],
    ["message", "available"],
  ]);
  expect(doc).not.toContain(P1);
  expect(doc).not.toContain(text.slice(0, 40));

  // ---- Keyboard only: tabs, a scope tick, the message list, the edge table ----
  await page.goto(`/case/${caseId}#evidence?tz=${NY}`);
  await tab(page, "Evidence").focus();
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("ArrowDown");
  await expect(tab(page, "Timeline")).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(tab(page, "Timeline")).toHaveAttribute("aria-current", "page");
  await tab(page, "Timeline").focus();
  await page.keyboard.press("ArrowUp");
  await page.keyboard.press("ArrowUp");
  await page.keyboard.press("ArrowUp");
  await expect(tab(page, "Evidence")).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
  const e2 = side(page).getByLabel("E2 E2-pilot-dm-telegram.json");
  await e2.focus();
  await page.keyboard.press("Space"); // untick E2: the others stay
  await expect(page).toHaveURL(/f=E1,E3,E4,E5,E6/);
  await page.keyboard.press("Space");
  await expect(page).not.toHaveURL(/f=/);
  const first = page.locator("[data-ref]").first();
  await first.focus();
  await page.keyboard.press("ArrowDown");
  await expect(page.locator("[data-ref]").nth(1)).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("evidence-text")).toBeVisible();
  await g(page, 18, "evidence-keyboard", "Evidence", "keyboard selection", "Arrow keys move through the message table and Enter opens the selected message.");
});

test("states and layout: stale snapshot, API error, collapsed scope, 1280 and 1920 px", async ({ page }) => {
  const caseId = await seedDemo(page);
  const refs = await refsOf(page, caseId);

  // The case changes elsewhere: the next pinned read is refused (409) and says so.
  await page.goto(`/case/${caseId}#communications?focus=${refs["E1:harbour-desk"]}`);
  await expect(page.getByRole("table", { name: "Observed edges" })).toBeVisible({ timeout: 30_000 });
  const other = join(FIX, "harbour_dispatch", "other-case-telegram.json");
  const added = await page.request.post(`${LIVE_API}/v1/cases/${caseId}/files`, {
    multipart: { file: { name: "other-case-telegram.json", mimeType: "application/json", buffer: readFileSync(other) } },
  });
  expect(added.status()).toBe(201);
  await page.getByRole("group", { name: "Edge types" }).getByRole("button", { name: /Co-posting/ }).click();
  const stale = page.getByTestId("communications").locator('[data-state="stale"]');
  await expect(stale).toContainText("The exhibits changed", { timeout: 30_000 });
  await g(page, 19, "communications-stale", "Communications", "stale snapshot", "When the exhibits change under an open view, the module says so instead of mixing two versions.", page.getByTestId("communications"));
  await stale.getByRole("button", { name: "Read the current exhibits" }).click();
  await expect(page.getByRole("table", { name: "Observed edges" })).toBeVisible({ timeout: 30_000 });
  await expect(side(page).getByRole("group", { name: "Exhibits" })).toContainText("other-case-telegram.json");

  // A failing route is an error with a retry, and the scope is unchanged.
  const wf = (u: URL) => u.pathname.endsWith("/writing-features");
  await page.route(wf, (route) =>
    route.fulfill({ status: 500, json: { code: "internal_error", message: "Synthetic failure.", request_id: "req-test" } }),
  );
  await tab(page, "Writing characteristics").click();
  const err = page.getByTestId("writing-features").locator('[data-state="error"]');
  await expect(err).toBeVisible({ timeout: 30_000 });
  await g(page, 20, "writing-features-error", "Writing features", "API error", "An API failure shows an error with its request id and a retry, never an empty result.");
  await page.unroute(wf);
  await err.getByRole("button", { name: /Try again|Retry/ }).click();
  await expect(page.getByRole("table", { name: "Writing features in registry order" })).toBeVisible({ timeout: 60_000 });

  // The scope folds to a rail and unfolds.
  await side(page).getByRole("button", { name: "Hide" }).click();
  await expect(page.getByRole("complementary", { name: "Scope" }).getByRole("button", { name: /Scope/ })).toHaveAttribute("aria-expanded", "false");
  await g(page, 21, "scope-collapsed", "Writing features", "scope folded", "The scope sidebar folds to a narrow rail so a module can use the full width.");
  await page.getByRole("complementary", { name: "Scope" }).getByRole("button", { name: /Scope/ }).click();
  await expect(side(page)).toBeVisible();

  // Empty: a case with no exhibits.
  const empty = (await (await page.request.post(`${LIVE_API}/v1/cases`, { data: { name: "Empty (synthetic)" } })).json()).case_id as string;
  await page.goto(`/case/${empty}#timeline`);
  await expect(page.locator('[data-state="empty"]')).toContainText("Add one to see its timeline.");
  await g(page, 22, "timeline-empty", "Timeline", "empty case", "A case without exhibits says so in each module and offers + Add exhibit in the sidebar.");

  // Layout: at 1280 and 1920 px nothing scrolls sideways, in the page or in a module table.
  const views = [
    "evidence",
    "timeline",
    `communications?focus=${refs["E1:harbour-desk"]}&et=direct,reply,co_post`,
    "reuse?rr=1",
    "writing",
    `style?sa=${refs["E6:dispatch-lead"]}&ss=2026-03-06T11:00:00Z&sr=2026-03-08T12:08:00Z&se=2026-03-12T17:24:00Z`,
  ];
  for (const width of [1280, 1920]) {
    await page.setViewportSize({ width, height: 900 });
    for (const v of views) {
      await page.goto(`/case/${caseId}#${v}`);
      await expect(page.locator("main#main")).not.toContainText("Reading", { timeout: 60_000 });
      await page.waitForTimeout(300);
      const over = await page.evaluate(() => {
        const out: string[] = [];
        if (document.documentElement.scrollWidth > window.innerWidth) out.push("page");
        for (const el of document.querySelectorAll<HTMLElement>("main#main div")) {
          const s = getComputedStyle(el);
          if ((s.overflowX === "auto" || s.overflowX === "scroll") && el.scrollWidth > el.clientWidth + 1) out.push(`${el.className} ${el.scrollWidth}>${el.clientWidth}`);
        }
        return out;
      });
      expect(over, `${width}px ${v.split("?")[0]}`).toEqual([]);
    }
  }
});
