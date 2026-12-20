// T10: the comparison workflow against the REAL API (no /v1 mocks). The API is
// scripts/e2e_live_api.py: the product routes with the T06 fixture smoke profile, fitted on
// generated synthetic personas, offline. The evidence is the synthetic bench-demo exports, whose
// ground truth is known (tests/fixtures/synthetic_only/bench_demo/ground_truth.json).
//
// import (the Bench's file picker, into a case) -> exploratory Cross-compare -> Bench hand-off
// (opaque pair reference) -> pinned spec with its evidence checks -> confirm -> one comparison ->
// full report -> printable document with the same facts -> manifest export -> offline
// verification and replay -> a changed input fails.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { LIVE_API, LIVE_API_DIR } from "./liveApi";

const BENCH = join(__dirname, "..", "..", "..", "tests", "fixtures", "synthetic_only", "bench_demo");
const QUESTIONED = "harbour-tips-telegram.json"; // bobby_tides, nightjar, ...
const KNOWN = "harbour-crew-discord.json"; // Bob, Alice, Carl, Dee
const TRUTH = JSON.parse(readFileSync(join(BENCH, "ground_truth.json"), "utf8"));

type Fact = [string, string];
async function facts(page: Page): Promise<Fact[]> {
  const all = (await page
    .locator("[data-fact]")
    .evaluateAll((els) => els.map((e) => [e.getAttribute("data-fact") ?? "", e.textContent.replace(/\s+/g, " ").trim()]))) as Fact[];
  // The web report may show a fact in more than one place (T04 parity is per fact, not per element).
  const unique = [...new Map(all.map((f) => [JSON.stringify(f), f])).values()];
  return unique.sort((a, b) => (a[0] + a[1]).localeCompare(b[0] + b[1]));
}

test.describe.configure({ mode: "serial", timeout: 180_000 });

test("live workflow: import, screen, hand off, pin, confirm, compare, report, print, export, verify, replay", async ({ page, context }) => {
  // Ground truth: bobby_tides and Bob are one synthetic writer.
  const writer = Object.entries(TRUTH.writers as Record<string, { file: string; account: string }[]>).find(([, accts]) =>
    accts.some((a) => a.file === QUESTIONED && a.account === "bobby_tides"),
  )!;
  expect(writer[1].some((a) => a.file === KNOWN && a.account === "Bob")).toBe(true);

  // A case, then the two exports added through the Bench's file picker (stored in the case).
  const made = await context.request.post(`${LIVE_API}/v1/cases`, { data: { name: "T10 live workflow" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  await page.goto(`/?case=${caseId}`);
  await page.locator('input[type="file"]').setInputFiles([join(BENCH, QUESTIONED), join(BENCH, KNOWN)]);
  await expect(page.getByText("accounts in 2 files").first()).toBeVisible({ timeout: 30_000 });

  // Exploratory screen of bobby_tides (E1) against every account in E2.
  await page.goto(`/search?case=${caseId}`);
  await expect(page.getByRole("heading", { name: "Cross-compare" })).toBeVisible();
  await page.getByLabel("Questioned file").selectOption("E1");
  await page.getByLabel("Account", { exact: true }).selectOption("bobby_tides");
  await page.getByLabel("Compare against", { exact: true }).selectOption("E2");
  await page.getByRole("button", { name: "Run" }).click();
  await expect(page.getByText("Exploratory screening, not a finding.")).toBeVisible({ timeout: 60_000 });
  const row = page.locator("tr[data-pair]").filter({ hasText: "Bob" }).first();
  await expect(row).toContainText("FIXTURE SMOKE");
  const href = await row.getByRole("link", { name: "Open as Compare draft" }).getAttribute("href");
  expect(href).toMatch(new RegExp(`^/case/${caseId}/compare\\?pair=[0-9a-f]{32}\\.\\d+\\.\\d+$`));
  expect(href).not.toContain("Bob");

  // Hand-off: the Bench pins a spec from what was screened, with its evidence checks.
  await row.getByRole("link", { name: "Open as Compare draft" }).click();
  await expect(page).toHaveURL(new RegExp(`/case/${caseId}/compare\\?spec=[0-9a-f]{32}$`));
  const spec = page.getByRole("region", { name: "Comparison specification" });
  await expect(spec).toContainText("exploratory Cross-compare screen");
  await expect(spec.getByTestId("spec-evidence")).toContainText("could not be read as messages");
  await expect(page.getByRole("region", { name: "Questioned writing" })).toContainText("bobby_tides");
  await expect(page.getByRole("region", { name: "Known writer" })).toContainText("Bob");
  const compare = page.getByRole("button", { name: "Compare", exact: true });
  await expect(compare).toBeDisabled();
  await spec.getByLabel(/I have checked this specification/).check();
  const run = page.waitForResponse((r) => /\/specs\/[0-9a-f]{32}\/comparisons$/.test(new URL(r.url()).pathname));
  await compare.click();
  const job: string = (await (await run).json()).job_id;
  await expect(page.getByText("Supports", { exact: true }).first()).toBeVisible({ timeout: 60_000 });

  // View: the full report.
  await page.getByRole("link", { name: "Full report" }).click();
  await expect(page).toHaveURL(new RegExp(`/report/${job}`));
  await expect(page.getByTestId("ws-decision")).toBeVisible();
  const shown = await facts(page);

  // Print: the service's printable document carries exactly the same facts.
  const reportRes = await context.request.get(`${LIVE_API}/v1/comparisons/${job}/report`);
  // Keep the exported bytes: a JSON round-trip in JS would rewrite numbers such as 2.0 as 2.
  const reportBytes = await reportRes.body();
  const report = JSON.parse(reportBytes.toString("utf8"));
  expect(report.report.decision).toBe("SUPPORTS");
  const doc = await (await context.request.get(`${LIVE_API}/v1/comparisons/${job}/report/document`)).text();
  const printed = await context.newPage();
  await printed.setContent(doc);
  expect(await facts(printed)).toEqual(shown);
  expect(shown.length).toBeGreaterThan(5);

  // Export the manifest; the document names it. No account name or text in it.
  const manifestRes = await context.request.get(`${LIVE_API}/v1/comparisons/${job}/manifest`);
  expect(manifestRes.status()).toBe(200);
  const manifestText = await manifestRes.text();
  const manifest = JSON.parse(manifestText);
  expect(doc).toContain(manifest.manifest_sha256);
  expect(manifestText).not.toContain("bobby_tides");
  expect(manifest.spec.screening).not.toBeNull();

  // Verify offline and replay with the service; then a changed input must fail.
  // Repeated `inputs` fields, so the form is a FormData.
  const blob = (b: Buffer | string) => new Blob([typeof b === "string" ? b : new Uint8Array(b)]);
  const form = (questioned: Buffer) => {
    const f = new FormData();
    f.append("manifest", blob(manifestText), "manifest.json");
    f.append("report", blob(reportBytes), "report.json");
    f.append("audit_log", blob(readFileSync(join(LIVE_API_DIR, "audit.jsonl"))), "audit.jsonl");
    f.append("inputs", blob(readFileSync(join(BENCH, KNOWN))), KNOWN);
    f.append("inputs", blob(questioned), QUESTIONED);
    f.append("input_roles", JSON.stringify(["known", "questioned"]));
    return f;
  };
  const check = async (questioned: Buffer) => (await context.request.post(`${LIVE_API}/v1/manifests/verify`, { multipart: form(questioned) })).json();
  const ok = await check(readFileSync(join(BENCH, QUESTIONED)));
  expect(ok.status, JSON.stringify(ok.checks)).toBe("verified");
  expect(ok.replay.matches).toBe(true);
  expect(ok.replay.decision).toBe("SUPPORTS");
  const tampered = await check(Buffer.concat([readFileSync(join(BENCH, QUESTIONED)), Buffer.from("\n")]));
  expect(tampered.status).toBe("failed");
});
