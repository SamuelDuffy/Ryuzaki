// Review screenshots of the Analysis lane (redesign), against the REAL API on synthetic exhibits.
// Skipped unless REDESIGN_SHOTS names a folder; writes <screen>-<size>.png and manifest.json there.
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { compareDraftHref } from "../lib/modules/compareDraft";
import { LIVE_API } from "./liveApi";
import { STREAM, accountRefs, makeCase } from "./caseWorkspace";

const DIR = process.env.REDESIGN_SHOTS;
test.skip(!DIR, "REDESIGN_SHOTS not set");
test.describe.configure({ timeout: 600_000 });

const SIZES = [
  { name: "1920", width: 1920, height: 1080 },
  { name: "1440", width: 1440, height: 900 },
];

test("analysis lane screenshots", async ({ page, request }) => {
  const dir = DIR as string;
  mkdirSync(dir, { recursive: true });
  const manifest: { file: string; screen: string; caption: string }[] = [];
  const caseId = await makeCase(request, ["E1", "E2"]);
  const stream = await makeCase(request, ["E3"], "Harbour stream (synthetic)");
  const refs = await accountRefs(request, stream);
  const evs = (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/evidence/events?limit=200`)).json()).events as {
    ref: { file_id: string; parse_revision: string; row_index: number };
    account: { account_ref: string };
  }[];
  const a = evs.find((e) => e.ref.file_id === "E1")!;
  const b = evs.find((e) => e.ref.file_id === "E2" && e.account.account_ref !== a.account.account_ref)!;
  const mref = (e: typeof a) => `${e.ref.file_id}.${e.ref.parse_revision}.${e.ref.row_index}`;

  const shots: { screen: string; caption: string; go: (p: Page) => Promise<void> }[] = [
    { screen: "analysis-index", caption: "Analysis index: every method with status, inputs, model and where it opens", go: async (p) => {
      await p.goto(`/case/${caseId}#analysis`);
      await expect(p.getByTestId("analysis-index")).toBeVisible();
    } },
    { screen: "authorship", caption: "Authorship: modes with status, run facts, comparisons, map and people", go: async (p) => {
      await p.goto(`/case/${caseId}#authorship`);
      await expect(p.getByTestId("authorship")).toBeVisible();
    } },
    { screen: "compare-draft", caption: "Compare: a draft from Evidence > Compare selected awaiting role confirmation", go: async (p) => {
      await p.goto(compareDraftHref(caseId, { source: "evidence", questioned: { message: mref(a), account: a.account.account_ref }, known: { message: mref(b), account: b.account.account_ref } }));
      await expect(p.getByTestId("compare-draft").getByRole("checkbox")).toBeVisible({ timeout: 30_000 });
    } },
    { screen: "compare-inspector", caption: "Compare: a pool exhibit open in the inspector", go: async (p) => {
      await p.goto(`/case/${caseId}/compare`);
      await p.getByRole("table", { name: "Files in the evidence pool" }).locator("tbody tr").first().click();
      await expect(p.getByRole("complementary", { name: "Inspector" })).toContainText("Exhibit");
    } },
    { screen: "cross-compare", caption: "Cross-compare: setup with run facts and the experimental gate, ranked by reference population", go: async (p) => {
      await p.goto(`/case/${caseId}/cross-compare`);
      const run = p.getByRole("button", { name: "Run" });
      await expect(p.getByTestId("run-facts")).toContainText(/pairs?/, { timeout: 30_000 });
      if (!(await run.isEnabled())) return; // nothing to screen in this pair of files: the setup is the shot
      await run.click();
      await expect(p.getByRole("heading", { name: /against every account/ })).toBeVisible({ timeout: 120_000 });
      await p.locator("tr[data-pair]").first().click();
    } },
    { screen: "writing", caption: "Writing characteristics: setup, run facts, features; a feature and its records in the inspector", go: async (p) => {
      await p.goto(`/case/${caseId}#writing?wf=char_count`);
      await expect(p.getByTestId("feature-records")).toContainText(/\d+ records/, { timeout: 30_000 });
    } },
    { screen: "style", caption: "Style change: setup, experimental gate, the abstention first, a window in the inspector", go: async (p) => {
      await p.goto(`/case/${stream}#style`);
      const form = p.getByRole("form", { name: "Scan selection" });
      await expect(form.getByLabel("Account").locator("option", { hasText: "harbour-desk (E1)" })).toHaveCount(1, { timeout: 30_000 });
      await form.getByLabel("Account").selectOption(refs["E1:harbour-desk"]!);
      await form.getByLabel("Scan from (UTC)").fill(STREAM.start.slice(0, 16));
      await form.getByLabel("Reference ends").fill(STREAM.reference_end.slice(0, 16));
      await form.getByLabel("Scan to").fill(STREAM.end.slice(0, 16));
      await form.getByRole("button", { name: "Run scan" }).click();
      await p.locator('[data-window="3"]').click({ timeout: 60_000 });
      await expect(p.getByTestId("window-detail")).toBeVisible({ timeout: 60_000 });
    } },
    { screen: "reuse", caption: "Content reuse: setup, partial-recall gate, pairs; a pair in the inspector", go: async (p) => {
      await p.goto(`/case/${caseId}#reuse?rr=1`);
      const row = p.getByRole("table", { name: "Reuse pairs" }).locator("[data-pair]").first();
      await row.click({ timeout: 60_000 });
      await expect(p.getByTestId("reuse-pair")).toBeVisible();
    } },
  ];
  for (const size of SIZES) {
    await page.setViewportSize({ width: size.width, height: size.height });
    for (const s of shots) {
      await s.go(page);
      await page.waitForTimeout(300);
      const file = `${s.screen}-${size.name}.png`;
      await page.screenshot({ path: join(dir, file) });
      manifest.push({ file, screen: `${s.screen} (${size.width}x${size.height})`, caption: s.caption });
    }
  }
  writeFileSync(join(dir, "manifest.json"), JSON.stringify(manifest, null, 2));
});
