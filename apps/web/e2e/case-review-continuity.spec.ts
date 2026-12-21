// FF10: review, tagging and workspace continuity, against the REAL API. The spec owns its API
// (startOwnApi) so it can kill it and restart it over the same cases and audit trail; the browser
// still calls LIVE_API and forward() routes those calls to it (so it runs in the live project). That kill and
// restart is the "restart". The case is the synthetic Harbour Dispatch demo (E1-E6) plus harbour_mixed
// (E7-E10). Flow: review across pages from mixed earlier states, a second tab's conflicting
// change, reverse the operation (partial: the conflict keeps its newer value, listed per item),
// tag then reverse the tag from the Operations list, save a named view in a narrowed scope,
// change scope, restart the API and the browser, reopen the view (scope, filters, ticked records
// and last position), move its position by reviewing, and see a removed exhibit's refs resolve to
// an explicit unavailable state. With FF_GALLERY=<dir> it writes screenshots at 1440 and 1920.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { API_PORT, startOwnApi } from "./liveApi";
import { FIX } from "./caseWorkspace";

test.describe.configure({ mode: "serial", timeout: 900_000 });
test.use({ viewport: { width: 1440, height: 900 } });

type Exhibit = { filename: string; media_type: string; mapping?: Record<string, string> | null; reader?: string; intended_type?: string; declaration?: object };
const DEMO = join(FIX, "harbour_demo");
const MIXED = join(FIX, "harbour_mixed");
const DEMO_EXP = JSON.parse(readFileSync(join(DEMO, "expected.json"), "utf8")) as { exhibits: Record<string, Exhibit> };
const MIXED_EXP = JSON.parse(readFileSync(join(MIXED, "expected.json"), "utf8")) as { exhibits: Record<string, Exhibit> };
const GALLERY = process.env.FF_GALLERY;
const VIEW_NAME = "Synthetic view: E1 and E2 follow-ups";

async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  for (const [w, h] of [
    [1440, 900],
    [1920, 1080],
  ] as const) {
    await page.setViewportSize({ width: w, height: h });
    await page.waitForTimeout(250);
    await page.screenshot({ path: join(GALLERY, `FF10-${name}-${w}.png`) });
  }
  await page.setViewportSize({ width: 1440, height: 900 });
}

async function seed(request: APIRequestContext, api: string): Promise<string> {
  const made = await request.post(`${api}/v1/cases`, { data: { name: "Harbour continuity (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  const add = async (dir: string, fileId: string, ex: Exhibit) => {
    const multipart: Record<string, string | { name: string; mimeType: string; buffer: Buffer }> = {
      file_id: fileId,
      file: { name: ex.filename, mimeType: ex.media_type, buffer: readFileSync(join(dir, ex.filename)) },
    };
    if (ex.mapping) Object.assign(multipart, { mapping: JSON.stringify(ex.mapping), mapping_source: "examiner" });
    const message = !ex.intended_type || ex.intended_type === "message";
    if (!message && ex.reader) multipart.reader = ex.reader;
    if (ex.declaration) multipart.declaration = JSON.stringify(ex.declaration);
    const r = await request.post(`${api}/v1/cases/${caseId}/${message ? "files" : "exhibits"}`, { multipart });
    expect(r.status()).toBe(201);
  };
  for (const [id, ex] of Object.entries(DEMO_EXP.exhibits)) await add(DEMO, id, ex);
  for (const [id, ex] of Object.entries(MIXED_EXP.exhibits)) await add(MIXED, id, ex);
  return caseId;
}

const datedRows = (page: Page) => page.getByRole("table", { name: "Evidence in time order" }).locator("tbody tr[data-ref]");
const toolbar = (page: Page) => page.getByRole("group", { name: "Review selection" });
const count = (page: Page) => page.getByTestId("review-count");
const status = (page: Page) => page.getByTestId("review-status");
const stateOf = (page: Page, i: number) => datedRows(page).nth(i).locator("[data-review-state]");

test("reverse across pages, tag reversal, named view after restart, unavailable refs", async ({ page, request, browser }) => {
  const api = await startOwnApi(API_PORT + 50);
  try {
    await api.forward(page);
    const caseId = await seed(request, api.url);
    const open = async (p: Page, hash = "evidence") => {
      await p.goto(`/case/${caseId}#${hash}`);
      await expect(datedRows(p).first()).toBeVisible({ timeout: 30_000 });
    };
    await open(page);
    const rows = datedRows(page);

    // 1. Mixed earlier states: rows 1-2 for follow-up, row 3 not relevant.
    await rows.nth(1).locator('input[type="checkbox"]').check();
    await rows.nth(2).locator('input[type="checkbox"]').check();
    await toolbar(page).getByRole("button", { name: "Follow-up", exact: true }).click();
    await expect(status(page)).toHaveText("2 of 2 marked for follow-up.");
    await toolbar(page).getByRole("button", { name: "Clear" }).click();
    await rows.nth(3).locator('input[type="checkbox"]').check();
    await toolbar(page).getByRole("button", { name: "Not relevant", exact: true }).click();
    await expect(status(page)).toContainText("1 of 1 marked not relevant");
    await toolbar(page).getByRole("button", { name: "Clear" }).click();

    // 2. Review across pages: a Shift-range from row 1 to row 59 (past the first page of 50).
    await rows.nth(1).click();
    await page.getByRole("button", { name: /^Show more \(/ }).click();
    await expect(rows).toHaveCount(100);
    await rows.nth(59).click({ modifiers: ["Shift"] });
    await expect(count(page)).toHaveText("59 selected");
    await toolbar(page).getByRole("button", { name: "Reviewed", exact: true }).click();
    await expect(status(page)).toHaveText("59 of 59 marked reviewed.");
    await expect(stateOf(page, 2)).toHaveAttribute("data-review-state", "reviewed");

    // 3. A second window changes row 4 after the operation.
    const other = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const b = await other.newPage();
    await api.forward(b);
    await open(b);
    await datedRows(b).nth(4).click();
    await b.keyboard.press("u");
    await expect(status(b)).toContainText("marked for follow-up");
    await other.close();

    // 4. Reverse: each item back to its own earlier value; the conflict keeps its newer value
    //    and is listed with its reason.
    await page.getByTestId("review-undo").click();
    await expect(status(page)).toContainText("Reversed: 58 of 59 put back; 1 changed in another tab or window");
    const failures = page.getByRole("table", { name: "Items the reversal did not change" });
    await expect(failures.locator("tbody tr")).toHaveCount(1);
    await expect(failures).toContainText("Changed in another tab or window");
    await expect(failures).toContainText("Follow-up");
    await expect(stateOf(page, 1)).toHaveAttribute("data-review-state", "needs_follow_up");
    await expect(stateOf(page, 2)).toHaveAttribute("data-review-state", "needs_follow_up");
    await expect(stateOf(page, 3)).toHaveAttribute("data-review-state", "not_relevant");
    await expect(stateOf(page, 4)).toHaveAttribute("data-review-state", "needs_follow_up");
    await expect(stateOf(page, 5)).toHaveAttribute("data-review-state", "unreviewed");
    await expect(stateOf(page, 59)).toHaveAttribute("data-review-state", "unreviewed");
    await shot(page, "01-partial-reversal");

    // 5. Tag three rows, then reverse the tag from the Operations list (scope shown per row).
    await toolbar(page).getByRole("button", { name: "Clear" }).click();
    for (const i of [10, 11, 12]) await rows.nth(i).locator('input[type="checkbox"]').check();
    await toolbar(page).getByRole("button", { name: "Tag…" }).click();
    await page.locator("#review-tag-input").fill("Synthetic gate tag");
    await page.getByRole("button", { name: "Add tag" }).click();
    await expect(status(page)).toHaveText("3 of 3 tagged.");
    await toolbar(page).getByRole("button", { name: "Operations" }).click();
    const ops = page.getByRole("table", { name: "Review operations" });
    const tagRow = ops.locator("tbody tr").first();
    await expect(tagRow).toContainText("Tagged “Synthetic gate tag”");
    await expect(tagRow).toContainText(/3 items in E\d/);
    await expect(ops.locator("tbody tr").nth(1)).toContainText("Reversal");
    await shot(page, "02-operations");
    await tagRow.getByRole("button", { name: /^Reverse:/ }).click();
    await expect(page.getByTestId("review-ops-status")).toContainText("3 of 3 put back");
    await expect(ops.locator("tbody tr").nth(1)).toContainText("reversed");
    const facets = (await (await request.get(`${api.url}/v1/cases/${caseId}/artifacts?limit=1`)).json()).review;
    expect(facets.tags).toEqual([]);
    await page.getByTestId("review-ops").getByRole("button", { name: "Close" }).click();

    // 6. A narrowed scope with a filter, two ticked records and an open item: save it as a view.
    await open(page, "evidence?f=E1,E2");
    await expect(page).toHaveURL(/f=E1,E2/);
    const scoped = datedRows(page);
    await scoped.nth(0).locator('input[type="checkbox"]').check();
    await scoped.nth(1).locator('input[type="checkbox"]').check();
    await scoped.nth(6).click();
    await expect(scoped.nth(6)).toHaveAttribute("aria-selected", "true");
    const positionRef = await scoped.nth(6).getAttribute("data-ref");
    await toolbar(page).getByRole("button", { name: "Views" }).click();
    const views = page.getByTestId("workspace-views");
    await views.getByLabel("Name for the current place").fill(VIEW_NAME);
    await views.getByRole("button", { name: "Save view" }).click();
    await expect(page.getByTestId("views-status")).toContainText("2 ticked records, with the current position");
    await shot(page, "03-saved-views");
    // The name is never in the URL.
    expect(decodeURIComponent(page.url())).not.toContain("Synthetic view");

    // Change scope: every exhibit again, nothing ticked.
    await open(page, "evidence");
    await expect(page).not.toHaveURL(/f=E1/);

    // 7. Restart the API (kill and start over the same store) and the browser.
    await api.restart();
    await page.context().close();
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const p2 = await ctx.newPage();
    await api.forward(p2);
    await open(p2);
    await toolbar(p2).getByRole("button", { name: "Views" }).click();
    const views2 = p2.getByTestId("workspace-views");
    await views2.getByRole("button", { name: `Open ${VIEW_NAME}` }).click();
    await expect(p2).toHaveURL(/f=E1,E2/);
    await expect(p2).toHaveURL(/wv=[0-9a-f]{32}/);
    await expect(count(p2)).toHaveText("2 selected", { timeout: 30_000 });
    await expect(p2.getByTestId("view-open")).toContainText(VIEW_NAME);
    const current = p2.locator(`tbody tr[data-ref="${positionRef}"]`);
    await expect(current).toHaveAttribute("aria-selected", "true");
    // Review progress in the open view moves its last position.
    await current.focus();
    await p2.keyboard.press("r");
    await expect(status(p2)).toContainText("marked reviewed");
    const wv = /wv=([0-9a-f]{32})/.exec(p2.url())![1]!;
    await expect
      .poll(async () => (await (await request.get(`${api.url}/v1/cases/${caseId}/review/views/${wv}`)).json()).position?.status)
      .toBe("available");
    const before = await (await request.get(`${api.url}/v1/cases/${caseId}/review/views/${wv}`)).json();
    expect(before.position_at).not.toBeNull();
    expect(before.refs.map((r: { status: string }) => r.status)).toEqual(["available", "available"]);

    // 8. An exhibit is removed: the view's refs from it resolve to an explicit unavailable state.
    const gone = before.refs[0].ref.file_id as string;
    expect((await request.delete(`${api.url}/v1/cases/${caseId}/files/${gone}`)).status()).toBe(204);
    const kept = before.refs.filter((r: { ref: { file_id: string } }) => r.ref.file_id !== gone).length;
    await p2.goto("about:blank"); // a fresh load: the old page holds the earlier exhibit list
    await open(p2);
    await toolbar(p2).getByRole("button", { name: "Views" }).click();
    await p2.getByTestId("workspace-views").getByRole("button", { name: `Open ${VIEW_NAME}` }).click();
    const unavailable = p2.getByTestId("view-unavailable");
    await expect(unavailable).toBeVisible({ timeout: 30_000 });
    await expect(unavailable.getByRole("table", { name: "Unavailable saved references" }).locator("tbody tr").first()).toContainText(
      "its exhibit or row is no longer in the case",
    );
    await expect(count(p2)).toHaveText(kept ? `${kept} selected` : "Nothing selected");
    await shot(p2, "04-unavailable-refs");
    // No sideways page scroll at 1440 px.
    expect(await p2.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await ctx.close();
  } finally {
    api.kill();
  }
});
