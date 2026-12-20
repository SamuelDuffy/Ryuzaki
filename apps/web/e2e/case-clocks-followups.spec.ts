// BT01 follow-ups (experimental), against the REAL API on the synthetic drift fixture
// (tests/fixtures/synthetic_only/clocks_drift): device logs are added from the Clocks card in
// the Timeline tab (no new tab), a linear drift fit places records where offset-only cannot, the
// drift estimate is withheld when the anchors are too close, and saved declarations are versioned
// and drawn in the Timeline lane only under the explicit policy. truth.json is never used here.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, shot, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1280, height: 900 } });
test.describe.configure({ timeout: 180_000 });

type Row = { file_id: string; source_row: number };
type Anchor = { anchor_id: string; role: string; records: Row[] };
const DIR = join(FIX, "clocks_drift");
const DECL = JSON.parse(readFileSync(join(DIR, "declarations.json"), "utf8")) as {
  logs: Record<string, { filename: string; declaration: Record<string, string | number | null> }>;
  anchors: Anchor[];
  short_anchors: Anchor[];
  targets: Row[];
  drift_ppm_max: number;
  minimum_span_s: number;
};
const name = (r: Row) => `${r.file_id} row ${r.source_row}`;

async function emptyCase(request: APIRequestContext) {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Clock drift (synthetic)" } });
  expect(made.status()).toBe(201);
  return (await made.json()).case_id as string;
}

async function addLogs(request: APIRequestContext, caseId: string) {
  for (const [fid, x] of Object.entries(DECL.logs)) {
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/device-logs`, {
      multipart: {
        file_id: fid,
        declaration: JSON.stringify(x.declaration),
        file: { name: x.filename, mimeType: "text/csv", buffer: readFileSync(join(DIR, x.filename)) },
      },
    });
    expect(r.status()).toBe(201);
  }
}

async function declare(page: Page, anchors: Anchor[]) {
  const panel = page.getByTestId("clocks");
  for (const a of anchors) for (const r of a.records) await panel.getByLabel(`Anchor for ${name(r)}`, { exact: true }).fill(a.anchor_id);
  for (const a of anchors) if (a.role === "held_out") await panel.getByLabel(`Use of anchor ${a.anchor_id}`).selectOption("held_out");
  for (const t of DECL.targets) await panel.getByLabel(`Place ${name(t)}`, { exact: true }).check();
}

async function driftSettings(page: Page, bound = DECL.drift_ppm_max) {
  const panel = page.getByTestId("clocks");
  await panel.getByLabel("Clock model").selectOption("drift");
  await panel.getByLabel("Drift bound (ppm)").fill(String(bound));
  await panel.getByLabel("Minimum anchor span (s)").fill(String(DECL.minimum_span_s));
}

test("clocks: device logs are added from the Clocks card and a drift fit places what offset-only cannot", async ({ page, request }) => {
  const caseId = await emptyCase(request);
  await page.goto(`/case/${caseId}#clocks`);
  const panel = page.getByTestId("clocks");
  await expect(panel.getByText("No device logs in this case.")).toBeVisible({ timeout: 30_000 });
  await expect(panel.getByText("Experimental", { exact: true })).toBeVisible();

  // Add both logs through the form, declaring how each is read (table first, then the form).
  const add = panel.getByRole("form", { name: "Add a device log" });
  for (const [fid, x] of Object.entries(DECL.logs)) {
    const d = x.declaration;
    await add.getByLabel("Device log (.csv)").setInputFiles({ name: x.filename, mimeType: "text/csv", buffer: readFileSync(join(DIR, x.filename)) });
    await add.getByLabel("Device kind").selectOption(String(d.device_kind));
    await add.getByLabel("Time column").selectOption(String(d.time_column));
    await add.getByLabel("Record id column").selectOption(String(d.record_id_column));
    await add.getByLabel("Event column").selectOption(String(d.label_column));
    await add.getByLabel("Time written as").selectOption(String(d.time_format));
    await add.getByLabel("Resolution (s)").fill(String(d.resolution_s));
    await add.getByLabel("Rounding").selectOption(String(d.rounding));
    await add.getByLabel("Exhibit label").fill(fid);
    await add.getByRole("button", { name: "Add device log" }).click();
    await expect(panel.getByRole("table", { name: "Device logs" }).locator("tr", { hasText: x.filename })).toBeVisible({ timeout: 30_000 });
  }
  const logs = panel.getByRole("table", { name: "Device logs" });
  await expect(logs.locator("tbody tr")).toHaveCount(2);
  await expect(logs.locator("tr", { hasText: "E1-door-access.csv" })).toContainText("Access control log");
  await expect(logs.locator("tr", { hasText: "E2-cctv-events.csv" })).toContainText("8");
  const records = panel.getByRole("table", { name: "Device records" });
  await expect(records.locator("tbody tr")).toHaveCount(15);
  await expect(records.getByText("2026-03-20 22:59:15.0")).toBeVisible();

  // Offset only: the six hours of anchors contradict a constant offset; the drift estimate says why.
  await declare(page, DECL.anchors);
  await panel.getByLabel("Reference clock").selectOption("E1");
  await panel.getByRole("button", { name: "Reconcile" }).click();
  const placed = panel.getByRole("table", { name: "Reconciled records" });
  await expect(placed.locator("tr", { hasText: name(DECL.targets[0]!) })).toContainText("anchors contradict each other", { timeout: 30_000 });
  const drift = panel.getByTestId("drift-E2-0");
  await expect(drift).toContainText("A1, A2, A3");
  await expect(drift).toContainText(/\+\d+\.\d to \+\d{3}\.\d/);

  // Linear drift within the declared bound: every record placed, held-out check consistent.
  await driftSettings(page);
  await panel.getByRole("button", { name: "Reconcile" }).click();
  await expect(panel.getByTestId("clocks-status")).toContainText("Result: ready", { timeout: 30_000 });
  await expect(panel.getByTestId("clocks-status")).toContainText("linear drift within 300 ppm");
  await expect(placed.locator("tr", { hasText: name(DECL.targets[0]!) })).toContainText("placed");
  await expect(panel.getByRole("table", { name: "Held-out checks" }).locator("tbody tr").first()).toContainText("consistent");
  await expect(panel.getByRole("table", { name: "Order of placed records" }).locator("tbody tr").first()).toContainText("before");
  await expect(panel.getByRole("table", { name: "Clock segments" })).toContainText("Offset at first anchor (s)");
  await shot(page, "clocks-drift", panel);
  // No sideways scroll at 1280 px.
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("clocks: drift is withheld when the anchors are too close together", async ({ page, request }) => {
  const caseId = await emptyCase(request);
  await addLogs(request, caseId);
  await page.goto(`/case/${caseId}#clocks`);
  const panel = page.getByTestId("clocks");
  await expect(panel.getByRole("table", { name: "Device records" }).locator("tbody tr")).toHaveCount(15, { timeout: 30_000 });
  await declare(page, DECL.short_anchors);
  await panel.getByLabel("Reference clock").selectOption("E1");
  await driftSettings(page);
  await panel.getByRole("button", { name: "Reconcile" }).click();
  await expect(panel.getByTestId("clocks-status")).toContainText("Result: insufficient", { timeout: 30_000 });
  await expect(panel.getByTestId("drift-E2-0")).toContainText("Withheld: anchors closer than the minimum span");
  const placed = panel.getByRole("table", { name: "Reconciled records" });
  await expect(placed.locator("tr", { hasText: name(DECL.targets[0]!) })).toContainText("insufficient anchors");
  await expect(placed.locator("tr", { hasText: name(DECL.targets[0]!) })).not.toContainText("20/03/2026"); // no interval on the reference clock
});

test("clocks: saved declarations are versioned and the Timeline lane uses them only when asked", async ({ page, request }) => {
  const caseId = await emptyCase(request);
  await addLogs(request, caseId);
  // Clock reconciliation is an Analysis module; the Timeline draws its lane when shown.
  await page.goto(`/case/${caseId}#clocks?g=hour&from=2026-03-20&to=2026-03-20`);
  const panel = page.getByTestId("clocks");
  await expect(panel.getByRole("table", { name: "Device records" }).locator("tbody tr")).toHaveCount(15, { timeout: 30_000 });
  await declare(page, DECL.anchors);
  await panel.getByLabel("Reference clock").selectOption("E1");
  await driftSettings(page);

  const decls = panel.getByTestId("clock-declarations");
  await expect(decls.getByLabel("Save as the declaration of")).toHaveValue("E2");
  await decls.getByRole("button", { name: "Save declaration" }).click();
  await expect(panel.getByTestId("decl-E2-v1")).toContainText("linear drift within 300 ppm", { timeout: 30_000 });
  await panel.getByLabel("Drift bound (ppm)").fill("250");
  await decls.getByRole("button", { name: "Save declaration" }).click();
  await expect(panel.getByTestId("decl-E2-v2")).toContainText("linear drift within 250 ppm", { timeout: 30_000 });
  await expect(panel.getByTestId("decl-E2-v1")).toBeVisible();

  // Nothing is drawn from saved declarations until the examiner picks the policy.
  await tab(page, "Timeline").click();
  await expect(page.locator("[data-bucket]").first()).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("reconciled")).toHaveCount(0);
  await tab(page, "Clock reconciliation").click();
  await decls.getByLabel("Timeline lane").selectOption("latest_saved");
  await expect(panel.getByTestId("decl-E2-v2")).toContainText("used (ready)", { timeout: 30_000 });
  await tab(page, "Timeline").click();
  const card = page.getByTestId("reconciled");
  await expect(card).toContainText("From the saved clock declarations", { timeout: 30_000 });
  await expect(card.getByText("Experimental", { exact: true })).toBeVisible();
  const table = card.getByRole("table", { name: "Reconciled device times (experimental)" });
  await expect(table.locator("tbody tr")).toHaveCount(3); // two targets and the held-out record
  await expect(table.locator("tbody tr").first()).toContainText("E2 declaration v2");
  await expect(page.getByTestId("reconciled-lane").getByRole("button")).toHaveCount(3);
  await shot(page, "clocks-saved-lane", card);
  await tab(page, "Clock reconciliation").click();
  await decls.getByLabel("Timeline lane").selectOption("latest_saved");
  await expect(panel.getByTestId("decl-E2-v2")).toContainText("used (ready)", { timeout: 30_000 });
  await expect(panel.getByTestId("decl-E2-v1")).toContainText("older version, not used");

  // Off: the lane is gone; counts never changed.
  await decls.getByLabel("Timeline lane").selectOption("off");
  await tab(page, "Timeline").click();
  await expect(page.locator("[data-bucket]").first()).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("reconciled")).toHaveCount(0);
  await tab(page, "Clock reconciliation").click();

  // Saved versions persist; a new visit starts with the visit policy (nothing drawn), and Load
  // brings a version back into the form.
  await page.reload();
  await expect(panel.getByTestId("decl-E2-v2")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("reconciled")).toHaveCount(0);
  await panel.getByRole("button", { name: "Load E2 version 1" }).click();
  await expect(panel.getByLabel("Clock model")).toHaveValue("drift");
  await expect(panel.getByLabel("Drift bound (ppm)")).toHaveValue("300");
  await expect(panel.getByLabel(`Anchor for ${name(DECL.anchors[0]!.records[1]!)}`, { exact: true })).toHaveValue("A1");
  await expect(panel.getByLabel("Use of anchor H1")).toHaveValue("held_out");
  await panel.getByRole("button", { name: "Reconcile" }).click();
  await expect(panel.getByTestId("clocks-status")).toContainText("Result: ready", { timeout: 30_000 });
  await shot(page, "clocks-saved-table", panel.getByTestId("clock-declarations"));
});
