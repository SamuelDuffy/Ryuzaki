// XCASE-PHONE: phone numbers and device ids in cross-case correlation, against the REAL API
// (scripts/e2e_live_api.py). Synthetic fixtures (tests/fixtures/synthetic_only/xcase_phone/):
// fictional number ranges and the published example IMEI. Cases A and B share a pool; case C
// holds B's SMS backup but is in another pool.
// The examiner declares the identifier columns of A's device log in the inspector, sees the
// parsed identifiers (original, normalized form, status) of a record, then looks the record up in
// the pool: the IMEI, the advertising id and the E.164 number match, the serial differing only in
// case is "not a match". On the SMS backup the national number is a collision with B's E.164
// form, never a match. Case C never appears, and both cases record the search.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, shot, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1280, height: 900 } });
test.describe.configure({ timeout: 180_000 });

const DIR = join(FIX, "xcase_phone");
const DEVICE_DECL = {
  device_kind: "other_device_log",
  time_column: "time",
  record_id_column: "id",
  label_column: "label",
  time_format: "iso_local",
  resolution_s: 1,
  rounding: "floor",
};
const COLUMNS = {
  columns: [
    { column: "msisdn", kind: "phone_number" },
    { column: "imei", kind: "imei" },
    { column: "serial", kind: "serial" },
    { column: "adid", kind: "advertising_id" },
  ],
};

async function seed(request: APIRequestContext, name: string, sms: string, devices: string | null, pool: string): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  const r1 = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, {
    multipart: { file_id: "E1", file: { name: sms, mimeType: "application/xml", buffer: readFileSync(join(DIR, sms)) } },
  });
  expect(r1.status(), await r1.text()).toBe(201);
  if (devices) {
    const r2 = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, {
      multipart: {
        file_id: "E2",
        reader: "device_log_csv",
        declaration: JSON.stringify(DEVICE_DECL),
        file: { name: devices, mimeType: "text/csv", buffer: readFileSync(join(DIR, devices)) },
      },
    });
    expect(r2.status(), await r2.text()).toBe(201);
  }
  const j = await request.put(`${LIVE_API}/v1/cases/${caseId}/correlation-pool`, { data: { pool } });
  expect(j.status()).toBe(200);
  return caseId;
}

async function events(request: APIRequestContext, caseId: string) {
  const r = await request.get(`${LIVE_API}/v1/cases/${caseId}/history`);
  return (await r.json()).events as { event: string; kind?: string; query_id?: string }[];
}

test("declared device ids and phone numbers match by type; other normalizations are collisions", async ({ page, request }) => {
  const pool = `phone-ring-${Date.now()}`;
  const a = await seed(request, "Handset north (synthetic)", "sms-a.xml", "devices-a.csv", pool);
  const b = await seed(request, "Handset south (synthetic)", "sms-b.xml", "devices-b.csv", pool);
  await seed(request, "Unrelated ferry handset (synthetic)", "sms-b.xml", null, `${pool}-other`);
  const declB = await request.put(`${LIVE_API}/v1/cases/${b}/exhibits/E2/identifier-columns`, { data: COLUMNS });
  expect(declB.status()).toBe(200);

  await page.goto(`/case/${a}#evidence`);
  await expect(tab(page, "Evidence")).toBeVisible({ timeout: 30_000 });
  const record = page.locator('[data-artifact="E2:r0"]');
  await expect(record).toBeVisible({ timeout: 30_000 });
  await record.click();

  // Declare the identifier columns in the inspector, then show the record's identifiers.
  const ids = page.getByTestId("parsed-identifiers");
  const form = ids.getByRole("form", { name: "Identifier columns" });
  await form.getByLabel("Phone number column").fill("msisdn");
  await form.getByLabel("IMEI column").fill("imei");
  await form.getByLabel("Serial number column").fill("serial");
  await form.getByLabel("Advertising id column").fill("adid");
  await form.getByRole("button", { name: "Save columns" }).click();
  await expect(ids.getByTestId("identifier-columns")).toContainText("msisdn");
  await ids.getByRole("button", { name: "Show identifiers" }).click();
  const table = ids.getByRole("table", { name: "Parsed identifiers" });
  await expect(table.locator("tbody tr")).toHaveCount(4);
  await expect(table).toContainText("49-015420-323751-8"); // as written
  await expect(table).toContainText("490154203237518"); // compared form
  await expect(table).toContainText("+447700900123");
  await shot(page, "xcase-phone-identifiers", ids);

  // Look the record up in the pool.
  const detail = page.getByTestId("evidence-detail");
  await detail.getByRole("button", { name: "Look up in other cases" }).click();
  const seen = detail.getByRole("table", { name: "Seen in other cases" });
  await expect(seen).toBeVisible({ timeout: 30_000 });
  const matches = seen.locator('tr[data-relation="match"]');
  await expect(matches.filter({ hasText: "490154203237518" })).toHaveCount(1);
  await expect(matches.filter({ hasText: "6f9619ff-8b86-d011-b42d-00cf4fc964ff" })).toHaveCount(1);
  await expect(matches.filter({ hasText: "+447700900123" })).toHaveCount(1);
  const serial = seen.locator('tr[data-relation="collision"]').filter({ hasText: "SN-ab12CD34" });
  await expect(serial).toContainText("Not a match: serial differs in letter case");
  await expect(seen).toContainText("Handset south (synthetic)");
  await expect(seen).not.toContainText("Unrelated ferry handset");
  await shot(page, "xcase-phone-seen", detail.getByTestId("seen-in-other-cases"));

  // The SMS backup: the national number is a collision with B's E.164 form, never a match.
  await page.locator('[data-artifact^="E1:"]').first().click();
  await detail.getByRole("button", { name: "Look up in other cases" }).click();
  const seen2 = detail.getByRole("table", { name: "Seen in other cases" });
  await expect(seen2).toBeVisible({ timeout: 30_000 });
  const national = seen2.locator("tbody tr").filter({ hasText: "07700900456" });
  await expect(national).toHaveCount(1);
  await expect(national).toHaveAttribute("data-relation", "collision");
  await expect(national).toContainText("Not a match: same digits, different country or normalization");
  await expect(national).toContainText("+447700900456");
  await expect(seen2).not.toContainText("Unrelated ferry handset");
  // Identifiers and refs only: no message text.
  expect(await detail.getByTestId("seen-in-other-cases").innerText()).not.toContain("Synthetic other");

  // Both cases record each search, paired by one query id; the view of the values is recorded.
  const evA = await events(request, a);
  const evB = await events(request, b);
  const queried = evA.filter((e) => e.event === "correlation_queried").map((e) => e.query_id);
  const searched = evB.filter((e) => e.event === "correlation_searched").map((e) => e.query_id);
  expect(queried).toHaveLength(2);
  expect(searched).toEqual(queried);
  expect(evA.some((e) => e.event === "identifier_columns_declared")).toBe(true);
  expect(evA.some((e) => e.kind === "artifact_identifiers")).toBe(true);
});
