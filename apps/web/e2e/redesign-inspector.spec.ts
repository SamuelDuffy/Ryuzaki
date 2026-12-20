// redesign-inspector: one evidence inspector beside every section, against the REAL API on the
// synthetic Harbour Dispatch exhibits. Covers the fixed section order, collapsible sections that
// remember the viewer's choice, collapse without losing the selection, close returning focus to
// the row, the same item beside an Analysis view (audited open there too), and the wide mode.
// With RP_GALLERY=<dir> it writes screenshots at 1920x1080 and 1440x900.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, makeCase } from "./caseWorkspace";

test.describe.configure({ timeout: 180_000 });
const GALLERY = process.env.RP_GALLERY;
const pane = (page: Page) => page.getByRole("complementary", { name: "Inspector" });

async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  await page.waitForTimeout(250);
  await page.screenshot({ path: join(GALLERY, `${name}.png`), fullPage: false });
}

test("the inspector: identity first, sections in order, collapse, close, beside another section, wide", async ({ page, request }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  const caseId = await makeCase(request, ["E1", "E2"], "Inspector (synthetic)");
  await page.goto(`/case/${caseId}#evidence`);
  const row = page.locator('[data-ref="E2:1"]');
  await row.click({ timeout: 30_000 });

  // Identity and provenance first, then the fixed section order.
  const detail = page.getByTestId("evidence-detail");
  await expect(pane(page)).toBeVisible();
  await expect(pane(page).getByRole("heading", { level: 2 })).toHaveText(/^Message · E2 row 1$/);
  await expect(detail.getByTestId("inspector-identity")).toContainText("harbour-desk");
  await expect(detail.getByTestId("inspector-identity").getByRole("button", { name: "Copy reference" })).toBeVisible();
  await expect(detail.getByRole("group", { name: "Go to" }).getByRole("button", { name: "Show in source" })).toBeVisible();
  const order = await detail.locator("section[data-section]").evaluateAll((els) => els.map((x) => x.getAttribute("data-section")));
  expect(order.slice(0, 4)).toEqual(["content", "thread", "mentions", "review"]);
  expect(order.indexOf("xcase")).toBeGreaterThan(order.indexOf("review"));
  // Every section has contextual help.
  for (const id of order) await expect(detail.locator(`section[data-section="${id}"]`).getByRole("button", { name: /^Help: / })).toHaveCount(1);
  await shot(page, "inspector-message-1920");

  // A collapsed section stays collapsed for this viewer across a reload; the selection is kept.
  const thread = detail.locator('section[data-section="thread"]');
  await thread.getByRole("button", { name: "Thread", exact: true }).click();
  await expect(thread).toHaveAttribute("data-open", "false");
  await page.reload();
  await expect(page.locator('section[data-section="thread"]')).toHaveAttribute("data-open", "false", { timeout: 30_000 });
  await expect(row).toHaveAttribute("aria-selected", "true");
  await page.locator('section[data-section="thread"]').getByRole("button", { name: "Thread", exact: true }).click();

  // Collapse keeps the selection; expand shows the same item again.
  await pane(page).getByRole("button", { name: "Collapse inspector" }).click();
  await expect(pane(page).getByRole("button", { name: "Expand inspector" })).toBeVisible();
  expect(page.url()).toMatch(/[?&]m=E2\.[0-9a-f]{32}\.1/);
  await pane(page).getByRole("button", { name: "Expand inspector" }).click();
  await expect(detail).toContainText("harbour-desk");

  // Close clears the selection and returns focus to the row that opened it.
  await row.click();
  await pane(page).getByRole("button", { name: "Close inspector" }).click();
  await expect(pane(page)).toBeHidden();
  expect(page.url()).not.toMatch(/[?&]m=/);
  await expect(row).toBeFocused();

  // The same item beside an Analysis view (Content reuse): the shell's selection inspector reads the one row and opens
  // the message through the same audited view.
  await row.click();
  const m = new URL(page.url()).hash.match(/m=([^&]+)/)?.[1];
  expect(m).toBeTruthy();
  await page.goto(`/case/${caseId}#reuse?m=${m}`);
  await expect(page.locator('main#main[data-module="reuse"]')).toBeVisible({ timeout: 30_000 });
  await expect(pane(page).getByRole("heading", { level: 2 })).toHaveText("Message · E2 row 1", { timeout: 30_000 });
  await expect(detail.getByTestId("inspector-identity")).toContainText("harbour-desk");
  await expect(detail.getByRole("link", { name: "Open in Evidence" })).toBeVisible();
  await detail.getByRole("button", { name: "Open message" }).click();
  await expect(page.getByTestId("evidence-text")).toBeVisible();
  const history = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json();
  expect((history.events as { event: string; kind?: string }[]).filter((x) => x.event === "content_viewed" && x.kind === "evidence_message")).toHaveLength(1);
  await shot(page, "inspector-beside-reuse-1920");

  // Wide mode gives wide content most of the workspace, and is remembered.
  await pane(page).getByRole("button", { name: "Widen the inspector (w)" }).click();
  await expect(pane(page)).toHaveAttribute("data-wide", "true");
  expect((await pane(page).boundingBox())!.width).toBeGreaterThan(700);
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await page.keyboard.press("w");
  await expect(pane(page)).not.toHaveAttribute("data-wide", "true");

  // Laptop width: the inspector beside Evidence still leaves the list readable.
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`/case/${caseId}#evidence?m=${m}`);
  await expect(pane(page)).toBeVisible({ timeout: 30_000 });
  await shot(page, "inspector-message-1440");
});

test("SQLite pages: outlined EXPERIMENTAL notice and the wide inspector (brief item 2)", async ({ page, request }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const dir = join(FIX, "sqlite_inspect");
  const exp = JSON.parse(readFileSync(join(dir, "expected.json"), "utf8")) as { db: string; wal_file: string };
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "App database (synthetic)" } });
  const caseId: string = (await made.json()).case_id;
  for (const [fid, name] of [
    ["E1", exp.db],
    ["E2", exp.wal_file],
  ] as const) {
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, {
      multipart: { file_id: fid, file: { name, mimeType: "application/octet-stream", buffer: readFileSync(join(dir, name)) } },
    });
    expect(r.status()).toBe(201);
  }
  await page.goto(`/case/${caseId}#evidence`);
  await page.locator('[data-artifact^="E1:"]').first().click({ timeout: 30_000 });
  const section = page.getByTestId("sqlite-inspect");
  await expect(section.locator('[data-experimental="true"]')).toBeVisible();
  await expect(section.locator('[data-experimental="true"]')).toContainText("never recovered facts");
  await section.getByRole("button", { name: "Inspect", exact: true }).click();
  await expect(page.getByTestId("sqlite-notice")).toBeVisible({ timeout: 30_000 });
  const narrow = (await pane(page).boundingBox())!.width;
  expect(narrow).toBeGreaterThanOrEqual(300);
  await page.locator('section[data-section="examination"]').getByRole("button", { name: "Widen", exact: true }).click();
  await expect(pane(page)).toHaveAttribute("data-wide", "true");
  expect((await pane(page).boundingBox())!.width).toBeGreaterThan(narrow + 200); // the workspace keeps room for its list and scope
  // No sideways scroll inside the inspector at the wide size.
  const overflow = await page.getByTestId("evidence-detail").evaluate((el) => el.scrollWidth - el.clientWidth);
  expect(overflow).toBeLessThanOrEqual(1);
  await shot(page, "inspector-sqlite-wide-1440");
  await page.setViewportSize({ width: 1920, height: 1080 });
  await shot(page, "inspector-sqlite-wide-1920");
});
