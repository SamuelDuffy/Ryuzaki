// Findings and Reports (case-first redesign), against the REAL API (scripts/e2e_live_api.py), on
// the synthetic Harbour Dispatch exhibits. Two records are bookmarked through the API; the
// investigator records a finding from them in Findings (list beside the draft), the selection
// survives reload, the report preview lists what is included and left out, a citation opens the
// exact record in Evidence, and the structured download is canonical JSON recorded in the case
// history. The finding text is written here (synthetic); no fixture message text is read.
import { appendFileSync } from "node:fs";
import { expect, test, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { makeCase, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 180_000 });

const STATEMENT =
  "Synthetic statement: the dispatch log and the chat agree on the handover.";
const RATIONALE =
  "Synthetic rationale: both bookmarked records name the same handover.";
const UNCERTAINTY =
  "Synthetic uncertainty: the chat export's clock is not declared.";
const SHOTS = process.env.REDESIGN_SHOTS;

/** With REDESIGN_SHOTS=<dir>: the screen at 1920x1080 and 1440x900, listed in shots.jsonl. */
async function shot(page: Page, name: string, caption = name) {
  if (!SHOTS) return;
  for (const [w, h, tag] of [
    [1920, 1080, "desktop"],
    [1440, 900, "laptop"],
  ] as const) {
    await page.setViewportSize({ width: w, height: h });
    await page.waitForTimeout(300);
    const file = `${name}-${tag}.png`;
    await page.screenshot({ path: `${SHOTS}/${file}`, fullPage: false });
    appendFileSync(`${SHOTS}/shots.jsonl`, `${JSON.stringify({ file, screen: `${w}x${h}`, caption })}\n`);
  }
  await page.setViewportSize({ width: 1440, height: 900 });
}

let caseId = "";
let refs: { file_id: string; locator: { kind: string; row_index?: number } }[] =
  [];

test.beforeAll(async ({ request }) => {
  caseId = await makeCase(
    request,
    ["E1", "E2"],
    "Findings walkthrough (synthetic)",
  );
  const page = await (
    await request.get(`${LIVE_API}/v1/cases/${caseId}/artifacts?limit=5`)
  ).json();
  refs = page.rows
    .slice(0, 2)
    .map((r: { ref: (typeof refs)[number] }) => r.ref);
  const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/review/bulk`, {
    data: {
      action: "bookmark",
      items: refs.map((ref) => ({ ref, expected_rev: 0 })),
    },
  });
  expect(r.status(), await r.text()).toBe(200);
});

test("record a finding from bookmarks; it survives reload and opens its records", async ({
  page,
}) => {
  await page.goto(`/case/${caseId}#findings`);
  await expect(tab(page, "Findings")).toHaveAttribute("aria-current", "page");
  const list = page.getByRole("region", { name: "Findings", exact: true });
  await expect(list.getByText("No finding yet")).toBeVisible({
    timeout: 30_000,
  });

  await page.getByRole("button", { name: "New finding" }).click();
  const form = page.getByRole("form", { name: "New finding" });
  await form.getByLabel("Statement", { exact: true }).fill(STATEMENT);
  await form.getByLabel(/^Rationale/).fill(RATIONALE);
  await form.getByLabel(/^Uncertainty/).fill(UNCERTAINTY);
  await expect(
    form.getByRole("button", { name: "Record finding" }),
  ).toBeDisabled();
  await form.getByRole("button", { name: "Add from bookmarks" }).click();
  const picks = form.getByRole("list", { name: "Bookmarked records" });
  await expect(picks.getByRole("button", { name: /^Add / })).toHaveCount(2);
  await picks.getByRole("button", { name: /^Add / }).first().click();
  await picks.getByRole("button", { name: /^Add / }).first().click();
  await expect(
    form
      .getByRole("list", { name: "Supporting references" })
      .getByRole("listitem"),
  ).toHaveCount(2);
  await shot(page, "findings-draft", "Findings: the list beside a new finding draft with references from bookmarks");
  await form.getByRole("button", { name: "Record finding" }).click();

  const table = page.getByTestId("findings-table");
  await expect(table.locator("tbody tr")).toHaveCount(1);
  await expect(page).toHaveURL(/[#&?]fd=[0-9a-f]{32}/);
  await expect(page.getByTestId("finding-detail")).toContainText(STATEMENT);
  await shot(page, "findings-list", "Findings: the list beside the recorded finding");

  // The finding's text is never in the URL; reload keeps the selection.
  expect(page.url()).not.toContain("Synthetic");
  await page.reload();
  await expect(page.getByTestId("finding-detail")).toContainText(UNCERTAINTY, {
    timeout: 30_000,
  });

  // A reference opens the exact record in Evidence; Back returns to the finding.
  const detail = page.getByTestId("finding-detail");
  await detail
    .getByRole("button", { name: /^Open original/ })
    .first()
    .click();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
  await expect(page).toHaveURL(new RegExp(`[#&?]f=${refs[0]!.file_id}`));
  await expect(page).toHaveURL(/[#&?](m|x)=E\d+\./);
  await page.goBack();
  await expect(page.getByTestId("finding-detail")).toContainText(STATEMENT);
});

test("the report preview lists inclusions, a citation resolves, and the download is recorded", async ({
  page,
  request,
}) => {
  await page.goto(`/case/${caseId}#reports`);
  const preview = page.getByTestId("report-preview");
  await expect(preview).toContainText(STATEMENT, { timeout: 30_000 });
  await expect(
    page.getByRole("list", { name: "What the report leaves out" }),
  ).toContainText("Originals and message text");
  await expect(
    page.getByRole("list", { name: "What the report includes" }),
  ).toContainText("Source references");
  await shot(page, "reports-preview", "Reports: findings report choices, inclusions and exclusions beside the printable preview");

  const [file] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: "Download structured report" }).click(),
  ]);
  expect(file.suggestedFilename()).toMatch(
    /^ryuzaki-findings-[0-9a-f]{8}-[0-9a-f]{12}\.json$/,
  );
  await expect(
    page
      .getByRole("status")
      .filter({ hasText: "Recorded in the case history" }),
  ).toBeVisible();
  const history = await (
    await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)
  ).json();
  const ev = (history.events as { event: string; n_items?: number }[]).filter(
    (e) => e.event === "findings_report_exported",
  );
  expect(ev).toHaveLength(1);
  expect(ev[0]!.n_items).toBe(1);

  // Following a citation from the report opens the exact record.
  await preview.getByRole("link").first().click();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
  await expect(page).toHaveURL(/[#&?](m|x)=E\d+\./);

  const wide = await page.evaluate(
    () =>
      document.documentElement.scrollWidth >
      document.documentElement.clientWidth,
  );
  expect(wide).toBe(false);
});

test("Leads: jobs, drafts and the review queue (screenshots)", async ({ page, request }) => {
  const made = await request.post(`${LIVE_API}/v1/cases/${caseId}/investigations`, {
    data: { question: "Do the two exhibits describe the same handover?", queries: ["handover"], exhibits: [] },
  });
  expect(made.status()).toBe(201);
  const jobId = (await made.json()).job.job_id as string;
  expect((await request.post(`${LIVE_API}/v1/cases/${caseId}/investigations/${jobId}/run`)).status()).toBe(200);
  await page.goto(`/case/${caseId}#leads?lj=${jobId}`);
  const jobs = page.getByTestId("investigation").getByRole("table", { name: "Investigation jobs" });
  await expect(jobs.locator(`tr[data-job="${jobId}"]`)).toBeVisible({ timeout: 30_000 });
  await shot(page, "leads", "Findings > Leads: jobs, the selected job's drafts (no prose), drafted leads");
  await page.getByTestId("investigation").getByRole("button", { name: "New job" }).click();
  await shot(page, "leads-new-job", "Findings > Leads: the new-job form");
});
