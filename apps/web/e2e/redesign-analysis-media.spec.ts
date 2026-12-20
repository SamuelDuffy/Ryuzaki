// Redesign, analysis-media lane, against the REAL API (scripts/e2e_live_api.py): Multimedia
// examination's sub-tools are reachable by URL and keyboard, the selection drives the inspector
// and survives reload and Back; every experimental tool shows the outlined notice with its gate.
// Fixtures: the synthetic floor-plane image and the synthetic video-timing original.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 180_000 });

const PLANE = JSON.parse(readFileSync(join(FIX, "plane_measure", "expected.json"), "utf8")) as { image: { filename: string } };
const VIDEO = JSON.parse(readFileSync(join(FIX, "video_timing", "expected.json"), "utf8")) as {
  exhibits: { file_id: string; filename: string; declaration: unknown }[];
};

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Media (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  const img = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, {
    multipart: { file_id: "E1", file: { name: PLANE.image.filename, mimeType: "image/png", buffer: readFileSync(join(FIX, "plane_measure", PLANE.image.filename)) } },
  });
  expect(img.status()).toBe(201);
  const v = VIDEO.exhibits.find((x) => !x.declaration)!;
  const vid = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, {
    multipart: { file_id: "E2", file: { name: v.filename, mimeType: "video/mp4", buffer: readFileSync(join(FIX, "video_timing", v.filename)) } },
  });
  expect(vid.status()).toBe(201);
  return caseId;
}

test("multimedia examination: tools by URL and keyboard, selection in the inspector, reload", async ({ page, request }) => {
  const caseId = await seed(request);
  await page.goto(`/case/${caseId}#media?mt=metadata`);
  await expect(tab(page, "Multimedia examination")).toHaveAttribute("aria-current", "page", { timeout: 30_000 });
  const tabs = page.getByRole("tablist", { name: "Multimedia examination tools" });
  await expect(tabs.getByRole("tab", { name: /Image metadata/ })).toHaveAttribute("aria-selected", "true");
  // Image metadata is descriptive: no experimental notice.
  await expect(page.getByTestId("media-notice")).toContainText("Descriptive");

  // Select the image: the inspector shows its reference, the tool its metadata.
  const items = page.getByRole("table", { name: "Image metadata: items" });
  await items.locator('[data-item="E1"]').click();
  await expect(page).toHaveURL(/#media\?.*mt=metadata.*x=E1\.[0-9a-f]{32}\.i/);
  const inspector = page.getByRole("complementary", { name: "Inspector" });
  await expect(inspector.getByRole("button", { name: "Copy reference" })).toBeVisible();
  await expect(inspector.getByRole("link", { name: "Open original" })).toHaveAttribute("href", /#evidence\?f=E1.*x=E1\./);
  await expect(page.getByTestId("preview-facts")).toBeVisible({ timeout: 30_000 });

  // Reload keeps tool and selection.
  await page.reload();
  await expect(page.getByTestId("media-result-metadata")).toBeVisible({ timeout: 30_000 });

  // Keyboard: arrow keys in the tab list, and the number keys.
  await tabs.getByRole("tab", { name: /Image metadata/ }).focus();
  await page.keyboard.press("ArrowLeft");
  await expect(tabs.getByRole("tab", { name: /Cell-sector consistency/ })).toHaveAttribute("aria-selected", "true");
  await expect(page).toHaveURL(/mt=sectors/);
  await expect(page.getByTestId("media-notice")).toContainText("Experimental");
  await expect(page.getByTestId("media-notice")).toContainText("never an attribution");
  await page.locator("main#main").click({ position: { x: 5, y: 5 } });
  await page.keyboard.press("2");
  await expect(tabs.getByRole("tab", { name: /Single-plane photogrammetry/ })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByTestId("media-result-plane").getByRole("button", { name: "Show image" })).toBeVisible();
  await page.keyboard.press("1");
  await expect(page).not.toHaveURL(/mt=/);
  const videos = page.getByRole("table", { name: "Video timing: items" });
  await videos.locator('[data-item="E2"]').click();
  const timing = page.getByTestId("video-timing");
  await expect(timing.getByText("Experimental", { exact: true })).toBeVisible();
  await expect(timing.getByTestId("timing-notice")).toContainText("no frame is decoded", { timeout: 30_000 });

  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});
