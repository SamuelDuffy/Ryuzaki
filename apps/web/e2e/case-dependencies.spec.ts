// ER09: "Sources and derivatives" on the Overview tab, against the REAL API (scripts/e2e_live_api.py).
// The synthetic Harbour Dispatch demo exhibits (harbour_demo E1-E6) plus harbour_mixed E7 (a PNG)
// and E9 (unsupported), then E10 (E7's exact bytes), E11 and E12 (synthetic files the examiner
// declares derived from E7). Two derivatives of one exhibit count as one upstream source, the
// duplicate collapses by computation, the unrelated E9 stays separate, and a ref from another case
// is refused. The graph and the table stay in sync and every node opens its exhibit.
import { mkdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1280, height: 900 } });
test.describe.configure({ timeout: 180_000 });

type Exhibit = { filename: string; media_type: string; mapping?: Record<string, string> | null; reader?: string };
const DEMO = join(FIX, "harbour_demo");
const MIXED = join(FIX, "harbour_mixed");
const DEMO_EXP = JSON.parse(readFileSync(join(DEMO, "expected.json"), "utf8")) as { exhibits: Record<string, Exhibit> };
const MIXED_EXP = JSON.parse(readFileSync(join(MIXED, "expected.json"), "utf8")) as { exhibits: Record<string, Exhibit> };
const E7 = MIXED_EXP.exhibits.E7!;
const E7_BYTES = readFileSync(join(MIXED, E7.filename));
const GALLERY = process.env.ER09_GALLERY;
type Part = string | { name: string; mimeType: string; buffer: Buffer };

async function post(request: APIRequestContext, caseId: string, route: "files" | "exhibits", multipart: Record<string, Part>) {
  const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/${route}`, { multipart });
  expect(r.status(), await r.text()).toBe(201);
}

async function seed(request: APIRequestContext, name: string, mixed: boolean): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  for (const [fileId, ex] of Object.entries(DEMO_EXP.exhibits)) {
    const parts: Record<string, Part> = {
      file_id: fileId,
      file: { name: ex.filename, mimeType: ex.media_type, buffer: readFileSync(join(DEMO, ex.filename)) },
    };
    if (ex.mapping) Object.assign(parts, { mapping: JSON.stringify(ex.mapping), mapping_source: "examiner" });
    await post(request, caseId, "files", parts);
  }
  if (!mixed) return caseId;
  const bin = (fileId: string, buffer: Buffer, reader: string) =>
    post(request, caseId, "exhibits", { file_id: fileId, reader, file: { name: `${fileId}.bin`, mimeType: "application/octet-stream", buffer } });
  await bin("E7", E7_BYTES, "image_png");
  await bin("E9", readFileSync(join(MIXED, MIXED_EXP.exhibits.E9!.filename)), "unsupported");
  await bin("E10", E7_BYTES, "image_png");
  await bin("E11", Buffer.from("synthetic preview of E7\n"), "unsupported");
  await bin("E12", Buffer.from("synthetic redaction of E7\n"), "unsupported");
  return caseId;
}

type Graph = { result: { payload: { nodes: { node_id: string; ref: Record<string, unknown> | null }[] } } };
async function wholeRef(request: APIRequestContext, caseId: string, fileId: string) {
  const g = (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/dependencies`)).json()) as Graph;
  return g.result.payload.nodes.find((n) => n.node_id === fileId)!.ref!;
}

test("two derivatives of one exhibit count once; duplicates collapse; unrelated stays; graph and table stay in sync", async ({
  page,
  request,
}) => {
  const caseId = await seed(request, "Harbour sources (synthetic)", true);
  // E12 is declared through the API; E11 through the panel below.
  const declared = await request.post(`${LIVE_API}/v1/cases/${caseId}/dependencies/declarations`, {
    data: { derived: await wholeRef(request, caseId, "E12"), source: await wholeRef(request, caseId, "E7"), derived_kind: "redacted", basis: "case_documents" },
  });
  expect(declared.status()).toBe(201);

  // A ref from another case is refused, whatever its labels.
  const other = await seed(request, "Other case (synthetic)", false);
  const refused = await request.post(`${LIVE_API}/v1/cases/${caseId}/dependencies/declarations`, {
    data: { derived: await wholeRef(request, caseId, "E11"), source: await wholeRef(request, other, "E1"), derived_kind: "preview", basis: "other" },
  });
  expect(refused.status()).toBe(422);
  expect((await refused.json()).code).toBe("ref_other_case");

  await page.goto(`/case/${caseId}#dependencies`);
  const panel = page.getByTestId("dependencies");
  await expect(panel.getByRole("heading", { name: "Sources and derivatives" })).toBeVisible();
  const counts = panel.getByTestId("dependency-counts");
  // 11 exhibits; E10 has E7's bytes (10 by computation); E12 declared from E7 (9).
  await expect(counts).toHaveText("11 exhibits · 10 distinct sources from computed relations · 9 distinct sources with your 1 declared link");

  // Declare E11 as a preview of E7 in the panel.
  await panel.getByText("Declare a derived-from link").click();
  await panel.getByLabel("Derived exhibit").selectOption("E11");
  await panel.getByLabel("Derived as").selectOption("preview");
  await panel.getByLabel("From exhibit").selectOption("E7");
  await panel.getByLabel("Basis").selectOption("acquisition_record");
  await panel.getByRole("button", { name: "Declare", exact: true }).click();
  await expect(panel.getByRole("status")).toContainText("Declared E11 derived from E7");
  await expect(counts).toHaveText("11 exhibits · 10 distinct sources from computed relations · 8 distinct sources with your 2 declared links");

  const table = page.getByRole("table", { name: "Exhibits and derivatives" });
  const row = (id: string) => table.locator(`tr[data-node="${id}"]`);
  // Both derivatives and the duplicate count as E7; E9 is unrelated and stays its own source.
  for (const id of ["E10", "E11", "E12"]) await expect(row(id).locator("td").nth(2)).toContainText("E7");
  await expect(row("E10")).toContainText("identical bytes to E7");
  await expect(row("E10")).toContainText("Computed · identical bytes · version sha256-v1");
  await expect(row("E11")).toContainText("preview of E7");
  await expect(row("E11")).toContainText("Declared by you · acquisition record");
  await expect(row("E11").locator("td").nth(2)).toContainText("computed only: E11");
  await expect(row("E12")).toContainText("redaction of E7");
  await expect(row("E9").locator("td").nth(2)).toHaveText("E9");
  await expect(row("E9")).toContainText("own source");
  // Copied passages between message exhibits are listed with their basis, without merging.
  const shared = page.getByRole("table", { name: "Copied passages and comparison inputs" });
  await expect(shared.getByTestId("shared-row").first()).toContainText("Computed · text reuse");
  await expect(row("E1").locator("td").nth(2)).toHaveText("E1");

  // Graph <-> table sync.
  const graph = panel.getByTestId("dependency-graph");
  // Selecting a row opens it in the inspector and marks its node in the graph.
  await row("E10").locator("td").nth(1).click();
  await expect(graph.locator('a[data-node="E10"]')).toHaveAttribute("data-active", "true");
  await expect(page.getByRole("complementary", { name: "Inspector" })).toContainText("Computed relations");
  await page.getByRole("button", { name: "Close inspector" }).click();
  // E9 has no relation: it is listed under the graph, not drawn (full-site review leftovers).
  await expect(graph.locator('a[data-node="E9"]')).toHaveCount(0);
  await panel.getByTestId("dependency-unrelated").locator('a[data-node="E9"]').hover();
  await expect(row("E9")).toHaveAttribute("data-active", "true");
  await expect(row("E7")).not.toHaveAttribute("data-active", "true");
  await expect(graph.locator('path[data-basis="examiner_declared"]')).toHaveCount(2);

  if (GALLERY) {
    mkdirSync(GALLERY, { recursive: true });
    await page.mouse.move(0, 0);
    await panel.screenshot({ path: join(GALLERY, "ER09-sources-and-derivatives.png") });
  }

  // Withdraw E11's link from its inspector, where declared links are kept apart from computed
  // ones: it counts as its own source again.
  await page.mouse.move(0, 0);
  await row("E11").locator("td").nth(1).click();
  const declaredByYou = page.getByRole("complementary", { name: "Inspector" }).getByRole("region", { name: "Declared by you" });
  await expect(declaredByYou).toContainText("preview of");
  await declaredByYou.getByRole("button", { name: "Withdraw" }).click();
  await expect(counts).toHaveText("11 exhibits · 10 distinct sources from computed relations · 9 distinct sources with your 1 declared link");
  await expect(row("E11").locator("td").nth(2)).toHaveText("E11");

  // Every node opens its exhibit: the image opens its detail in the Evidence tab.
  await graph.locator('a[data-node="E7"]').click();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
  await expect(page).toHaveURL(/#evidence\?.*x=E7\.[0-9a-f]{32}\.i/);
  await expect(page.getByTestId("evidence-detail")).toBeVisible();
  if (GALLERY) await page.screenshot({ path: join(GALLERY, "ER09-node-opens-exhibit.png") });
  await page.goBack();
  await expect(tab(page, "Sources and derivatives")).toHaveAttribute("aria-current", "page");
  // A message exhibit opens its rows, scoped to it.
  await page.getByRole("table", { name: "Exhibits and derivatives" }).locator('tr[data-node="E1"] td a').first().click();
  await expect(page).toHaveURL(/#evidence\?f=E1/);
});
