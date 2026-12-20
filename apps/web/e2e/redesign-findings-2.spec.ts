// Redesign, Findings lane part 2, against the REAL API (scripts/e2e_live_api.py; synthetic
// Harbour Dispatch E1 and E2):
// - Hash links (Next Link, ButtonLink, EvidenceRef's Open, a plain <a>, a hash edited by hand) to
//   the case's own page move the active module and the section highlight, from every section
//   that has one, and Back returns. The shell handles them once (components/shell/CaseShell.tsx).
// - Hypotheses, Objections and Acquisition planning in the design system: the open question,
//   entry and objection are URL keys (hq, he, ob) that survive a reload; rows open in the
//   inspector by mouse and keyboard; the module shortcuts (e, a) start editing and deciding.
// With FINDINGS2_SHOTS=<dir> it writes 1920x1080 and 1440x900 screenshots and a manifest.
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, accountRefs, makeCase, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 240_000 });

const SHOTS = process.env.FINDINGS2_SHOTS;
const manifest: { file: string; screen: string; caption: string }[] = [];
async function shots(page: Page, name: string, screen: string, caption: string) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  for (const [w, h] of [
    [1920, 1080],
    [1440, 900],
  ] as const) {
    await page.setViewportSize({ width: w, height: h });
    await page.waitForTimeout(300);
    const file = `${name}-${w}.png`;
    await page.screenshot({ path: join(SHOTS, file) });
    manifest.push({ file, screen, caption: `${caption} (${w}x${h})` });
  }
  await page.setViewportSize({ width: 1440, height: 900 });
}
test.afterAll(() => {
  if (SHOTS && manifest.length) writeFileSync(join(SHOTS, "manifest.json"), `${JSON.stringify(manifest, null, 2)}\n`);
});

const inspector = (page: Page) => page.getByRole("complementary", { name: "Inspector" });
const current = (page: Page, name: string) => expect(tab(page, name)).toHaveAttribute("aria-current", "page", { timeout: 30_000 });

const MATRIX = (JSON.parse(readFileSync(join(FIX, "hypotheses_timestamp", "matrix.json"), "utf8")) as { matrix: Record<string, unknown> & { observations: { sources: unknown[] }[]; tests: { sources: unknown[] }[] } }).matrix;

let caseId = "";
test.beforeAll(async ({ request }) => {
  caseId = await makeCase(request, ["E1", "E2"], "Findings two (synthetic)");
});

test("hash links from every section move the module and the section highlight; Back returns", async ({ page, request }) => {
  // Overview: the exhibit inspector's ButtonLinks (Next Link to /case/<id>#timeline?f=E1).
  await page.goto(`/case/${caseId}`);
  const row = page.getByTestId("overview-exhibits").locator("tbody tr").first();
  await expect(row).toContainText("E1", { timeout: 30_000 });
  await row.click();
  await inspector(page).getByRole("link", { name: "Timeline", exact: true }).click();
  await current(page, "Timeline");
  await expect(page).toHaveURL(new RegExp(`/case/${caseId}#timeline\\?f=E1$`));
  await expect(page.getByTestId("active-scope")).toContainText("Exhibit E1");
  await page.goBack();
  await current(page, "Overview");
  // EvidenceRef's Open original (a Next Link) in the same inspector.
  await row.click();
  await inspector(page).getByRole("link", { name: "Open original" }).click();
  await current(page, "Evidence");

  // Timeline: links to the Analysis modules that read its records.
  await page.goto(`/case/${caseId}#timeline`);
  await page.getByRole("link", { name: "Clock reconciliation" }).last().click({ timeout: 30_000 });
  await current(page, "Clock reconciliation");
  await page.goBack();
  await current(page, "Timeline");
  await page.locator("main#main").getByRole("link", { name: "Event reconstruction" }).click();
  await current(page, "Event reconstruction");

  // Connections: the relationship inspector's "Account in Timeline".
  const refs = await accountRefs(request, caseId);
  await page.goto(`/case/${caseId}#communications?focus=${refs["E1:harbour-desk"]}`);
  const edges = page.getByRole("table", { name: "Observed edges" });
  await edges.locator("tbody tr").first().click({ timeout: 30_000 });
  await inspector(page).getByRole("link", { name: "Account in Timeline" }).click({ timeout: 30_000 });
  await current(page, "Timeline");
  await expect(page).toHaveURL(/#timeline\?a=[0-9a-f]{32}$/);
  await page.goBack();
  await current(page, "Communications");

  // Analysis: the index's method links (their own handler; one history entry, not two).
  await page.goto(`/case/${caseId}#analysis`);
  await page.locator("main#main").getByRole("link", { name: "Writing characteristics" }).click({ timeout: 30_000 });
  await current(page, "Writing characteristics");
  await page.goBack();
  await current(page, "Analysis");

  // Findings: the empty Acquisition planning links to Hypotheses (a Next Link in AvailabilityState).
  await page.goto(`/case/${caseId}#acquisitions`);
  await page.getByRole("link", { name: "Open Hypotheses" }).click({ timeout: 30_000 });
  await current(page, "Hypotheses");
  await page.goBack();
  await current(page, "Acquisition planning");

  // Reports: "Select evidence to package".
  await page.goto(`/case/${caseId}#reports`);
  await page.getByRole("link", { name: "Select evidence to package" }).click({ timeout: 30_000 });
  await current(page, "Evidence");
  await page.goBack();
  await current(page, "Reports");

  // Evidence: a hash edited by hand (hashchange) is read the same way.
  await page.goto(`/case/${caseId}#evidence`);
  await current(page, "Evidence");
  await page.evaluate(() => {
    window.location.hash = "#timeline?f=E2";
  });
  await current(page, "Timeline");
  await expect(page.getByTestId("active-scope")).toContainText("Exhibit E2");

  // Overview's Resume link is a plain <a> to the last location: it opens in place.
  await tab(page, "Overview").click();
  const resume = page.getByRole("link", { name: /^Continue in / });
  await expect(resume).toBeVisible({ timeout: 30_000 });
  const label = ((await resume.textContent()) ?? "").replace(/^Continue in /, "").trim();
  await resume.click();
  await current(page, label);

  // A modified click is left to the browser (a new tab), not taken over.
  await page.goto(`/case/${caseId}#reports`);
  const link = page.getByRole("link", { name: "Select evidence to package" });
  await expect(link).toBeVisible({ timeout: 30_000 });
  const [popup] = await Promise.all([page.context().waitForEvent("page"), link.click({ modifiers: ["ControlOrMeta"] })]);
  await popup.close();
  await current(page, "Reports");
});

test("Hypotheses: the open question and entry are URL state, keyboard rows, inspector, shortcut edit", async ({ page, request }) => {
  const body = structuredClone(MATRIX);
  for (const x of [...body.observations, ...body.tests]) x.sources = [];
  const made = await request.post(`${LIVE_API}/v1/cases/${caseId}/hypotheses`, { data: body });
  expect(made.status()).toBe(201);
  const mid = (await made.json()).matrix.matrix_id as string;

  await page.goto(`/case/${caseId}#hypotheses`);
  const panel = page.getByRole("region", { name: "Hypotheses" });
  const obs = panel.getByRole("table", { name: "Observations" });
  await obs.locator('[data-observation="O1"]').click({ timeout: 30_000 });
  await expect(page).toHaveURL(/[?&]he=O1/);
  await expect(inspector(page).getByRole("heading", { name: "Observation O1" })).toBeVisible();
  await expect(inspector(page)).toContainText("Examiner assertion");
  await shots(page, "hypotheses", "Findings > Hypotheses", "Question list, the open matrix and an observation in the inspector");
  // Keyboard: Down moves to O2 and the inspector follows.
  await obs.locator('[data-observation="O1"]').focus();
  await page.keyboard.press("ArrowDown");
  await expect(page).toHaveURL(/[?&]he=O2/);
  await expect(inspector(page).getByRole("heading", { name: "Observation O2" })).toBeVisible();
  // Reload keeps the open entry.
  await page.reload();
  await expect(inspector(page).getByRole("heading", { name: "Observation O2" })).toBeVisible({ timeout: 30_000 });
  // "e" edits the open question; Cancel leaves it unchanged.
  await page.locator("main#main").click({ position: { x: 5, y: 5 } });
  await page.keyboard.press("e");
  const matrix = panel.getByRole("region", { name: String(MATRIX.question) });
  await expect(matrix.getByRole("button", { name: "Save" })).toBeVisible();
  await matrix.getByRole("button", { name: "Cancel" }).click();
  await expect(matrix.getByRole("button", { name: "Edit" })).toBeVisible();

  // The question stays open in Acquisition planning (shared `hq`), and Back returns.
  await panel.getByRole("table", { name: "Questions" }).locator(`tr[data-question="${mid}"]`).click();
  await expect(page).toHaveURL(new RegExp(`[?&]hq=${mid}`));
  await tab(page, "Acquisition planning").click();
  await expect(page.locator(`[data-acq-matrix="${mid}"]`)).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("acq-basis")).toContainText("Experimental");
  await shots(page, "acquisitions", "Findings > Acquisition planning", "The open question with no declared inputs, under the EXPERIMENTAL notice");
  await page.goBack();
  await current(page, "Hypotheses");
});

test("Objections: one per row, the open one in the inspector, a shortcut decision that survives a reload", async ({ page, request }) => {
  await page.goto(`/case/${caseId}#objections`);
  const panel = page.getByRole("region", { name: "Objections" });
  await expect(panel.getByText("Experimental")).toBeVisible({ timeout: 30_000 });
  await panel.getByRole("button", { name: "Review case" }).first().click();
  const table = panel.getByRole("table", { name: "Objections" });
  const first = table.locator("tbody tr").first();
  await expect(first).toBeVisible({ timeout: 30_000 });
  await first.click();
  await expect(page).toHaveURL(/[?&]ob=[0-9a-f]{32}/);
  const id = await first.getAttribute("data-objection");
  await expect(inspector(page).getByRole("region", { name: "Grounds" })).toBeVisible();
  // "a" starts an accept decision on the open objection.
  await page.keyboard.press("a");
  const form = inspector(page).getByRole("form", { name: "Decision" });
  await form.getByLabel(/^Reason/).fill("Checked against the import record.");
  await shots(page, "objections", "Findings > Objections", "Objections table with the open objection's grounds and decision in the inspector");
  await form.getByRole("button", { name: "Save" }).click();
  await expect(table.locator(`tr[data-objection="${id}"]`)).toHaveAttribute("data-state", "accepted");
  await page.reload();
  await expect(inspector(page)).toContainText("Checked against the import record.", { timeout: 30_000 });
  // The history records the decision, never the reason.
  const history = JSON.stringify(await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json());
  expect(history).toContain("objection_decided");
  expect(history).not.toContain("Checked against the import record.");
  await page.setViewportSize({ width: 1280, height: 900 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});
