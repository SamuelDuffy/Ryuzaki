// RP02: the intake queue against a REAL API this spec owns (scripts/e2e_live_api.py, started by
// startOwnApi so it can be SIGKILLed and restarted over the same cases). The case is the
// synthetic Harbour Dispatch demo (harbour_demo E1-E6); the dropped files are harbour_mixed's
// E10 chat, E7 PNG, E8 door CSV and its intake_cases/ (a copy of E1 under another name, a
// truncated JSON, two different files both named handover-note.txt). Expected digests and
// outcomes come from the fixtures' expected.json files.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page, type Route } from "@playwright/test";
import { API_PORT, LIVE_API, startOwnApi } from "./liveApi";
import { DISPATCH, FIX, shot } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 240_000 });

const DEMO = join(FIX, "harbour_demo");
const MIXED = join(FIX, "harbour_mixed");
type Exhibit = { filename: string; media_type: string; sha256: string; mapping?: Record<string, string> | null; n_messages?: number };
const DEMO_EXP = JSON.parse(readFileSync(join(DEMO, "expected.json"), "utf8")) as { exhibits: Record<string, Exhibit> };
const MIXED_EXP = JSON.parse(readFileSync(join(MIXED, "expected.json"), "utf8")) as {
  exhibits: Record<string, Exhibit>;
  intake_cases: { filename: string; sha256: string; case: string; duplicate_of?: string }[];
};
const intake = (part: string) => MIXED_EXP.intake_cases.find((c) => c.filename.includes(part))!;

// Upload order = commit order: CHAT -> E7, PNG -> E8, NOTE_A -> E9, NOTE_B -> E10.
const FILES = [
  { path: join(MIXED, MIXED_EXP.exhibits.E10!.filename), sha256: MIXED_EXP.exhibits.E10!.sha256 },
  { path: join(MIXED, MIXED_EXP.exhibits.E7!.filename), sha256: MIXED_EXP.exhibits.E7!.sha256 },
  { path: join(MIXED, MIXED_EXP.exhibits.E8!.filename), sha256: MIXED_EXP.exhibits.E8!.sha256 },
  { path: join(MIXED, intake("ops-room").filename), sha256: intake("ops-room").sha256 },
  { path: join(MIXED, intake("truncated").filename), sha256: intake("truncated").sha256 },
  { path: join(MIXED, intake("same-name-a").filename), sha256: intake("same-name-a").sha256 },
  { path: join(MIXED, intake("same-name-b").filename), sha256: intake("same-name-b").sha256 },
];
const NAMES = FILES.map((f) => f.path.split("/").at(-1)!);

const row = (page: Page, n: number) => page.getByTestId("intake-queue").locator(`tr[data-item="I${n + 1}"]`);
const cell = (page: Page, n: number, col: number) => row(page, n).locator("th, td").nth(col);

test("intake: one row per file, kill and resume, bad item stays failed, cancel the rest", async ({ page, request }) => {
  const api = await startOwnApi(API_PORT + 40);
  try {
    await api.forward(page);
    const made = await request.post(`${api.url}/v1/cases`, { data: { name: "Harbour intake (synthetic)" } });
    const caseId: string = (await made.json()).case_id;
    for (const [fileId, ex] of Object.entries(DEMO_EXP.exhibits)) {
      const multipart: Record<string, string | { name: string; mimeType: string; buffer: Buffer }> = {
        file_id: fileId,
        file: { name: ex.filename, mimeType: ex.media_type, buffer: readFileSync(join(DEMO, ex.filename)) },
      };
      if (ex.mapping) Object.assign(multipart, { mapping: JSON.stringify(ex.mapping), mapping_source: "examiner" });
      expect((await request.post(`${api.url}/v1/cases/${caseId}/files`, { multipart })).status()).toBe(201);
    }

    await page.goto(`/case/${caseId}#evidence`);
    const side = page.getByTestId("scope-bar");
    await expect(side.getByRole("checkbox", { name: /^E6 / })).toBeVisible({ timeout: 30_000 });

    // The last file's upload never arrives before the kill.
    let held: Route | null = null;
    await page.route("**/items/I7/content", (route) => {
      held = route;
    });
    await page.getByLabel("Add an exhibit").setInputFiles(FILES.map((f) => f.path));

    // 1-2. One row per file with its type, digest prefix, state and reason.
    const queue = page.getByTestId("intake-queue");
    await expect(queue.getByRole("table", { name: "Intake queue" })).toBeVisible({ timeout: 30_000 });
    await expect(queue.locator("tbody tr")).toHaveCount(FILES.length);
    await expect(cell(page, 5, 3)).toHaveText("added as E9", { timeout: 30_000 });
    // The CSV opened its field mapping; the examiner leaves it for now.
    await page.getByText(`${NAMES[2]} is a records file`).getByRole("button", { name: "Cancel" }).click();
    for (const [n, label] of [[0, "E7"], [1, "E8"]] as const) await expect(cell(page, n, 3)).toHaveText(`added as ${label}`);
    expect(await cell(page, 1, 1).textContent()).toBe("Image (PNG)");
    expect(await cell(page, 0, 1).textContent()).toBe("Chat (discord)");
    for (const [n, f] of FILES.slice(0, 6).entries()) await expect(cell(page, n, 2)).toHaveText(f.sha256.slice(0, 12));
    await expect(cell(page, 2, 3)).toHaveText("needs a field mapping");
    await expect(row(page, 2).getByRole("button", { name: "Map fields" })).toBeVisible();
    await expect(cell(page, 3, 3)).toHaveText(`duplicate of ${intake("ops-room").duplicate_of}`);
    await expect(row(page, 3).getByRole("button", { name: "Add as separate exhibit" })).toBeVisible();
    await expect(cell(page, 4, 3)).toHaveText("failed: invalid JSON");
    await expect(row(page, 4).getByRole("button", { name: "Retry" })).toBeVisible();
    await expect(cell(page, 5, 4)).toHaveText("kept unread");
    await expect(cell(page, 6, 3)).toHaveText("waiting for the file");
    await shot(page, "rp02-intake-queue", queue);

    // 3. Kill the API halfway (SIGKILL), restart it over the same cases, reload.
    await api.restart();
    await page.unroute("**/items/I7/content");
    await (held as Route | null)?.abort().catch(() => undefined);
    await page.reload();
    await expect(queue.locator("tbody tr")).toHaveCount(FILES.length, { timeout: 30_000 });
    await expect(cell(page, 6, 3)).toHaveText("waiting for the file");
    // Only the missing upload asks for its file.
    await expect(queue.getByLabel(/^Choose .* again$/)).toHaveCount(1);
    await queue.getByLabel(`Choose ${NAMES[6]} again`).setInputFiles(FILES[6]!.path);
    await expect(cell(page, 6, 3)).toHaveText("added as E10", { timeout: 30_000 });
    await expect(cell(page, 6, 2)).toHaveText(FILES[6]!.sha256.slice(0, 12));
    // The two handover notes: both kept, each flagged against the other.
    await expect(cell(page, 5, 4)).toContainText("name collision with E10");
    await expect(cell(page, 6, 4)).toContainText("name collision with E9");
    await shot(page, "rp02-intake-resumed", queue);

    // 4. The committed chat opens in Evidence while the bad item is still failed.
    await expect(side.getByRole("checkbox", { name: /^E7 / })).toBeVisible({ timeout: 30_000 });
    await expect(side).toContainText(`E7E10-dispatch-notes.jsonDiscord · ${MIXED_EXP.exhibits.E10!.n_messages} messages`);
    for (const id of Object.keys(DEMO_EXP.exhibits)) await side.getByRole("checkbox", { name: new RegExp(`^${id} `) }).uncheck();
    await expect(page.locator('[data-ref^="E7:"]')).toHaveCount(MIXED_EXP.exhibits.E10!.n_messages!, { timeout: 30_000 });
    await expect(page.locator('[data-state="partial"]')).toHaveCount(0);
    await expect(cell(page, 4, 3)).toHaveText("failed: invalid JSON");
    const files = (await (await request.get(`${api.url}/v1/cases/${caseId}/manifest`)).json()).exhibits as {
      source: { file_id: string; file_sha256: string };
    }[];
    const sha = Object.fromEntries(files.map((x) => [x.source.file_id, x.source.file_sha256]));
    expect([sha.E7, sha.E8, sha.E9, sha.E10]).toEqual([FILES[0]!.sha256, FILES[1]!.sha256, FILES[5]!.sha256, FILES[6]!.sha256]);
    for (const [id, ex] of Object.entries(DEMO_EXP.exhibits)) expect(sha[id]).toBe(ex.sha256);

    // 5. Cancel the rest; the history lists intake events and no file name.
    await queue.getByRole("button", { name: "Cancel the rest" }).click();
    await expect(queue.getByText("cancelled", { exact: true }).first()).toBeVisible();
    for (const n of [2, 3, 4]) await expect(cell(page, n, 3)).toHaveText("cancelled");
    await shot(page, "rp02-intake-cancelled", queue);
    const history = (await (await request.get(`${api.url}/v1/cases/${caseId}/history`)).json()).events as { event: string }[];
    const names = new Set(history.map((h) => h.event));
    for (const ev of ["intake_batch_opened", "intake_item_stored", "intake_item_failed", "intake_item_duplicate", "intake_batch_cancelled"])
      expect(names.has(ev)).toBe(true);
    const text = JSON.stringify(history);
    for (const n of NAMES) expect(text).not.toContain(n.replace(/\.[a-z]+$/, ""));
    expect(decodeURIComponent(page.url())).not.toMatch(/handover|contacts|gate-camera/);
  } finally {
    api.kill();
  }
});

// Regression (CI, PR #39): "Use this mapping" closed the panel, but until the retry landed the
// batch still read `needs_mapping`, so the panel reopened over the added exhibit. A slow retry
// widens that window; the panel must stay closed.
test("intake: the field mapping stays closed after it is used, even when the retry is slow", async ({ page }) => {
  const M = DISPATCH.cases.harbour_dispatch.exhibits.E2.mapping;
  const made = await page.request.post(`${LIVE_API}/v1/cases`, { data: { name: "Harbour mapping (synthetic)" } });
  const caseId: string = (await made.json()).case_id;
  await page.route("**/intake/batches/*/items/*/retry", async (route) => {
    await new Promise((r) => setTimeout(r, 3000));
    await route.continue();
  });
  await page.goto(`/case/${caseId}#evidence`);
  await page.getByLabel("Add an exhibit").setInputFiles(join(FIX, "harbour_dispatch", "E2-dispatch-log.csv"));
  const mapping = page.getByTestId("field-mapping");
  await expect(mapping).toBeVisible({ timeout: 30_000 });
  await mapping.getByLabel("Author (who wrote each message)", { exact: true }).selectOption(M.speaker!);
  await mapping.getByLabel("Message text").selectOption(M.text!);
  await mapping.getByRole("button", { name: "Preview" }).click();
  await mapping.getByRole("button", { name: "Use this mapping" }).click();
  await expect(mapping).toHaveCount(0);
  await expect(page.getByTestId("scope-bar").getByRole("checkbox", { name: /^E1 / })).toBeVisible({ timeout: 30_000 });
  await expect(mapping).toHaveCount(0);
});
