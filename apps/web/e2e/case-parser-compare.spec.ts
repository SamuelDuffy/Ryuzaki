// BT07 (experimental): "Parser comparison" in the exhibit detail of an SMS-backup XML export,
// against the REAL API (scripts/e2e_live_api.py). Fixtures: tests/fixtures/synthetic_only/
// sms_backup (hand-seeded; expected.json holds the planted cases). Expected rows and kinds come
// from that file, never from the app. Reached from the scope sidebar's exhibit row; no new tab.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, shot, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1280, height: 900 } });
test.describe.configure({ timeout: 180_000 });

const DIR = join(FIX, "sms_backup");
type Want = { ordinal: number | null; kind: string; parser: string | null };
const EXP = JSON.parse(readFileSync(join(DIR, "expected.json"), "utf8")) as {
  files: Record<string, { filename: string; cases: Record<string, Want[]> }>;
};

async function seed(request: APIRequestContext, key: "planted" | "clean"): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Mobile export (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  const name = EXP.files[key]!.filename;
  const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, {
    multipart: { file_id: "E1", file: { name, mimeType: "application/xml", buffer: readFileSync(join(DIR, name)) } },
  });
  expect(r.status()).toBe(201);
  return caseId;
}

test("planted losses surface in a labelled table; no new tab; source pivot narrows to a row", async ({ page, request }) => {
  const caseId = await seed(request, "planted");
  await page.goto(`/case/${caseId}#evidence`);

  // No new top-level tab for this feature.
  await expect(tab(page, "Evidence")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("navigation", { name: "Case sections" }).getByRole("link", { name: /parser/i })).toHaveCount(0);

  // The exhibit row in the scope sidebar, then the exhibit in the table.
  const side = page.getByTestId("scope-bar");
  await expect(side.getByRole("group", { name: "Exhibits" })).toBeVisible({ timeout: 30_000 });
  const row = page.locator('[data-artifact^="E1:"]').first();
  await expect(row).toBeVisible({ timeout: 30_000 });
  await row.click();

  const section = page.getByTestId("parser-compare");
  await expect(section.getByText("EXPERIMENTAL")).toBeVisible();
  await expect(section.getByRole("table")).toHaveCount(0);
  await section.getByRole("button", { name: "Compare parsers" }).click();

  // The agreement notice is always shown.
  await expect(page.getByTestId("parser-notice")).toContainText("does not show the export is complete", { timeout: 30_000 });

  // Per-parser counts: both parsers named; rows read differ (the DOM parser stops at the damage).
  const counts = section.getByRole("table", { name: "Counts per parser" });
  await expect(counts.getByRole("columnheader", { name: "Stream parser" })).toBeVisible();
  await expect(counts.getByRole("columnheader", { name: "DOM parser" })).toBeVisible();
  const readRow = counts.getByRole("row", { name: /^Rows read/ });
  await expect(readRow.getByRole("cell").nth(0)).not.toHaveText(await readRow.getByRole("cell").nth(1).innerText());

  // Every planted case appears as a finding row of that kind (and row, where it has one).
  const table = section.getByRole("table", { name: "Parser disagreements and findings" });
  await expect(table).toBeVisible();
  for (const [name, wants] of Object.entries(EXP.files.planted!.cases)) {
    for (const w of wants) {
      const sel = `tr[data-kind="${w.kind}"]` + (w.ordinal != null ? `[data-row="${w.ordinal}"]` : "") + (w.parser ? `[data-parser="${w.parser}"]` : "");
      await expect(table.locator(sel).first(), `${name}: ${sel}`).toBeVisible();
    }
  }
  // Source links carry the row, byte offset and line. No message text appears anywhere.
  await expect(table.locator('tr[data-kind="source_normalization"][data-row="5"]')).toContainText(/row 5 · byte \d+ · line \d+/);
  await expect(page.getByText("Synthetic message")).toHaveCount(0);
  await shot(page, "bt07-parser-compare", section);

  // The source pivot narrows the table to one row; the type filter narrows to one kind.
  await table.locator('tr[data-kind="source_normalization"]').getByRole("button", { name: "Only row 5" }).click();
  await expect(table.locator("tbody tr[data-row]:not([data-row='5'])")).toHaveCount(0);
  await section.getByRole("button", { name: "Show every row" }).click();
  await section.getByLabel("Finding type").selectOption("duplicate_id");
  await expect(table.locator("tbody tr")).toHaveCount(1);

  // No horizontal scroll at 1280.
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  // No export text in the URL.
  expect(decodeURIComponent(page.url())).not.toMatch(/Synthetic|\+1555/);
});

test("a clean export says nothing was found, and that this is not proof of completeness", async ({ page, request }) => {
  const caseId = await seed(request, "clean");
  await page.goto(`/case/${caseId}#evidence`);
  await page.locator('[data-artifact^="E1:"]').first().click({ timeout: 30_000 });
  const section = page.getByTestId("parser-compare");
  await section.getByRole("button", { name: "Compare parsers" }).click();
  await expect(section.locator('[data-state="empty"]')).toContainText("does not show the export is complete", { timeout: 30_000 });
  await expect(section.getByRole("table", { name: "Parser disagreements and findings" })).toHaveCount(0);
});
