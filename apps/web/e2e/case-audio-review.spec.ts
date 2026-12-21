// BT03 audio review (examiner tooling only) in Analysis > Multimedia examination > Audio,
// against the REAL API (scripts/e2e_live_api.py). Fixtures: tests/fixtures/synthetic_only/
// audio_review (generated tone and silence, scripts/make_audio_fixtures.py); expected values come
// from its hand-written expected.json. Nothing in the case is detected or flagged.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, shot } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 180_000 });

const DIR = join(FIX, "audio_review");
const EXP = JSON.parse(readFileSync(join(DIR, "expected.json"), "utf8")) as {
  exhibits: { file_id: string; filename: string }[];
  gap: { file_id: string; sample_start: number; sample_end: number; sample_rate: number };
};

async function seed(request: APIRequestContext, labels: string[]): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Audio review (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  for (const x of EXP.exhibits.filter((e) => labels.includes(e.file_id))) {
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, {
      multipart: { file_id: x.file_id, file: { name: x.filename, mimeType: "audio/wav", buffer: readFileSync(join(DIR, x.filename)) } },
    });
    expect(r.status()).toBe(201);
  }
  return caseId;
}

async function history(request: APIRequestContext, caseId: string): Promise<{ event: string; kind?: string; reason_code?: string }[]> {
  return (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json()).events;
}

async function openAudio(page: Page, caseId: string, fileId: string) {
  await page.goto(`/case/${caseId}#media?mt=audio`);
  const tool = page.getByRole("tab", { name: /^Audio/ });
  await expect(tool).toHaveAttribute("aria-selected", "true", { timeout: 30_000 });
  await page.locator(`tr[data-item="${fileId}"]`).click({ timeout: 30_000 });
  const review = page.getByTestId("audio-review");
  await expect(review).toBeVisible();
  return review;
}

test("an examiner reviews a recording: format, waveform, exact range, mark, review and conditions", async ({ page, request }) => {
  const caseId = await seed(request, ["E1", "E5"]);
  const review = await openAudio(page, caseId, "E1");
  await expect(review.getByText("pcm_s16le", { exact: false })).toBeVisible({ timeout: 30_000 });
  await expect(review.getByText("8,000 Hz")).toBeVisible();
  // Nothing is shown or flagged until the examiner asks: no waveform read, no marks.
  await expect(review.getByText("No marks.", { exact: false })).toBeVisible();
  expect((await history(request, caseId)).filter((e) => e.kind === "artifact_audio_overview")).toHaveLength(0);

  await review.getByTestId("audio-show-waveform").click();
  await expect(review.getByTestId("audio-waveform")).toBeVisible({ timeout: 30_000 });
  expect((await history(request, caseId)).filter((e) => e.kind === "artifact_audio_overview")).toHaveLength(1);

  // An exact sample range: typed, URL-backed, zoomed to exactly that range.
  const g = EXP.gap;
  await review.getByTestId("audio-start").fill(String(g.sample_start));
  await review.getByTestId("audio-end").fill(String(g.sample_end));
  await review.getByRole("button", { name: "Open range" }).click();
  await expect(page).toHaveURL(new RegExp(`a0\\.${g.sample_start}-${g.sample_end}`));
  await expect(review.getByTestId("audio-range-label")).toHaveText(`Selected: ${g.sample_start}–${g.sample_end} (0.500000–0.550000 s)`);
  await expect(review.getByText(`samples ${g.sample_start}–${g.sample_end} ·`, { exact: false })).toBeVisible({ timeout: 30_000 });

  // Sample-accurate cursor: one sample per bucket shows the exact value.
  const slider = review.getByRole("slider", { name: "Cursor (sample)" });
  await slider.focus();
  await page.keyboard.press("ArrowRight");
  await expect(review.getByTestId("audio-cursor")).toContainText(`sample ${g.sample_start + 1} · 0.500125 s · value 0`);

  // The examiner's mark, with a reason from the closed list.
  await review.getByTestId("audio-reason").selectOption("pause");
  await review.getByTestId("audio-mark").click();
  await expect(page.locator('tr[data-mark="pause"]')).toHaveCount(1, { timeout: 30_000 });
  const ev = await history(request, caseId);
  expect(ev.filter((e) => e.event === "audio_mark_saved").map((e) => e.reason_code)).toEqual(["pause"]);

  // RP05 review state, bookmark and note attach to the range itself.
  const detail = page.getByTestId("review-detail");
  await expect(detail.getByRole("button", { name: "Bookmark" })).toBeVisible({ timeout: 30_000 });
  await detail.getByRole("button", { name: "Bookmark" }).click();
  await expect(detail.getByRole("button", { name: "Bookmarked" })).toBeVisible({ timeout: 30_000 });
  await detail.locator("#review-note-body").fill("Silence for 400 samples");
  await detail.getByRole("button", { name: "Add note" }).click();
  await expect(detail.getByText("Silence for 400 samples")).toBeVisible({ timeout: 30_000 });

  // Recording conditions, declared beside the waveform.
  const cond = review.getByTestId("audio-conditions");
  await cond.getByRole("button", { name: "Declare conditions" }).click();
  await cond.getByLabel("Device").fill("Synthetic recorder");
  await cond.getByLabel("Codec chain").fill("PCM 16-bit, unchanged");
  await cond.getByRole("button", { name: "Save" }).click();
  await expect(cond.getByText("Synthetic recorder")).toBeVisible({ timeout: 30_000 });
  await shot(page, "BT03-audio-review", review);

  // Reload: the range, its mark and its review come back from the URL and the API.
  await page.reload();
  await expect(page.getByTestId("audio-range-label")).toContainText(`${g.sample_start}–${g.sample_end}`, { timeout: 30_000 });
  await expect(page.locator('tr[data-mark="pause"]')).toHaveCount(1);
  await expect(page.getByRole("table", { name: "Ranges with a review state, bookmark or note" }).locator("tbody tr")).toHaveCount(1);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
});

test("playback is the audited original, and an undecoded codec shows no waveform", async ({ page, request }) => {
  const caseId = await seed(request, ["E1", "E5"]);
  const review = await openAudio(page, caseId, "E1");
  await review.getByTestId("audio-load").click();
  await expect(review.locator("audio")).toBeVisible({ timeout: 30_000 });
  expect((await history(request, caseId)).filter((e) => e.kind === "artifact_audio")).toHaveLength(1);

  await page.locator('tr[data-item="E5"]').click();
  await expect(page.getByText("No waveform for this recording.")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("audio-show-waveform")).toHaveCount(0);
});
