// AI-1 x AI-3: "Send to review" from the Investigation section's leads table, against the REAL
// API (scripts/e2e_live_api.py), on the Harbour Dispatch demo case (synthetic). A baseline job
// drafts v2 leads (typed claim, per-citation observed detail); L1 is sent to lead review, its
// row then shows the review state and opens the review pane; the reviewer opens every cited
// original, and only then do the claim type and the observed detail appear; L1 is verified and
// the leads table says so. After the case changes, an unsent lead is refused (409
// `lead_snapshot_stale`) and its row offers no send. The search term is read from the fixture.
// With RP_GALLERY=<dir> it writes screenshots.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1280, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 300_000 });

const DIR = join(FIX, "harbour_demo");
type Exhibit = { filename: string; media_type: string; mapping: Record<string, string> | null };
const EXP = JSON.parse(readFileSync(join(DIR, "expected.json"), "utf8")) as { exhibits: Record<string, Exhibit> };
const GALLERY = process.env.RP_GALLERY;

function texts(fid: "E1" | "E2"): string[] {
  const doc = JSON.parse(readFileSync(join(DIR, EXP.exhibits[fid]!.filename), "utf8")) as { messages: Record<string, unknown>[] };
  const key = fid === "E1" ? "content" : "text";
  return doc.messages.map((m) => m[key]).filter((t): t is string => typeof t === "string");
}

/** As in case-investigation.spec.ts: the most frequent 7+ letter word in both E1 and E2. */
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
  const id = (await made.json()).case_id as string;
  for (const [fileId, ex] of Object.entries(EXP.exhibits)) {
    const multipart: Record<string, string | { name: string; mimeType: string; buffer: Buffer }> = {
      file_id: fileId,
      file: { name: ex.filename, mimeType: ex.media_type, buffer: readFileSync(join(DIR, ex.filename)) },
    };
    if (ex.mapping) Object.assign(multipart, { mapping: JSON.stringify(ex.mapping), mapping_source: "examiner" });
    const r = await request.post(`${LIVE_API}/v1/cases/${id}/files`, { multipart });
    expect(r.status()).toBe(201);
  }
  return id;
}

/** Open every cited original from the review pane, through the Evidence tab's audited viewer. */
async function openOriginals(page: Page, lead: string) {
  const rows = () => page.getByRole("region", { name: `Review of ${lead}` }).getByRole("table", { name: "Cited originals" }).locator("tbody tr");
  const n = await rows().count();
  expect(n).toBeGreaterThan(1);
  for (let i = 0; i < n; i++) {
    await rows().nth(i).getByRole("button").click();
    await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
    const viewed = page.waitForResponse((r) => /\/(message-view|artifacts\/view)$/.test(new URL(r.url()).pathname) && r.status() === 200);
    await page.getByTestId("evidence-detail").getByRole("button", { name: "Open message" }).click({ timeout: 30_000 });
    await viewed;
    await tab(page, "Leads").click();
    await expect(rows().nth(i)).toHaveAttribute("data-opened", "true");
  }
}

let caseId = "";

test.beforeAll(async ({ request }) => {
  caseId = await seedDemo(request);
});

test("send a drafted lead to review, open the originals, reveal the typed detail, verify", async ({ page }) => {
  // Originals first: the browser reads lead summaries and queues by id, never the deprecated
  // routes that carry a draft's prose (GET .../leads, POST .../lead-reviews {draft}).
  const deprecated: string[] = [];
  page.on("request", (r) => {
    const p = new URL(r.url()).pathname;
    if (/\/investigations\/[0-9a-f]{32}\/leads$/.test(p) || (r.method() === "POST" && /\/lead-reviews$/.test(p))) deprecated.push(`${r.method()} ${p}`);
  });
  await page.goto(`/case/${caseId}#leads`);
  const panel = page.getByTestId("investigation");
  await expect(panel.getByRole("heading", { name: "Investigation" })).toBeVisible({ timeout: 30_000 });
  await panel.getByRole("button", { name: "New job" }).click();
  const form = panel.getByRole("form", { name: "New investigation job" });
  await form.getByLabel("Question").fill("Which exhibits mention it, and do they corroborate each other?");
  await form.getByLabel("Search queries (one per line, optional)").fill(term());
  await form.getByLabel("Exhibits (blank for all)").fill("E1, E2");
  await form.getByRole("button", { name: "Create and run" }).click();

  const jobs = panel.getByRole("table", { name: "Investigation jobs" });
  await expect(jobs.getByRole("row").nth(1).getByRole("cell", { name: /^Completed/ })).toBeVisible({ timeout: 60_000 });
  await expect(jobs.getByRole("row").nth(1)).toContainText("search-rules-v2");
  const leads = panel.getByRole("table", { name: /^Leads of job / });
  const l1 = leads.locator('tr[data-lead="L1"]');
  await expect(l1.getByRole("button", { name: "Send to review" })).toBeVisible();
  await shot(page, "LDV2-send");

  await l1.getByRole("button", { name: "Send to review" }).click();
  await expect(l1).toContainText("Not started");
  await expect(l1.getByRole("button", { name: "Open review" })).toBeVisible();
  // The lead is in the Drafted leads table and its review pane is open (URL key `ld`).
  const drafted = page.getByRole("table", { name: "Drafted leads" });
  await expect(drafted.locator('tr[data-lead="L1"]')).toBeVisible();
  const pane = page.getByRole("region", { name: "Review of L1" });
  await expect(pane).toBeVisible();
  await expect(page).toHaveURL(/[?&#]ld=[0-9a-f]{32}/);
  const cited = pane.getByRole("table", { name: "Cited originals" });
  await expect(cited.getByRole("columnheader", { name: "Agent observed" })).toBeVisible();
  await expect(pane.getByText("Claim type")).toHaveCount(0);
  await expect(cited).not.toContainText("Text: characters");
  await shot(page, "LDV2-review-hidden");

  await pane.getByRole("button", { name: "Begin review" }).click();
  await openOriginals(page, "L1");
  await pane.getByRole("button", { name: "Show interpretation" }).click();
  await expect(pane.getByRole("definition").filter({ hasText: /^Term match \(query 1, E/ })).toBeVisible();
  await expect(cited).toContainText("Text: characters");
  await shot(page, "LDV2-revealed");

  const decision = pane.getByRole("form", { name: "Decision" });
  await decision.getByLabel("Decision").selectOption("verified");
  await decision.getByLabel("Rationale").fill("Both originals use the term about the same event.");
  await decision.getByRole("button", { name: "Save decision" }).click();
  await expect(pane).toHaveAttribute("data-state", "verified");

  // The Investigation row reflects the review state, and its link opens the review pane.
  await page.reload();
  await panel.getByRole("button", { name: "Show leads" }).click();
  await expect(l1).toContainText("Verified");
  await l1.getByRole("button", { name: "Open review" }).click();
  await expect(page.getByRole("region", { name: "Review of L1" })).toHaveAttribute("data-state", "verified");

  const wide = await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth);
  expect(wide).toBe(false);
  expect(deprecated).toEqual([]);
});

test("a lead from a stale snapshot is refused and offers no send", async ({ page, request }) => {
  // A second job, not sent; then the case changes.
  const made = await request.post(`${LIVE_API}/v1/cases/${caseId}/investigations`, {
    data: { question: "A second pass over the same term.", queries: [term()], exhibits: ["E1", "E2"] },
  });
  expect(made.status()).toBe(201);
  const jobId = (await made.json()).job.job_id as string;
  expect((await request.post(`${LIVE_API}/v1/cases/${caseId}/investigations/${jobId}/run`)).status()).toBe(200);
  const drafts = (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/investigations/${jobId}/leads`)).json()).leads as {
    lead_id: string;
    schema_version: string;
  }[];
  expect(drafts.length).toBeGreaterThan(0);
  expect(drafts.every((d) => d.schema_version === "investigation-lead-v2")).toBe(true);

  expect((await request.delete(`${LIVE_API}/v1/cases/${caseId}/files/E6`)).status()).toBe(204);
  const refused = await request.post(`${LIVE_API}/v1/cases/${caseId}/lead-reviews`, { data: { draft: drafts[0] } });
  expect(refused.status()).toBe(409);
  expect((await refused.json()).code).toBe("lead_snapshot_stale");

  await page.goto(`/case/${caseId}#leads`);
  const panel = page.getByTestId("investigation");
  const jobs = panel.getByRole("table", { name: "Investigation jobs" });
  const leads = panel.getByRole("table", { name: /^Leads of job / });
  // Newest job first: its unsent lead offers no send.
  await jobs.locator(`tr[data-job="${jobId}"]`).getByRole("button", { name: "Show leads" }).click({ timeout: 30_000 });
  const row = leads.locator('tr[data-lead="L1"]');
  await expect(row).toContainText("Case changed: run again");
  await expect(row.getByRole("button", { name: "Send to review" })).toHaveCount(0);
  // The first job's sent lead was reopened by the change, and its row says so.
  await jobs.locator(`tr:not([data-job="${jobId}"])`).getByRole("button", { name: "Show leads" }).click();
  await expect(leads.locator('tr[data-lead="L1"]')).toContainText("Reopened");
  await shot(page, "LDV2-stale");
});
