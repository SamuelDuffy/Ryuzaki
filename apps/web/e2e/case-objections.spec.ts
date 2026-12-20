// ER02: the virtual opposing expert, against the REAL API (scripts/e2e_live_api.py). The case is
// the ER10 simulator's synthetic `harbour_review` export (seed 7): E3 re-exports messages of E1
// (a shared source), E2 has zoneless times. "Review case" in the Overview proposes objections by
// fixed rules; the shared-source one cites E1 and E3 messages and proposes re-running with E3
// excluded. One objection per row; the open one is in the inspector with its grounds, its cited
// originals and the decision. The examiner accepts, edits and dismisses with reasons, which
// survive a reload and never reach the history; a cited original opens in Evidence. The same case without E3
// gets no shared-source objection. With RP_GALLERY=<dir> it writes screenshots.
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { tab } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 240_000 });

type ExportEntry = { file_id: string; filename: string; media_type: string; intended_type: string; reader: string | null };
const GALLERY = process.env.RP_GALLERY;
let dir = "";
let entries: ExportEntry[] = [];

async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  await page.getByRole("region", { name: "Objections" }).evaluate((x) => x.scrollIntoView({ block: "start" }));
  await page.waitForTimeout(200);
  await page.screenshot({ path: join(GALLERY, `${name}.png`), fullPage: false });
}

async function seed(request: APIRequestContext, skip: string[] = []): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Harbour review (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  for (const x of entries.filter((e) => !skip.includes(e.file_id))) {
    const file = { name: x.filename, mimeType: x.media_type, buffer: readFileSync(join(dir, "examiner_export", x.filename)) };
    const message = x.intended_type === "message";
    const multipart: Record<string, string | typeof file> = { file_id: x.file_id, file, ...(message || !x.reader ? {} : { reader: x.reader }) };
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/${message ? "files" : "exhibits"}`, { multipart });
    expect(r.status(), x.file_id).toBe(201);
  }
  return caseId;
}

test.beforeAll(() => {
  dir = mkdtempSync(join(tmpdir(), "er02-"));
  execFileSync("uv", ["run", "--frozen", "--offline", "python", "../../scripts/make_er10_case.py", "--seed", "7", "--out", dir], { stdio: "ignore" });
  entries = (JSON.parse(readFileSync(join(dir, "examiner_export", "case_export.json"), "utf8")) as { exhibits: ExportEntry[] }).exhibits;
});

const inspector = (page: Page) => page.getByRole("complementary", { name: "Inspector" });

async function decide(page: Page, row: ReturnType<Page["locator"]>, action: "Accept" | "Edit" | "Dismiss", reason: string, test?: string) {
  await row.click();
  const pane = inspector(page);
  await pane.getByRole("button", { name: action, exact: true }).click();
  if (test !== undefined) await pane.getByLabel("Proposed test").fill(test);
  const form = pane.getByRole("form", { name: "Decision" });
  await form.getByLabel(/^Reason/).fill(reason);
  await form.getByRole("button", { name: "Save" }).click();
  await expect(form).toHaveCount(0);
}

test("a shared source grounds an objection with a control test; decisions persist with reasons", async ({ page, request }) => {
  const caseId = await seed(request);
  await page.goto(`/case/${caseId}#objections`);
  const panel = page.getByRole("region", { name: "Objections" });
  await expect(panel.getByText("No review run yet for this case.")).toBeVisible({ timeout: 30_000 });
  await panel.getByRole("button", { name: "Review case" }).click();

  const table = panel.getByRole("table", { name: "Objections" });
  const shared = table.locator('tr[data-rule="shared_source_reuse"]').filter({ hasText: "reappear in E3" });
  await expect(shared).toHaveCount(1, { timeout: 30_000 });
  await expect(shared).toContainText("messages of E1 reappear in E3");
  await expect(shared).toContainText("Reuse search");
  await expect(shared).toContainText("with E3 excluded");
  await expect(shared).toContainText(/\d+ cited originals?/);
  // The open objection's cited originals are one labelled list in the inspector.
  await shared.click();
  await expect(page).toHaveURL(/[?&]ob=[0-9a-f]{32}/);
  const cited = inspector(page).getByRole("list", { name: "Cited originals" }).getByRole("listitem");
  await expect(cited.first()).toHaveAttribute("data-ref-label", /^E[13] · message \d+$/);
  const labels = await cited.evaluateAll((xs) => xs.map((x) => (x as HTMLElement).dataset.refLabel ?? ""));
  expect(new Set(labels.map((x) => x.split(" ")[0]))).toEqual(new Set(["E1", "E3"]));
  const assumed = table.locator('tr[data-rule="times_assumed"]').filter({ hasText: "messages in E2" });
  await expect(assumed).toContainText("time zone of E2");
  await assumed.click();
  await expect(inspector(page)).toContainText("Limitation:");
  await shot(page, "ER02-01-objections");

  // Accept the shared-source objection, edit the assumed-time test, dismiss a coverage one.
  await decide(page, shared, "Accept", "E3 looks like a re-export of E1; check before counting it.");
  await expect(shared).toHaveAttribute("data-state", "accepted");
  await decide(page, assumed, "Edit", "The device settings are available.", "Read the zone from the E2 device settings and re-run the timeline.");
  await expect(assumed).toHaveAttribute("data-state", "edited");
  const coverage = table.locator('tr[data-rule="coverage_not_declared"]').first();
  await decide(page, coverage, "Dismiss", "No activity view is relied on.");

  // A reload (and a new review) keeps every decision and reason.
  await page.reload();
  await panel.getByRole("button", { name: "Review case" }).click();
  await expect(shared).toHaveAttribute("data-state", "accepted", { timeout: 30_000 });
  await expect(shared).toContainText("E3 looks like a re-export of E1");
  await expect(assumed).toContainText("Read the zone from the E2 device settings");
  await expect(table.locator('tr[data-state="dismissed"]')).toHaveCount(1);
  await shot(page, "ER02-02-decided");

  // The history records the decisions, never the reasons.
  const history = JSON.stringify(await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json());
  expect(history).toContain("objection_decided");
  expect(history).not.toContain("re-export of E1");

  await page.setViewportSize({ width: 1280, height: 900 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);

  // A cited original opens in Evidence (Open original in the inspector).
  await shared.click();
  await inspector(page).getByRole("button", { name: /^Open original E3\./ }).first().click();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
  await expect(page.getByTestId("evidence-detail")).toBeVisible({ timeout: 30_000 });
});

test("the same case without the re-export gets no shared-source objection", async ({ page, request }) => {
  const caseId = await seed(request, ["E3"]);
  await page.goto(`/case/${caseId}#objections`);
  const panel = page.getByRole("region", { name: "Objections" });
  await panel.getByRole("button", { name: "Review case" }).click({ timeout: 30_000 });
  const table = panel.getByRole("table", { name: "Objections" });
  await expect(table.locator('tr[data-rule="times_assumed"]')).toHaveCount(1, { timeout: 30_000 });
  await expect(table.locator('tr[data-rule="shared_source_reuse"]')).toHaveCount(0);
});
