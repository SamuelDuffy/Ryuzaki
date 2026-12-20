// BT05 (experimental) "Sector check" in the record detail pane, against the REAL API on the
// synthetic sectors fixture (tests/fixtures/synthetic_only/sectors_harbour): carrier events (E2)
// and a dated site/sector inventory (E3) are record exhibits next to one message exhibit (E1).
// The examiner names columns and time zones; the check says per record whether record and
// inventory agree, with ambiguity or "not decided" for conflicts, overlaps, clock changes and
// missing history. Expected verdicts come from truth.json, never from the app.
import { mkdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, makeCase } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 180_000 });

const SEC = join(FIX, "sectors_harbour");
const DECL = JSON.parse(readFileSync(join(SEC, "declarations.json"), "utf8")) as {
  exhibits: Record<string, { filename: string; declaration: object }>;
};
const TRUTH = JSON.parse(readFileSync(join(SEC, "truth.json"), "utf8")) as { rows: Record<string, { verdict: string }> };
const IDS = Object.keys(TRUTH.rows);
// Screenshots only when a gallery directory is given (never a machine-specific default).
const GALLERY = process.env.WAVE3_GALLERY;
const SHORT: Record<string, string> = { agrees: "agrees", disagrees: "disagrees", ambiguous: "ambiguous", abstained: "not decided" };

async function seed(request: APIRequestContext): Promise<string> {
  const caseId = await makeCase(request, ["E1"]);
  for (const [key, label] of [
    ["E1", "E2"],
    ["E2", "E3"],
  ] as const) {
    const x = DECL.exhibits[key]!;
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, {
      multipart: {
        file_id: label,
        reader: "device_log_csv",
        declaration: JSON.stringify(x.declaration),
        file: { name: x.filename, mimeType: "text/csv", buffer: readFileSync(join(SEC, x.filename)) },
      },
    });
    expect(r.status()).toBe(201);
  }
  return caseId;
}

async function snap(page: Page, name: string) {
  if (!GALLERY) return;
  mkdirSync(GALLERY, { recursive: true });
  await page.screenshot({ path: join(GALLERY, `BT05-${name}.png`) });
}

test("sector check: date-specific matches, explicit ambiguity and abstention, checked-records table", async ({ page, request }) => {
  const caseId = await seed(request);
  await page.goto(`/case/${caseId}#evidence`);
  const row = (id: string) => page.locator(`[data-artifact="E2:r${IDS.indexOf(id)}"]`);
  await expect(row("C07")).toBeVisible({ timeout: 30_000 });
  await row("C07").click();

  const box = page.getByTestId("sector-check");
  await expect(box.locator("summary").getByText("Experimental", { exact: true })).toBeVisible();
  await box.locator("summary").click();
  await expect(box.locator('[data-experimental="true"]')).toBeVisible();
  await expect(page.getByTestId("sector-note")).toContainText("not a handset location");
  await expect(page.getByTestId("sector-note")).toContainText("does not attribute anything to a person");
  const run = box.getByRole("button", { name: "Check sectors" });
  await expect(run).toBeDisabled();

  await box.getByLabel("Event site column").fill("site");
  await box.getByLabel("Event sector column").fill("sector");
  await box.getByLabel("Event time zone").fill("Europe/London");
  await box.getByLabel("Inventory exhibit").selectOption("E3");
  await box.getByLabel("Inventory site column").fill("site");
  await box.getByLabel("Inventory sector column").fill("sector");
  await box.getByLabel("Effective-to column").fill("effective_to");
  await box.getByLabel("Physical sector column").fill("site_key");
  await box.getByLabel("Status column").fill("status");
  await box.getByLabel("Unresolved status values").fill("pending");
  await box.getByLabel("Source column").fill("work_order");
  await box.getByLabel("Inventory time zone").fill("UTC");
  await run.click();

  // The selected record (C07: the new site number after the renumbering) agrees, naming its row.
  const verdict = box.getByTestId("sector-verdict");
  await expect(verdict).toHaveAttribute("data-verdict", "agrees", { timeout: 30_000 });
  await expect(verdict).toContainText("Names site 2001, sector 1");
  const behind = box.getByRole("table", { name: "Inventory rows behind this verdict" });
  await expect(behind).toContainText("E3 line 5");
  await expect(behind).toContainText("2025-03-01 00:00:00 to still in force");
  await expect(behind).toContainText("WO-101");
  await expect(box.getByTestId("sector-coverage")).toContainText("2 unresolved");
  await snap(page, "sector-check-agrees");

  // The checked-records table is reachable from the section and labels every record.
  await box.getByRole("button", { name: "Show checked records" }).click();
  const table = box.getByRole("table", { name: "Checked records" });
  await expect(table.locator("tbody tr")).toHaveCount(IDS.length);
  for (const id of IDS) await expect(table.getByTestId(`sector-row-${id}`)).toContainText(SHORT[TRUTH.rows[id]!.verdict]!);
  await expect(table.getByTestId("sector-row-C06")).toContainText("period ended");
  await expect(table.getByTestId("sector-row-C12")).toContainText("overlapping dates");
  await expect(table.getByTestId("sector-row-C13")).toContainText("conflicting rows");
  await expect(table.getByTestId("sector-row-C20")).toContainText("clock change");
  await expect(table.getByTestId("sector-row-C23")).toContainText("time does not exist");
  await expect(table.getByTestId("sector-row-C19")).toContainText("site not listed");
  await snap(page, "sector-check-table");

  // Nothing inside the detail pane runs past it, and the page does not scroll sideways.
  const overflow = await page.getByTestId("evidence-detail").evaluate((pane) => {
    const edge = pane.getBoundingClientRect().right + 1;
    return [...pane.querySelectorAll("*")]
      .filter((n) => n.getBoundingClientRect().right > edge && !n.closest("[class*=scroll]"))
      .map((n) => `${n.tagName}.${n.className}:${Math.round(n.getBoundingClientRect().right)}>${Math.round(edge)}`)
      .slice(0, 8);
  });
  expect(overflow).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);

  // Choosing another record keeps the check and shows that record's verdict (clock change).
  await row("C20").click();
  await expect(page.getByTestId("sector-check")).toHaveAttribute("open", "");
  const repeat = page.getByTestId("sector-check").getByTestId("sector-verdict");
  await expect(repeat).toHaveAttribute("data-verdict", "ambiguous");
  await expect(repeat).toContainText("2025-10-26 00:30:00 UTC or 2025-10-26 01:30:00 UTC");
  // The old site number after the renumbering disagrees and lists the period that ended.
  await row("C06").click();
  const old = page.getByTestId("sector-check").getByTestId("sector-verdict");
  await expect(old).toHaveAttribute("data-verdict", "disagrees");
  await expect(page.getByTestId("sector-check").getByRole("table", { name: "Inventory rows behind this verdict" })).toContainText("2025-03-01 00:00:00");
});

test("sector check: a wrong column and a missing zone are stated, never guessed", async ({ page, request }) => {
  const caseId = await seed(request);
  await page.goto(`/case/${caseId}#evidence`);
  await page.locator(`[data-artifact="E2:r0"]`).click();
  const box = page.getByTestId("sector-check");
  await box.locator("summary").click();
  await box.getByLabel("Event site column").fill("no_such_column");
  await box.getByLabel("Event sector column").fill("sector");
  await box.getByLabel("Inventory site column").fill("site");
  await box.getByLabel("Inventory sector column").fill("sector");
  await box.getByLabel("Effective-to column").fill("effective_to");
  await box.getByRole("button", { name: "Check sectors" }).click();
  await expect(box.getByRole("alert")).toContainText("declared column");
  await expect(box.getByRole("alert")).not.toContainText("no_such_column");

  // No time zone declared: every record that could be decided is not decided.
  await box.getByLabel("Event site column").fill("site");
  await box.getByRole("button", { name: "Check sectors" }).click();
  await expect(box.getByTestId("sector-verdict")).toHaveAttribute("data-verdict", "abstained", { timeout: 30_000 });
  await expect(box.getByTestId("sector-verdict")).toContainText("time zone is not declared");
});
