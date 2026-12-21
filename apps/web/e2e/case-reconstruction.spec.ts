// Phase 08: conversation reconstruction in the Timeline tab, against the REAL API
// (scripts/e2e_live_api.py). The case holds the synthetic reconstruction fixture
// (tests/fixtures/synthetic_only/reconstruction): E1 and E2 are overlapping exports of one Discord
// channel (truncated, shuffled, timestamps removed, one amended and one re-timed message under a
// shared id), E3 is another channel reusing id strings plus one repeated message. Expected counts
// come from the fixture's expected.json (derived from the simulator's truth), never from the API.
import { mkdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1280, height: 900 } });
test.describe.configure({ timeout: 180_000 });

const DIR = join(FIX, "reconstruction");
const EXP = JSON.parse(readFileSync(join(DIR, "expected.json"), "utf8")) as {
  files: Record<string, string>;
  n_observations: number;
  n_records: number;
  n_conflicts: number;
  n_shared_clean: number;
  n_reply_targets_absent: number;
};
const GALLERY = process.env.P08_GALLERY;

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Reconstruction (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  for (const [fileId, name] of Object.entries(EXP.files)) {
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/files`, {
      multipart: { file_id: fileId, file: { name, mimeType: "application/json", buffer: readFileSync(join(DIR, name)) } },
    });
    expect(r.status(), await r.text()).toBe(201);
  }
  return caseId;
}

test("observed and reconstructed stay apart; conflicts and possible duplicates are shown, decided and exported", async ({ page, request }) => {
  const caseId = await seed(request);
  await page.goto(`/case/${caseId}#reconstruction`);
  const panel = page.getByTestId("reconstruction");
  await expect(panel.getByRole("heading", { name: "Reconstructed sequence" })).toBeVisible({ timeout: 30_000 });
  await expect(panel.getByText("Experimental", { exact: true })).toBeVisible();

  const counts = panel.getByRole("table", { name: "Observed and reconstructed counts" });
  const count = (label: string) => counts.getByRole("row").filter({ hasText: label }).locator("td");
  await expect(count("Messages observed in the exports")).toHaveText(String(EXP.n_observations));
  await expect(count("Records in the reconstructed sequence")).toHaveText(String(EXP.n_records));
  await expect(count("Joined across exports")).toHaveText(String(EXP.n_shared_clean));
  await expect(count("Conflicts: same message id")).toHaveText(String(EXP.n_conflicts));
  await expect(count("Reply targets missing from every export")).toHaveText(String(EXP.n_reply_targets_absent));

  const exports = panel.getByRole("table", { name: "Exports in this reconstruction" });
  await expect(exports.getByRole("row")).toHaveCount(4);
  await expect(exports).toContainText("Conversation id read from the export");

  const rows = panel.getByTestId("reconstruction-row");
  await expect(rows).toHaveCount(EXP.n_records);

  // Conflicts: same id, a check differs; never combined.
  const show = panel.getByLabel("Show records");
  await show.selectOption("conflicts");
  await expect(rows).toHaveCount(EXP.n_conflicts);
  await expect(rows.first()).toHaveAttribute("data-kind", "conflict");
  await expect(rows.first()).toContainText("Conflict: same message id");
  await rows.first().click();
  await expect(page.getByTestId("record-checks")).toContainText(/(content|time) differs/);
  const occ = page.getByRole("list", { name: /Occurrences of record/ });
  await expect(occ.getByRole("listitem")).toHaveCount(2);
  await expect(occ).toContainText("E1");
  await expect(occ).toContainText("E2");

  // "Mark in Timeline" shares the selection with the Timeline (m) without leaving the tab.
  await occ.getByRole("button", { name: "Mark in Timeline" }).first().click();
  await expect(page).toHaveURL(/#reconstruction\?.*m=E1\.[0-9a-f]{32}\.\d+/);
  await expect(rows.first()).toHaveAttribute("aria-current", "true");

  // Missing reply target: kept, cited, never filled in.
  await show.selectOption("missing");
  await expect(rows).toHaveCount(EXP.n_reply_targets_absent);
  await expect(rows.first()).toContainText("Target missing from every export");

  // Ambiguous: equal content in another channel without a shared id is a possible duplicate.
  await show.selectOption("duplicates");
  await expect(rows).toHaveCount(2);
  for (const r of await rows.all()) await expect(r).toContainText("possible duplicate");
  const dups = panel.getByRole("table", { name: "Possible duplicates" });
  const dup = dups.getByTestId("duplicate-row").first();
  await expect(dup).toContainText("Unresolved");
  await expect(dup).toContainText("E3 row");

  if (GALLERY) {
    mkdirSync(GALLERY, { recursive: true });
    await show.selectOption("all");
    await panel.screenshot({ path: join(GALLERY, "P08-reconstruction.png") });
    await show.selectOption("duplicates");
  }

  // The examiner joins them: recorded, shown as an examiner assertion, and withdrawable.
  await dup.getByLabel("Basis: Same message").selectOption("case_documents");
  await dup.getByRole("button", { name: "Same message" }).click();
  await expect(panel.getByText("Decision recorded in the case history.")).toBeVisible();
  await expect(dups).toHaveCount(0);
  await show.selectOption("all");
  await expect(rows).toHaveCount(EXP.n_records - 1);
  await expect(panel.locator('[data-kind="examiner_combined"]')).toContainText("Joined by your decision");
  const decisions = panel.getByRole("table", { name: "Your reconstruction decisions" });
  await expect(decisions).toContainText("Same message");
  await expect(decisions).toContainText("Case documents");

  // Deterministic export of refs and chronology constraints.
  const download = page.waitForEvent("download");
  await panel.getByRole("button", { name: "Export refs and constraints" }).click();
  const file = await download;
  const doc = (
    JSON.parse(readFileSync(await file.path(), "utf8")) as {
      document: { items: { kind: string; status: string; result: { payload: { records: unknown[] } } }[] };
    }
  ).document;
  expect(doc.items[0]!.kind).toBe("reconstruction");
  expect(doc.items[0]!.status).toBe("available");
  expect(doc.items[0]!.result.payload.records).toHaveLength(EXP.n_records - 1);
  expect(JSON.stringify(doc)).not.toContain("acct-");

  await decisions.getByRole("button", { name: "Withdraw" }).click();
  await expect(rows).toHaveCount(EXP.n_records);
  await expect(decisions).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);

  // An occurrence opens its message through the audited Evidence view.
  await rows.first().click();
  await page.getByRole("button", { name: /^Open E\d+ row \d+ in Evidence$/ }).first().click();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
  await expect(page).toHaveURL(/#evidence\?.*m=E\d+\.[0-9a-f]{32}\.\d+/);
});

test("one export alone is inconclusive: nothing is joined", async ({ page, request }) => {
  const caseId = await seed(request);
  await page.goto(`/case/${caseId}#reconstruction?f=E1`);
  const panel = page.getByTestId("reconstruction");
  await expect(panel.getByTestId("reconstruction-inconclusive")).toContainText("Inconclusive");
  await expect(panel.getByTestId("reconstruction-row").first()).toHaveAttribute("data-kind", "single");
  await expect(panel.locator('[data-kind="combined"], [data-kind="conflict"]')).toHaveCount(0);
});

// Telegram (a supergroup; E4 a basic group whose ids are numbered per account), email (one mbox
// per export) and WhatsApp (text exports without message ids) hold the same synthetic thread.
type PlatformExp = { files: Record<string, string>; n_observations: number; n_records: number; n_joined: number; n_conflict_records: number };
const MIME: Record<string, string> = { json: "application/json", mbox: "application/mbox", txt: "text/plain" };

async function seedPlatform(request: APIRequestContext, platform: string): Promise<{ caseId: string; exp: PlatformExp }> {
  const dir = join(DIR, platform);
  const exp = JSON.parse(readFileSync(join(dir, "expected.json"), "utf8")) as PlatformExp;
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: `Reconstruction ${platform} (synthetic)` } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  for (const [fileId, name] of Object.entries(exp.files)) {
    const mimeType = MIME[name.split(".").pop() ?? ""] ?? "application/octet-stream";
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/files`, {
      multipart: { file_id: fileId, file: { name, mimeType, buffer: readFileSync(join(dir, name)) } },
    });
    expect(r.status(), await r.text()).toBe(201);
  }
  return { caseId, exp };
}

for (const platform of ["telegram", "email"]) {
  test(`${platform} exports join by message id inside one conversation; conflicts stay apart`, async ({ page, request }) => {
    const { caseId, exp } = await seedPlatform(request, platform);
    await page.goto(`/case/${caseId}#reconstruction`);
    const panel = page.getByTestId("reconstruction");
    await expect(panel.getByRole("heading", { name: "Reconstructed sequence" })).toBeVisible({ timeout: 30_000 });
    const counts = panel.getByRole("table", { name: "Observed and reconstructed counts" });
    const count = (label: string) => counts.getByRole("row").filter({ hasText: label }).locator("td");
    await expect(count("Messages observed in the exports")).toHaveText(String(exp.n_observations));
    await expect(count("Records in the reconstructed sequence")).toHaveText(String(exp.n_records));
    await expect(count("Joined across exports")).toHaveText(String(exp.n_joined));
    await expect(count("Conflicts: same message id")).toHaveText(String(exp.n_conflict_records));

    const exports = panel.getByRole("table", { name: "Exports in this reconstruction" });
    if (platform === "telegram") {
      await expect(exports).toContainText("Conversation id read from the export");
      await expect(exports.getByRole("row").filter({ hasText: "E4" })).toContainText("Ids numbered per account in this chat type");
    } else {
      await expect(exports).toContainText("Thread read from each message's headers");
    }

    const rows = panel.getByTestId("reconstruction-row");
    await panel.getByLabel("Show records").selectOption("conflicts");
    await expect(rows).toHaveCount(exp.n_conflict_records);
    await rows.first().click();
    await expect(page.getByTestId("record-checks")).toContainText(/(content|time) differs/);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  });
}

test("WhatsApp text exports have no message ids: inconclusive, nothing joined", async ({ page, request }) => {
  const { caseId, exp } = await seedPlatform(request, "whatsapp");
  await page.goto(`/case/${caseId}#reconstruction`);
  const panel = page.getByTestId("reconstruction");
  await expect(panel.getByTestId("reconstruction-inconclusive")).toContainText("Inconclusive", { timeout: 30_000 });
  await expect(panel.getByRole("table", { name: "Exports in this reconstruction" })).toContainText("No message ids to join on");
  await expect(panel.getByTestId("reconstruction-row")).toHaveCount(exp.n_records);
  await expect(panel.locator('[data-kind="combined"], [data-kind="conflict"]')).toHaveCount(0);
});
