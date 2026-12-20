// ER03: the Fragility section of the Overview tab, against the REAL API (scripts/e2e_live_api.py).
// Photogrammetry: three rendered views of one floor plane (tests/fixtures/synthetic_only/fragility)
// with the fixture's two frozen plans, one driven by view E1 and one stable; the runs are made
// through the API (the plan editor for several views is not in the UI) and read in the UI, then
// reopened. Timeline: a run declared in the UI form on two synthetic CSV exhibits. With
// RP_GALLERY=<dir> it also writes review screenshots.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX } from "./caseWorkspace";

test.use({ viewport: { width: 1280, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 180_000 });

type Plan = { measurement_id: string; views: Record<string, unknown>; tolerance: unknown; perturbations: unknown[] };
const DIR = join(FIX, "fragility");
const EXP = JSON.parse(readFileSync(join(DIR, "expected.json"), "utf8")) as {
  images: Record<string, { filename: string }>;
  plans: Record<"driven_by_one_view" | "stable", Plan>;
};
const GALLERY = process.env.RP_GALLERY;

async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  await page.waitForTimeout(200);
  await page.screenshot({ path: join(GALLERY, `${name}.png`), fullPage: false });
}

async function newCase(request: APIRequestContext, name: string): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name } });
  expect(made.status()).toBe(201);
  return (await made.json()).case_id;
}

let caseId = "";
const runIds: Record<string, string> = {};

test.beforeAll(async ({ request }) => {
  caseId = await newCase(request, "Three views (synthetic)");
  for (const [fileId, img] of Object.entries(EXP.images)) {
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, {
      multipart: { file_id: fileId, file: { name: img.filename, mimeType: "image/png", buffer: readFileSync(join(DIR, img.filename)) } },
    });
    expect(r.status()).toBe(201);
  }
  const rows = (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/artifacts?kind=image`)).json()).rows as {
    ref: { file_id: string };
  }[];
  const refs = Object.fromEntries(rows.map((x) => [x.ref.file_id, x.ref]));
  for (const name of ["driven_by_one_view", "stable"] as const) {
    const p = EXP.plans[name];
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/fragility`, {
      data: {
        input: {
          analysis: "plane_measurement",
          measurement_id: p.measurement_id,
          views: Object.entries(p.views).map(([fileId, declaration]) => ({ image: refs[fileId], declaration })),
        },
        tolerance: p.tolerance,
        perturbations: p.perturbations,
      },
    });
    expect(r.status()).toBe(201);
    runIds[name] = (await r.json()).run.run_id;
  }
});

test("one dominant view is named, a stable plan stays stable, and both runs survive reopening", async ({ page }) => {
  await page.goto(`/case/${caseId}#fragility`);
  const panel = page.getByTestId("fragility");
  await expect(panel.getByRole("heading", { name: "Fragility" })).toBeVisible({ timeout: 30_000 });

  const driven = panel.locator(`[data-run="${runIds.driven_by_one_view}"]`);
  const stable = panel.locator(`[data-run="${runIds.stable}"]`);
  await expect(driven.getByText("Experimental")).toBeVisible();
  const table = driven.getByRole("table", { name: "Plane measurement across views: baseline and perturbations" });
  const leaveOutE1 = table.getByRole("row", { name: /Leave out E1/ });
  await expect(leaveOutE1.getByRole("cell", { name: "Beyond", exact: true })).toBeVisible();
  await expect(leaveOutE1.getByRole("button", { name: "Open E1 in Evidence" })).toBeVisible();
  await expect(table.getByRole("row", { name: /Leave out E2/ }).getByRole("cell", { name: "Within", exact: true })).toBeVisible();
  await expect(table.getByRole("row", { name: /Baseline/ })).toContainText("3 of 3 views");
  await expect(driven).toContainText("2 of 11 beyond");

  await expect(stable).toContainText("0 of 11 beyond");
  await expect(stable.locator('tr[data-verdict="beyond_tolerance"]')).toHaveCount(0);
  await expect(stable.locator('tr[data-verdict="within_tolerance"]')).toHaveCount(11);

  // No sideways scroll at 1280 px.
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await driven.scrollIntoViewIfNeeded();
  await shot(page, "ER03-fragility-overview");

  // Reopening (a fresh page load) keeps both runs exactly.
  await page.reload();
  await expect(panel.locator("[data-run]")).toHaveCount(2, { timeout: 30_000 });
  await expect(panel.locator(`[data-run="${runIds.driven_by_one_view}"]`)).toContainText("2 of 11 beyond");
  await expect(panel.locator(`[data-run="${runIds.stable}"]`)).toContainText("0 of 11 beyond");

  // The source pivot opens the driving view in the Evidence tab.
  await panel
    .locator(`[data-run="${runIds.driven_by_one_view}"]`)
    .getByRole("row", { name: /Leave out E1/ })
    .getByRole("button", { name: "Open E1 in Evidence" })
    .click();
  await expect(page).toHaveURL(/#evidence\?f=E1/);
  await expect(page.getByTestId("evidence-detail")).toBeVisible({ timeout: 30_000 });
});

test("a timeline run declared in the form leaves out each exhibit in turn", async ({ page, request }) => {
  const id = await newCase(request, "Timeline (synthetic)");
  const mapping = JSON.stringify({ speaker: "who", text: "body", timestamp: "at", conversation_id: "thread" });
  const csv = (times: string[]) =>
    Buffer.from(["who,at,thread,body", ...times.map((t, i) => `Synth A,${t},t1,synthetic line ${i} about the tide`)].join("\n") + "\n");
  const d1 = "2026-03-01T12:00:00Z";
  const d2 = "2026-03-02T12:00:00Z";
  for (const [fileId, times] of [
    ["E1", [d1, d1, d1, d1, d1]],
    ["E2", [d1, d2, d2, d2]],
  ] as const) {
    const r = await request.post(`${LIVE_API}/v1/cases/${id}/files`, {
      multipart: { file_id: fileId, mapping, mapping_source: "examiner", file: { name: `${fileId}.csv`, mimeType: "text/csv", buffer: csv([...times]) } },
    });
    expect(r.status()).toBe(201);
  }
  await page.goto(`/case/${id}#fragility`);
  const panel = page.getByTestId("fragility");
  await expect(panel.getByText("No fragility runs yet.")).toBeVisible({ timeout: 30_000 });
  await panel.getByRole("button", { name: "New timeline run" }).click();
  const form = panel.getByRole("form", { name: "New timeline fragility run" });
  await expect(form).toContainText("3 perturbations");
  await form.getByRole("button", { name: "Run" }).click();
  const table = panel.getByRole("table", { name: "Timeline counts: baseline and perturbations" });
  await expect(table.getByRole("row", { name: /Baseline/ })).toContainText("6 records on 2026-03-01");
  const e1 = table.getByRole("row", { name: /Leave out E1/ });
  await expect(e1.getByRole("cell", { name: "Beyond", exact: true })).toBeVisible();
  await expect(e1).toContainText("−3 records");
  await expect(table.getByRole("row", { name: /Leave out E2/ }).getByRole("cell", { name: "Within", exact: true })).toBeVisible();
  await expect(panel.getByText("Experimental")).toHaveCount(0);
  await table.scrollIntoViewIfNeeded();
  await shot(page, "ER03-fragility-timeline");
});
