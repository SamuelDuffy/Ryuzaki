// ER04: the competing hypothesis matrix, against the REAL API (scripts/e2e_live_api.py). The
// case holds the synthetic harbour_mixed E7 (gate camera PNG) and E8 (door-controller log).
// The examiner records the two-hypothesis fixture (tests/fixtures/synthetic_only/
// hypotheses_timestamp/matrix.json: clock offset vs an actual event delay) in the Overview
// panel, links sources from the Evidence detail pane, and the shared observation, the
// discriminating observation and the pending synchronization check survive a reload and the
// export as distinct entries with their source refs. With RP_GALLERY=<dir> it writes screenshots.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Locator, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 240_000 });

type Entry = { statement: string };
type Fixture = {
  matrix: {
    question: string;
    hypotheses: (Entry & { hypothesis_id: string })[];
    observations: (Entry & {
      observation_id: string;
      role: string;
      expectations: { hypothesis_id: string; expectation: string }[];
    })[];
    tests: (Entry & { test_id: string; expected_outcomes: { hypothesis_id: string; outcome: string }[] })[];
    uncertainties: (Entry & { uncertainty_id: string; applies_to: string[] })[];
  };
};
const MIXED = join(FIX, "harbour_mixed");
const MIXED_EXP = JSON.parse(readFileSync(join(MIXED, "expected.json"), "utf8")) as {
  exhibits: Record<string, { filename: string; media_type: string; reader: string; declaration?: object }>;
};
const FX = (JSON.parse(readFileSync(join(FIX, "hypotheses_timestamp", "matrix.json"), "utf8")) as Fixture).matrix;
const [H1, H2] = FX.hypotheses;
const [O1, O2] = FX.observations;
const T1 = FX.tests[0]!;
const U1 = FX.uncertainties[0]!;
const GALLERY = process.env.RP_GALLERY;

async function shot(page: Page, name: string, at?: Locator) {
  if (!GALLERY) return;
  if (at) await at.evaluate((x) => x.scrollIntoView({ block: "start" }));
  await page.waitForTimeout(200);
  await page.screenshot({ path: join(GALLERY, `${name}.png`), fullPage: false });
}

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Gate C timing (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  for (const fileId of ["E7", "E8"]) {
    const ex = MIXED_EXP.exhibits[fileId]!;
    const multipart: Record<string, string | { name: string; mimeType: string; buffer: Buffer }> = {
      file_id: fileId,
      reader: ex.reader,
      file: { name: ex.filename, mimeType: ex.media_type, buffer: readFileSync(join(MIXED, ex.filename)) },
    };
    if (ex.declaration) multipart.declaration = JSON.stringify(ex.declaration);
    expect((await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, { multipart })).status()).toBe(201);
  }
  return caseId;
}

const EXPECT_LABEL: Record<string, string> = { expected: "Expected", not_expected: "Not expected", indifferent: "Neutral" };

async function linkFrom(page: Page, caseId: string, row: string, filter: string, entry: string) {
  await page.goto(`/case/${caseId}#evidence?f=${filter}`);
  await page.locator(`[data-artifact="${row}"]`).click({ timeout: 30_000 });
  const detail = page.getByTestId("evidence-detail");
  await detail.getByRole("button", { name: "Link to hypothesis" }).click();
  const box = detail.getByRole("group", { name: "Link to hypothesis" });
  await box.getByLabel("Observation or test").selectOption(entry);
  await box.getByRole("button", { name: "Link", exact: true }).click();
  await expect(detail.getByText(new RegExp(`^Linked ${row.split(":")[0]} · .+ to ${entry}\\.$`))).toBeVisible();
}

let caseId = "";

test.beforeAll(async ({ request }) => {
  caseId = await seed(request);
});

test("record the two-hypothesis matrix, link sources, reload and export as distinct entries", async ({ page, request }) => {
  await page.goto(`/case/${caseId}#hypotheses`);
  const panel = page.getByRole("region", { name: "Hypotheses" });
  await expect(panel.getByText("No hypotheses recorded for this case.")).toBeVisible({ timeout: 30_000 });

  // A new question, then its entries in the editable tables.
  await panel.getByRole("button", { name: "New question" }).click();
  await panel.getByLabel("Question").fill(FX.question);
  await panel.getByRole("button", { name: "Add", exact: true }).click();
  const matrix = panel.getByRole("region", { name: FX.question });
  await expect(matrix).toBeVisible();
  await matrix.getByRole("button", { name: "Edit" }).click();
  for (const x of [H1!, H2!]) {
    await matrix.getByRole("button", { name: "Add hypothesis" }).click();
    await matrix.getByLabel(`${x.hypothesis_id} statement`).fill(x.statement);
  }
  for (const o of [O1!, O2!]) {
    await matrix.getByRole("button", { name: "Add observation" }).click();
    await matrix.getByLabel(`${o.observation_id} statement`).fill(o.statement);
    for (const e of o.expectations) await matrix.getByLabel(`${o.observation_id} under ${e.hypothesis_id}`).selectOption(e.expectation);
    await matrix.getByLabel(`${o.observation_id} role`).selectOption(o.role);
  }
  await matrix.getByRole("button", { name: "Add test" }).click();
  await matrix.getByLabel(`${T1.test_id} statement`).fill(T1.statement);
  const tests = matrix.getByRole("table", { name: "Tests" });
  for (const x of T1.expected_outcomes) {
    await tests.getByRole("checkbox", { name: `Bears on ${x.hypothesis_id}` }).check();
    await matrix.getByLabel(`${T1.test_id} expected outcome under ${x.hypothesis_id}`).fill(x.outcome);
  }
  await matrix.getByRole("button", { name: "Add uncertainty" }).click();
  await matrix.getByLabel(`${U1.uncertainty_id} statement`).fill(U1.statement);
  const applies = matrix.getByLabel(`${U1.uncertainty_id} applies to (entry ids, comma separated)`);
  await applies.fill(U1.applies_to.join(", "));
  await applies.blur();
  await shot(page, "ER04-02-editing", matrix);

  // An inconsistent role is refused with the entry named, and nothing is saved.
  await matrix.getByLabel(`${O1!.observation_id} role`).selectOption("discriminating");
  await matrix.getByRole("button", { name: "Save" }).click();
  await expect(matrix.getByRole("alert")).toContainText("O1 is discriminating");
  await matrix.getByLabel(`${O1!.observation_id} role`).selectOption("shared");
  await matrix.getByRole("button", { name: "Save" }).click();
  await expect(matrix.getByRole("button", { name: "Edit" })).toBeVisible();
  await expect(matrix).toContainText("save 2");

  // Sources from the Evidence detail pane: the camera image and the badge scan (E8 record 2)
  // for the shared observation, the camera image for the discriminating one, the controller
  // log record for the synchronization check.
  await linkFrom(page, caseId, "E7:i", "E7", "O1");
  await linkFrom(page, caseId, "E8:r2", "E8", "O1");
  await linkFrom(page, caseId, "E7:i", "E7", "O2");
  await linkFrom(page, caseId, "E8:r2", "E8", "T1");

  // Reopen: the Overview shows the entries as distinct rows with their sources.
  await page.goto(`/case/${caseId}#hypotheses`);
  await tab(page, "Hypotheses").click();
  await page.reload();
  const obs = page.getByRole("table", { name: "Observations" });
  await expect(obs.locator('[data-observation="O1"]')).toHaveAttribute("data-role", "shared", { timeout: 30_000 });
  await expect(obs.locator('[data-observation="O2"]')).toHaveAttribute("data-role", "discriminating");
  for (const o of [O1!, O2!]) {
    const row = obs.locator(`[data-observation="${o.observation_id}"]`);
    await expect(row).toContainText(o.statement);
    for (const e of o.expectations) await expect(row.locator(`[data-under="${e.hypothesis_id}"]`)).toHaveText(EXPECT_LABEL[e.expectation]!);
  }
  await expect(obs.getByRole("list", { name: "O1 sources" }).getByRole("listitem")).toHaveText(["E7 · image", "E8 · record 2"]);
  await expect(obs.getByRole("list", { name: "O2 sources" }).getByRole("listitem")).toHaveText(["E7 · image"]);
  const t1 = page.getByRole("table", { name: "Tests" }).locator('[data-test="T1"]');
  await expect(t1).toHaveAttribute("data-status", "pending");
  await expect(t1).toContainText("Pending");
  await expect(t1.getByRole("list", { name: "T1 sources" })).toHaveText("E8 · record 2");
  await shot(page, "ER04-01-overview", page.getByRole("region", { name: "Hypotheses" }));

  // A save from another tab since this one was opened is refused, not overwritten.
  const listed = (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/hypotheses`)).json()).matrices[0];
  const panel2 = page.getByRole("region", { name: FX.question });
  await panel2.getByRole("button", { name: "Edit" }).click();
  const put = await request.put(`${LIVE_API}/v1/cases/${caseId}/hypotheses/${listed.matrix.matrix_id}`, {
    data: { base_revision: listed.revision, matrix: { ...listed.matrix, case_id: undefined, matrix_id: undefined, schema_version: undefined, observation_class: undefined } },
  });
  expect(put.status()).toBe(200);
  await panel2.getByLabel(`${H1!.hypothesis_id} statement`).fill(`${H1!.statement} Edited.`);
  await panel2.getByRole("button", { name: "Save" }).click();
  await expect(panel2.getByRole("alert")).toContainText("changed in another tab or window");
  await panel2.getByRole("button", { name: "Cancel" }).click();
  await page.reload();

  // Export the selected matrix: distinct entries with their source refs, no message text.
  const hp = page.getByRole("region", { name: "Hypotheses" });
  await hp.getByRole("button", { name: "Export selected" }).click({ timeout: 30_000 });
  const box = hp.getByRole("group", { name: "Export" });
  await box.getByRole("checkbox").first().check();
  const [file] = await Promise.all([page.waitForEvent("download"), box.getByRole("button", { name: "Download" }).click()]);
  const out = JSON.parse(readFileSync((await file.path())!, "utf8")) as {
    document: {
      contains_message_text: boolean;
      items: {
        kind: string;
        status: string;
        observation_class: string;
        hypotheses: {
          observations: { observation_id: string; role: string; sources: { file_id: string; locator: { kind: string } }[] }[];
          tests: { test_id: string; status: string; sources: { file_id: string }[] }[];
        };
        hypothesis_sources: { status: string }[];
      }[];
    };
  };
  const [item] = out.document.items;
  expect([item!.kind, item!.status, item!.observation_class]).toEqual(["hypotheses", "available", "examiner_assertion"]);
  const got = item!.hypotheses;
  expect(got.observations.map((o) => [o.observation_id, o.role, o.sources.map((s) => `${s.file_id}:${s.locator.kind}`)])).toEqual([
    ["O1", "shared", ["E7:image", "E8:record"]],
    ["O2", "discriminating", ["E7:image"]],
  ]);
  expect(got.tests.map((t) => [t.test_id, t.status, t.sources.map((s) => s.file_id)])).toEqual([["T1", "pending", ["E8"]]]);
  expect(item!.hypothesis_sources.every((s) => s.status === "ok")).toBe(true);
  expect(out.document.contains_message_text).toBe(false);
  const history = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json();
  const saved = (history.events as { event: string }[]).filter((x) => x.event === "hypotheses_saved");
  expect(saved.length).toBeGreaterThanOrEqual(6); // create, entries, four links, the other-tab save
  expect(JSON.stringify(history)).not.toContain(H1!.statement);

  await page.setViewportSize({ width: 1280, height: 900 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});
