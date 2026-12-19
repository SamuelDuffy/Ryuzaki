// RP01: a mixed-source case against the REAL API (scripts/e2e_live_api.py). The synthetic
// Harbour Dispatch demo exhibits (harbour_demo E1-E6) plus non-message exhibits from
// harbour_mixed (E8 device log with its declaration, E9 unsupported) are one case snapshot, yet
// the message modules read only the message exhibits: never partial, no unreadable source. Adding
// E7 (a PNG) through the API makes the pinned view stale, and "Read the current exhibits"
// recovers. Expected values come from the fixtures' expected.json files.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 180_000 });

type Exhibit = { filename: string; media_type: string; mapping?: Record<string, string> | null };
type MixedExhibit = Exhibit & { reader: string; declaration?: object; image?: { width: number; height: number } };
const DEMO = join(FIX, "harbour_demo");
const MIXED = join(FIX, "harbour_mixed");
const DEMO_EXP = JSON.parse(readFileSync(join(DEMO, "expected.json"), "utf8")) as { exhibits: Record<string, Exhibit> };
const MIXED_EXP = JSON.parse(readFileSync(join(MIXED, "expected.json"), "utf8")) as {
  exhibits: Record<string, MixedExhibit>;
};

async function addMessageFile(request: APIRequestContext, caseId: string, fileId: string, ex: Exhibit) {
  const multipart: Record<string, string | { name: string; mimeType: string; buffer: Buffer }> = {
    file_id: fileId,
    file: { name: ex.filename, mimeType: ex.media_type, buffer: readFileSync(join(DEMO, ex.filename)) },
  };
  if (ex.mapping) {
    multipart.mapping = JSON.stringify(ex.mapping);
    multipart.mapping_source = "examiner";
  }
  const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/files`, { multipart });
  expect(r.status()).toBe(201);
}

async function addExhibit(request: APIRequestContext, caseId: string, fileId: string) {
  const ex = MIXED_EXP.exhibits[fileId]!;
  const multipart: Record<string, string | { name: string; mimeType: string; buffer: Buffer }> = {
    file_id: fileId,
    reader: ex.reader,
    file: { name: ex.filename, mimeType: ex.media_type, buffer: readFileSync(join(MIXED, ex.filename)) },
  };
  if (ex.declaration) multipart.declaration = JSON.stringify(ex.declaration);
  const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, { multipart });
  expect(r.status()).toBe(201);
}

test("mixed case: message modules stay whole beside non-message exhibits; a new exhibit makes them stale", async ({
  page,
  request,
}) => {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Harbour mixed (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  for (const [fileId, ex] of Object.entries(DEMO_EXP.exhibits)) await addMessageFile(request, caseId, fileId, ex);
  await addExhibit(request, caseId, "E8");
  await addExhibit(request, caseId, "E9");

  // One snapshot lists every exhibit; the manifest says what each is.
  const manifest = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/manifest`)).json();
  const ids = manifest.snapshot.sources.map((s: { file_id: string }) => s.file_id);
  expect(ids).toEqual(["E1", "E2", "E3", "E4", "E5", "E6", "E8", "E9"]);
  const states = Object.fromEntries(
    manifest.exhibits.map((x: { source: { file_id: string }; state: string }) => [x.source.file_id, x.state]),
  );
  expect(states.E8).toBe("readable");
  expect(states.E9).toBe("unsupported");

  // Timeline: E1-E6 read in full, nothing partial or unreadable.
  await page.goto(`/case/${caseId}#timeline`);
  const side = page.getByTestId("scope-bar");
  await expect(side.getByRole("checkbox", { name: /^E6 / })).toBeVisible({ timeout: 30_000 });
  await expect(page.locator("[data-bucket]").first()).toBeVisible({ timeout: 30_000 });
  await expect(page.locator('[data-state="partial"]')).toHaveCount(0);
  await expect(page.getByText("can’t be read")).toHaveCount(0);

  // Evidence: message rows only, none from the non-message exhibits, not partial.
  await tab(page, "Evidence").click();
  await expect(page.locator("[data-ref]").first()).toBeVisible({ timeout: 30_000 });
  await expect(page.locator('[data-ref^="E8:"], [data-ref^="E9:"]')).toHaveCount(0);
  await expect(page.locator('[data-state="partial"]')).toHaveCount(0);
  await expect(page.getByText("can’t be read")).toHaveCount(0);

  // E7 (a PNG) is added elsewhere: the pinned Timeline read is refused as stale, then recovers.
  await tab(page, "Timeline").click();
  await expect(page.locator("[data-bucket]").first()).toBeVisible({ timeout: 30_000 });
  await addExhibit(request, caseId, "E7");
  await page.getByRole("group", { name: "Bucket size" }).getByRole("button", { name: "Week" }).click();
  const stale = page.getByTestId("timeline").locator('[data-state="stale"]');
  await expect(stale).toContainText("The exhibits changed since this timeline was read.", { timeout: 30_000 });
  await stale.getByRole("button", { name: "Read the current exhibits" }).click();
  await expect(page.locator("[data-bucket]").first()).toBeVisible({ timeout: 30_000 });
  await expect(page.locator('[data-state="partial"]')).toHaveCount(0);

  const after = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/manifest`)).json();
  const e7 = after.exhibits.find((x: { source: { file_id: string } }) => x.source.file_id === "E7");
  expect(e7.dimensions).toEqual(MIXED_EXP.exhibits.E7!.image);
  // No record value or filename in the URL.
  expect(decodeURIComponent(page.url())).not.toMatch(/door-controller|gate-camera|DC-00/);
});
