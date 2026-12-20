// Lab slice, against the REAL API (scripts/e2e_live_api.py), synthetic exhibits only:
// 1. An examination request is registered from the Lab page, accepted, assigned, started, gets a
//    processing run through the RP02 intake queue (one good file, one malformed), its failed item
//    is retried (two attempts in the history), the results are returned and the request closed.
//    Every step is in the request trail under its role label, and the queue links into the case.
// 2. A retention policy that refuses export is declared on the request page; "Export selected"
//    in the case workspace is then refused with the reason, nothing is downloaded, and the refusal
//    is in the case history. A policy that warns lets the export go ahead once acknowledged.
// With CASE_SHOTS=<dir> it writes screenshots.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, makeCase, shot } from "./caseWorkspace";

test.use({ viewport: { width: 1280, height: 900 } });
test.describe.configure({ timeout: 180_000 });

const GOOD = { name: "second-chat.json", mimeType: "application/json", buffer: readFileSync(join(FIX, "harbour_dispatch", "other-case-telegram.json")) };
const BAD = { name: "broken.json", mimeType: "application/json", buffer: Buffer.from('{"messages": [ {"author": ') };
const QUESTION = "Synthetic question: are the E1 posts consistent with one writer?";

async function step(page: Page, name: RegExp) {
  await page.getByRole("group", { name: "Next steps" }).getByRole("button", { name }).click();
}

test("request lifecycle: register, assign, process with a retry, return and close", async ({ page, request }) => {
  const caseId = await makeCase(request, ["E1"], "Lab lifecycle (synthetic)");

  await page.goto("/lab");
  // The lab queue is the Processing destination of the global navigation.
  await expect(page.getByRole("navigation", { name: "Global" }).getByRole("link", { name: "Processing", exact: true })).toHaveAttribute("aria-current", "page");
  await page.getByRole("button", { name: "New request" }).click();
  const form = page.getByRole("form", { name: "New examination request" });
  await form.getByLabel("Case").selectOption(caseId);
  await form.getByLabel("Requester").fill("Synthetic Unit 7");
  await form.getByLabel("Question").fill(QUESTION);
  await form.getByLabel("Priority").selectOption("urgent");
  await form.getByLabel("Due date").fill("2030-01-15");
  await form.getByRole("checkbox", { name: /E1/ }).check();
  await form.getByRole("button", { name: "Register request" }).click();

  await expect(page).toHaveURL(new RegExp(`/lab/${caseId}/R1$`));
  const state = page.getByTestId("request-state");
  await expect(state).toHaveText("Submitted");
  await expect(page.getByRole("link", { name: "E1" })).toHaveAttribute("href", `/case/${caseId}#evidence?f=E1`);

  await step(page, /^Accept as lab manager/);
  await expect(state).toHaveText("Accepted");
  await page.getByRole("group", { name: "Next steps" }).getByLabel("Assignee").fill("Examiner Synth");
  await step(page, /^Assign as lab manager/);
  await expect(state).toHaveText("Assigned");
  await step(page, /^Start examination as examiner/);
  await expect(state).toHaveText("In progress");

  // A processing run: both files declared with their SHA-256, then sent through intake.
  await page.getByLabel("Files for a processing run").setInputFiles([GOOD, BAD]);
  const status = page.getByTestId("run-status-P1");
  await expect(status).toHaveText("Completed with errors", { timeout: 60_000 });
  const runs = page.getByRole("table", { name: "Processing runs" });
  const p1 = runs.locator('tr[data-run="P1"]');
  await expect(p1.locator("td").nth(2)).toHaveText("1"); // committed
  await expect(p1.locator("td").nth(3)).toHaveText("1"); // failed
  const items = page.getByRole("table", { name: "Run P1 items" });
  await expect(items.locator('tr[data-item="I1"]')).toContainText("E2");
  await expect(items.locator('tr[data-item="I2"]')).toContainText("invalid json");

  await p1.getByRole("button", { name: "Retry failed" }).click();
  await expect(page.getByRole("status")).toContainText("attempt 2");
  await expect(items.locator('tr[data-item="I2"]')).toContainText("invalid json, then invalid json", { timeout: 30_000 });
  await expect(p1.locator("td").nth(6)).toHaveText("2"); // attempts
  await shot(page, "lab-request-runs", runs);

  await step(page, /^Return results as examiner/);
  await expect(state).toHaveText("Returned");
  await step(page, /^Close as completed as lab manager/);
  await expect(state).toHaveText("Closed");
  await expect(page.getByRole("group", { name: "Next steps" })).toHaveCount(0);

  const trail = page.getByRole("table", { name: "Request trail" });
  const roles = await trail.locator("tbody tr td:nth-child(4)").allTextContents();
  expect(roles).toEqual(["requester", "lab manager", "lab manager", "examiner", "examiner", "examiner", "examiner", "lab manager"]);
  await expect(trail).toContainText("returned to closed (completed)");

  // The queue lists it (closed requests on request) and links into the case workspace.
  await page.goto("/lab");
  await page.getByLabel("Show closed").check();
  const row = page.getByRole("table", { name: "Lab queue" }).locator(`tr[data-request="${caseId}/R1"]`);
  await expect(row).toContainText("Closed");
  await expect(row).toContainText(QUESTION);
  await shot(page, "lab-queue");
  await row.getByRole("link", { name: "Lab lifecycle (synthetic)" }).click();
  await expect(page).toHaveURL(new RegExp(`/case/${caseId}`));

  // The case history carries the lab events (codes and roles, never the question).
  const history = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json();
  const names = (history.events as { event: string }[]).map((e) => e.event);
  expect(names).toEqual(expect.arrayContaining(["lab_request_submitted", "lab_run_started", "lab_run_retried"]));
  expect(JSON.stringify(history)).not.toContain("Synthetic Unit 7");
});

test("retention refusal: a declared policy refuses export in the case workspace, and is recorded", async ({ page, request }) => {
  const caseId = await makeCase(request, ["E1"], "Lab retention (synthetic)");
  const made = await request.post(`${LIVE_API}/v1/cases/${caseId}/lab/requests`, {
    data: { requester: "Synthetic Unit 9", question: "Synthetic retention question", exhibit_ids: ["E1"] },
  });
  expect(made.status()).toBe(201);

  await page.goto(`/lab/${caseId}/R1`);
  const panel = page.getByRole("region", { name: "Retention policy" });
  await panel.getByRole("button", { name: "Declare a policy" }).click();
  const form = panel.getByRole("form", { name: "Declare retention policy" });
  await form.getByLabel("Basis").selectOption("court_order");
  await form.getByLabel("Reference").fill("Synthetic order 12");
  await form.getByLabel("Export").selectOption("refuse");
  await form.getByRole("button", { name: "Save policy" }).click();
  const now = panel.getByRole("table", { name: "What the retention policy does now" });
  await expect(now.locator('tr[data-action="export"]')).toContainText("Refused");
  await expect(now.locator('tr[data-action="share"]')).toContainText("Allowed");
  await shot(page, "lab-retention", panel);

  // Export selected in the case workspace is refused, with the reason; nothing downloads.
  await page.goto(`/case/${caseId}#evidence`);
  await expect(page.locator("[data-ref]")).toHaveCount(5, { timeout: 30_000 });
  await page.getByRole("button", { name: "Export selected" }).click();
  const box = page.getByRole("group", { name: "Export" });
  await box.getByLabel("Coverage of this selection").check();
  let downloaded = false;
  page.on("download", () => (downloaded = true));
  await box.getByRole("button", { name: "Download" }).click();
  await expect(box.getByRole("alert")).toContainText("refused by the case's retention policy");
  await expect(box.getByRole("button", { name: /Acknowledge the warning/ })).toHaveCount(0);
  expect(downloaded).toBe(false);

  let history = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json();
  let events = history.events as { event: string; retention_outcome?: string; retention_action?: string }[];
  expect(events.filter((e) => e.event === "case_exported")).toHaveLength(0);
  expect(events.filter((e) => e.event === "retention_enforced")).toEqual([
    expect.objectContaining({ retention_action: "export", retention_outcome: "refused" }),
  ]);

  // A new revision that warns: the export goes ahead once the warning is acknowledged.
  const warned = await request.put(`${LIVE_API}/v1/cases/${caseId}/retention`, {
    data: { base_revision: 1, basis: "court_order", reference: "Synthetic order 12", export_rule: "warn", share_rule: "allow", declared_by_role: "custodian" },
  });
  expect(warned.status()).toBe(200);
  await box.getByRole("button", { name: "Download" }).click();
  await expect(box.getByRole("alert")).toContainText("warns before export");
  const [file] = await Promise.all([page.waitForEvent("download"), box.getByRole("button", { name: /Acknowledge the warning and download/ }).click()]);
  expect(file.suggestedFilename()).toMatch(/^ryuzaki-export-/);
  history = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json();
  events = history.events as typeof events;
  expect(events.filter((e) => e.event === "retention_enforced").map((e) => e.retention_outcome)).toEqual(["refused", "ack_required", "acknowledged"]);
  expect(events.filter((e) => e.event === "case_exported")).toHaveLength(1);
});
