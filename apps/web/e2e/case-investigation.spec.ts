// AI-1: the Investigation section of the Overview tab, against the REAL API
// (scripts/e2e_live_api.py), on the Harbour Dispatch demo case (tests/fixtures/synthetic_only/
// harbour_demo). A job is created and run from the UI; the jobs table and the leads table show
// the run, every lead is labelled "Draft, not verified", and a supporting ref opens in Evidence.
// The search term is read from the fixture, never written here. With RP_GALLERY=<dir> it also
// writes review screenshots.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1280, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 180_000 });

const DIR = join(FIX, "harbour_demo");
type Exhibit = { filename: string; media_type: string; mapping: Record<string, string> | null };
const EXP = JSON.parse(readFileSync(join(DIR, "expected.json"), "utf8")) as { exhibits: Record<string, Exhibit> };
const GALLERY = process.env.RP_GALLERY;

function texts(fid: "E1" | "E2"): string[] {
  const doc = JSON.parse(readFileSync(join(DIR, EXP.exhibits[fid]!.filename), "utf8")) as { messages: Record<string, unknown>[] };
  const key = fid === "E1" ? "content" : "text";
  return doc.messages.map((m) => m[key]).filter((t): t is string => typeof t === "string");
}

/** The same term as tests/w1_g_api/test_investigations.py: the most frequent 7+ letter word in
 *  both E1 and E2 (then alphabetical). */
function term(): string {
  const count = (fid: "E1" | "E2") => {
    const c = new Map<string, number>();
    for (const t of texts(fid)) for (const w of t.match(/[A-Za-z]{7,}/g) ?? []) c.set(w.toLowerCase(), (c.get(w.toLowerCase()) ?? 0) + 1);
    return c;
  };
  const a = count("E1");
  const b = count("E2");
  const both = [...a].filter(([w]) => b.has(w)).map(([w, n]) => [w, n + (b.get(w) ?? 0)] as const);
  both.sort((x, y) => y[1] - x[1] || (x[0] < y[0] ? -1 : 1));
  return both[0]![0];
}

async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  await page.waitForTimeout(200);
  await page.screenshot({ path: join(GALLERY, `${name}.png`), fullPage: false });
}

async function seedDemo(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Harbour Dispatch demo (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId = (await made.json()).case_id as string;
  for (const [fileId, ex] of Object.entries(EXP.exhibits)) {
    const multipart: Record<string, string | { name: string; mimeType: string; buffer: Buffer }> = {
      file_id: fileId,
      file: { name: ex.filename, mimeType: ex.media_type, buffer: readFileSync(join(DIR, ex.filename)) },
    };
    if (ex.mapping) Object.assign(multipart, { mapping: JSON.stringify(ex.mapping), mapping_source: "examiner" });
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/files`, { multipart });
    expect(r.status()).toBe(201);
  }
  return caseId;
}

let caseId = "";

test.beforeAll(async ({ request }) => {
  caseId = await seedDemo(request);
});

test("a job runs from Leads, its leads are drafts withheld until review, and a cited original opens in Evidence", async ({ page }) => {
  await page.goto(`/case/${caseId}#leads`);
  const panel = page.getByTestId("investigation");
  await expect(panel.getByRole("heading", { name: "Investigation" })).toBeVisible({ timeout: 30_000 });
  await expect(panel.getByText("Experimental")).toBeVisible();
  await expect(panel.getByText("No investigation jobs yet.")).toBeVisible();

  await panel.getByRole("button", { name: "New job" }).click();
  const form = panel.getByRole("form", { name: "New investigation job" });
  await form.getByLabel("Question").fill("Which exhibits mention it, and do they corroborate each other?");
  await form.getByLabel("Search queries (one per line, optional)").fill(term());
  await shot(page, "AI1-new-job");
  await form.getByRole("button", { name: "Create and run" }).click();

  const jobs = panel.getByRole("table", { name: "Investigation jobs" });
  const row = jobs.getByRole("row").nth(1);
  await expect(row.getByRole("cell", { name: /^Completed/ })).toBeVisible({ timeout: 60_000 });
  await expect(row.getByRole("cell", { name: "Search and rules baseline search-rules-v2" })).toBeVisible();
  await expect(row.getByRole("cell", { name: "E1, E2, E3, E4, E5, E6" })).toBeVisible();

  const leads = panel.getByRole("table", { name: /^Leads of job / });
  await expect(leads).toBeVisible();
  const lead = leads.getByRole("row", { name: /^L1 / });
  await expect(lead.getByRole("cell", { name: "Draft, not verified", exact: true })).toBeVisible();
  await shot(page, "AI1-leads");

  // Originals first: no lead prose anywhere outside the review pane; the lead is sent to review.
  await lead.getByRole("cell").first().click();
  const inspector = page.getByRole("complementary", { name: "Inspector" });
  await expect(inspector.locator('[data-withheld="true"]')).toContainText("Interpretation withheld");
  await lead.getByRole("button", { name: "Send to review" }).click();
  const pane = page.getByRole("region", { name: "Review of L1" });
  await expect(pane).toBeVisible();
  await expect(pane.getByRole("table", { name: "Cited originals" })).toContainText("Hidden");
  await shot(page, "AI1-lead-details");

  const first = pane.getByRole("table", { name: "Cited originals" }).locator("tbody tr").first().getByRole("button");
  const label = (await first.textContent()) ?? "";
  const fileId = label.split(" · ")[0];
  await first.click();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
  await expect(page).toHaveURL(new RegExp(`[#&?](m|x)=${fileId}\\.`));

  // Reopening keeps the job and its run.
  await page.goto(`/case/${caseId}#leads`);
  await expect(page.getByTestId("investigation").getByRole("table", { name: "Investigation jobs" }).getByRole("row")).toHaveCount(2, {
    timeout: 30_000,
  });
});
