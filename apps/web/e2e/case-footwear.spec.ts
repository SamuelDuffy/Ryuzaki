// BT06 (experimental): Analysis > Multimedia examination > Footwear comparison, against the REAL
// API (scripts/e2e_live_api.py). Images are the synthetic tread maps of
// tests/fixtures/synthetic_only/footwear; marks, transform and labels come from its
// expected.json, never from the app. With RP_GALLERY=<dir> it also writes review screenshots.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Locator, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 240_000 });

type Px = { x: number; y: number };
const DIR = join(FIX, "footwear");
const EXP = JSON.parse(readFileSync(join(DIR, "expected.json"), "utf8")) as {
  width: number;
  height: number;
  files: Record<string, { sha256: string; file_id: string }>;
  transform: { matrix: number[] };
  scales: Record<"E1" | "E2" | "E4", { start: Px; end: Px; length_mm: number }>;
  impression_region: { E1: { x0: number; y0: number; x1: number; y1: number } };
  pairs: { pair_id: string; questioned: Px; reference: Px }[];
  gallery: Record<"E2" | "E4", { physical_shoe: string; design: string; size: string }>;
};
const GALLERY = process.env.RP_GALLERY;

async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  await page.waitForTimeout(250);
  await page.screenshot({ path: join(GALLERY, `BT06-${name}.png`), fullPage: false });
}

/** Click a viewer's mark layer at an original-pixel position. */
async function at(page: Page, viewer: Locator, p: Px) {
  await viewer.scrollIntoViewIfNeeded();
  const b = (await viewer.locator("svg").boundingBox())!;
  await page.mouse.click(b.x + ((p.x + 0.25) / EXP.width) * b.width, b.y + ((p.y + 0.25) / EXP.height) * b.height);
}

let caseId = "";
const refs: Record<string, unknown> = {};

test.beforeAll(async ({ request }) => {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Footwear (synthetic)" } });
  expect(made.status()).toBe(201);
  caseId = (await made.json()).case_id;
  for (const [name, meta] of Object.entries(EXP.files)) {
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, {
      multipart: { file_id: meta.file_id, file: { name, mimeType: "image/png", buffer: readFileSync(join(DIR, name)) } },
    });
    expect(r.status()).toBe(201);
  }
  const page = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/artifacts?kind=image`)).json();
  for (const row of page.rows) refs[row.ref.file_id] = row.ref;
  // E4 (second reference) and E5 (a low-quality questioned image) are declared through the API;
  // the flow below declares E1, E2 and the E3 copy link in the UI.
  const g = EXP.gallery.E4;
  const e4 = { image: refs.E4, role: "reference", physical_shoe: g.physical_shoe, design: g.design, size: g.size, impression_method: "test_impression", capture: "flatbed_scan", scale_present: true, scale_mark: EXP.scales.E4, coverage_percent: 100 };
  expect((await request.put(`${LIVE_API}/v1/cases/${caseId}/footwear/images/E4`, { data: e4 })).status()).toBe(200);
  const e5 = { image: refs.E5, role: "questioned", impression_method: "scene_impression", capture: "photograph_oblique", scale_present: false, coverage_percent: 60 };
  expect((await request.put(`${LIVE_API}/v1/cases/${caseId}/footwear/images/E5`, { data: e5 })).status()).toBe(200);
});

test("declare, check quality, link a format copy, compare with synchronized views and alignment", async ({ page }) => {
  await page.goto(`/case/${caseId}#media?mt=footwear`);
  const tool = page.getByRole("tab", { name: /Footwear comparison/ });
  await expect(tool).toHaveAttribute("aria-selected", "true", { timeout: 30_000 });
  await expect(page.getByTestId("media-notice")).toContainText("no retrieval, ranking or source attribution");

  // E2: a known reference.
  await page.locator('[data-item="E2"]').click();
  const decl = page.getByTestId("footwear-declaration");
  await decl.getByLabel("Role").selectOption("reference");
  await decl.getByLabel("Physical shoe").fill(EXP.gallery.E2.physical_shoe);
  await decl.getByLabel("Outsole design").fill(EXP.gallery.E2.design);
  await decl.getByLabel("Size").fill(EXP.gallery.E2.size);
  await decl.getByLabel("Impression method").selectOption("test_impression");
  await decl.getByLabel("Outsole visible (%)").fill("100");
  await decl.getByRole("button", { name: "Show image to mark" }).click();
  const markViewer = page.getByTestId("footwear-mark-viewer");
  await expect(markViewer.locator("img")).toBeVisible();
  await page.getByRole("radio", { name: "Scale endpoints" }).check();
  await at(page, markViewer, EXP.scales.E2.start);
  await at(page, markViewer, EXP.scales.E2.end);
  await decl.getByLabel("Scale length (mm)").fill(String(EXP.scales.E2.length_mm));
  await decl.getByRole("button", { name: "Save declaration" }).click();
  await expect(decl).toContainText("Declaration saved");
  const quality = page.getByTestId("footwear-quality");
  await expect(quality.getByTestId("footwear-quality-state")).toHaveText("Within the screening limits");
  await expect(quality).toContainText("px/mm");

  // E3: a format copy of E2, linked through the declared-derivative mechanism, never declared.
  await page.locator('[data-item="E3"]').click();
  await page.getByLabel("Original image").selectOption("E2");
  await page.getByRole("button", { name: "Link as format copy" }).click();
  await expect(page.getByTestId("footwear-declaration")).toContainText("E3 is a format copy of E2");

  // E5: declared low quality through the API; the state is explicit.
  await page.locator('[data-item="E5"]').click();
  await expect(page.getByTestId("footwear-quality-state")).toHaveText("Low quality");
  await expect(page.getByRole("table", { name: "Quality flags" })).toContainText("Blur measure below the limit");

  // E1: the questioned impression, with its region and scale.
  await page.locator('[data-item="E1"]').click();
  await decl.getByLabel("Role").selectOption("questioned");
  await decl.getByLabel("Scene item or lift").fill("Lift 1");
  await decl.getByLabel("Outsole visible (%)").fill("45");
  await decl.getByRole("button", { name: "Show image to mark" }).click();
  const r = EXP.impression_region.E1;
  await at(page, markViewer, { x: r.x0, y: r.y0 });
  await at(page, markViewer, { x: r.x1, y: r.y1 });
  await expect(page.getByTestId("footwear-region")).toHaveText(`${r.x0},${r.y0} to ${r.x1},${r.y1}`);
  await page.getByRole("radio", { name: "Scale endpoints" }).check();
  await at(page, markViewer, EXP.scales.E1.start);
  await at(page, markViewer, EXP.scales.E1.end);
  await decl.getByLabel("Scale length (mm)").fill(String(EXP.scales.E1.length_mm));
  await decl.getByRole("button", { name: "Save declaration" }).click();
  await expect(page.getByTestId("footwear-quality-state")).toHaveText("Within the screening limits");
  await shot(page, "declaration");

  // Comparison: the reference list is every declared reference (E3 is a copy, not listed).
  const comp = page.getByTestId("footwear-comparison");
  const choice = comp.getByLabel("Reference to compare");
  await expect(choice.locator("option")).toHaveText(["Choose a reference", /^E2 /, /^E4 /]);
  await choice.selectOption("E2");
  await expect(page).toHaveURL(/fwr=E2/);
  await comp.getByRole("button", { name: "Show both images" }).click();
  const vq = page.getByTestId("footwear-viewer-q");
  const vr = page.getByTestId("footwear-viewer-r");
  await expect(vq.locator("img").first()).toBeVisible();
  await expect(vr.locator("img").first()).toBeVisible();

  // Synchronized zoom: one control moves both views.
  await comp.getByRole("button", { name: "Zoom in" }).click();
  await expect(vq).toHaveAttribute("data-zoom", "1.250");
  await expect(vr).toHaveAttribute("data-zoom", "1.250");
  await comp.getByRole("button", { name: "Fit" }).click();
  await expect(vr).toHaveAttribute("data-zoom", "1.000");

  // Point pairs (questioned, then reference) from the fixture's landmarks.
  for (const p of EXP.pairs) {
    await at(page, vq, p.questioned);
    await at(page, vr, p.reference);
  }
  const pairs = comp.getByRole("table", { name: "Point pairs" });
  await expect(pairs.locator("tbody tr")).toHaveCount(EXP.pairs.length);
  // One corresponding region with a note.
  await comp.getByRole("radio", { name: "Region pair" }).check();
  await at(page, vq, { x: 60, y: 80 });
  await at(page, vq, { x: 100, y: 120 });
  await at(page, vr, { x: 80, y: 60 });
  await at(page, vr, { x: 130, y: 110 });
  await comp.getByLabel("r1 note").fill("Wear mark at the toe (synthetic)");
  await comp.getByRole("button", { name: "Save and align" }).click();
  const align = page.getByTestId("footwear-alignment");
  await expect(align).toContainText("Similarity fit of your 4 point pairs");
  const rot = Number((await align.textContent())!.match(/Rotation(-?\d+\.\d+)/)![1]);
  const truth = (Math.atan2(EXP.transform.matrix[1]!, EXP.transform.matrix[0]!) * 180) / Math.PI;
  expect(Math.abs(rot - truth)).toBeLessThan(1.5);
  await expect(align).toContainText("Scale from the two scale marks0.8");
  await comp.getByLabel("Overlay the aligned reference").check();
  await expect(page.getByTestId("footwear-overlay")).toBeVisible();
  await shot(page, "comparison");

  // Nothing ranks, scores or proposes a reference; no sideways scroll at 1280 px.
  for (const id of ["footwear-declaration", "footwear-quality", "footwear-comparison", "footwear-gallery"])
    await expect(page.getByTestId(id)).not.toContainText(/rank|candidate|best match|likely source/i);
  await page.setViewportSize({ width: 1280, height: 900 });
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);

  // Gallery completeness note.
  const gallery = page.getByTestId("footwear-gallery");
  await expect(gallery.getByRole("table", { name: "Declared references" }).locator("tbody tr")).toHaveCount(2);
  await gallery.getByLabel("Missing designs").fill("C");
  await gallery.getByLabel("Missing sizes").fill("11");
  // Regression: the panel is keyed by the note's declared_seq, so the refetch after the save
  // remounts it. Wait until that refetch has landed (only the refetched payload says "Declared.")
  // and only then require the confirmation, which must survive the remount.
  await expect(gallery.getByTestId("footwear-gallery-form")).toContainText("Not declared yet");
  await gallery.getByRole("button", { name: "Save gallery note" }).click();
  await expect(gallery.getByTestId("footwear-gallery-form")).toContainText("Declared. Saving again replaces the note.");
  await expect(gallery).toContainText("Gallery note saved");
  await expect(page.getByTestId("footwear-reasons")).toHaveCount(0);
  await shot(page, "gallery");

  // Reload keeps the tool, the image and the chosen reference; the saved marks come back.
  await page.reload();
  await expect(page.getByTestId("footwear-comparison").getByRole("table", { name: "Point pairs" }).locator("tbody tr")).toHaveCount(EXP.pairs.length, {
    timeout: 30_000,
  });
});
