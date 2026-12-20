// BT01 (experimental) Clock reconciliation (Analysis; it was inside the Timeline tab), against the REAL API on the synthetic
// clocks fixture (tests/fixtures/synthetic_only/clocks_harbour): the examiner declares anchors
// by naming rows, holds one out, ticks the rows to place and the reset row; the result shows
// intervals on the reference clock, an ambiguous order, the insufficient post-reset segment,
// the held-out check, and drills to the source row. truth.json is never used here.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, makeCase, shot } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 180_000 });

type Row = { file_id: string; source_row: number; native_time: string };
const CLK = join(FIX, "clocks_harbour");
const DECL = JSON.parse(readFileSync(join(CLK, "declarations.json"), "utf8")) as {
  logs: Record<string, { filename: string; declaration: Record<string, unknown> }>;
  resets: { file_id: string; first_source_row: number }[];
  anchors: { anchor_id: string; role: string; records: Row[] }[];
  targets: Row[];
};

async function addLogs(request: APIRequestContext, caseId: string) {
  for (const [fid, x] of Object.entries(DECL.logs)) {
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/device-logs`, {
      multipart: {
        file_id: fid,
        declaration: JSON.stringify(x.declaration),
        file: { name: x.filename, mimeType: "text/csv", buffer: readFileSync(join(CLK, x.filename)) },
      },
    });
    expect(r.status()).toBe(201);
  }
}

const name = (r: { file_id: string; source_row: number }) => `${r.file_id} row ${r.source_row}`;

async function declare(page: Page) {
  const panel = page.getByTestId("clocks");
  for (const a of DECL.anchors) for (const r of a.records) await panel.getByLabel(`Anchor for ${name(r)}`, { exact: true }).fill(a.anchor_id);
  await panel.getByLabel("Use of anchor H1").selectOption("held_out");
  for (const t of DECL.targets) await panel.getByLabel(`Place ${name(t)}`, { exact: true }).check();
  const reset = DECL.resets[0]!;
  await panel.getByLabel(`Reset starts at ${reset.file_id} row ${reset.first_source_row}`, { exact: true }).check();
}

test("clocks: declared anchors place records with intervals, ambiguous order and source drilldown", async ({ page, request }) => {
  const caseId = await makeCase(request, ["E1"]);
  await addLogs(request, caseId);
  await page.goto(`/case/${caseId}#clocks`);
  const panel = page.getByTestId("clocks");
  await expect(panel.getByText("Experimental", { exact: true })).toBeVisible({ timeout: 30_000 });
  await expect(panel.getByTestId("clocks-note")).toContainText("not verified to UTC");
  const records = panel.getByRole("table", { name: "Device records" });
  await expect(records.locator("tbody tr")).toHaveCount(31);
  // Native times are shown exactly as written, including the unreadable one.
  await expect(records.getByText("14/03/2026 2?:??:??")).toBeVisible();
  await expect(panel.getByRole("button", { name: "Reconcile" })).toBeDisabled();

  await declare(page);
  await expect(panel.getByRole("table", { name: "Declared anchors" }).locator("tbody tr")).toHaveCount(3);
  await panel.getByRole("button", { name: "Reconcile" }).click();

  const placed = panel.getByRole("table", { name: "Reconciled records" });
  await expect(placed.locator("tbody tr")).toHaveCount(6);
  await expect(panel.getByTestId("clocks-status")).toContainText("Result: partial");
  const cctv = placed.locator("tr", { hasText: "E7 row 8" });
  await expect(cctv).toContainText("placed");
  await expect(cctv).toContainText("A1, A2 (left out: H1)");
  await expect(cctv).toContainText(/14\/03\/2026 21:05:0\d\.\d{3}/);
  await expect(placed.locator("tr", { hasText: "E7 row 13" })).toContainText("insufficient anchors");

  const order = panel.getByRole("table", { name: "Order of placed records" });
  await expect(order.locator("tr", { hasText: "E7 row 8" }).filter({ hasText: "E8 row 7" })).toContainText("ambiguous order");
  await expect(order.locator("tr", { hasText: "E7 row 8" }).filter({ hasText: "E9 row 7" })).toContainText("before");
  const held = panel.getByRole("table", { name: "Held-out checks" });
  await expect(held.locator("tbody tr")).toHaveCount(2);
  await expect(held.locator("tbody tr").first()).toContainText("consistent");
  const segs = panel.getByRole("table", { name: "Clock segments" });
  await expect(segs.locator("tr", { hasText: "insufficient anchors" })).toHaveCount(1);
  await shot(page, "clocks-reconciled", panel);

  // Drilldown to the source row of a placed record.
  await cctv.getByRole("button", { name: "Source row" }).click();
  const src = page.getByTestId("clocks-source");
  await expect(src.locator('[data-field="exhibit"]')).toHaveText("E7 (E7-cctv-events.csv)");
  await expect(src.locator('[data-field="row"]')).toHaveText("8");
  await expect(src.locator('[data-field="native-time"]')).toHaveText("2026-03-14 21:03:22.4");
  await expect(page).toHaveURL(/ck=E7:8/);
  await expect(records.getByTestId("clk-row-E7:8")).toHaveAttribute("aria-current", "true");
});

test("clocks: an anchor without a reference record is refused; a case without device logs says so", async ({ page, request }) => {
  const caseId = await makeCase(request, ["E1"]);
  await addLogs(request, caseId);
  await page.goto(`/case/${caseId}#clocks`);
  const panel = page.getByTestId("clocks");
  const a1 = DECL.anchors[0]!.records.filter((r) => r.file_id !== "E9");
  for (const r of a1) await panel.getByLabel(`Anchor for ${name(r)}`, { exact: true }).fill("A1");
  await panel.getByLabel(`Place ${name(DECL.targets[0]!)}`, { exact: true }).check();
  await panel.getByRole("button", { name: "Reconcile" }).click();
  await expect(panel.getByRole("alert")).toContainText("exactly one record on the reference clock");

  const empty = await makeCase(request, ["E1"]);
  await page.goto(`/case/${empty}#clocks`);
  await expect(page.getByTestId("clocks").getByText("No device logs in this case.")).toBeVisible({ timeout: 30_000 });
});
