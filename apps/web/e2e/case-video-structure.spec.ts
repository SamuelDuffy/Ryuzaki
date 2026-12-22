// Wave 7 gap 4 (experimental, extends BT02): the video structure review in Analysis >
// Multimedia examination > Video timing, against the REAL API (scripts/e2e_live_api.py).
// Fixtures: tests/fixtures/synthetic_only/video_structure, built by scripts/make_video_structure.py;
// every expected value comes from its hand-derived expected.json, never from the app.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, shot, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1280, height: 900 } });
test.describe.configure({ timeout: 180_000 });

const DIR = join(FIX, "video_structure");
type Pos = { display_index: number | null; decode_index: number; pts: number | null } | null;
type Cand = { kind: string; stream_index: number; before: Pos; after: Pos; start_pts: number | null; detail?: string };
const ORACLE = JSON.parse(readFileSync(join(DIR, "expected.json"), "utf8")) as {
  exhibits: { file_id: string; filename: string; declaration: Record<string, string> | null }[];
  expected: Record<string, { candidates: Cand[]; warnings: { code: string }[]; tracks: { stream_index: number; status: string }[]; streams: [number, string, string | null][] }>;
  explanations: Record<string, string[]>;
};

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Video structure (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  for (const x of ORACLE.exhibits) {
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

async function openVideo(page: Page, caseId: string, fileId: string) {
  await page.goto(`/case/${caseId}#media`);
  await expect(tab(page, "Multimedia examination")).toHaveAttribute("aria-current", "page", { timeout: 30_000 });
  await page.locator(`[data-item="${fileId}"]`).click({ timeout: 30_000 });
  const vs = page.getByTestId("video-structure");
  await expect(vs.getByTestId("vs-notice")).toContainText("no frame is decoded", { timeout: 30_000 });
  return vs;
}

test("edits: discontinuities at exact positions, explanations, locator check, Timeline link", async ({ page, request }) => {
  const caseId = await seed(request);
  const vs = await openVideo(page, caseId, "E5");
  const want = ORACLE.expected.E5!.candidates;
  const table = vs.getByTestId("vs-discontinuities");
  await expect(table.locator("tr[data-candidate]")).toHaveCount(want.length);
  for (const [k, c] of want.entries()) await expect(table.locator(`tr[data-candidate="c${k + 1}"]`)).toHaveAttribute("data-kind", c.kind);

  // the edit boundary: exact frames, PTS, explanations; no verdict words
  await table.locator('tr[data-candidate="c2"]').click();
  await expect(page).toHaveURL(/vc=c2/);
  const sel = vs.getByTestId("vs-selected");
  const b = want[1]!;
  await expect(sel.locator('[data-field="before"]')).toContainText(`PTS ${b.before!.pts}`);
  await expect(sel.locator('[data-field="after"]')).toContainText(`frame ${b.after!.display_index} (decode ${b.after!.decode_index}), PTS ${b.after!.pts}`);
  for (const e of ORACLE.explanations.edit_boundary!) await expect(sel.locator(`[data-explanation="${e}"]`)).toBeVisible();
  await expect(sel.getByTestId("vs-locator-check")).toHaveAttribute("data-check", "ok", { timeout: 30_000 });
  await expect(sel).toContainText("not a finding that the file was edited");
  await expect(vs).not.toContainText(/tamper|forged|manipulat/i);
  await shot(page, "w7-video-structure-edits", sel);

  await sel.getByTestId("vs-open-timeline").click();
  await expect(tab(page, "Timeline")).toHaveAttribute("aria-current", "page", { timeout: 30_000 });
  await expect(page).toHaveURL(new RegExp(`vf=0\\.${b.after!.pts}\\.30000`));
  await expect(page.getByTestId("timeline-video-frame")).toContainText(`PTS ${b.after!.pts} at 1/30000`, { timeout: 30_000 });
  await expect(page.getByTestId("timeline-video-frame")).toContainText("not a clock time");
});

test("original, codec change and corrupt track; original bytes saved and recorded", async ({ page, request }) => {
  const caseId = await seed(request);
  let vs = await openVideo(page, caseId, "E1");
  await expect(vs.getByTestId("vs-original").locator('[data-field="verified"]')).toContainText("Matches the hash");
  await expect(vs.getByTestId("vs-container").locator('[data-field="created"]')).toContainText("zone not stated");
  await expect(vs.getByTestId("vs-discontinuities").locator("tr[data-candidate]")).toHaveCount(0);
  const download = page.waitForEvent("download");
  await vs.getByTestId("vs-original").getByRole("button", { name: "Save original" }).click();
  const got = await download;
  expect(got.suggestedFilename()).toBe("E1-original.mp4");
  const path = await got.path();
  expect(readFileSync(path).equals(readFileSync(join(DIR, "avc-original.mp4")))).toBe(true);
  const hist = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json();
  const events = (Array.isArray(hist) ? hist : hist.events) as { kind?: string }[];
  expect(events.some((e) => e.kind === "artifact_video")).toBe(true);

  vs = await openVideo(page, caseId, "E4");
  const change = ORACLE.expected.E4!.candidates[0]!;
  const row = vs.getByTestId("vs-discontinuities").locator('tr[data-candidate="c1"]');
  await expect(row).toHaveAttribute("data-kind", "sample_description_change");
  await expect(row).toContainText(change.detail!);
  await expect(vs.getByTestId("vs-warnings").locator('[data-code="multiple_sample_descriptions"]')).toBeVisible();

  vs = await openVideo(page, caseId, "E6");
  await expect(vs.getByTestId("vs-tracks").locator('tr[data-stream="1"]')).toHaveAttribute("data-status", "failed");
  await expect(vs.getByTestId("vs-tracks").locator('tr[data-stream="1"]')).toContainText("a coded sample lies outside the file");
  await expect(vs.getByTestId("vs-withheld")).toContainText("the track’s tables can’t be followed");
  await shot(page, "w7-video-structure-corrupt", vs.getByTestId("vs-discontinuities"));
});
