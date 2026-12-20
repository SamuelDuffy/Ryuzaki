// LOWLEVEL (experimental): "Inspect" in the exhibit detail of a SQLite database, against the
// REAL API (scripts/e2e_live_api.py). Fixture: tests/fixtures/synthetic_only/sqlite_inspect,
// hand-built by scripts/make_sqlite_inspect.py; expected.json holds the offsets where the writer
// put every cell, freeblock and frame. Expected values come from that file, never from the app.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX, shot, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1280, height: 900 } });
test.describe.configure({ timeout: 180_000 });

const DIR = join(FIX, "sqlite_inspect");
type Frame = { frame: number; page: number; page_offset: number; frame_offset: number };
const EXP = JSON.parse(readFileSync(join(DIR, "expected.json"), "utf8")) as {
  db: string;
  wal_file: string;
  messages: Record<string, { cell_offset: number; file_offset: number }>;
  freeblocks: { page: number; offset: number; size: number; file_offset: number }[];
  wal: { frames: Frame[] };
};
const DB = readFileSync(join(DIR, EXP.db));

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "App database (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  for (const [fid, name] of [
    ["E1", EXP.db],
    ["E2", EXP.wal_file],
  ] as const) {
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/exhibits`, {
      multipart: { file_id: fid, file: { name, mimeType: "application/octet-stream", buffer: readFileSync(join(DIR, name)) } },
    });
    expect(r.status()).toBe(201);
  }
  return caseId;
}

test("rows, WAL frames and unallocated space carry exact offsets; Hex highlights the cell", async ({ page, request }) => {
  const caseId = await seed(request);
  await page.goto(`/case/${caseId}#evidence`);
  await expect(tab(page, "Evidence")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("navigation", { name: "Case sections" }).getByRole("link", { name: /inspect|sqlite/i })).toHaveCount(0);

  await page.locator('[data-artifact^="E1:"]').first().click({ timeout: 30_000 });
  const section = page.getByTestId("sqlite-inspect");
  await expect(section.getByText("EXPERIMENTAL")).toBeVisible();
  // The WAL is proposed from the file name, and the examiner can change it.
  await expect(section.getByLabel("WAL file")).toHaveValue("E2");
  await section.getByRole("button", { name: "Inspect", exact: true }).click();
  await expect(page.getByTestId("sqlite-notice")).toContainText("status is unknown", { timeout: 30_000 });

  // Rows: states and offsets from the oracle.
  const rows = section.getByRole("table", { name: "Rows with byte offsets" });
  const row = (id: number) => rows.locator(`tr[data-table="messages"][data-rowid="${id}"]`);
  await expect(row(4)).toHaveAttribute("data-state", "absent_after_commit");
  await expect(row(4).locator('[data-field="main"]')).toContainText(
    `DB page 2 · cell ${EXP.messages["4"]!.cell_offset} · byte ${EXP.messages["4"]!.file_offset}`,
  );
  await expect(row(2)).toHaveAttribute("data-state", "changed_in_wal");
  await expect(row(5)).toHaveAttribute("data-state", "added_in_wal");
  const f2 = EXP.wal.frames[1]!;
  await expect(row(5).locator('[data-field="current"]')).toContainText(`WAL frame 2, page 2`);
  await expect(rows.locator('tr[data-rowid="3"][data-table="messages"]')).toHaveCount(0);

  // WAL frames: committed, after the last commit, other salts.
  const frames = section.getByRole("table", { name: "WAL frames" });
  await expect(frames.locator('tr[data-frame="2"]')).toHaveAttribute("data-state", "committed");
  await expect(frames.locator('tr[data-frame="2"]')).toContainText(`WAL byte ${f2.frame_offset}`);
  await expect(frames.locator('tr[data-frame="3"]')).toHaveAttribute("data-state", "after_last_commit");
  await expect(frames.locator('tr[data-frame="4"]')).toHaveAttribute("data-state", "salt_mismatch");

  // The deleted row's bytes: unallocated, status unknown, by offset only. Freelist: possible remnants.
  const fb = EXP.freeblocks[0]!;
  const free = section.getByRole("table", { name: "Unallocated space" });
  const fbRow = free.locator(`tr[data-kind="freeblock"][data-page="${fb.page}"][data-offset="${fb.offset}"]`);
  await expect(fbRow).toContainText("Unallocated, status unknown");
  await expect(fbRow).toContainText(`file byte ${fb.file_offset}`);
  await expect(section.getByRole("table", { name: "Freelist pages" }).locator("tbody tr")).toHaveCount(2);
  await expect(section.getByRole("table", { name: "Freelist pages" })).toContainText("Possible remnants");
  // No row content in the inspection itself (metadata only).
  await expect(section.getByText(/Synthetic message/)).toHaveCount(0);
  await shot(page, "lowlevel-sqlite-inspect", section);
  await shot(page, "lowlevel-sqlite-rows", rows);
  await shot(page, "lowlevel-sqlite-frames", frames);

  // Hex of the absent row (main file, page 2): its cell is highlighted at the oracle's offset.
  await row(4).getByRole("button", { name: "Hex of messages rowid 4" }).click();
  const bytes = page.getByTestId("sqlite-page");
  await expect(bytes.locator('[data-field="file-range"]')).toHaveText("512–1023", { timeout: 30_000 });
  await expect(bytes.locator('[data-field="highlight"]')).toContainText(`page bytes ${EXP.messages["4"]!.cell_offset}–`);
  await expect(bytes.locator('[data-field="highlight"]')).toContainText(`file byte ${EXP.messages["4"]!.file_offset}`);
  const first = DB.subarray(EXP.messages["4"]!.file_offset, EXP.messages["4"]!.file_offset + 4).toString("hex").match(/../g)!.join(" ");
  await expect(bytes.locator("mark").first()).toContainText(first.slice(0, 5));
  await shot(page, "lowlevel-sqlite-hex", bytes);

  // Hex of the freeblock highlights exactly its size.
  await fbRow.getByRole("button").click();
  await expect(bytes.locator('[data-field="highlight"]')).toContainText(`Freeblock: page bytes ${fb.offset}–${fb.offset + fb.size - 1}`);

  // Filters narrow the rows table.
  await section.getByLabel("Row state").selectOption("absent_after_commit");
  await expect(rows.locator("tbody tr")).toHaveCount(1);

  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  expect(decodeURIComponent(page.url())).not.toMatch(/Synthetic/);
});

test("the WAL file itself is refused as a database, and no WAL is fine", async ({ page, request }) => {
  const caseId = await seed(request);
  await page.goto(`/case/${caseId}#evidence`);
  await page.locator('[data-artifact^="E1:"]').first().click({ timeout: 30_000 });
  const section = page.getByTestId("sqlite-inspect");
  await section.getByLabel("WAL file").selectOption("");
  await section.getByRole("button", { name: "Inspect", exact: true }).click();
  const rows = section.getByRole("table", { name: "Rows with byte offsets" });
  await expect(rows.locator('tr[data-table="messages"]')).toHaveCount(3, { timeout: 30_000 });
  await expect(rows.locator('tr[data-state="allocated"]')).toHaveCount(6);
  await expect(section.getByRole("table", { name: "WAL frames" })).toHaveCount(0);
  // The -wal exhibit's name does not match the database names, so no Inspect section there.
  await page.locator('[data-artifact^="E2:"]').first().click();
  await expect(page.getByTestId("sqlite-inspect")).toHaveCount(0);
});
