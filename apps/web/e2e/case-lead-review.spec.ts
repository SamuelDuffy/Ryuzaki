// AI-3: original-first verification of agent-drafted leads, against the REAL API
// (scripts/e2e_live_api.py). The case holds synthetic Harbour Dispatch exhibits: E1 (Discord,
// harbour_demo), E7 (gate camera PNG), E8 (door-controller log) and E10 (dispatch notes chat,
// harbour_mixed). The two drafted leads are tests/fixtures/synthetic_only/lead_drafts/leads.json
// in AI-1's LeadDraft shape, queued through the API. In the Overview's "Drafted leads" table the
// reviewer begins L1, opens each cited original in the Evidence tab's existing detail, and only
// then can show the interpretation (the API refuses earlier); then verifies and promotes it.
// L2 resolves but is rejected. Removing E10 reopens both reviews, L2 because its cited original
// changed. With RP_GALLERY=<dir> it writes screenshots.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX } from "./caseWorkspace";

test.use({ viewport: { width: 1280, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 240_000 });

type Ref = { file_id: string; locator: { kind: string; row_index?: number; record_index?: number } };
type Lead = {
  lead_id: string;
  question: string;
  scoped_claim: string;
  uncertainty: string;
  alternative_explanation: string;
  discriminator: string;
  status: string;
  observed_facts: Ref[];
  supporting_refs: Ref[];
  contrary_refs: Ref[];
};
const LEADS = (JSON.parse(readFileSync(join(FIX, "lead_drafts", "leads.json"), "utf8")) as { leads: Lead[] }).leads;
const [L1, L2] = LEADS as [Lead, Lead];
const MIXED = join(FIX, "harbour_mixed");
const MIXED_EXP = JSON.parse(readFileSync(join(MIXED, "expected.json"), "utf8")) as {
  exhibits: Record<string, { filename: string; media_type: string; reader: string; declaration?: object }>;
};
const GALLERY = process.env.RP_GALLERY;
const JOB = "cd".repeat(16);

async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  await page.waitForTimeout(200);
  await page.screenshot({ path: join(GALLERY, `${name}.png`), fullPage: false });
}

async function upload(request: APIRequestContext, caseId: string, route: string, fileId: string, path: string, mime: string, extra: Record<string, string> = {}) {
  const multipart = { file_id: fileId, ...extra, file: { name: path.split("/").pop()!, mimeType: mime, buffer: readFileSync(path) } };
  const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/${route}`, { multipart });
  expect(r.status(), await r.text()).toBe(201);
}

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Gate C leads (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  await upload(request, caseId, "files", "E1", join(FIX, "harbour_demo", "E1-ops-room-discord.json"), "application/json");
  for (const fileId of ["E7", "E8"]) {
    const ex = MIXED_EXP.exhibits[fileId]!;
    const extra: Record<string, string> = { reader: ex.reader };
    if (ex.declaration) extra.declaration = JSON.stringify(ex.declaration);
    await upload(request, caseId, "exhibits", fileId, join(MIXED, ex.filename), ex.media_type, extra);
  }
  const e10 = MIXED_EXP.exhibits.E10!;
  await upload(request, caseId, "files", "E10", join(MIXED, e10.filename), e10.media_type);

  const manifest = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/manifest`)).json();
  const src: Record<string, { file_sha256: string; parse_revision: string }> = {};
  for (const x of manifest.exhibits) src[x.source.file_id] = x.source;
  const fill = (refs: Ref[]) => refs.map((r) => ({ case_id: caseId, file_id: r.file_id, ...pick(src[r.file_id]!), locator: r.locator }));
  for (const lead of LEADS) {
    const draft = {
      ...lead,
      job_id: JOB,
      case_id: caseId,
      snapshot_id: manifest.snapshot.snapshot_id,
      observed_facts: fill(lead.observed_facts),
      supporting_refs: fill(lead.supporting_refs),
      contrary_refs: fill(lead.contrary_refs),
    };
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/lead-reviews`, { data: { draft } });
    expect(r.status(), await r.text()).toBe(201);
  }
  return caseId;
}

const pick = (s: { file_sha256: string; parse_revision: string }) => ({ file_sha256: s.file_sha256, parse_revision: s.parse_revision });

/** Open every cited original from the review pane, through the Evidence tab's audited viewer. */
async function openOriginals(page: Page, lead: string) {
  const pane = () => page.getByRole("region", { name: `Review of ${lead}` });
  const rows = pane().getByRole("table", { name: "Cited originals" }).locator("tbody tr");
  const n = await rows.count();
  for (let i = 0; i < n; i++) {
    const link = pane().getByRole("table", { name: "Cited originals" }).locator("tbody tr").nth(i).getByRole("button");
    const label = (await link.textContent()) ?? "";
    await link.click();
    await expect(page.getByRole("tab", { name: "Evidence" })).toHaveAttribute("aria-selected", "true");
    const detail = page.getByTestId("evidence-detail");
    const kind = (["message", "record"] as const).find((k) => label.includes(k)) ?? "image";
    const button = detail.getByRole("button", { name: VIEW_BUTTON[kind] });
    const viewed = page.waitForResponse((r) => /\/(message-view|artifacts\/view|artifacts\/content)$/.test(new URL(r.url()).pathname) && r.status() === 200);
    await button.click({ timeout: 30_000 });
    await viewed;
    if (i === 0) await shot(page, "AI-3-original-opened");
    await page.getByRole("tab", { name: "Overview" }).click();
    await expect(pane().getByRole("table", { name: "Cited originals" }).locator("tbody tr").nth(i)).toHaveAttribute("data-opened", "true");
  }
}

const VIEW_BUTTON = { message: "Open message", record: "Show record", image: "Show image" } as const;

let caseId = "";

test("the interpretation shows only after every cited original is opened; verify and promote", async ({ page, request }) => {
  caseId = await seed(request);
  await page.goto(`/case/${caseId}`);
  const panel = page.getByRole("region", { name: "Drafted leads" });
  const table = panel.getByRole("table", { name: "Drafted leads" });
  await expect(table.locator("tbody tr")).toHaveCount(2);
  await expect(table.locator('tr[data-lead="L1"]')).toContainText(L1.question);
  await expect(table.locator('tr[data-lead="L1"]')).toContainText("0 of 3");
  await table.getByRole("button", { name: "L1" }).click();

  const pane = page.getByRole("region", { name: "Review of L1" });
  await expect(pane.getByRole("table", { name: "Cited originals" }).locator("tbody tr")).toHaveCount(3);
  await expect(pane.getByRole("table", { name: "Cited originals" })).toContainText("Hidden");
  for (const t of [L1.scoped_claim, L1.alternative_explanation, L1.discriminator]) await expect(page.getByText(t)).toHaveCount(0);
  await shot(page, "AI-3-review-hidden");

  await pane.getByRole("button", { name: "Begin review" }).click();
  await expect(pane.getByRole("button", { name: "Show interpretation" })).toBeDisabled();
  // The server refuses the reveal, whatever the client does.
  const id = (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/lead-reviews`)).json()).reviews.find((r: { lead_id: string }) => r.lead_id === "L1").review_id;
  const early = await request.post(`${LIVE_API}/v1/cases/${caseId}/lead-reviews/${id}/reveal`, { data: { round: 1 } });
  expect(early.status()).toBe(409);
  expect((await early.json()).code).toBe("originals_not_opened");
  expect(await early.text()).not.toContain(L1.scoped_claim);

  await openOriginals(page, "L1");
  await expect(pane.getByRole("status")).toContainText("3 of 3 originals opened.");
  await pane.getByRole("button", { name: "Show interpretation" }).click();
  const interp = pane.getByRole("definition").filter({ hasText: L1.scoped_claim });
  await expect(interp).toBeVisible();
  const cited = pane.getByRole("table", { name: "Cited originals" });
  await expect(cited).toContainText("Observed fact");
  await expect(cited).toContainText("Supporting");
  await expect(cited.locator("tr", { hasText: "E1 · message 0" })).toContainText("Contrary");
  await shot(page, "AI-3-interpretation");

  const form = pane.getByRole("form", { name: "Decision" });
  await form.getByLabel("Decision").selectOption("verified");
  await form.getByLabel("Rationale").fill("The badge scan and the frame both show gate C; the contrary message does not concern the gate.");
  await form.getByRole("button", { name: "Save decision" }).click();
  await expect(pane).toHaveAttribute("data-state", "verified");
  await pane.getByRole("button", { name: "Promote to finding" }).click();
  await pane.getByRole("button", { name: "Promote", exact: true }).click();
  await expect(pane).toHaveAttribute("data-state", "promoted");
  await expect(table.locator('tr[data-lead="L1"]')).toContainText("Promoted to finding");
  await expect(pane.getByRole("table", { name: "Review history" })).toContainText("Verified");

  // No sideways scroll at 1280 px.
  const wide = await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth);
  expect(wide).toBe(false);
});

test("a resolving citation can still be rejected, and a changed exhibit reopens the review", async ({ page, request }) => {
  await page.goto(`/case/${caseId}`);
  const table = page.getByRole("table", { name: "Drafted leads" });
  await table.getByRole("button", { name: "L2" }).click();
  const pane = page.getByRole("region", { name: "Review of L2" });
  await pane.getByRole("button", { name: "Begin review" }).click();
  await expect(pane.getByRole("table", { name: "Cited originals" })).not.toContainText("Exhibit");
  await openOriginals(page, "L2");
  await pane.getByRole("button", { name: "Show interpretation" }).click();
  await expect(pane.getByText(L2.scoped_claim)).toBeVisible();
  const form = pane.getByRole("form", { name: "Decision" });
  await form.getByLabel("Decision").selectOption("rejected");
  await form.getByLabel("Rationale").fill("The cited messages resolve but say nothing about a departure time.");
  await form.getByRole("button", { name: "Save decision" }).click();
  await expect(pane).toHaveAttribute("data-state", "rejected");
  await expect(pane.getByRole("button", { name: "Promote to finding" })).toHaveCount(0);

  // E10 (cited by L2 only) leaves the case.
  expect((await request.delete(`${LIVE_API}/v1/cases/${caseId}/files/E10`)).status()).toBe(204);
  await page.reload();
  await expect(table.locator('tr[data-lead="L1"]')).toContainText("Reopened");
  await expect(table.locator('tr[data-lead="L2"]')).toContainText("Reopened");
  const reopened = page.getByRole("region", { name: "Review of L2" });
  await expect(reopened).toContainText("Round 2");
  await expect(reopened).toContainText("reopened because a cited original changed");
  await expect(reopened.getByRole("table", { name: "Cited originals" })).toContainText("Exhibit deleted");
  await expect(page.getByText(L2.scoped_claim)).toHaveCount(0);
  await expect(reopened.getByRole("table", { name: "Review history" })).toContainText("Rejected");
  await shot(page, "AI-3-reopened");

  await table.getByRole("button", { name: "L1" }).click();
  const l1 = page.getByRole("region", { name: "Review of L1" });
  await expect(l1).toContainText("reopened because the case's exhibits changed");
  await expect(page.getByText(L1.scoped_claim)).toHaveCount(0);
  await expect(l1.getByRole("button", { name: "Begin review" })).toBeVisible();
});
