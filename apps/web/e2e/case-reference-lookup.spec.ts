// Gap 10 (experimental): tower and BSSID reference lookup on the Locations map, against the REAL
// API and the pinned synthetic offline reference (tests/fixtures/synthetic_only/radio_reference).
// A case holds the BT05 carrier records (E2, site and sector), a Wi-Fi scan log (E3, BSSID) and
// the RP08 handset location points (E11). The examiner looks up one cell exhibit and one BSSID
// exhibit; every record gets an explicit state from expected.json (never computed here), the
// reference revision and snapshot date are shown, reference records draw as dashed areas with
// their precision (never as points), and a coordinate link replays its reference line.
import { mkdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { API_PORT, E2E_PORT, LIVE_API } from "./liveApi";
import { FIX, makeCase } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 180_000 });

const RADIO = join(FIX, "radio_reference");
const SEC = join(FIX, "sectors_harbour");
const LOC = join(FIX, "harbour_locations");
type Decl = { filename: string; declaration: object };
const SECTORS = JSON.parse(readFileSync(join(SEC, "declarations.json"), "utf8")) as { exhibits: Record<string, Decl> };
const RDECL = JSON.parse(readFileSync(join(RADIO, "declarations.json"), "utf8")) as { exhibits: Record<string, Decl> };
const EXPECTED = JSON.parse(readFileSync(join(RADIO, "expected.json"), "utf8")) as {
  cell: Record<string, { state: string }>;
  bssid: Record<string, { state: string }>;
};
const REF_CSV = readFileSync(join(RADIO, "reference", "harbour-synthetic-v1", "reference.csv"), "utf8").split("\n");
const LOCAL = new Set([`127.0.0.1:${E2E_PORT}`, `127.0.0.1:${API_PORT}`]);
const GALLERY = process.env.WAVE7_GALLERY;
const STATE: Record<string, string> = {
  known: "known",
  conflicting: "conflicting records",
  stale: "stale",
  absent: "not in the reference",
  key_missing: "no key in the record",
  key_invalid: "not a valid key",
};

async function upload(request: APIRequestContext, caseId: string, fileId: string, dir: string, x: Decl | { filename: string }, reader: string) {
  const multipart: Record<string, string | { name: string; mimeType: string; buffer: Buffer }> = {
    file_id: fileId,
    reader,
    file: { name: x.filename, mimeType: "text/csv", buffer: readFileSync(join(dir, x.filename)) },
  };
  if ("declaration" in x) multipart.declaration = JSON.stringify(x.declaration);
  const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, { multipart });
  expect(r.status()).toBe(201);
}

async function seed(request: APIRequestContext): Promise<string> {
  const caseId = await makeCase(request, ["E1"], "Harbour reference lookup (synthetic)");
  await upload(request, caseId, "E2", SEC, SECTORS.exhibits.E1!, "device_log_csv");
  await upload(request, caseId, "E3", RADIO, RDECL.exhibits.E3!, "device_log_csv");
  await upload(request, caseId, "E11", LOC, { filename: "E11-handset-locations.csv" }, "location_csv");
  return caseId;
}

async function snap(page: Page, name: string) {
  if (!GALLERY) return;
  mkdirSync(GALLERY, { recursive: true });
  await page.waitForTimeout(200);
  await page.screenshot({ path: join(GALLERY, `10-${name}.png`) });
}

test("reference lookup: explicit states, revision, areas with precision, replay to the source line", async ({ page, request }) => {
  const away: string[] = [];
  page.on("request", (r) => {
    const u = new URL(r.url());
    if (u.protocol !== "data:" && u.protocol !== "blob:" && !LOCAL.has(u.host)) away.push(u.origin);
  });
  const caseId = await seed(request);
  await page.goto(`/case/${caseId}#evidence?vw=map`);
  const box = page.getByTestId("reference-lookup");
  await expect(box).toBeVisible({ timeout: 30_000 });
  await expect(box.locator('[data-experimental="true"]')).toBeVisible();
  await expect(page.getByTestId("reference-statement")).toContainText("not where any device was");
  const prov = page.getByTestId("reference-provenance");
  await expect(prov).toContainText("harbour-synthetic");
  await expect(prov).toContainText("revision v1");
  await expect(prov).toContainText("snapshot 2026-06-30");
  await expect(prov).toContainText("Synthetic test data");
  // Before a lookup the map holds the device points only.
  await expect(page.locator("[data-area]")).toHaveCount(0);

  const run = box.getByRole("button", { name: "Look up" });
  await expect(run).toBeDisabled();
  await box.getByLabel("Cell records exhibit").selectOption("E2");
  await box.getByLabel("Site column").fill("site");
  await box.getByLabel("Sector column").fill("sector");
  await box.getByLabel("Record time zone").first().fill("Europe/London");
  await box.getByLabel("BSSID records exhibit").selectOption("E3");
  await box.getByLabel("BSSID column").fill("bssid");
  await box.getByLabel("Record time zone").nth(1).fill("America/New_York");
  await run.click();

  const table = box.getByRole("table", { name: "Reference lookups" });
  const n = Object.keys(EXPECTED.cell).length + Object.keys(EXPECTED.bssid).length;
  await expect(table.locator("tbody tr")).toHaveCount(n, { timeout: 30_000 });
  for (const [id, w] of [...Object.entries(EXPECTED.cell), ...Object.entries(EXPECTED.bssid)]) {
    const row = table.locator(`tr[data-lookup-row="${id}"]`);
    await expect(row).toHaveAttribute("data-state", w.state);
    await expect(row).toContainText(STATE[w.state]!);
  }
  await expect(page.getByTestId("reference-counts")).toContainText("harbour-synthetic revision v1");
  // Conflicting records are both listed with their own sources.
  const c07 = table.locator('tr[data-lookup-row="C07"]');
  await expect(c07.locator("[data-ref-record]")).toHaveCount(2);
  await expect(c07).toContainText("synthetic-survey-A");
  await expect(c07).toContainText("synthetic-survey-B");
  // A precision that is not stated is listed and never drawn.
  await expect(table.locator('tr[data-lookup-row="C12"]')).toContainText("precision not stated: not drawn");
  await expect(page.locator('[data-area="R-C06"]')).toHaveCount(0);

  // Areas to scale with their stated radius; no area has a centre mark, and the key says what it is.
  const area = page.locator('[data-area="R-W01"]');
  await expect(area).toHaveAttribute("data-radius-m", "60");
  await expect(page.locator('[data-area="R-C05"]')).toHaveAttribute("data-conflicting", "true");
  await expect(page.getByTestId("reference-area-key")).toContainText("not a device position");
  // Device points stay as they were (RP08 marks), separate from the areas.
  await expect(page.locator("[data-point^='E11:']").first()).toBeVisible();
  await snap(page, "map-areas");

  // Picking a lookup row selects its input record and highlights its areas.
  await c07.click();
  await expect(page).toHaveURL(/x=E2\./);
  await expect(page.locator('[data-area="R-C04"]')).toHaveAttribute("data-on", "true");
  await expect(page.locator('[data-area="R-C05"]')).toHaveAttribute("data-on", "true");
  await expect(page.locator('[data-area="R-W01"]')).not.toHaveAttribute("data-on", "true");

  // Replay: the reference record read again from the installed file, its line exactly as written.
  await c07.getByRole("button", { name: /Replay line/ }).first().click();
  const replay = page.getByTestId("reference-replay");
  await expect(replay).toContainText("R-C04");
  await expect(replay).toContainText("revision v1");
  const line = REF_CSV.find((x) => x.startsWith("R-C04,"))!;
  await expect(page.getByTestId("reference-replay-line")).toHaveText(line);
  await snap(page, "replay");
  expect(away).toEqual([]);
});
