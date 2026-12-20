// The case-first acceptance walkthrough (docs/roadmap/case-first-ui.md), against the REAL API
// (scripts/e2e_live_api.py) on the synthetic sample case that Cases installs. One investigator
// pass with mouse and keyboard, reload and Back:
//   open the sample from Cases > search inside it > inspect a conversation record > pivot to
//   Timeline > Back to the same result > bookmark it > launch a Compare draft > add a finding >
//   preview the report > follow a citation back to the exact record.
// Then the same case with the models absent, an expired old link and an unsupported exhibit, and
// the main screens at 1280, 1440 and 1920 px without a sideways scroll. Only synthetic text.
import { expect, test, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { tab } from "./caseWorkspace";

test.describe.configure({ mode: "serial", timeout: 240_000 });
test.use({ viewport: { width: 1440, height: 900 } });

const TERM = "wind";
const STATEMENT = "Synthetic statement: the bookmarked message is part of the reviewed exchange.";
const list = (page: Page) => page.getByTestId("evidence-list");
const rows = (page: Page) => list(page).locator("[data-ref], [data-artifact]");
const insp = (page: Page) => page.getByRole("complementary", { name: "Inspector" });
const selRow = (page: Page) => page.getByRole("group", { name: "Review selection" });
const noSideways = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);

let caseId = "";

test("walkthrough: sample case, search, inspect, Timeline and back, bookmark, Compare draft, finding, report citation", async ({ page }) => {
  // Cases is the landing page; the sample case is installed from it.
  await page.goto("/");
  await expect(page.getByRole("navigation", { name: "Global" }).getByRole("link", { name: "Cases", exact: true })).toHaveAttribute("aria-current", "page");
  await page.getByRole("button", { name: "Open sample case" }).click();
  await expect(page).toHaveURL(/\/case\/[0-9a-f]{32}/, { timeout: 60_000 });
  caseId = /\/case\/([0-9a-f]{32})/.exec(page.url())![1]!;
  await expect(tab(page, "Overview")).toHaveAttribute("aria-current", "page");
  await expect(page.getByRole("region", { name: "Case header" })).toContainText("Harbour tips (demo)");

  // Search inside the case from the header (keyboard: "/" focuses it).
  await page.locator("body").click({ position: { x: 5, y: 5 } });
  await page.keyboard.press("/");
  const box = page.getByRole("searchbox", { name: "Search this case" });
  await expect(box).toBeFocused();
  await box.fill(TERM);
  await box.press("Enter");
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
  await expect(page).toHaveURL(/s=[0-9a-f]{32}/);
  await expect(list(page).getByRole("heading", { name: "Search results" })).toBeVisible({ timeout: 30_000 });
  expect(decodeURIComponent(page.url())).not.toContain(TERM);

  // Inspect a conversation record: the first hit (mouse), then Enter opens the audited view.
  await rows(page).first().click();
  await expect(page).toHaveURL(/[?&]m=E\d+\.[0-9a-f]{32}\.\d+/);
  const hitUrl = page.url();
  await page.keyboard.press("Enter");
  await expect(insp(page).getByRole("heading", { level: 2 })).toContainText(/^Message · E\d+ row \d+$/);
  await expect(insp(page).getByTestId("evidence-text")).toBeVisible({ timeout: 30_000 });
  await expect(insp(page).getByRole("button", { name: "Copy reference" })).toBeVisible();
  await expect(insp(page).locator('section[data-section="thread"]')).toBeVisible();

  // Pivot to the Timeline: the same record is the selection there, in the same ItemInspector,
  // with its placement first.
  await insp(page).getByRole("button", { name: "In Timeline" }).click();
  await expect(tab(page, "Timeline")).toHaveAttribute("aria-current", "page");
  const placed = insp(page).getByTestId("timeline-selected");
  await expect(placed).toBeVisible({ timeout: 30_000 });
  await expect(placed).toContainText("How it is known");
  await expect(insp(page).locator('section[data-section="review"]')).toBeVisible();
  // Reload keeps the selection and the inspector.
  await page.reload();
  await expect(insp(page).getByTestId("timeline-selected")).toBeVisible({ timeout: 30_000 });

  // Back returns to the same search result, selected.
  await page.goBack();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
  expect(page.url()).toBe(hitUrl);
  await expect(list(page).getByRole("heading", { name: "Search results" })).toBeVisible({ timeout: 30_000 });
  await expect(rows(page).first()).toHaveAttribute("aria-selected", "true");

  // Bookmark it from the keyboard ("b" acts on the open item when nothing is ticked).
  await rows(page).first().focus();
  await page.keyboard.press("b");
  await expect(insp(page).locator('section[data-section="review"]')).toContainText(/Bookmarked/i, { timeout: 30_000 });

  // A Compare draft from two ticked messages of two accounts, with the mouse.
  await list(page).getByRole("button", { name: "Clear search" }).click();
  await expect(list(page).getByRole("heading", { name: "Search results" })).toHaveCount(0);
  const msgs = list(page).locator("[data-ref]");
  await expect(page).not.toHaveURL(/[?&]s=/);
  // The whole scope again (a page of 50), not the search hits still shown while it is read.
  await expect.poll(() => msgs.count(), { timeout: 30_000 }).toBeGreaterThan(20);
  await msgs.nth(0).locator('input[type="checkbox"]').check();
  const heads = await msgs.first().locator("xpath=ancestor::table[1]").locator("thead th").allTextContents();
  const acc = heads.findIndex((h) => /^\s*Account/.test(h));
  expect(acc).toBeGreaterThan(0);
  const first = (await msgs.nth(0).locator("td").nth(acc).textContent()) ?? "";
  let other = 1;
  const n = await msgs.count();
  while (other < n - 1 && (await msgs.nth(other).locator("td").nth(acc).textContent()) === first) other += 1;
  await msgs.nth(other).locator('input[type="checkbox"]').check();
  await selRow(page).getByRole("button", { name: "Compare selected", exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`/case/${caseId}/compare\\?src=evidence&qm=`));
  const draft = page.getByTestId("compare-draft");
  await expect(draft.getByRole("checkbox")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("button", { name: "Compare", exact: true })).toBeDisabled();
  await page.goBack();
  await expect(page.getByTestId("review-count")).toHaveText("2 selected", { timeout: 30_000 });

  // Add a finding from the bookmark.
  await tab(page, "Findings").click();
  await page.getByRole("button", { name: "New finding" }).click();
  const form = page.getByRole("form", { name: "New finding" });
  await form.getByLabel("Statement", { exact: true }).fill(STATEMENT);
  await form.getByLabel(/^Rationale/).fill("Synthetic rationale.");
  await form.getByLabel(/^Uncertainty/).fill("Synthetic uncertainty.");
  await form.getByRole("button", { name: "Add from bookmarks" }).click();
  await form.getByRole("list", { name: "Bookmarked records" }).getByRole("button", { name: /^Add / }).first().click();
  await form.getByRole("button", { name: "Record finding" }).click();
  await expect(page.getByTestId("finding-detail")).toContainText(STATEMENT, { timeout: 30_000 });

  // Preview the report and follow its citation back to the exact record.
  await tab(page, "Reports").click();
  const preview = page.getByTestId("report-preview");
  await expect(preview).toContainText(STATEMENT, { timeout: 30_000 });
  await preview.getByRole("link").first().click();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
  expect(new URL(page.url()).hash).toContain(new URL(hitUrl).hash.match(/m=[^&]+/)![0]);
  await expect(list(page).locator('[aria-selected="true"]')).toHaveCount(1, { timeout: 30_000 });
  await page.goBack();
  await expect(tab(page, "Reports")).toHaveAttribute("aria-current", "page");
});

test("absent models: Compare is gated with the reason; descriptive analysis still runs", async ({ page }) => {
  await page.route(`${LIVE_API}/v1/models`, (r) => r.fulfill({ status: 200, json: { models: [] } }));
  await page.goto(`/case/${caseId}/compare`);
  await expect(page.getByText("None installed").first()).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("link", { name: "Settings > Models" }).first()).toHaveAttribute("href", "/settings/models");
  await expect(page.getByRole("button", { name: "Compare", exact: true })).toBeDisabled();
  await page.goto(`/case/${caseId}#analysis`);
  await expect(page.getByTestId("analysis-index")).toContainText("unavailable", { timeout: 30_000 });
  await page.goto(`/case/${caseId}#writing`);
  await expect(page.getByRole("table", { name: "Writing features in registry order" })).toBeVisible({ timeout: 60_000 });
});

test("an expired old link and a message from an earlier exhibit version say so", async ({ page, request }) => {
  // A case that no longer exists: old section links and the legacy bench link.
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Gone (synthetic)" } });
  const gone = (await made.json()).case_id as string;
  expect((await request.delete(`${LIVE_API}/v1/cases/${gone}`)).ok()).toBe(true);
  await page.goto(`/case/${gone}#evidence`);
  await expect(page.locator("main#main")).toContainText(/no longer available|not found|could not be found/i, { timeout: 30_000 });
  await page.goto(`/?case=${gone}`);
  await expect(page.locator("main#main")).toContainText(/no longer available|not found|could not be found|not valid/i, { timeout: 30_000 });

  // A selection from an earlier parse of an exhibit: the inspector names it, nothing is guessed.
  await page.goto(`/case/${caseId}#timeline?m=E1.${"0".repeat(32)}.1`);
  await expect(insp(page)).toContainText(/not in the case now|earlier version/i, { timeout: 30_000 });
});

test("an unsupported exhibit is listed with its hash and an honest reading", async ({ page, request }) => {
  const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, {
    multipart: { file: { name: "unknown-format.qz9", mimeType: "application/octet-stream", buffer: Buffer.from("synthetic bytes with no reader") } },
  });
  expect(r.status(), await r.text()).toBe(201);
  await page.goto(`/case/${caseId}#evidence?vw=files`);
  const row = list(page).locator("[data-artifact]").filter({ hasText: "unknown-format.qz9" });
  await expect(row).toBeVisible({ timeout: 30_000 });
  await row.click();
  await expect(insp(page)).toContainText("No reader supports this file");
  await expect(insp(page)).toContainText("SHA-256");
});

test("main screens at 1280, 1440 and 1920 px: no sideways scroll, inspector beside the view", async ({ page }) => {
  const views = ["overview", "evidence", "evidence?vw=conv", "timeline", "communications", "analysis", "authorship", "writing", "findings", "reports"];
  for (const width of [1280, 1440, 1920]) {
    await page.setViewportSize({ width, height: 900 });
    for (const v of views) {
      await page.goto(`/case/${caseId}#${v}`);
      await expect(page.locator("main#main")).toBeVisible();
      await page.waitForLoadState("networkidle");
      expect(await noSideways(page), `${width} ${v}`).toBe(false);
    }
  }
});
