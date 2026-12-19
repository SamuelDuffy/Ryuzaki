// ER07: review session (sequential disclosure), against the REAL API (scripts/e2e_live_api.py).
// The case is the synthetic Harbour Dispatch demo (harbour_demo E1-E6) with synthetic notes and
// description. The session releases E1 and E2 first, then E3 with the case notes; nothing else
// is released. The reviewer cannot reach withheld material through the page, the API or export,
// and the decision made before the release is kept after a reload. With RP_GALLERY=<dir> it also
// writes review screenshots.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1280, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 240_000 });

type Exhibit = { filename: string; media_type: string; mapping?: Record<string, string> | null; sha256: string };
const DEMO = join(FIX, "harbour_demo");
const EXP = JSON.parse(readFileSync(join(DEMO, "expected.json"), "utf8")) as { exhibits: Record<string, Exhibit> };
const NOTES = "Synthetic briefing NOTE-SENTINEL-4b1 for the review session test";
const DESCRIPTION = "DESC-SENTINEL-77c synthetic description";
const NAME = "NAME-SENTINEL-0d9 Harbour (synthetic)";
const DECISION = "Stage 1: E1 and E2 read as one writer's habits (synthetic decision).";
const GALLERY = process.env.RP_GALLERY;
const WITHHELD = ["E3", "E4", "E5", "E6"];

async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  await page.waitForTimeout(200);
  await page.screenshot({ path: join(GALLERY, `ER07-${name}.png`), fullPage: false });
}

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: NAME, description: DESCRIPTION } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  for (const [fileId, ex] of Object.entries(EXP.exhibits)) {
    const multipart: Record<string, string | { name: string; mimeType: string; buffer: Buffer }> = {
      file_id: fileId,
      file: { name: ex.filename, mimeType: ex.media_type, buffer: readFileSync(join(DEMO, ex.filename)) },
    };
    if (ex.mapping) {
      multipart.mapping = JSON.stringify(ex.mapping);
      multipart.mapping_source = "examiner";
    }
    expect((await request.post(`${LIVE_API}/v1/cases/${caseId}/files`, { multipart })).status()).toBe(201);
  }
  expect((await request.patch(`${LIVE_API}/v1/cases/${caseId}`, { data: { notes: NOTES } })).status()).toBe(200);
  return caseId;
}

let caseId = "";
let e3Ref: unknown = null;

test.beforeAll(async ({ request }) => {
  caseId = await seed(request);
  const ev = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/evidence/events?file_id=E3&limit=1`)).json();
  e3Ref = ev.events[0].ref;
});

const secrets = () => [NOTES, DESCRIPTION, NAME, ...WITHHELD.flatMap((f) => [EXP.exhibits[f]!.filename, EXP.exhibits[f]!.sha256])];

test("plan, blind, record a decision, release, reopen", async ({ page, request }) => {
  await page.goto(`/case/${caseId}`);
  await expect(page.getByRole("heading", { level: 1, name: NAME })).toBeVisible({ timeout: 30_000 });

  // Plan from the case header: two stages, declared up front.
  await page.getByRole("button", { name: "Review session" }).click();
  const plan = page.getByRole("region", { name: "Plan a review session" });
  await plan.getByLabel("Stage 1 name").fill("Questioned and known chats");
  await plan.getByLabel("Stage 2 name").fill("Mail and case notes");
  const start = plan.getByRole("button", { name: "Start review session" });
  await expect(start).toBeDisabled();
  await plan.getByLabel("E1 released at").selectOption("0");
  await plan.getByLabel("E2 released at").selectOption("0");
  await plan.getByLabel("E3 released at").selectOption("1");
  await plan.getByLabel("Case notes released at").selectOption("1");
  await shot(page, "01-plan");
  await start.click();

  // The bar: the session, the current stage, the one way to see more.
  const bar = page.getByRole("region", { name: "Review session", exact: true });
  await expect(bar).toContainText("Stage 1 of 2: Questioned and known chats", { timeout: 30_000 });
  await expect(bar).toContainText("E1, E2");
  await expect(page.getByRole("button", { name: "Review session", exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Edit" })).toHaveCount(0);

  // The workspace shows released material only.
  await tab(page, "Evidence").click();
  const exhibits = page.getByTestId("scope-bar").getByRole("group", { name: "Exhibits" });
  await expect(exhibits.getByRole("checkbox", { name: /^E1/ })).toBeVisible({ timeout: 30_000 });
  for (const f of WITHHELD) await expect(exhibits.getByRole("checkbox", { name: new RegExp(`^${f}\\b`) })).toHaveCount(0);
  await expect(page.locator("[data-ref]").first()).toBeVisible({ timeout: 30_000 });
  const refs = await page.locator("[data-ref]").evaluateAll((els) => els.map((x) => x.getAttribute("data-ref") ?? ""));
  expect(refs.every((x) => x.startsWith("E1:") || x.startsWith("E2:"))).toBe(true);
  const body = await page.content();
  for (const s of secrets()) expect(body).not.toContain(s);
  await shot(page, "02-session-bar");

  // A synthetic reviewer using the API or export directly is refused too.
  for (const url of [`/files/E3/content`, `/evidence/events?file_id=E3`, `/timeline?file_id=E4`, `/artifacts?file_id=E5`]) {
    const r = await request.get(`${LIVE_API}/v1/cases/${caseId}${url}`);
    expect(r.status(), url).toBe(403);
  }
  const view = await request.post(`${LIVE_API}/v1/cases/${caseId}/evidence/message-view`, { data: { ref: e3Ref } });
  expect(view.status()).toBe(403);
  const exp = await request.post(`${LIVE_API}/v1/cases/${caseId}/exports`, { data: { items: [{ kind: "message", ref: e3Ref }] } });
  expect(exp.status()).toBe(403);
  const whole = await request.post(`${LIVE_API}/v1/cases/${caseId}/exports`, { data: { items: [{ kind: "coverage" }] } });
  expect(whole.status()).toBe(200);
  const doc = await whole.text();
  for (const s of secrets()) expect(doc).not.toContain(s);
  expect((await request.patch(`${LIVE_API}/v1/cases/${caseId}`, { data: { notes: "x" } })).status()).toBe(409);

  // Record the decision: stage 2 is released and audited.
  await bar.getByLabel(/Decision on stage 1/).fill(DECISION);
  await bar.getByRole("button", { name: "Record decision and release next" }).click();
  await expect(bar).toContainText("Stage 2 of 2: Mail and case notes", { timeout: 30_000 });
  await expect(bar).toContainText("E1, E2, E3");
  await expect(exhibits.getByRole("checkbox", { name: /^E3\b/ })).toBeVisible({ timeout: 30_000 });
  await expect(exhibits.getByRole("checkbox", { name: /^E4\b/ })).toHaveCount(0);
  const hist = (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json()).events as Record<string, unknown>[];
  const released = hist.filter((e) => e.event === "review_stage_released");
  expect(released.map((e) => e.stage_index)).toEqual([0, 1]);
  expect(released[1]!.released_file_ids).toEqual(["E3"]);
  expect(released[1]!.released_context).toEqual(["case_notes"]);
  expect(hist.filter((e) => e.event === "review_decision_recorded")).toHaveLength(1);

  // Reopen: the session, its stage and the earlier decision are kept.
  await page.reload();
  await expect(bar).toContainText("Stage 2 of 2", { timeout: 30_000 });
  await bar.getByText("Decisions recorded (1)").click();
  const record = bar.getByRole("table", { name: /Decisions of the session/ });
  await expect(record).toContainText(DECISION);
  await expect(record).toContainText("Exhibits E1, E2; context none");
  await shot(page, "03-after-release");

  // The final decision completes the session and the case opens fully.
  await bar.getByLabel(/Decision on stage 2/).fill("Final decision (synthetic).");
  await bar.getByRole("button", { name: "Record final decision and end session" }).click();
  await expect(bar).toHaveCount(0, { timeout: 30_000 });
  await expect(page.getByRole("heading", { level: 1, name: NAME })).toBeVisible();
  expect((await request.get(`${LIVE_API}/v1/cases/${caseId}/files/E4/content`)).status()).toBe(200);
  const width = await page.evaluate(() => document.documentElement.scrollWidth);
  expect(width).toBeLessThanOrEqual(1280);
});
