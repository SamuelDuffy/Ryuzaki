// Phase 10: Analysis > Authorship > Cross-platform eligibility, against the REAL API
// (scripts/e2e_live_api.py). The synthetic Harbour Dispatch demo exhibits (harbour_demo E1-E6):
// E1 is a Discord export, E2 a Telegram export. The examiner declares known harbour-desk on E1
// and questioned pilot-line on E2, then the reverse: two ordered specifications, each checked
// against its own direction. No direction is supported, so both are unsupported with no score.
// The enrollment record counts one usable unit in its direction and truth cell against 150.
import { mkdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Locator } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1280, height: 900 } });
test.describe.configure({ timeout: 120_000 });

type Exhibit = { filename: string; media_type: string; mapping?: Record<string, string> | null };
const DEMO = join(FIX, "harbour_demo");
const EXP = JSON.parse(readFileSync(join(DEMO, "expected.json"), "utf8")) as { exhibits: Record<string, Exhibit> };
const GALLERY = process.env.P10_GALLERY;

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Harbour cross-platform (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  for (const [fileId, ex] of Object.entries(EXP.exhibits)) {
    const multipart: Record<string, string | { name: string; mimeType: string; buffer: Buffer }> = {
      file_id: fileId,
      file: { name: ex.filename, mimeType: ex.media_type, buffer: readFileSync(join(DEMO, ex.filename)) },
    };
    if (ex.mapping) Object.assign(multipart, { mapping: JSON.stringify(ex.mapping), mapping_source: "examiner" });
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/files`, { multipart });
    expect(r.status(), await r.text()).toBe(201);
  }
  return caseId;
}

async function pick(select: Locator, text: string) {
  const value = await select.locator("option", { hasText: text }).first().getAttribute("value");
  await select.selectOption(value!);
}

test("ordered specifications are checked per direction, unsupported with no score; enrollment counts", async ({ page, request }) => {
  const caseId = await seed(request);
  await page.goto(`/case/${caseId}#authorship`);
  await tab(page, "Cross-platform eligibility").click();
  const view = page.getByTestId("cross-platform");
  await expect(view.locator("[data-experimental]")).toContainText("Experimental");

  // Known harbour-desk on E1 (Discord, from the format), questioned pilot-line on E2 (Telegram).
  await view.getByLabel("Known exhibit").selectOption("E1");
  await pick(view.getByLabel("Known account"), "harbour-desk");
  await view.getByLabel("Questioned exhibit").selectOption("E2");
  await pick(view.getByLabel("Questioned account"), "pilot-line");
  await expect(view.getByLabel("Known platform")).toHaveValue("discord");
  await expect(view.getByLabel("Questioned platform")).toHaveValue("telegram");
  await expect(view).toContainText("Known on Discord, questioned on Telegram");
  await view.getByRole("button", { name: "Declare specification" }).click();

  const elig = view.getByTestId("xp-eligibility");
  await expect(elig).toHaveAttribute("data-eligibility", "unsupported");
  await expect(elig).toContainText("Unsupported: no score");
  const diag = view.getByTestId("xp-diagnostics");
  const row = (code: string) => diag.locator(`tr[data-code="${code}"]`);
  await expect(row("direction_unsupported")).toHaveAttribute("data-passed", "false");
  await expect(row("calibration_missing")).toHaveAttribute("data-passed", "false");
  await expect(row("platform_matches_format").first()).toHaveAttribute("data-passed", "true");
  await expect(row("provenance_clear")).toHaveAttribute("data-passed", "true");
  await expect(row("material_sufficient").first()).toContainText("E1");
  // The inspector shows the declared sides.
  const inspector = page.getByRole("complementary").filter({ hasText: "Specification" });
  await expect(inspector).toContainText("harbour-desk");
  if (GALLERY) {
    mkdirSync(GALLERY, { recursive: true });
    await page.screenshot({ path: join(GALLERY, "P10-eligibility.png"), fullPage: false });
  }

  // The reverse direction is a second specification with its own direction.
  await view.getByRole("button", { name: "Swap roles" }).click();
  await expect(view).toContainText("Known on Telegram, questioned on Discord");
  await view.getByRole("button", { name: "Declare specification" }).click();
  const specs = view.getByTestId("xp-specs");
  await expect(specs.locator("tbody tr")).toHaveCount(2);
  await expect(elig).toContainText("Known on Telegram, questioned on Discord");

  // Reload keeps the selected specification (URL key xs).
  await page.reload();
  await expect(page.getByTestId("xp-eligibility")).toContainText("Known on Telegram, questioned on Discord");

  // Nothing on the page is a score.
  const body = await page.getByTestId("cross-platform").innerText();
  expect(body).not.toMatch(/log10|likelihood ratio of|SUPPORTS|INCONSISTENT|similarity/i);

  // Enrollment: two specimens of one pseudonymous writer, one unit.
  const add = async (platform: string, thread: string) => {
    await view.getByLabel("Specimen key").fill("w01");
    await view.getByLabel("Specimen platform").selectOption(platform);
    await view.getByLabel("Specimen date").fill("2026-01-05");
    await view.getByLabel("Specimen split").selectOption("final");
    await view.getByLabel("Thread group").fill(thread);
    await view.getByLabel("Source family").fill(`s-${thread}`);
    await view.getByLabel("Copy family").fill(`c-${thread}`);
    await view.getByLabel("Messages").fill("12");
    await view.getByLabel("Consent declared").check();
    await view.getByLabel("Independent linkage declared").check();
    await view.getByRole("button", { name: "Add specimen" }).click();
  };
  await add("discord", "t1");
  await expect(view.getByTestId("xp-specimens").locator("tbody tr")).toHaveCount(1);
  await add("telegram", "t2");
  await expect(view.getByTestId("xp-specimens").locator("tbody tr")).toHaveCount(2);
  await pick(view.getByLabel("Known specimen"), "Discord");
  await pick(view.getByLabel("Questioned specimen"), "Telegram");
  await view.getByRole("button", { name: "Add unit" }).click();
  const cell = view.getByTestId("xp-cells").locator("tbody tr").first();
  await expect(cell).toContainText("Known on Discord, questioned on Telegram");
  await expect(cell).toContainText("Same writer");
  await expect(cell.locator("td").nth(2)).toHaveText("1");
  await expect(cell.locator("td").nth(3)).toHaveText("150");
  await expect(cell.locator("td").nth(4)).toHaveText("149");
  if (GALLERY) await view.getByTestId("xp-cells").screenshot({ path: join(GALLERY, "P10-enrollment.png") });
});
