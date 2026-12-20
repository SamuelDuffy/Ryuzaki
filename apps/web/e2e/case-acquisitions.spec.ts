// ER06: acquisition recommendations for information gain, against the REAL API
// (scripts/e2e_live_api.py). Questions come from the ER04 fixtures (created through the API); the
// declared inputs are the synthetic ER06 fixtures (tests/fixtures/synthetic_only/acquisitions/).
// The examiner opens a question (Findings > Acquisition planning, `hq`) and declares priors,
// candidates, costs and outcome probabilities; the distinguishing candidate ranks above the equal-cost one expected to
// give the same result under both hypotheses, and changing the declared priors changes the
// ranking. With RP_GALLERY=<dir> it writes screenshots.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Locator, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, makeCase, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1280, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 240_000 });

type Likelihood = { hypothesis_id: string; probability: number };
type Candidate = {
  candidate_id: string;
  statement: string;
  authorized: boolean;
  cost: number;
  test_id?: string;
  outcomes: { outcome_id: string; label: string; likelihoods: Likelihood[] }[];
};
type Inputs = { cost_unit: string; priors: Likelihood[]; candidates: Candidate[]; sweep: { prior_delta: number; likelihood_delta: number } };
const read = (p: string) => JSON.parse(readFileSync(join(FIX, p), "utf8"));
const TIMESTAMP = read(join("hypotheses_timestamp", "matrix.json")).matrix as {
  question: string;
  hypotheses: { hypothesis_id: string; statement: string }[];
  observations: { sources: unknown[] }[];
  tests: { sources: unknown[] }[];
};
const TWO = read(join("acquisitions", "two_hypotheses.json")) as { inputs: Inputs };
const SENS = read(join("acquisitions", "prior_sensitive.json")) as {
  matrix: { question: string; hypotheses: unknown[] };
  inputs: Inputs;
  priors_favour_h2: number[];
  priors_near_tie: number[];
};
const GALLERY = process.env.RP_GALLERY;
const BASIS = "These numbers come from your declared probabilities, not from evidence.";

async function shot(page: Page, name: string, at: Locator) {
  if (!GALLERY) return;
  await at.evaluate((x) => x.scrollIntoView({ block: "start" }));
  await page.waitForTimeout(200);
  await page.screenshot({ path: join(GALLERY, `${name}.png`), fullPage: false });
}

async function question(request: APIRequestContext, caseId: string, body: object): Promise<string> {
  const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/hypotheses`, { data: body });
  expect(r.status()).toBe(201);
  return (await r.json()).matrix.matrix_id as string;
}

const order = (block: Locator) =>
  block.getByRole("table", { name: "Ranked acquisitions" }).locator("tbody tr").evaluateAll((rows) =>
    rows.map((r) => `${(r as HTMLElement).dataset.candidate}:${(r as HTMLElement).dataset.rank}:${(r as HTMLElement).dataset.stability}`),
  );

async function fillCandidate(block: Locator, c: Candidate) {
  await block.getByRole("button", { name: "Add candidate" }).click();
  const id = c.candidate_id;
  await block.getByLabel(`${id} acquisition`).fill(c.statement);
  if (c.test_id) await block.getByLabel(`${id} serves test`).selectOption(c.test_id);
  const auth = block.locator(`[data-input-candidate="${id}"]`).getByRole("checkbox", { name: "Authorized" });
  if (c.authorized) await auth.check();
  await block.getByLabel(`${id} cost`).fill(String(c.cost));
  for (const o of c.outcomes) {
    await block.getByLabel(`${id} ${o.outcome_id} description`).fill(o.label);
    for (const l of o.likelihoods) await block.getByLabel(`${id} ${o.outcome_id} under ${l.hypothesis_id}`).fill(String(l.probability));
  }
}

let caseId = "";
let timestampId = "";
let sensitiveId = "";

test.beforeAll(async ({ request }) => {
  caseId = await makeCase(request, ["E1"], "Gate C acquisitions (synthetic)");
  const body = structuredClone(TIMESTAMP);
  for (const x of [...body.observations, ...body.tests]) x.sources = [];
  timestampId = await question(request, caseId, body);
  sensitiveId = await question(request, caseId, SENS.matrix);
  const r = await request.put(`${LIVE_API}/v1/cases/${caseId}/acquisitions/${sensitiveId}`, {
    data: { base_revision: null, inputs: SENS.inputs },
  });
  expect(r.status()).toBe(200);
});

test("a distinguishing candidate ranks above an equal-cost one that predicts the same under both", async ({ page, request }) => {
  await page.goto(`/case/${caseId}#acquisitions`);
  await tab(page, "Acquisition planning").click();
  const panel = page.getByRole("region", { name: "Acquisitions" });
  await expect(panel.getByTestId("acq-basis")).toContainText(BASIS);
  await expect(panel.getByTestId("acq-basis")).toContainText("examiner's decision");
  const block = panel.locator(`[data-acq-matrix="${timestampId}"]`);
  await expect(block.getByText("No inputs declared")).toBeVisible();

  await block.getByRole("button", { name: "Declare inputs" }).click();
  for (const p of TWO.inputs.priors) await block.getByLabel(`Prior of ${p.hypothesis_id}`).fill(String(p.probability));
  for (const c of TWO.inputs.candidates) await fillCandidate(block, c);
  await shot(page, "ER06-01-inputs", block);
  await block.getByRole("button", { name: "Save inputs" }).click();
  await expect(block.getByText("Declared inputs · save 1")).toBeVisible();

  await expect.poll(() => order(block)).toEqual(["A1:1:stable", "A2:2:stable", "A3::not_assessed"]);
  await expect(block.locator('[data-candidate="A3"]')).toContainText("Not ranked: not authorized");
  await expect(block.getByText("Formula and assumptions")).toBeVisible();
  await expect(block.getByText(/EIG\(a\) = H\(p\) - sum_o P\(o\) H\(p\(\.\|o\)\)/)).toBeVisible();
  await expect(block.getByText(/Dependency-aware scoring is not available yet \(ER09\)/)).toBeVisible();
  await shot(page, "ER06-02-ranking", block.getByRole("table", { name: "Ranked acquisitions" }));

  // Survives a reload; nothing was acted on beyond the declaration (history: ids and counts).
  await page.reload();
  await tab(page, "Acquisition planning").click();
  const again = page.getByRole("region", { name: "Acquisitions" }).locator(`[data-acq-matrix="${timestampId}"]`);
  await expect.poll(() => order(again)).toEqual(["A1:1:stable", "A2:2:stable", "A3::not_assessed"]);
  const history = JSON.stringify(await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json());
  expect(history).toContain("acquisitions_saved");
  for (const c of TWO.inputs.candidates) expect(history).not.toContain(c.statement);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("changing the declared priors changes the ranking, and a near tie is flagged unstable", async ({ page }) => {
  await page.goto(`/case/${caseId}#acquisitions`);
  await tab(page, "Acquisition planning").click();
  const panel = page.getByRole("region", { name: "Acquisitions" });
  await panel.getByRole("table", { name: "Questions" }).locator(`tr[data-question="${sensitiveId}"]`).click();
  await expect(page).toHaveURL(new RegExp(`[?&]hq=${sensitiveId}`));
  const block = panel.locator(`[data-acq-matrix="${sensitiveId}"]`);
  await expect.poll(() => order(block)).toEqual(["A1:1:stable", "A2:2:stable"]);
  // A ranked candidate opens in the inspector (`ac`), from the declared numbers only.
  await block.locator('[data-candidate="A1"]').click();
  const pane = page.getByRole("complementary", { name: "Inspector" });
  await expect(pane.getByRole("heading", { name: "Acquisition A1" })).toBeVisible();
  await expect(pane).toContainText("From declared probabilities");

  const setPriors = async (values: number[]) => {
    await block.getByRole("button", { name: "Edit inputs" }).click();
    for (const [i, p] of values.entries()) await block.getByLabel(`Prior of H${i + 1}`).fill(String(p));
    await block.getByRole("button", { name: "Save inputs" }).click();
  };
  await setPriors(SENS.priors_favour_h2);
  await expect(block.getByText("Declared inputs · save 2")).toBeVisible();
  await expect.poll(() => order(block)).toEqual(["A2:1:stable", "A1:2:stable"]);

  await setPriors(SENS.priors_near_tie);
  await expect(block.getByText("Declared inputs · save 3")).toBeVisible();
  await expect.poll(() => order(block)).toEqual(["A1:1:unstable", "A2:2:unstable"]);
  await expect(block.locator('[data-candidate="A1"]')).toContainText(/Unstable: rank 1–2, changed in \d+ of \d+ scenarios \(first: prior H2 \+0\.05\)/);
  await shot(page, "ER06-03-unstable", block.getByRole("table", { name: "Ranked acquisitions" }));

  // Priors that do not sum to 1 are refused, by id, and nothing changes.
  await block.getByRole("button", { name: "Edit inputs" }).click();
  await block.getByLabel("Prior of H1").fill("0.9");
  await block.getByRole("button", { name: "Save inputs" }).click();
  await expect(block.getByRole("alert")).toContainText("the priors do not sum to 1");
  await block.getByRole("button", { name: "Cancel" }).click();
  await expect(block.getByText("Declared inputs · save 3")).toBeVisible();
});
