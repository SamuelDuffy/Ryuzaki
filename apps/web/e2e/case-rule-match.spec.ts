// Gap 13 against the REAL API (scripts/e2e_live_api.py): Analysis > Rule matching on the
// synthetic fixture tests/fixtures/synthetic_only/rule_match (a process-event JSONL export, a
// text file and an over-limit export; two profiles written for the fixture). Import through the
// page, rules listed with their refusals, a run with the hand-written statuses from expected.json
// (benign match, near miss, unsupported format, resource limit), a candidate in the inspector
// with its cited offsets, removal and the history. With RP_GALLERY=<dir> it writes screenshots.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX } from "./caseWorkspace";

test.use({ viewport: { width: 1280, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 180_000 });

const DIR = join(FIX, "rule_match");
type Exp = {
  exhibits: Record<string, string>;
  profiles: Record<string, { targets: Record<string, [string, string | null, number | null, number | null, number]>; candidates: unknown[] }>;
};
const EXP = JSON.parse(readFileSync(join(DIR, "expected.json"), "utf8")) as Exp;
const GALLERY = process.env.RP_GALLERY;
const STATUS: Record<string, string> = { scanned: "Scanned", unsupported_format: "Unsupported format", resource_limit: "Resource limit" };

async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  await page.waitForTimeout(200);
  await page.screenshot({ path: join(GALLERY, `rule-match-${name}.png`), fullPage: false });
}

let caseId = "";

test.beforeAll(async ({ request }) => {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Rule matching (synthetic)" } });
  expect(made.status()).toBe(201);
  caseId = (await made.json()).case_id;
  for (const [fileId, name] of Object.entries(EXP.exhibits)) {
    const file = { name, mimeType: "application/octet-stream", buffer: readFileSync(join(DIR, name)) };
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, { multipart: { file_id: fileId, file } });
    expect(r.status()).toBe(201);
  }
});

async function importAndRun(page: Page, profile: string, title: string) {
  await page.locator('input[aria-label="Rule profile file"]').setInputFiles(join(DIR, profile));
  await expect(page.getByRole("heading", { name: title })).toBeVisible();
  const run = page.getByRole("region", { name: "Run", exact: true });
  for (const f of Object.keys(EXP.exhibits)) await run.getByRole("checkbox", { name: new RegExp(`^${f} `) }).check();
  await page.getByRole("button", { name: "Run profile" }).click();
  const targets = page.getByRole("table", { name: "Exhibit statuses of the run" });
  for (const [f, [status]] of Object.entries(EXP.profiles[profile]!.targets)) {
    await expect(targets.getByRole("row", { name: new RegExp(`^${f} `) })).toContainText(STATUS[status]!);
  }
  await expect(page.getByRole("table", { name: "Rule matches to review" }).locator("tbody tr")).toHaveCount(EXP.profiles[profile]!.candidates.length);
}

test("Sigma: import, refused rules, statuses and a candidate with its cited line", async ({ page }) => {
  const outside: string[] = [];
  page.on("request", (r) => {
    const u = new URL(r.url());
    if (u.hostname !== "127.0.0.1" && u.protocol.startsWith("http")) outside.push(u.hostname);
  });
  await page.goto(`/case/${caseId}#rules`);
  await expect(page.getByTestId("rules-notice")).toContainText(/experimental/i);
  await expect(page.getByTestId("rules-engines")).toContainText("ryuzaki-sigma-subset 1");
  await expect(page.getByTestId("rules-engines")).toContainText("yara-python 4.5.4");
  await importAndRun(page, "sigma-profile.yaml", "Synthetic process rules 1.0.0");
  const rules = page.getByRole("table", { name: "Rules in the profile" });
  await expect(rules).toContainText("Refused: Modifier not supported");
  await expect(rules).toContainText("Refused: Keyword search (not supported)");
  await expect(rules).toContainText("Refused: Another log source");
  await expect(page.getByRole("table", { name: "Exhibit statuses of the run" })).toContainText("a line is not a JSON object (line 1)");
  const outcomes = page.getByRole("table", { name: "Outcome of each loaded rule on each exhibit" });
  await expect(outcomes.getByRole("row", { name: /000000000002/ })).toContainText("No match");
  await page.getByRole("table", { name: "Rule matches to review" }).getByRole("row", { name: /000000000001/ }).click();
  await expect(page.getByTestId("rules-citations")).toContainText("line 1, bytes 0–");
  await expect(page.getByTestId("rules-citations")).toContainText("fields CommandLine, Image");
  await expect(page.getByText("Examiner-review candidate", { exact: true })).toBeVisible();
  await shot(page, "sigma");
  // Nothing is offered as a finding from here.
  await expect(page.getByRole("button", { name: /finding/i })).toHaveCount(0);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
  expect(outside).toEqual([]);
});

test("YARA: benign marker offsets, near miss, resource limit; then removal and history", async ({ page }) => {
  await page.goto(`/case/${caseId}#rules`);
  await importAndRun(page, "yara-profile.yaml", "Synthetic file markers 1.0.0");
  const rules = page.getByRole("table", { name: "Rules in the profile" });
  await expect(rules).toContainText("Refused: Imports a module (not allowed)");
  await expect(rules).toContainText("Refused: Does not compile");
  await page.getByRole("table", { name: "Rule matches to review" }).getByRole("row", { name: /E2/ }).click();
  await expect(page.getByTestId("rules-citations")).toContainText("$marker at bytes 51–67");
  await shot(page, "yara");
  await page.getByRole("button", { name: "Remove profile" }).click();
  await expect(page.getByRole("table", { name: "Rule profiles of the case" }).locator("tbody tr")).toHaveCount(1);
  const history = await (await page.request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json();
  const events = (history.events as { event: string }[]).map((e) => e.event).filter((e) => e.startsWith("rule_profile_"));
  expect(events).toEqual(["rule_profile_imported", "rule_profile_imported", "rule_profile_removed"]);
});
