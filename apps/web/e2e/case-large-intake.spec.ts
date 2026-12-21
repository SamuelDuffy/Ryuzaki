// FF05: large and resumable intake against a REAL API this spec owns (startOwnApi, with scaled
// limits: one request carries at most 256 KiB, chunks are 64 KiB, a case holds 4 MiB). The large
// file is ff05_intake's synthetic stream (1.5 MiB, generated here byte-for-byte as the fixture
// script does); the archive is ff05_intake/bundle.zip. Expected digests and counts come from the
// fixture's expected.json. The disconnect is a chunk request the browser aborts; the corrupt
// chunk is one whose body is altered in flight, so the server refuses it and the page resends.
import { createHash } from "node:crypto";
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { API_PORT, LIVE_API, startOwnApi } from "./liveApi";
import { FIX, SHOTS } from "./caseWorkspace";

test.describe.configure({ timeout: 480_000 });

const DIR = join(FIX, "ff05_intake");
const EXP = JSON.parse(readFileSync(join(DIR, "expected.json"), "utf8")) as {
  bundle: {
    filename: string;
    sha256: string;
    n_members: number;
    n_encrypted: number;
    n_nested_archives: number;
  };
  large_stream: { n_bytes: number; sha256: string };
};
const DEMO = join(FIX, "harbour_demo");
const DEMO_EXP = JSON.parse(
  readFileSync(join(DEMO, "expected.json"), "utf8"),
) as {
  exhibits: Record<
    string,
    {
      filename: string;
      media_type: string;
      mapping?: Record<string, string> | null;
    }
  >;
};
const KIB = 1024;
const CHUNK = 64 * KIB;

function largeStream(n: number, seed = "ff05-large"): Buffer {
  const parts: Buffer[] = [];
  let have = 0;
  for (let k = 0; have < n; k++) {
    const counter = Buffer.alloc(8);
    counter.writeBigUInt64BE(BigInt(k));
    const d = createHash("sha256")
      .update(Buffer.concat([Buffer.from(seed), counter]))
      .digest();
    parts.push(d);
    have += d.length;
  }
  return Buffer.concat([
    Buffer.from([0, 0x53, 0x59, 0x4e]),
    Buffer.concat(parts).subarray(0, n - 4),
  ]);
}

async function shots(page: Page, name: string) {
  if (!SHOTS) return;
  for (const width of [1440, 1920]) {
    await page.setViewportSize({ width, height: width === 1440 ? 900 : 1080 });
    await page.waitForTimeout(200);
    await page.screenshot({ path: join(SHOTS, `${name}-${width}.png`) });
  }
  await page.setViewportSize({ width: 1440, height: 900 });
}

test.use({ viewport: { width: 1440, height: 900 } });

test("large intake: chunked stream over the request cap, disconnect and resume, corrupt chunk resent, archive kept whole, case limit", async ({
  page,
  request,
}) => {
  const api = await startOwnApi(API_PORT + 45, [
    "--max-artifact-bytes",
    String(256 * KIB),
    "--intake-chunk-bytes",
    String(CHUNK),
    "--intake-max-case-bytes",
    String(4096 * KIB),
  ]);
  try {
    await api.forward(page);
    // This spec's own route handler fetches itself, so it sends to the own API directly.
    const ownUrl = (u: string) => u.replace(LIVE_API, api.url);
    const made = await request.post(`${api.url}/v1/cases`, {
      data: { name: "Large intake (synthetic)" },
    });
    const caseId: string = (await made.json()).case_id;
    for (const [fileId, ex] of Object.entries(DEMO_EXP.exhibits)) {
      const multipart: Record<
        string,
        string | { name: string; mimeType: string; buffer: Buffer }
      > = {
        file_id: fileId,
        file: {
          name: ex.filename,
          mimeType: ex.media_type,
          buffer: readFileSync(join(DEMO, ex.filename)),
        },
      };
      if (ex.mapping)
        Object.assign(multipart, {
          mapping: JSON.stringify(ex.mapping),
          mapping_source: "examiner",
        });
      expect(
        (
          await request.post(`${api.url}/v1/cases/${caseId}/files`, {
            multipart,
          })
        ).status(),
      ).toBe(201);
    }
    const tmp = mkdtempSync(join(tmpdir(), "ff05-"));
    const large = largeStream(EXP.large_stream.n_bytes);
    expect(createHash("sha256").update(large).digest("hex")).toBe(
      EXP.large_stream.sha256,
    );
    const largePath = join(tmp, "large-synthetic-stream.bin");
    writeFileSync(largePath, large);

    await page.goto(`/case/${caseId}#evidence`);
    await expect(
      page.getByTestId("scope-bar").getByRole("checkbox", { name: /^E6 / }),
    ).toBeVisible({ timeout: 30_000 });

    // The 4th chunk's request is cut off once (a disconnect); the 7th arrives corrupted once.
    const seen: { offset: string; status: number }[] = [];
    let cut = false;
    let corrupted = false;
    await page.route("**/items/I1/content", async (route) => {
      const offset = route.request().headers()["upload-offset"] ?? "whole";
      if (!cut && offset === String(3 * CHUNK)) {
        cut = true;
        return route.abort("connectionreset");
      }
      if (!corrupted && offset === String(6 * CHUNK)) {
        corrupted = true;
        const body = Buffer.from(route.request().postDataBuffer()!);
        body[body.length - 1] = (body[body.length - 1] ?? 0) ^ 0xff;
        const res = await route.fetch({ url: ownUrl(route.request().url()), postData: body });
        seen.push({ offset, status: res.status() });
        return route.fulfill({ response: res });
      }
      const res = await route.fetch({ url: ownUrl(route.request().url()) });
      seen.push({ offset, status: res.status() });
      return route.fulfill({ response: res });
    });

    await page.getByLabel("Add an exhibit").setInputFiles(largePath);
    const queue = page.getByTestId("intake-queue");
    const row = queue.locator('tr[data-item="I1"]');
    await expect(row).toHaveAttribute("data-state", "partial", {
      timeout: 30_000,
    });
    await expect(row.locator("td").nth(2)).toHaveText(
      `paused at 192.0 KB of 1.5 MB`,
    );
    await expect(page.locator("p[role=alert]")).toContainText(
      "Resume sends the rest",
    );
    await shots(page, "ff05-paused");
    expect(seen.map((s) => s.offset)).toEqual([
      "0",
      String(CHUNK),
      String(2 * CHUNK),
    ]);

    await row.getByRole("button", { name: "Resume" }).click();
    // Once every file is added the batch hides itself (RP02); the exhibit is listed, unread.
    const side = page.getByTestId("scope-bar");
    await expect(side.getByRole("checkbox", { name: /^E7 / })).toBeVisible({ timeout: 60_000 });
    await expect(side).toContainText("large-synthetic-stream.bin");
    await expect(page.locator("p[role=alert]")).toHaveCount(0);
    await expect(queue).toHaveCount(0);
    // Resumed at the durable offset; the corrupted chunk was refused once and sent again.
    const offsets = seen.map((s) => s.offset);
    expect(offsets.filter((o) => o === String(3 * CHUNK))).toHaveLength(1);
    expect(
      seen.filter((s) => s.offset === String(6 * CHUNK)).map((s) => s.status),
    ).toEqual([422, 200]);
    expect(offsets.every((o) => o !== "whole")).toBe(true);
    await shots(page, "ff05-large-added");

    // The original's bytes in the case are the ones sent.
    const manifest = (
      await (await request.get(`${api.url}/v1/cases/${caseId}/manifest`)).json()
    ).exhibits as { source: { file_id: string; file_sha256: string } }[];
    expect(
      manifest.find((x) => x.source.file_id === "E7")?.source.file_sha256,
    ).toBe(EXP.large_stream.sha256);
    const batches = (
      await (
        await request.get(`${api.url}/v1/cases/${caseId}/intake/batches`)
      ).json()
    ).batches as { items: { state: string; sha256: string; unread_reason: string | null }[] }[];
    const done = batches.flatMap((b) => b.items).filter((i) => i.state === "committed");
    expect(done.map((i) => [i.sha256, i.unread_reason])).toEqual([[EXP.large_stream.sha256, "over_reader_limit"]]);

    // An archive stops for the examiner; it is kept whole, not extracted.
    await page
      .getByLabel("Add an exhibit")
      .setInputFiles(join(DIR, EXP.bundle.filename));
    const zipRow = page
      .getByTestId("intake-queue")
      .filter({ hasText: EXP.bundle.filename })
      .locator('tr[data-item="I1"]');
    await expect(zipRow.locator("td").nth(2)).toHaveText(
      "archive: choose how to add it",
      { timeout: 30_000 },
    );
    await expect(zipRow.locator("td").nth(3)).toContainText(
      `ZIP archive, ${EXP.bundle.n_members} members, ${EXP.bundle.n_encrypted} encrypted, ${EXP.bundle.n_nested_archives} nested archives`,
    );
    await expect(zipRow.locator("td").nth(3)).toContainText(
      "member extraction is not available",
    );
    await shots(page, "ff05-archive-confirm");
    await zipRow
      .getByRole("button", { name: "Keep whole, don't extract" })
      .click();
    await expect(side.getByRole("checkbox", { name: /^E8 / })).toBeVisible({ timeout: 30_000 });
    const zipItem = (
      (await (await request.get(`${api.url}/v1/cases/${caseId}/intake/batches`)).json()).batches as {
        items: { state: string; sha256: string; unread_reason: string | null; nested_extraction: string | null }[];
      }[]
    ).at(-1)!.items[0]!;
    expect([zipItem.state, zipItem.sha256, zipItem.unread_reason, zipItem.nested_extraction]).toEqual([
      "committed",
      EXP.bundle.sha256,
      "nested_not_extracted",
      "keep_whole",
    ]);

    // A file that would take the case past its byte limit is refused before any byte is sent.
    const over = join(tmp, "over-limit-synthetic.bin");
    writeFileSync(over, largeStream(3 * 1024 * KIB, "ff05-over"));
    await page.getByLabel("Add an exhibit").setInputFiles(over);
    await expect(page.locator("p[role=alert]")).toContainText(
      "A case holds at most",
      { timeout: 30_000 },
    );

    // The history records the choice, with no file name.
    const history = (
      await (await request.get(`${api.url}/v1/cases/${caseId}/history`)).json()
    ).events as { event: string }[];
    expect(history.some((h) => h.event === "intake_item_confirmed")).toBe(true);
    expect(JSON.stringify(history)).not.toMatch(
      /large-synthetic|bundle\.zip|over-limit/,
    );
  } finally {
    api.kill();
  }
});
