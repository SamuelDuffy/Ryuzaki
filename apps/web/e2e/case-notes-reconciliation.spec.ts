// Evidence-first review of case notes, against the REAL API (scripts/e2e_live_api.py), on the
// Harbour Dispatch demo case (tests/fixtures/synthetic_only/harbour_demo). A job's evidence pass
// is frozen; the examiner authorizes notes for the stated purpose, reconciles, and opens a
// comparison: the inspector shows both sides, with the lead's interpretation withheld. The
// search term is read from the fixture, never written here; the finding text is synthetic.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX } from "./caseWorkspace";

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

/** The same term as case-investigation.spec.ts (most frequent 7+ letter word in E1 and E2). */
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
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Harbour Dispatch notes review (synthetic)" } });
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
let jobId = "";

test.beforeAll(async ({ request }) => {
  caseId = await seedDemo(request);
  const base = `${LIVE_API}/v1/cases/${caseId}/investigations`;
  const made = await request.post(base, { data: { question: "Which exhibits mention it?", queries: [term()] } });
  expect(made.status()).toBe(201);
  jobId = (await made.json()).job.job_id as string;
  expect((await request.post(`${base}/${jobId}/run`)).status()).toBe(200);
  // A prior finding that cites the lead's first original (refs come from the frozen pass).
  const review = await (await request.get(`${base}/${jobId}/notes-review`)).json();
  const ref = review.freeze.leads[0].cited[0];
  const f = await request.post(`${LIVE_API}/v1/cases/${caseId}/findings`, {
    data: { statement: "Synthetic prior finding.", rationale: "Synthetic.", uncertainty: "Synthetic.", refs: [ref] },
  });
  expect(f.status()).toBe(201);
});

test("the frozen evidence pass is reconciled with authorized notes, and a row opens both sides", async ({ page, request }) => {
  await page.goto(`/case/${caseId}#leads?lj=${jobId}`);
  const pass = page.getByTestId("evidence-pass");
  await expect(pass.getByRole("heading", { name: /Evidence pass \(frozen\)/ })).toBeVisible({ timeout: 30_000 });
  await expect(pass).toContainText("Unreachable during this pass");
  await expect(pass).toContainText("The stored leads match the freeze");

  const recon = page.getByTestId("notes-reconciliation");
  await expect(recon.getByRole("heading", { name: /Reconciliation with notes/ })).toBeVisible();
  // Reconciling needs an authorization: the server refuses without one.
  const refused = await request.post(`${LIVE_API}/v1/cases/${caseId}/investigations/${jobId}/reconcile`);
  expect(refused.status()).toBe(409);

  const form = recon.getByRole("form", { name: "Authorize notes for reconciliation" });
  const submit = form.getByRole("button", { name: "Authorize notes access" });
  await expect(submit).toBeDisabled();
  await form.getByLabel("Findings").check();
  await form.getByLabel("Case notes").check();
  await shot(page, "NOTES-authorize");
  await submit.click();
  await expect(recon).toContainText("Case notes, Findings");
  await recon.getByRole("button", { name: "Reconcile with notes" }).click();

  const table = recon.getByRole("table", { name: "Reconciliation with notes" });
  await expect(table).toBeVisible({ timeout: 60_000 });
  const row = table.locator('tr[data-state="already_recorded"]').first();
  await expect(row).toContainText("Finding");
  await shot(page, "NOTES-reconciled");
  await row.getByRole("cell").first().click();
  await expect(page).toHaveURL(/[?&]nr=R\d+/);

  const inspector = page.getByRole("complementary", { name: "Inspector" });
  await expect(inspector).toContainText("Already recorded");
  await expect(inspector.locator('[data-withheld="true"]')).toContainText("Interpretation withheld");
  await expect(inspector.getByRole("list", { name: "Evidence side references" }).getByRole("listitem")).toHaveCount(1);
  await expect(inspector.getByRole("list", { name: "Prior record references" }).getByRole("listitem")).toHaveCount(1);
  await expect(inspector.getByRole("link", { name: "Open the record" })).toHaveAttribute("href", /#findings\?fd=/);
  await shot(page, "NOTES-inspector");

  // Reload keeps the selection; the authorization is fixed once reconciled.
  await page.reload();
  await expect(page.getByRole("complementary", { name: "Inspector" })).toContainText("Already recorded", { timeout: 30_000 });
  await expect(page.getByTestId("notes-reconciliation").getByRole("button", { name: "Reconcile with notes" })).toHaveCount(0);
  const again = await request.put(`${LIVE_API}/v1/cases/${caseId}/investigations/${jobId}/notes-authorization`, {
    data: { purpose: "reconcile_with_notes", sources: ["findings"] },
  });
  expect(again.status()).toBe(409);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});
