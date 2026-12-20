// Case-first redesign, global destinations, against the REAL API (LIVE_API,
// scripts/e2e_live_api.py), synthetic exhibits only:
// 1. Processing: a request's run with one failed file is visible on Requests, Runs and Intake with
//    its failed stage; it is retried from Runs; every item links to its case and exhibit; the lab
//    request page does not scroll sideways (brief item 1); keyboard opens a run's request.
// 2. Settings: effective storage and retention, models and tools with availability, deployment;
//    the Settings navigation by keyboard; Methods and validation and About inside Settings.
// 3. Cases counts every exhibit (message files as detail); Overview names non-message exhibits
//    by their file name, never their media type.
// 4. Legacy entry: /workspace?case= and /report/<job>?case= say where they sit and lead back.
// With REDESIGN_SHOTS=<dir> it writes screenshots at 1920x1080 and 1440x900.
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { FIX, makeCase } from "./caseWorkspace";
import { LIVE_API } from "./liveApi";

test.describe.configure({ timeout: 180_000 });

const SHOTS = process.env.REDESIGN_SHOTS;
const manifest: { file: string; screen: string; caption: string }[] = [];
async function shots(page: Page, name: string, screen: string, caption: string) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  const size = page.viewportSize();
  for (const [w, h] of [
    [1920, 1080],
    [1440, 900],
  ] as const) {
    await page.setViewportSize({ width: w, height: h });
    await page.waitForTimeout(250);
    const file = `${name}-${w}.png`;
    await page.screenshot({ path: join(SHOTS, file) });
    manifest.push({ file, screen, caption: `${caption} (${w}x${h})` });
  }
  if (size) await page.setViewportSize(size);
  writeFileSync(join(SHOTS, "manifest.json"), JSON.stringify(manifest, null, 2));
}

const GOOD = { name: "second-chat.json", mimeType: "application/json", buffer: readFileSync(join(FIX, "harbour_dispatch", "other-case-telegram.json")) };
const BAD = { name: "broken.json", mimeType: "application/json", buffer: Buffer.from('{"messages": [ {"author": ') };
const PNG = join(FIX, "harbour_mixed", "E7-gate-camera.png");

const processing = (page: Page) => page.getByRole("navigation", { name: "Processing" });
const settings = (page: Page) => page.getByRole("navigation", { name: "Settings" });
const inspector = (page: Page) => page.getByRole("complementary", { name: "Inspector" });

async function step(request: APIRequestContext, caseId: string, body: Record<string, unknown>) {
  const cur = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/lab/requests/R1`)).json();
  const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/lab/requests/R1/transitions`, { data: { base_revision: cur.request.revision, reason: null, assignee: null, ...body } });
  expect(r.status()).toBe(200);
}

async function inProgressRequest(request: APIRequestContext, name: string) {
  const caseId = await makeCase(request, ["E1"], name);
  const made = await request.post(`${LIVE_API}/v1/cases/${caseId}/lab/requests`, {
    data: { requester: "Synthetic Unit 4", question: "Synthetic: process the second chat export", exhibit_ids: ["E1"], priority: "high" },
  });
  expect(made.status()).toBe(201);
  await step(request, caseId, { to_state: "accepted", actor_role: "lab_manager" });
  await step(request, caseId, { to_state: "assigned", actor_role: "lab_manager", assignee: "Examiner Synth" });
  await step(request, caseId, { to_state: "in_progress", actor_role: "examiner" });
  return caseId;
}

test("Processing: a failed stage shows on Requests, Runs and Intake, is retried, and links to its case and exhibit", async ({ page, request }) => {
  const name = "Processing walkthrough (synthetic)";
  const caseId = await inProgressRequest(request, name);
  await page.setViewportSize({ width: 1440, height: 900 });

  // The request page: no sideways scroll (the run's file input used to be a 1440 px box).
  await page.goto(`/lab/${caseId}/R1`);
  await expect(page.getByTestId("request-state")).toHaveText("In progress", { timeout: 30_000 });
  await expect(processing(page).getByRole("link", { name: "Requests" })).toHaveAttribute("aria-current", "page");
  await page.getByLabel("Files for a processing run").setInputFiles([GOOD, BAD]);
  await expect(page.getByTestId("run-status-P1")).toHaveText("Completed with errors", { timeout: 60_000 });
  const wide = await page.evaluate(() => {
    const ws = document.getElementById("global-workspace");
    return document.documentElement.scrollWidth > document.documentElement.clientWidth || (!!ws && ws.scrollWidth > ws.clientWidth);
  });
  expect(wide).toBe(false);
  await expect(page.getByRole("table", { name: "Run P1 items" }).locator('tr[data-item="I1"]').getByRole("link", { name: "E2" })).toHaveAttribute("href", `/case/${caseId}#evidence?f=E2`);
  await shots(page, "processing-request", "Processing > Requests > R1", "A request in progress: next steps, retention, a run with one failed item and its items");

  // Requests: the queue row, its inspector, the counts.
  await processing(page).getByRole("link", { name: "Requests" }).click();
  const row = page.getByRole("table", { name: "Lab queue" }).locator(`tr[data-request="${caseId}/R1"]`);
  await expect(row).toContainText("Completed with errors", { timeout: 30_000 });
  await row.click();
  await expect(inspector(page).getByRole("heading", { name: "Request R1" })).toBeVisible();
  await expect(inspector(page).getByRole("link", { name })).toHaveAttribute("href", `/case/${caseId}`);
  await shots(page, "processing-requests", "Processing > Requests", "The request queue of every case with the selected request in the inspector");

  // Runs: the run with its failed item; retry; the inspector lists items with exhibit links.
  await processing(page).getByRole("link", { name: "Runs" }).click();
  await expect(processing(page).getByRole("link", { name: "Runs" })).toHaveAttribute("aria-current", "page");
  await page.getByLabel("Status").selectOption("attention");
  const run = page.locator(`tr[data-run="${caseId}/R1/P1"]`);
  await expect(run).toContainText("1 of 2 added, 1 failed", { timeout: 30_000 });
  await run.click();
  await expect(inspector(page).getByRole("heading", { name: "Run P1" })).toBeVisible();
  await expect(inspector(page)).toContainText("failed: invalid json");
  await expect(inspector(page).getByRole("link", { name: "E2" })).toHaveAttribute("href", `/case/${caseId}#evidence?f=E2`);
  await shots(page, "processing-runs", "Processing > Runs", "Runs that need attention, with the selected run's items in the inspector");
  await run.getByRole("button", { name: "Retry failed" }).click();
  await expect(page.getByRole("status")).toContainText("attempt 2");
  // Keyboard: Enter on the focused run opens its request.
  await run.focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(new RegExp(`/lab/${caseId}/R1$`));
  await expect(page.getByRole("table", { name: "Run P1 items" }).locator('tr[data-item="I2"]')).toContainText("invalid json, then invalid json", { timeout: 30_000 });

  // Intake: every file of every case, its stage and why it stopped; the failed one can be retried.
  await processing(page).getByRole("link", { name: "Intake" }).click();
  await page.getByLabel("Show").selectOption("all");
  await page.getByRole("searchbox", { name: "Filter intake" }).fill("Processing walkthrough");
  const bad = page.locator("tr", { hasText: "broken.json" });
  await expect(bad).toContainText("Failed: invalid JSON", { timeout: 30_000 });
  await expect(bad.getByRole("button", { name: "Retry" })).toBeVisible();
  await expect(page.locator("tr", { hasText: "second-chat.json" }).getByRole("link", { name: "E2" })).toHaveAttribute("href", `/case/${caseId}#evidence?f=E2`);
  await bad.click();
  await expect(inspector(page).getByRole("heading", { name: "broken.json" })).toBeVisible();
  await expect(inspector(page).getByRole("button", { name: "Add unread" })).toBeVisible();
  await shots(page, "processing-intake", "Processing > Intake", "The intake queue of every case: stages, a failed file in the inspector with its actions");
});

test("Settings: effective storage, models and tools, deployment, and the Settings navigation", async ({ page, request }) => {
  const name = "Settings walkthrough (synthetic)";
  await makeCase(request, ["E1"], name);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/settings/storage");
  await expect(page.getByRole("heading", { level: 1, name: "Storage and retention" })).toBeVisible();
  await expect(settings(page).getByRole("link", { name: "Storage and retention" })).toHaveAttribute("aria-current", "page");
  await expect(page.getByTestId("retention-default")).toHaveText("30 days", { timeout: 30_000 });
  await expect(page.getByTestId("cases-dir")).not.toBeEmpty();
  await expect(page.getByRole("table", { name: "Retention of each case" })).toContainText(name);
  await shots(page, "settings-storage", "Settings > Storage and retention", "Where cases are kept, retention defaults and limits, as the service applies them");

  await page.goto("/settings/models");
  const tools = page.getByTestId("tools-table");
  await expect(tools.locator("tr", { hasText: "Validated comparison profile" })).toContainText("Not configured", { timeout: 30_000 });
  await expect(page.getByRole("table", { name: "Installed model profiles" })).toContainText("Uncalibrated similarity");
  await shots(page, "settings-models", "Settings > Models and tools", "Installed model profiles and optional local tools with their availability");

  await page.goto("/settings/deployment");
  await expect(page.getByTestId("build-id")).not.toBeEmpty({ timeout: 30_000 });
  await expect(page.getByRole("region", { name: "Records" })).toContainText("Written to a file");
  await shots(page, "settings-deployment", "Settings > Deployment", "Build id, audit trail and service details");

  // Keyboard: Up/Down move through the Settings navigation.
  await settings(page).getByRole("link", { name: "Preferences" }).focus();
  await page.keyboard.press("ArrowDown");
  await expect(settings(page).getByRole("link", { name: "Storage and retention" })).toBeFocused();

  // Methods and validation and About live inside Settings.
  await page.goto("/research/errors");
  await expect(settings(page).getByRole("link", { name: "Error explorer" })).toHaveAttribute("aria-current", "page");
  await expect(page.getByRole("navigation", { name: "Breadcrumb" })).toContainText("Methods and validation");
  await shots(page, "settings-methods-errors", "Settings > Methods and validation > Error explorer", "A research page inside Settings: every figure names its source file");
  await page.goto("/research");
  await shots(page, "settings-methods", "Settings > Methods and validation", "The research workbench: studies one per row");
  await page.goto("/research/failures");
  await expect(page.locator(".tag")).toHaveText("EXPERIMENTAL");
  expect(await page.locator(".tag").evaluate((el) => getComputedStyle(el).borderStyle)).toBe("solid");
  await page.goto("/about");
  await expect(settings(page).getByRole("link", { name: "About" })).toHaveAttribute("aria-current", "page");
  await shots(page, "settings-about", "Settings > About", "About: panels and labelled tables, no hero");
  await page.goto("/settings");
  await shots(page, "settings-preferences", "Settings > Preferences", "Theme, density and display zone for lists");
});

test("Cases counts every exhibit; Overview names a non-message exhibit by its file", async ({ page, request }) => {
  const name = "Exhibit count (synthetic)";
  const caseId = await makeCase(request, ["E1"], name);
  const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, {
    multipart: { file: { name: "E7-gate-camera.png", mimeType: "image/png", buffer: readFileSync(PNG) }, reader: "image_png" },
  });
  expect(r.status()).toBe(201);
  await page.goto("/");
  const table = page.getByTestId("cases-table");
  await expect(table.getByRole("columnheader", { name: /Exhibits/ })).toBeVisible({ timeout: 30_000 });
  const caseRow = table.getByRole("row", { name: new RegExp(name.replace(/[()]/g, "\\$&")) });
  await expect(caseRow.locator("td").nth(1)).toHaveText("21 message file");
  await shots(page, "cases", "Cases", "Cases: every exhibit counted, message files as detail");
  await page.goto(`/case/${caseId}`);
  const png = page.getByTestId("overview-exhibits").locator("tbody tr", { hasText: "E2" });
  await expect(png).toContainText("E7-gate-camera.png", { timeout: 30_000 });
  await expect(png).not.toContainText("image/png");
});

test("legacy /workspace and /report entries say where they sit and lead back to the case", async ({ page, request }) => {
  const name = "Legacy entry (synthetic)";
  const caseId = await makeCase(request, ["E1"], name);
  await page.goto(`/workspace?case=${caseId}`);
  const bar = page.getByTestId("legacy-entry");
  await expect(bar.getByRole("link", { name })).toHaveAttribute("href", `/case/${caseId}`, { timeout: 30_000 });
  await expect(bar.getByRole("link", { name: "Return to the case" })).toHaveAttribute("href", `/case/${caseId}`);
  await shots(page, "legacy-workspace", "/workspace?case=", "The kept case record, placed in its case with a way back");
  await page.goto("/workspace?case=not-a-case");
  await expect(bar).toContainText("This link named a case that is not valid.");
  await expect(bar.getByRole("link", { name: "Choose a case" })).toHaveAttribute("href", "/");
  await page.goto(`/report/0123456789abcdef0123456789abcdef?case=${caseId}&known=E1&questioned=E1`);
  await expect(bar.getByRole("link", { name: "Return to the case's reports" })).toHaveAttribute("href", `/case/${caseId}#reports`, { timeout: 30_000 });
  await expect(bar.getByText("Comparison report", { exact: true })).toBeVisible();
});
