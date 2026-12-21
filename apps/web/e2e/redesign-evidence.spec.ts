// Redesign, Evidence lane: one Evidence section with five views of the same scoped evidence,
// facets above the list, the selection count with its actions beside it, Compare selected, the
// Timeline and Connections pivots, keyboard rows and the inspector, and view, sort, selection
// and scroll kept across sections and Back. Against the REAL API (scripts/e2e_live_api.py) on the
// synthetic Harbour Dispatch demo (E1-E6) plus harbour_mixed (E7 PNG, E8 log, E9 file, E10 chat).
// With EV_SHOTS=<dir> it writes the lane's screenshots at 1920x1080 and 1440x900.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, tab } from "./caseWorkspace";

test.describe.configure({ mode: "serial", timeout: 240_000 });

type Exhibit = { filename: string; media_type: string; mapping?: Record<string, string> | null; reader?: string; intended_type?: string; declaration?: object };
const DEMO = join(FIX, "harbour_demo");
const MIXED = join(FIX, "harbour_mixed");
const DEMO_EXP = JSON.parse(readFileSync(join(DEMO, "expected.json"), "utf8")) as { exhibits: Record<string, Exhibit> };
const MIXED_EXP = JSON.parse(readFileSync(join(MIXED, "expected.json"), "utf8")) as { exhibits: Record<string, Exhibit> };
const SHOTS = process.env.EV_SHOTS;

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Harbour evidence views (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  const add = async (dir: string, fileId: string, ex: Exhibit) => {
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

const list = (page: Page) => page.getByTestId("evidence-list");
const rows = (page: Page) => list(page).locator("[data-ref], [data-artifact]");
const count = (page: Page) => page.getByTestId("review-count");
const selRow = (page: Page) => page.getByRole("group", { name: "Review selection" });

const shots: { file: string; screen: string; caption: string }[] = [];
async function shot(page: Page, name: string, screen: string, caption: string) {
  if (!SHOTS) return;
  for (const [w, h] of [
    [1920, 1080],
    [1440, 900],
  ] as const) {
    await page.setViewportSize({ width: w, height: h });
    await page.waitForTimeout(300);
    const file = `${name}-${w}.png`;
    await page.screenshot({ path: join(SHOTS, file) });
    shots.push({ file, screen, caption: `${caption} ${w}x${h}.` });
  }
  await page.setViewportSize({ width: 1440, height: 900 });
}

let caseId = "";
test.beforeAll(async ({ request }) => {
  caseId = await seed(request);
});
test.afterAll(async () => {
  if (!SHOTS) return;
  const { writeFileSync } = await import("node:fs");
  writeFileSync(join(SHOTS, "manifest.json"), JSON.stringify(shots, null, 2));
});
test.use({ viewport: { width: 1440, height: 900 } });

test("five views in the section nav; a view never changes the shared type scope", async ({ page }) => {
  await page.goto(`/case/${caseId}#evidence`);
  await expect(rows(page).first()).toBeVisible({ timeout: 30_000 });
  const nav = page.getByRole("navigation", { name: "Case sections" });
  for (const v of ["Conversations", "Media", "Files", "Locations"]) await expect(nav.getByRole("link", { name: v, exact: true })).toBeVisible();
  await expect(list(page).getByRole("heading", { name: "All artifacts" })).toBeVisible();
  await expect(page.getByTestId("evidence-facets")).toBeVisible();
  await shot(page, "01-all-artifacts", "Evidence > All artifacts", "All artifacts: facets above the list, the selection row, day groups, times with their zone.");

  // Files: documents, video, audio and unparsed files, read without touching `k`.
  await tab(page, "Files").click();
  await expect(page).toHaveURL(/vw=files/);
  expect(page.url()).not.toMatch(/[?&]k=/);
  await expect(list(page).getByRole("heading", { name: "Files" })).toBeVisible();
  await expect(rows(page).first()).toBeVisible({ timeout: 30_000 });
  for (const r of await rows(page).all()) expect(await r.getAttribute("data-artifact")).not.toBeNull();
  await shot(page, "02-files", "Evidence > Files", "Files: whole files with type, size, SHA-256 and file checks.");

  // Conversations: grouped by exhibit and native conversation id; choosing one lists its messages.
  // Regression (CI, PR #113): a conversation picked while later pages were still being read got
  // a key that a later page changed, so its messages never opened. Slow pages widen that window.
  const laterPages = /\/artifacts\?.*cursor=/;
  await page.route(laterPages, async (route) => {
    await new Promise((r) => setTimeout(r, 1500));
    await route.continue();
  });
  await tab(page, "Conversations").click();
  await expect(page).toHaveURL(/vw=conv/);
  expect(page.url()).not.toMatch(/[?&]k=/);
  const convs = page.getByTestId("conversations").locator("[data-conversation]");
  await expect(convs.first()).toBeVisible({ timeout: 30_000 });
  await convs.first().click();
  await expect(page).toHaveURL(/cv=E\d+\.[0-9a-f]{32}\.\d+/);
  await expect(list(page).getByText(/^reading [\d,]+ of [\d,]+ messages…$/)).toHaveCount(0, { timeout: 30_000 });
  await expect(rows(page).first()).toBeVisible();
  for (const r of await rows(page).all()) expect(await r.getAttribute("data-ref")).not.toBeNull();
  await page.unroute(laterPages);
  await shot(page, "03-conversations", "Evidence > Conversations", "Conversations beside the chosen conversation's messages.");
  // The conversation is a ref, never the native id or any text.
  expect(decodeURIComponent(page.url())).not.toMatch(/chan-|gate-|subject/);

  await tab(page, "Media").click();
  await expect(page.getByTestId("media-gallery")).toBeVisible({ timeout: 30_000 });
  await shot(page, "04-media", "Evidence > Media", "Media: audited thumbnails.");
  await tab(page, "Locations").click();
  await expect(page).toHaveURL(/vw=map/);
  await shot(page, "05-locations", "Evidence > Locations", "Locations on a local plane.");
});

test("facets above the list filter through the URL; selection actions sit beside the count", async ({ page }) => {
  await page.goto(`/case/${caseId}#evidence`);
  await expect(rows(page).first()).toBeVisible({ timeout: 30_000 });
  // Tick two messages from two accounts: Compare selected opens a Compare draft with both slots.
  const msgs = list(page).locator("[data-ref]");
  await msgs.nth(0).locator('input[type="checkbox"]').check();
  const firstAccount = (await msgs.nth(0).locator("td").nth(4).textContent()) ?? "";
  let other = 1;
  while ((await msgs.nth(other).locator("td").nth(4).textContent()) === firstAccount) other += 1;
  await msgs.nth(other).locator('input[type="checkbox"]').check();
  await expect(count(page)).toHaveText("2 selected");
  for (const name of ["Reviewed", "Follow-up", "Not relevant", "Tag…", "Bookmark", "Export selected", "Build exhibit", "Compare selected", "Timeline"])
    await expect(selRow(page).getByRole("button", { name, exact: true })).toBeVisible();
  await shot(page, "06-selection-actions", "Evidence > selection", "Two messages ticked: review state, tag, bookmark, export, exhibit, Compare selected and the pivots beside the count.");
  const qRef = (await msgs.nth(0).getAttribute("data-ref")) ?? "";
  const kRef = (await msgs.nth(other).getAttribute("data-ref")) ?? "";
  await selRow(page).getByRole("button", { name: "Compare selected", exact: true }).click();
  // The Compare draft contract: refs only (message refs and opaque account refs), never a label.
  await expect(page).toHaveURL(new RegExp(`/case/${caseId}/compare\\?src=evidence&qm=E\\d+\\.[0-9a-f]{32}\\.\\d+&qa=[0-9a-f]{32}&km=E\\d+\\.[0-9a-f]{32}\\.\\d+&ka=[0-9a-f]{32}$`));
  expect(decodeURIComponent(page.url())).not.toContain(firstAccount);
  // Compare fills both slots and asks for the roles to be confirmed.
  const draft = page.getByTestId("compare-draft");
  await expect(draft).toBeVisible({ timeout: 30_000 });
  await expect(draft).toContainText(`${qRef.split(":")[0]}.`);
  await expect(draft).toContainText(`${kRef.split(":")[0]}.`);
  await expect(draft.getByRole("checkbox")).toBeVisible({ timeout: 30_000 });
  await page.goBack();
  await expect(count(page)).toHaveText("2 selected", { timeout: 30_000 });

  // The same account twice: the reason, not the action.
  await selRow(page).getByRole("button", { name: "Clear", exact: true }).click();
  await msgs.nth(0).locator('input[type="checkbox"]').check();
  let same = 1;
  while ((await msgs.nth(same).locator("td").nth(4).textContent()) !== firstAccount) same += 1;
  await msgs.nth(same).locator('input[type="checkbox"]').check();
  await expect(selRow(page).getByRole("button", { name: "Compare selected", exact: true })).toBeDisabled();
  await expect(page.getByTestId("compare-why")).toContainText("same account");

  // Timeline pivot carries the selected source and account; Back returns to the same view.
  await selRow(page).getByRole("button", { name: "Timeline", exact: true }).click();
  await expect(page).toHaveURL(/#timeline\?.*f=E\d+.*a=[0-9a-f]{32}/);
  await page.goBack();
  await expect(count(page)).toHaveText("2 selected", { timeout: 30_000 });

  // A facet: Review > Bookmarked only is named on the button and kept in the URL.
  await page.locator('[data-facet="review"]').click();
  await page.getByTestId("review-facets").getByRole("checkbox", { name: "Bookmarked only" }).check();
  await expect(page).toHaveURL(/bm=1/);
  await expect(page.locator('[data-facet="review"]')).toContainText("Bookmarked");
  await page.keyboard.press("Escape");
  await shot(page, "07-facets", "Evidence > facets", "A facet in force is named on its button; Clear filters resets them.");
  await page.getByRole("button", { name: "Clear filters" }).click();
  await expect(page).not.toHaveURL(/bm=1/);
});

test("keyboard: rows, Enter opens the inspector, Shift-range, shortcuts in the overlay; view and scroll on Back", async ({ page }) => {
  await page.goto(`/case/${caseId}#evidence`);
  await expect(rows(page).first()).toBeVisible({ timeout: 30_000 });
  await rows(page).first().focus();
  await page.keyboard.press("ArrowDown");
  await expect(rows(page).nth(1)).toBeFocused();
  await expect(page).toHaveURL(/[?&]m=E\d+\./);
  await page.keyboard.press("Enter");
  const insp = page.getByRole("complementary", { name: "Inspector" });
  await expect(insp).toBeVisible();
  await expect(insp.getByRole("heading", { level: 2 })).toContainText(/^Message · E\d+ row \d+$/);
  await shot(page, "08-inspector", "Evidence > inspector", "Enter opens the row in the inspector beside the list.");
  await rows(page).nth(1).focus();
  await page.keyboard.press("Space");
  await page.keyboard.press("Shift+ArrowDown");
  await page.keyboard.press("Shift+ArrowDown");
  await expect(count(page)).toHaveText("3 selected");
  // Shift-click across rows: a server-resolved range with an exact count.
  await selRow(page).getByRole("button", { name: "Clear", exact: true }).click();
  await rows(page).nth(0).click();
  await rows(page).nth(9).click({ modifiers: ["Shift"] });
  await expect(count(page)).toHaveText("10 selected");

  await rows(page).nth(5).focus();
  await page.keyboard.press("?");
  const dlg = page.getByRole("dialog", { name: "Keyboard shortcuts" });
  await expect(dlg).toContainText("Next unreviewed item");
  await expect(dlg).toContainText("Evidence view: Conversations");
  await shot(page, "09-shortcuts", "Shortcut overlay", "The overlay lists the Evidence and review keys.");
  await page.keyboard.press("Escape");

  // v c switches to Conversations; Back returns to All artifacts with the list scrolled as left.
  const box = list(page).locator("[data-scroll]").first();
  await box.evaluate((el) => (el.scrollTop = 400));
  await page.locator("body").click({ position: { x: 5, y: 5 } });
  await page.keyboard.press("v");
  await page.keyboard.press("c");
  await expect(page).toHaveURL(/vw=conv/);
  await page.goBack();
  await expect(page).not.toHaveURL(/vw=conv/);
  await expect(rows(page).first()).toBeVisible({ timeout: 30_000 });
  await expect.poll(() => list(page).locator("[data-scroll]").first().evaluate((el) => el.scrollTop)).toBeGreaterThan(300);
});

test("case search results carry type, source, time and match location, and Back keeps the run", async ({ page }) => {
  await page.goto(`/case/${caseId}#evidence`);
  await expect(rows(page).first()).toBeVisible({ timeout: 30_000 });
  const box = page.getByRole("searchbox", { name: "Search this case" });
  await box.fill("gate");
  await box.press("Enter");
  await expect(page).toHaveURL(/s=[0-9a-f]{32}/);
  await expect(list(page).getByRole("heading", { name: "Search results" })).toBeVisible({ timeout: 30_000 });
  const head = page.getByTestId("evidence-table").first().locator("thead");
  for (const h of ["Time", "Type", "Source", "Match"]) await expect(head.getByRole("columnheader", { name: h })).toBeVisible();
  await expect(page.getByTestId("match-location").first()).toBeVisible();
  await expect(page.getByTestId("search-scope-note")).toContainText("narrow only this list");
  expect(decodeURIComponent(page.url())).not.toContain("gate&");
  await shot(page, "10-search-results", "Case search results", "Search results: type, source, time and where it matched; the note says which filters narrow the search.");
  const url = page.url();
  await tab(page, "Timeline").click();
  await page.goBack();
  expect(page.url()).toBe(url);
  await expect(box).toHaveValue("gate");
});
