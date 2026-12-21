// FF03 media playback against the REAL API (scripts/e2e_live_api.py): Analysis > Multimedia
// examination > Playback. Fixtures: tests/fixtures/synthetic_only/playback (H.264/AAC samples
// from the browser's WebCodecs, muxed by scripts/make_playback_fixtures.py; hand-written
// expected.json) and the BT03 WAV recordings. The long clip is built by the same script into a
// temporary folder and added through the intake queue (it is over the direct-upload limit).
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, SHOTS } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 240_000 });

const DIR = join(FIX, "playback");
const AUDIO = join(FIX, "audio_review");
type Exp = {
  exhibits: { file_id: string; filename: string; declaration: unknown }[];
  short: { cited_pts: number; cited_seconds: string };
  vfr: { cited_pts: number; cited_seconds: string };
  proxy: { original_pts: number; proxy_pts: number; seconds: string };
  long: { cited_pts: number; cited_seconds: string; seconds: number };
};
const EXP = JSON.parse(readFileSync(join(DIR, "expected.json"), "utf8")) as Exp;
const RANGE_MAX = 1024 * 1024;

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Playback (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  const add = async (fileId: string, name: string, buffer: Buffer, mimeType: string, decl: unknown = null) => {
    const multipart: Record<string, string | { name: string; mimeType: string; buffer: Buffer }> = { file_id: fileId, file: { name, mimeType, buffer } };
    if (decl) Object.assign(multipart, { reader: "mp4_timing", declaration: JSON.stringify(decl) });
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, { multipart });
    expect(r.status(), await r.text()).toBe(201);
  };
  for (const x of EXP.exhibits) await add(x.file_id, x.filename, readFileSync(join(DIR, x.filename)), "video/mp4", x.declaration);
  await add("E7", "tone.wav", readFileSync(join(AUDIO, "tone-16bit-mono.wav")), "audio/wav");
  return caseId;
}

/** The long clip through the intake queue (RP02), committed as E9. */
async function addLong(request: APIRequestContext, caseId: string): Promise<number> {
  const out = join(mkdtempSync(join(tmpdir(), "ff03-")), "long.mp4");
  execFileSync("uv", ["run", "--frozen", "--offline", "python", "../../scripts/make_playback_fixtures.py", "--long", out], { stdio: "ignore" });
  const data = readFileSync(out);
  const sha256 = createHash("sha256").update(data).digest("hex");
  const base = `${LIVE_API}/v1/cases/${caseId}/intake/batches`;
  const b = await request.post(base, { data: { items: [{ client_name: "long.mp4", size: data.length, sha256, file_id: "E9" }] } });
  expect(b.status(), await b.text()).toBe(201);
  const batch = await b.json();
  const item = batch.items[0].item_id as string;
  const put = await request.put(`${base}/${batch.batch_id}/items/${item}/content`, { data, headers: { "Content-Type": "application/octet-stream" } });
  expect(put.status(), await put.text()).toBe(200);
  await expect
    .poll(async () => (await (await request.get(`${base}/${batch.batch_id}`)).json()).items[0].state, { timeout: 120_000 })
    .toBe("committed");
  return data.length;
}

async function rev(request: APIRequestContext, caseId: string, fileId: string): Promise<string> {
  const rows = (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/artifacts?file_id=${fileId}`)).json()).rows;
  return rows[0].ref.parse_revision as string;
}

async function views(request: APIRequestContext, caseId: string) {
  const ev = (await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json()).events as { event: string; kind?: string; file_id?: string; source_role?: string }[];
  return ev.filter((e) => e.event === "content_viewed");
}

/** Open the player on a cited frame (the URL a Findings citation opens) and start playback. */
async function openCited(page: Page, caseId: string, x: string, fileId: string) {
  await page.goto(`/case/${caseId}#media?f=${fileId}&mt=playback&x=${x}`);
  await expect(page.getByRole("tab", { name: /^Playback/ })).toHaveAttribute("aria-selected", "true", { timeout: 30_000 });
  const player = page.getByTestId("media-player");
  await expect(player).toBeVisible({ timeout: 30_000 });
  return player;
}

async function seekedTo(page: Page): Promise<number> {
  const video = page.getByTestId("media-video");
  await expect(video).toBeVisible({ timeout: 30_000 });
  await expect.poll(async () => video.evaluate((v: HTMLVideoElement) => (v.readyState >= 1 && !v.seeking ? v.currentTime : -1)), { timeout: 30_000 }).toBeGreaterThan(0);
  return video.evaluate((v: HTMLVideoElement) => v.currentTime);
}

async function shots(page: Page, name: string) {
  if (!SHOTS) return;
  await page.screenshot({ path: join(SHOTS, `${name}-1440.png`) });
  await page.setViewportSize({ width: 1920, height: 1080 });
  await page.waitForTimeout(300);
  await page.screenshot({ path: join(SHOTS, `${name}-1920.png`) });
  await page.setViewportSize({ width: 1440, height: 900 });
}

test("short and variable-frame-rate MP4: the cited frame is the instant played, audited once", async ({ page, request }) => {
  const caseId = await seed(request);
  const player = await openCited(page, caseId, `E1.${await rev(request, caseId, "E1")}.v0.${EXP.short.cited_pts}`, "E1");
  await expect(player.getByTestId("media-cited-ref")).toContainText(`PTS ${EXP.short.cited_pts} at 1/90000`);
  expect(await views(request, caseId)).toHaveLength(0); // the profile is metadata only
  await player.getByTestId("media-open").click();
  const t = await seekedTo(page);
  expect(t).toBeCloseTo(1.701, 3);
  await expect(player.getByTestId("media-cited")).toContainText(`1.700000 s (exact ${EXP.short.cited_seconds}, until 9/5)`);
  await expect(player.getByText("Original E1, its own bytes")).toBeVisible();
  expect((await views(request, caseId)).map((e) => [e.kind, e.file_id, e.source_role])).toEqual([["artifact_video", "E1", "original"]]);
  // Media controls: go to an instant, then back to the cited one.
  await player.getByTestId("media-goto").fill("0.5");
  await player.getByRole("button", { name: "Go", exact: true }).click();
  await expect.poll(() => page.getByTestId("media-video").evaluate((v: HTMLVideoElement) => v.currentTime)).toBeCloseTo(0.5, 3);
  await player.getByTestId("media-seek-cited").click();
  await expect.poll(() => page.getByTestId("media-video").evaluate((v: HTMLVideoElement) => v.currentTime)).toBeCloseTo(1.701, 3);
  // A file under the range limit fits in one range; the long clip below never does.
  await expect(player.getByTestId("media-reads")).toContainText("(limit 1.0 MB)");
  await shots(page, "FF03-short");

  const vfr = await openCited(page, caseId, `E2.${await rev(request, caseId, "E2")}.v0.${EXP.vfr.cited_pts}`, "E2");
  await vfr.getByTestId("media-open").click();
  expect(await seekedTo(page)).toBeCloseTo(22 / 15 + 0.001, 3);
  await expect(vfr.getByTestId("media-cited")).toContainText(`exact ${EXP.vfr.cited_seconds}`);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
});

test("long MP4: a seek far in reads bounded ranges only, never the whole file", async ({ page, request }) => {
  const caseId = await seed(request);
  const size = await addLong(request, caseId);
  const ranges: number[] = [];
  page.on("response", (r) => {
    if (!r.url().includes("/playback/") || r.url().endsWith("/reads") || r.request().method() !== "GET") return;
    const m = (r.headers()["content-range"] ?? "").match(/^bytes (\d+)-(\d+)\/(\d+)$/);
    expect(r.status()).toBe(206);
    expect(m).not.toBeNull();
    if (m) ranges.push(Number(m[2]) - Number(m[1]) + 1);
  });
  const player = await openCited(page, caseId, `E9.${await rev(request, caseId, "E9")}.v0.${EXP.long.cited_pts}`, "E9");
  await expect(player.getByText(`${EXP.long.seconds}.000000 s`, { exact: false })).toBeVisible({ timeout: 30_000 });
  await player.getByTestId("media-open").click();
  expect(await seekedTo(page)).toBeCloseTo(432.101, 2);
  await expect(player.getByTestId("media-cited")).toContainText(`exact ${EXP.long.cited_seconds}`);
  await player.getByTestId("media-seek-cited").click(); // a refresh of the read counts
  await expect(player.getByTestId("media-reads")).toContainText("whole-file reads 0", { timeout: 30_000 });
  expect(ranges.length).toBeGreaterThan(0);
  expect(Math.max(...ranges)).toBeLessThanOrEqual(RANGE_MAX);
  expect(ranges.reduce((a, b) => a + b, 0)).toBeLessThan(size / 2);
  await shots(page, "FF03-long-seek");
});

test("unsupported codec plays only its declared proxy, with the mapping; corrupt files say why", async ({ page, request }) => {
  const caseId = await seed(request);
  const x = `E3.${await rev(request, caseId, "E3")}.v0.${EXP.proxy.original_pts}`;
  const player = await openCited(page, caseId, x, "E3");
  await expect(player.getByTestId("media-not-playable")).toContainText("codec is not in the declared playback set");
  await expect(player.getByTestId("media-open")).toHaveCount(0);
  await player.getByTestId("media-open-proxy").click();
  const mapping = player.getByTestId("media-mapping");
  await expect(mapping).toContainText(`PTS ${EXP.proxy.original_pts} at 1/90000, 1.700000 s`, { timeout: 30_000 });
  await expect(mapping).toContainText(`E4 stream 0, PTS ${EXP.proxy.proxy_pts} at 1/1000, 1.700000 s`);
  await expect(mapping).toContainText("Exact");
  expect(await seekedTo(page)).toBeCloseTo(1.701, 3);
  expect((await views(request, caseId)).map((e) => [e.file_id, e.source_role])).toEqual([["E4", "proxy"]]);
  await shots(page, "FF03-proxy");

  const bad = await openCited(page, caseId, `E5.${await rev(request, caseId, "E5")}.w`, "E5");
  await expect(bad.getByTestId("media-not-playable")).toContainText("point past the end of the file");
  await expect(bad.getByTestId("media-open")).toHaveCount(0);
  // A file whose container can't be walked is not a video row; its profile says why.
  const cut = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/exhibits/E6/playback`)).json();
  expect([cut.playable, cut.reasons]).toEqual([false, ["not_read_as_media"]]);
});

test("audio: a cited sample range plays from its first sample through a ranged stream", async ({ page, request }) => {
  const caseId = await seed(request);
  const x = `E7.${await rev(request, caseId, "E7")}.a0.4000-4400`;
  await page.goto(`/case/${caseId}#media?f=E7&mt=audio&x=${x}`);
  const review = page.getByTestId("audio-review");
  await expect(review).toBeVisible({ timeout: 30_000 });
  await review.getByTestId("audio-load").click();
  const audio = review.locator("audio");
  await expect(audio).toHaveAttribute("src", /\/playback\//, { timeout: 30_000 });
  await expect.poll(() => audio.evaluate((a: HTMLAudioElement) => a.readyState)).toBeGreaterThanOrEqual(1);
  await review.getByTestId("audio-play-range").click();
  await expect.poll(() => audio.evaluate((a: HTMLAudioElement) => a.currentTime)).toBeGreaterThanOrEqual(0.5);
  expect(await audio.evaluate((a: HTMLAudioElement) => a.currentTime)).toBeLessThan(0.56);
  // The range view also reads the BT03 overview (its own audited kind); playback is one view.
  expect((await views(request, caseId)).filter((e) => e.kind === "artifact_audio")).toHaveLength(1);
});
