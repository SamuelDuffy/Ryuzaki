// FF03 playback seed (SYNTHETIC ONLY): coded H.264 and AAC samples made by the browser's own
// WebCodecs encoders, from a drawn test pattern and a generated tone. Run once; the output is
// committed and `scripts/make_playback_fixtures.py` muxes every playback fixture from it.
//
//     cd apps/web && node ../../scripts/make_playback_seed.mjs
//     # -> tests/fixtures/synthetic_only/playback/seed/
//
// Encoder output depends on the browser build, so this is not re-run by tests; the muxed
// fixtures' expected values come from the seed's own sample counts, never from a decoder.
// 100 frames at 10 fps (10 GOPs of 10, an IDR every second, Baseline profile: no B-frames),
// each frame labelled with its index; 3 s of a 440 Hz tone at 48 kHz mono in AAC-LC.
import { mkdirSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const OUT = join(ROOT, "tests", "fixtures", "synthetic_only", "playback", "seed");
const require = createRequire(join(ROOT, "apps", "web", "package.json"));
const { chromium } = require("playwright");

const browser = await chromium.launch();
const page = await browser.newPage();
await page.route("https://seed.test/", (r) => r.fulfill({ contentType: "text/html", body: "<html><body></body></html>" }));
await page.goto("https://seed.test/");
const seed = await page.evaluate(async () => {
  const W = 320, H = 180, N = 100, FPS = 10;
  const hex = (buf) => Array.from(new Uint8Array(buf), (b) => b.toString(16).padStart(2, "0")).join("");
  const b64 = (u8) => { let s = ""; for (const b of u8) s += String.fromCharCode(b); return btoa(s); };
  const video = [];
  let avcC = null;
  const enc = new VideoEncoder({
    output: (chunk, meta) => {
      if (meta?.decoderConfig?.description) avcC = hex(meta.decoderConfig.description);
      const u8 = new Uint8Array(chunk.byteLength);
      chunk.copyTo(u8);
      video.push({ key: chunk.type === "key", data: b64(u8) });
    },
    error: (e) => { throw e; },
  });
  enc.configure({ codec: "avc1.42001f", width: W, height: H, bitrate: 300_000, framerate: FPS, avc: { format: "avc" }, latencyMode: "quality" });
  const canvas = new OffscreenCanvas(W, H);
  const g = canvas.getContext("2d");
  let state = 12345;
  const rnd = () => ((state = (state * 1103515245 + 12345) >>> 0) / 4294967296);
  for (let i = 0; i < N; i++) {
    for (let y = 0; y < H; y += 10) for (let x = 0; x < W; x += 10) {
      const v = Math.floor(60 + rnd() * 120);
      g.fillStyle = `rgb(${v},${v},${v})`;
      g.fillRect(x, y, 10, 10);
    }
    g.fillStyle = "#000";
    g.fillRect(40, 50, 240, 80);
    g.fillStyle = "#fff";
    g.font = "bold 56px monospace";
    g.fillText(`F${String(i).padStart(3, "0")}`, 70, 110);
    g.fillRect((i % 10) * 32, 160, 32, 20);
    const frame = new VideoFrame(canvas, { timestamp: i * 100_000, duration: 100_000 });
    enc.encode(frame, { keyFrame: i % 10 === 0 });
    frame.close();
  }
  await enc.flush();

  const audio = [];
  let asc = null;
  const aenc = new AudioEncoder({
    output: (chunk, meta) => {
      if (meta?.decoderConfig?.description) asc = hex(meta.decoderConfig.description);
      const u8 = new Uint8Array(chunk.byteLength);
      chunk.copyTo(u8);
      audio.push(b64(u8));
    },
    error: (e) => { throw e; },
  });
  const RATE = 48000;
  aenc.configure({ codec: "mp4a.40.2", sampleRate: RATE, numberOfChannels: 1, bitrate: 64_000 });
  const total = RATE * 3;
  for (let s = 0; s < total; s += 1024) {
    const n = Math.min(1024, total - s);
    const pcm = new Float32Array(n);
    for (let k = 0; k < n; k++) pcm[k] = 0.25 * Math.sin((2 * Math.PI * 440 * (s + k)) / RATE);
    const data = new AudioData({ format: "f32", sampleRate: RATE, numberOfFrames: n, numberOfChannels: 1, timestamp: Math.round((s * 1e6) / RATE), data: pcm });
    aenc.encode(data);
    data.close();
  }
  await aenc.flush();
  return { width: W, height: H, fps: FPS, avcC, video, asc, audio_rate: RATE, audio };
});
await browser.close();

mkdirSync(OUT, { recursive: true });
const v = seed.video.map((f) => Buffer.from(f.data, "base64"));
const a = seed.audio.map((f) => Buffer.from(f, "base64"));
writeFileSync(join(OUT, "video.avc"), Buffer.concat(v));
writeFileSync(join(OUT, "audio.aac"), Buffer.concat(a));
const meta = {
  note: "SYNTHETIC ONLY: browser WebCodecs output (scripts/make_playback_seed.mjs). Length-prefixed H.264 samples and raw AAC-LC frames.",
  width: seed.width,
  height: seed.height,
  fps: seed.fps,
  avcC: seed.avcC,
  video_sizes: v.map((b) => b.length),
  video_keys: seed.video.map((f) => f.key),
  aac_asc: seed.asc,
  audio_rate: seed.audio_rate,
  audio_frame_samples: 1024,
  audio_sizes: a.map((b) => b.length),
};
writeFileSync(join(OUT, "seed.json"), JSON.stringify(meta, null, 1) + "\n");
console.log(`video ${v.length} frames ${Buffer.concat(v).length} bytes; audio ${a.length} frames`);
