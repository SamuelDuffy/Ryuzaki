// BT04 (experimental): the Measure tool in the image detail pane, against the REAL API
// (scripts/e2e_live_api.py). The image is the synthetic rendered floor plane
// (tests/fixtures/synthetic_only/plane_measure); control pixels, plane coordinates, the check
// length and the true length come from its expected.json, never from the app. With
// RP_GALLERY=<dir> it also writes review screenshots.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Locator, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 240_000 });

type Px = { x: number; y: number };
const DIR = join(FIX, "plane_measure");
const EXP = JSON.parse(readFileSync(join(DIR, "expected.json"), "utf8")) as {
  image: { filename: string; width: number; height: number };
  controls: { point_id: string; at: Px; x: number; y: number }[];
  measurement: { start: Px; end: Px; true_length: number };
  check: { start: Px; end: Px; known_length: number };
};
const W = EXP.image.width;
const H = EXP.image.height;
const GALLERY = process.env.RP_GALLERY;

async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  await page.waitForTimeout(200);
  await page.screenshot({ path: join(GALLERY, `${name}.png`), fullPage: false });
}

/** Click the layer at an original-pixel position (scrolled into view first). */
async function at(layer: Locator, p: Px) {
  await layer.scrollIntoViewIfNeeded();
  const b = (await layer.boundingBox())!;
  await layer.click({ position: { x: ((p.x + 0.25) / W) * b.width, y: ((p.y + 0.25) / H) * b.height } });
}

const numbers = (s: string) => (s.match(/\d+(?:\.\d+)?/g) ?? []).map(Number);

let caseId = "";

test.beforeAll(async ({ request }) => {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Floor plane (synthetic)" } });
  expect(made.status()).toBe(201);
  caseId = (await made.json()).case_id;
  const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, {
    multipart: { file_id: "E1", file: { name: EXP.image.filename, mimeType: "image/png", buffer: readFileSync(join(DIR, EXP.image.filename)) } },
  });
  expect(r.status()).toBe(201);
});

test("measure a length on the plane, with a held-out check and explicit abstentions", async ({ page }) => {
  await page.goto(`/case/${caseId}#evidence?f=E1`);
  await page.locator('[data-artifact="E1:i"]').click({ timeout: 30_000 });
  const detail = page.getByTestId("evidence-detail");
  await detail.getByRole("button", { name: "Show image" }).click();
  await expect(page.getByTestId("artifact-image").locator("img")).toBeVisible();

  const tool = page.getByTestId("measure-tool");
  await expect(tool).toContainText("Experimental");
  await tool.getByRole("button", { name: "Measure" }).click();
  const layer = page.getByTestId("measure-layer");
  await expect(layer).toHaveAttribute("viewBox", `0 0 ${W} ${H}`);

  // Controls: place each, then type its known plane coordinates.
  for (const c of EXP.controls) await at(layer, c.at);
  const controls = tool.getByRole("table", { name: "Control points" });
  await expect(controls.locator("tbody tr")).toHaveCount(EXP.controls.length);
  for (const [i, c] of EXP.controls.entries()) {
    await tool.getByLabel(`c${i + 1} X`).fill(String(c.x));
    await tool.getByLabel(`c${i + 1} Y`).fill(String(c.y));
  }

  // A length to measure and a check length held out of the fit.
  await tool.getByRole("radio", { name: "Length", exact: true }).check();
  await at(layer, EXP.measurement.start);
  await at(layer, EXP.measurement.end);
  await expect(tool.getByRole("rowheader", { name: "m1" })).toBeVisible();
  await tool.getByRole("radio", { name: "Check length" }).check();
  await at(layer, EXP.check.start);
  await at(layer, EXP.check.end);
  await tool.getByLabel("k1 known length").fill(String(EXP.check.known_length));
  await tool.getByLabel("k1 tolerance").fill("1");
  await tool.getByLabel("Distortion bound (px)").fill("1");
  await layer.scrollIntoViewIfNeeded();
  await shot(page, "BT04-measure-points");

  // Membership is not assumed: the default withholds the length.
  const compute = tool.getByRole("button", { name: "Compute" });
  await compute.click();
  const m1 = tool.getByTestId("measure-row-m1");
  await expect(m1).toContainText("Not declared on the plane.");

  await tool.getByLabel("m1 plane").selectOption("on_plane");
  await expect(tool.getByTestId("measure-results")).toHaveCount(0); // a changed declaration drops the result
  await compute.click();
  await expect(m1).toContainText("Measured");
  const [length] = numbers(await m1.getByTestId("measure-length").innerText());
  const [lo, hi] = numbers(await m1.getByTestId("measure-interval").innerText());
  expect(lo).toBeLessThanOrEqual(EXP.measurement.true_length);
  expect(hi).toBeGreaterThanOrEqual(EXP.measurement.true_length);
  expect(lo).toBeLessThanOrEqual(length!);
  await expect(tool.getByTestId("measure-row-k1")).toContainText("Check agrees");
  await expect(tool.getByTestId("measure-fit")).toContainText(`${EXP.controls.length} controls`);
  await expect(tool.getByRole("columnheader", { name: /^Length \(mm\)/ })).toBeVisible();
  await shot(page, "BT04-measure-result");

  // No sideways scroll at 1280, and the tool stays inside the detail pane.
  await page.setViewportSize({ width: 1280, height: 900 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  expect(await detail.evaluate((x) => x.scrollWidth <= x.clientWidth + 1)).toBe(true);

  // Too few controls: the fit abstains and nothing is measured.
  for (const id of ["c6", "c5", "c4"]) await tool.getByRole("button", { name: `Remove ${id}` }).click();
  await compute.click();
  await expect(tool.getByTestId("measure-fit")).toContainText("Fewer than four control points.");
  await expect(m1).toContainText("No plane was fitted.");
  await expect(m1.locator("td").nth(0)).toHaveText("–");
  await shot(page, "BT04-measure-abstain");
});
