// BT02 (experimental): the "Timing map" in a video exhibit's detail, against the REAL API
// (scripts/e2e_live_api.py). Fixtures: tests/fixtures/synthetic_only/video_timing, built by
// scripts/make_video_timing.py; every expected value comes from its hand-derived expected.json,
// never from the app. Reached by selecting the exhibit's row; no new tab, no playback.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, shot, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1280, height: 900 } });
test.describe.configure({ timeout: 180_000 });

const DIR = join(FIX, "video_timing");
type Stream = { stream_index: number; handler: string; status: string; reasons: string[]; pts_in_display_order?: number[]; decode_index_in_display_order?: number[] };
const EXP = JSON.parse(readFileSync(join(DIR, "expected.json"), "utf8")) as {
  exhibits: { file_id: string; filename: string; declaration: Record<string, string> | null }[];
  streams: Record<string, Stream[]>;
  correspondence: Record<string, { original: string; status: string; reasons: string[]; matches?: [number, number | null, string, boolean | null][] }>;
  drilldown: { transcode: string; transcode_display_index: number; original: string; stream_index: number; pts: number; time_base_num: number; time_base_den: number; locator_key: string };
};

async function seed(request: APIRequestContext, labels: string[]): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Video timing (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  for (const x of EXP.exhibits.filter((e) => labels.includes(e.file_id))) {
    const multipart: Record<string, string | { name: string; mimeType: string; buffer: Buffer }> = {
      file_id: x.file_id,
      file: { name: x.filename, mimeType: "video/mp4", buffer: readFileSync(join(DIR, x.filename)) },
    };
    if (x.declaration) {
      multipart.reader = "mp4_timing";
      multipart.declaration = JSON.stringify(x.declaration);
    }
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, { multipart });
    expect(r.status()).toBe(201);
  }
  return caseId;
}

async function open(page: Page, caseId: string, fileId: string, go = true) {
  if (go) await page.goto(`/case/${caseId}#evidence`);
  await expect(tab(page, "Evidence")).toBeVisible({ timeout: 30_000 });
  await page.locator(`[data-artifact^="${fileId}:"]`).first().click({ timeout: 30_000 });
  const section = page.getByTestId("video-timing");
  await expect(section.getByText("Experimental", { exact: true })).toBeVisible();
  await expect(section.getByTestId("timing-notice")).toContainText("no frame is decoded", { timeout: 30_000 });
  return section;
}

test("original: streams, frames in display order with native PTS, gaps, and a frame locator", async ({ page, request }) => {
  const caseId = await seed(request, ["E1", "E2", "E3"]);
  const section = await open(page, caseId, "E1");
  await expect(page.getByRole("navigation", { name: "Case sections" }).getByRole("link", { name: /timing/i })).toHaveCount(0);

  const want = EXP.streams.E1!;
  const streams = section.getByRole("table", { name: "Streams" });
  for (const s of want) await expect(streams.locator(`tr[data-stream="${s.stream_index}"][data-status="${s.status}"]`)).toBeVisible();

  const video = want.find((s) => s.handler === "vide")!;
  const frames = section.getByRole("table", { name: `Frames of stream ${video.stream_index}` });
  const pts = video.pts_in_display_order!;
  for (let k = 0; k < pts.length; k++) await expect(frames.locator(`tr[data-display="${k}"] [data-field="pts"]`)).toHaveText(String(pts[k]));
  await expect(section.getByRole("table", { name: "Gaps and long intervals" }).locator('tr[data-kind="long_interval"]')).toHaveCount(1);
  await expect(section.getByTestId("linked-transcodes")).toContainText("E2, E3");

  // Drill down from frame 9 to its locator, checked by the API.
  await frames.locator('tr[data-display="9"]').getByRole("button", { name: "Locate" }).click();
  const loc = section.getByTestId("frame-locator");
  await expect(loc.locator('[data-field="pts"]')).toHaveText(String(pts[9]));
  await expect(loc.locator('[data-field="key"]')).toHaveText(`v${video.stream_index}.${pts[9]}`);
  await expect(loc.locator('[data-check="ok"]')).toBeVisible({ timeout: 30_000 });
  await shot(page, "BT02-timing-map", section);
  await shot(page, "BT02-frames", frames);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
});

test("transcode: correspondence by presentation time drills down to the correct original frame", async ({ page, request }) => {
  const caseId = await seed(request, ["E1", "E2", "E3"]);
  const d = EXP.drilldown;
  const section = await open(page, caseId, d.transcode);

  // Reordered frames: the display order is not the decode order (from the oracle).
  const own = EXP.streams[d.transcode]![0]!;
  const frames = section.getByRole("table", { name: `Frames of stream ${own.stream_index}` });
  const decode = own.decode_index_in_display_order!;
  for (let k = 0; k < decode.length; k++) await expect(frames.locator(`tr[data-display="${k}"]`)).toHaveAttribute("data-decode", String(decode[k]));

  const corr = section.getByTestId("transcode-correspondence");
  await expect(corr).toContainText(`transcode of ${d.original}`);
  const table = corr.getByRole("table", { name: "Frame correspondence" });
  for (const [x, o, kind] of EXP.correspondence[d.transcode]!.matches!)
    await expect(table.locator(`tr[data-transcode="${x}"][data-original="${o ?? ""}"][data-kind="${kind}"]`)).toBeVisible();
  await expect(corr.getByRole("table", { name: "Disagreements" }).locator('tr[data-kind="dropped_original"]')).toBeVisible();
  await shot(page, "BT02-transcode-correspondence", corr);

  await table.locator(`tr[data-transcode="${d.transcode_display_index}"]`).getByRole("button", { name: /Locate original frame/ }).click();
  const loc = section.getByTestId("frame-locator");
  await expect(loc.locator('[data-field="exhibit"]')).toHaveText(d.original);
  await expect(loc.locator('[data-field="stream"]')).toHaveText(String(d.stream_index));
  await expect(loc.locator('[data-field="pts"]')).toHaveText(String(d.pts));
  await expect(loc.locator('[data-field="time-base"]')).toHaveText(`${d.time_base_num}/${d.time_base_den}`);
  await expect(loc.locator('[data-field="key"]')).toHaveText(d.locator_key);
  await expect(loc.locator('[data-check="ok"]')).toBeVisible({ timeout: 30_000 });
  await shot(page, "BT02-frame-locator", loc);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
});

test("unavailable timing map: interval findings and the correspondence are withheld with reasons", async ({ page, request }) => {
  const caseId = await seed(request, ["E5", "E8"]);
  let section = await open(page, caseId, "E5");
  await expect(section.getByTestId("gaps-withheld")).toContainText("unavailable");
  await expect(section.getByTestId("gaps-withheld")).toContainText("no sample times");
  await expect(section.getByRole("button", { name: "Locate" })).toHaveCount(0);

  section = await open(page, caseId, "E8", false);
  const corr = section.getByTestId("transcode-correspondence");
  await expect(corr.getByTestId("correspondence-withheld")).toContainText("the original’s timing map is unavailable");
  await expect(corr.getByRole("table", { name: "Frame correspondence" })).toHaveCount(0);
});
