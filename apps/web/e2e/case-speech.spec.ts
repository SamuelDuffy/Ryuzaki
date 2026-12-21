// LE10 speech-to-text and translation, against the REAL API (scripts/e2e_live_api.py) with the
// deterministic fake speech CLI and fake translation runtime (no model). Fixtures:
// tests/fixtures/synthetic_only/speech (generated tones with an invented scripted transcript,
// scripts/make_speech_fixtures.py).
//
// The examiner transcribes a recording in the audio inspector, approves it, translates and
// approves the translation; the original speech and the translation stay in separate labelled
// columns. A planted phrase found by case search opens the exact original clip. An unsupported
// recording shows its coverage gaps. Redacting the clip takes the phrase out of search.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, shot } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 240_000 });

const DIR = join(FIX, "speech");
const FILES: Record<string, string> = { E1: "dispatch-es.wav", E3: "stereo-44k.wav" };

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Speech (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  for (const [fid, name] of Object.entries(FILES)) {
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, {
      multipart: { file_id: fid, file: { name, mimeType: "audio/wav", buffer: readFileSync(join(DIR, name)) } },
    });
    expect(r.status()).toBe(201);
  }
  return caseId;
}

async function openAudio(page: Page, caseId: string, fileId: string) {
  await page.goto(`/case/${caseId}#media?mt=audio`);
  await expect(page.getByRole("tab", { name: /^Audio/ })).toHaveAttribute("aria-selected", "true", { timeout: 30_000 });
  await page.locator(`tr[data-item="${fileId}"]`).click({ timeout: 30_000 });
  await expect(page.getByTestId("audio-review")).toBeVisible();
  const t = page.getByTestId("speech-transcript");
  await expect(t).toBeVisible({ timeout: 30_000 });
  return t;
}

const box = (page: Page) => page.getByRole("searchbox", { name: "Search this case" });

async function search(page: Page, query: string) {
  await box(page).fill(query);
  await box(page).press("Enter");
  await expect(page).toHaveURL(/#evidence\?.*s=[0-9a-f]{32}/);
}

test("transcribe, translate, find a planted phrase and open its original clip; redact it", async ({ page, request }) => {
  const caseId = await seed(request);
  const t = await openAudio(page, caseId, "E1");
  await expect(t.getByText("Experimental", { exact: false }).first()).toBeVisible();
  await t.getByTestId("speech-language").selectOption("es");
  await t.getByTestId("speech-transcribe").click();
  await expect(t.getByTestId("speech-transcript-facts")).toContainText("Pending your review · 3 segments · heard Spanish", { timeout: 60_000 });
  await expect(t.getByTestId("speech-gaps")).toContainText("Segments dropped");
  await t.getByTestId("speech-approve").click();
  await expect(t.getByTestId("speech-transcript-facts")).toContainText("Approved", { timeout: 30_000 });
  await t.getByTestId("speech-translate").click();
  await expect(t.getByTestId("speech-translation-status")).toContainText("Pending your review · Spanish to English", { timeout: 60_000 });
  await t.getByTestId("speech-approve-translation").click();
  await expect(t.getByTestId("speech-translation-status")).toContainText("Approved", { timeout: 30_000 });

  await t.getByTestId("speech-show").click();
  const segs = t.getByTestId("speech-segments");
  await expect(segs.getByRole("columnheader", { name: "Original speech (machine transcript, Spanish)" })).toBeVisible({ timeout: 30_000 });
  await expect(segs.getByRole("columnheader", { name: "Translation (English, machine)" })).toBeVisible();
  const first = segs.locator('tr[data-segment="0"]');
  await expect(first.locator('[data-kind="transcript"]')).toHaveText("la entrega llega al muelle norte");
  await expect(first.locator('[data-kind="translation"]')).toHaveText("the delivery arrives at the north pier");
  await expect(first.locator('[data-kind="transcript"]')).toHaveAttribute("lang", "es");
  await expect(first.locator('[data-kind="translation"]')).toHaveAttribute("lang", "en");
  await shot(page, "le10-01-transcript-inspector");

  // The planted phrase, through case search, resolves to the original clip.
  await search(page, '"muelle norte"');
  const row = page.locator('[data-artifact^="E1:"]');
  await expect(row).toHaveCount(1, { timeout: 30_000 });
  await row.click();
  const detail = page.getByTestId("search-hit-detail");
  await expect(detail).toContainText("Speech transcript (machine, derivative)", { timeout: 30_000 });
  await shot(page, "le10-02-search-hit");
  await detail.getByTestId("speech-hit-clip").click();
  await expect(page).toHaveURL(/a0\.0-19200/, { timeout: 30_000 });
  await expect(page.getByTestId("audio-range-label")).toHaveText("Selected: 0–19200 (0.000000–1.200000 s)", { timeout: 30_000 });

  // The translation is found separately, and named as a translation.
  await search(page, '"north pier"');
  await expect(page.locator('[data-artifact^="E1:"]')).toHaveCount(1, { timeout: 30_000 });
  await page.locator('[data-artifact^="E1:"]').click();
  await expect(page.getByTestId("search-hit-detail")).toContainText("Translation of speech (machine, derivative)", { timeout: 30_000 });

  // Redact the clip: the phrase leaves search.
  const t2 = await openAudio(page, caseId, "E1");
  await page.getByTestId("audio-start").fill("0");
  await page.getByTestId("audio-end").fill("19200");
  await page.getByRole("button", { name: "Open range" }).click();
  await expect(page).toHaveURL(/a0\.0-19200/);
  await t2.getByTestId("speech-redact").click();
  await expect(t2.getByTestId("speech-transcript-facts")).toContainText("1 interval(s), 1 segment(s) withheld", { timeout: 30_000 });
  await search(page, '"muelle norte" OR "north pier"');
  await expect(page.locator('[data-artifact^="E1:"]')).toHaveCount(0, { timeout: 30_000 });

  // Nothing planted in the URL or browser storage.
  const stored = (await page.evaluate(() => JSON.stringify([{ ...localStorage }, { ...sessionStorage }, document.cookie]))).toLowerCase();
  for (const w of ["muelle", "north pier"]) {
    expect(decodeURIComponent(page.url()).toLowerCase()).not.toContain(w);
    expect(stored).not.toContain(w);
  }
});

test("an unsupported recording shows its coverage gaps and cannot be transcribed", async ({ page, request }) => {
  const caseId = await seed(request);
  const t = await openAudio(page, caseId, "E3");
  const gaps = t.getByTestId("speech-gaps");
  await expect(gaps.locator('[data-gap="sample_rate_unsupported"]')).toBeVisible({ timeout: 30_000 });
  await expect(gaps.locator('[data-gap="channels_unsupported"]')).toBeVisible();
  await expect(t.getByTestId("speech-transcribe")).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await shot(page, "le10-03-coverage-gaps");
});
