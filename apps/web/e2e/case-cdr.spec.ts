// Gap 5: carrier CDR exports against the REAL API (scripts/e2e_live_api.py). Synthetic fixtures
// (tests/fixtures/synthetic_only/cdr_carrier/, scripts/make_cdr_fixtures.py): one line exported
// twice with overlapping periods, profile A (UTC) and profile B (local Europe/London times across
// the October clock change). Profile A is added through the API; the examiner adds profile B in
// Connections > Call records with its profile and zone. Every row is listed with its source row:
// the known call events normalized, the repeated local hour, unknown direction and malformed rows
// excluded with their reasons, the overlap counted, and a row opens its source record.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, shot, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1360, height: 900 } });
test.describe.configure({ timeout: 180_000 });

const DIR = join(FIX, "cdr_carrier");
const EXP = JSON.parse(readFileSync(join(DIR, "expected.json"), "utf8")) as {
  case: { n_normalized_kept: number; overlap: { n_duplicates: number; n_only_first: number }; connections: unknown[] };
};

test("two documented profiles map known call events; exclusions and overlaps stay inspectable", async ({ page, request }) => {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Carrier records (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  const a = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, {
    multipart: {
      file_id: "E1",
      reader: "carrier_cdr_csv",
      declaration: JSON.stringify({ profile: "cdr_profile_a_v1" }),
      file: { name: "profile-a.csv", mimeType: "text/csv", buffer: readFileSync(join(DIR, "profile-a.csv")) },
    },
  });
  expect(a.status(), await a.text()).toBe(201);

  await page.goto(`/case/${caseId}#calls`);
  await expect(tab(page, "Call records")).toBeVisible({ timeout: 30_000 });
  const view = page.getByTestId("call-records");
  const rows = view.getByRole("table", { name: "Call records" });
  await expect(rows.locator("tbody tr")).toHaveCount(13, { timeout: 30_000 });

  // Add profile B with its zone through the form.
  const form = view.getByRole("form", { name: "Add a carrier export" });
  await form.getByLabel("Export file (CSV)").setInputFiles(join(DIR, "profile-b.csv"));
  await form.getByLabel("Profile").selectOption("cdr_profile_b_v1");
  await form.getByLabel("Time zone of the written times").fill("Europe/London");
  await form.getByRole("button", { name: "Add export" }).click();
  await expect(rows.locator("tbody tr")).toHaveCount(22, { timeout: 30_000 });
  await expect(view.getByText(`${EXP.case.n_normalized_kept} normalized, 11 excluded of 22`)).toBeVisible();

  // Exclusions keep their source row and reason.
  await expect(rows.locator('tr[data-cdr="E1:5"]')).toContainText("Direction not documented by the profile");
  await expect(rows.locator('tr[data-cdr="E1:7"]')).toContainText("Malformed row");
  await expect(rows.locator('tr[data-cdr="E2:0"]')).toContainText("Skipped local hour");
  await expect(rows.locator('tr[data-cdr="E2:1"]')).toContainText("Duplicate of a row in an earlier upload");
  const ambiguous = rows.locator('tr[data-cdr="E2:2"]');
  await expect(ambiguous).toContainText("Repeated local hour");
  await ambiguous.click();
  const insp = page.getByRole("complementary").filter({ hasText: "Excluded call record" });
  await expect(insp).toContainText("2026-10-25T00:45:00Z or 2026-10-25T01:45:00Z");
  await expect(insp).toContainText("25/10/2026 01:45:00"); // as written
  await shot(page, "cdr-ambiguous", insp);

  // Overlap and connections.
  const ov = view.getByRole("table", { name: "Overlapping uploads" });
  await expect(ov.locator("tbody tr")).toHaveCount(1);
  await expect(ov).toContainText("E1 and E2");
  const con = view.getByRole("table", { name: "Observed connections" });
  await expect(con.locator("tbody tr")).toHaveCount(EXP.case.connections.length);
  await expect(con.locator("tbody tr").filter({ hasText: "07700900606" })).toContainText("No country");
  await shot(page, "cdr-view", view);

  // A row opens its source record in Evidence.
  await rows.locator('tr[data-cdr="E1:5"]').click();
  await page.getByRole("link", { name: "Open source record" }).click();
  await expect(page.getByTestId("evidence-detail")).toBeVisible({ timeout: 30_000 });

  // The rows are on the Timeline by their normalized time; the viewing is recorded.
  const tl = await request.get(`${LIVE_API}/v1/cases/${caseId}/timeline/mixed?file_id=E2&tz=UTC&granularity=day&include_assumed=false`);
  const sc = (await tl.json()).result.payload.status_counts;
  expect(sc.n_native_only).toBe(2);
  const hist = await request.get(`${LIVE_API}/v1/cases/${caseId}/history`);
  const ev = ((await hist.json()).events as { kind?: string }[]).filter((e) => e.kind === "artifact_cdr");
  expect(ev.length).toBeGreaterThan(0);
});
