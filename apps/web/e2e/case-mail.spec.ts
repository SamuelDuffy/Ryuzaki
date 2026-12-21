// FF08: Evidence > Mail and containers against the REAL API (scripts/e2e_live_api.py). The case
// holds the synthetic mail_containers fixture: E1 an mbox (HTML with scripts, remote loads and an
// inline image; a ZIP attachment with unsafe names, an encrypted member, a nesting chain and an
// expansion bomb; the same attachment four times; an HTML-only and an encrypted record), E2 a ZIP
// exhibit, E3 a ZIP cut short and E4 a PST header. Expectations come from the fixture's
// expected.json, never from the app. With FF_GALLERY=<dir> it also writes screenshots at 1440
// and 1920.
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX } from "./caseWorkspace";

test.describe.configure({ mode: "serial", timeout: 180_000 });

const DIR = join(FIX, "mail_containers");
const EXP = JSON.parse(readFileSync(join(DIR, "expected.json"), "utf8")) as {
  exhibits: Record<string, { filename: string; kind: string; profile: string }>;
  sha256: Record<string, string>;
  records: { item: number; row: number | null; not_imported?: string | null; parts?: [string, string | null, string, string][]; html?: { remote_host: string } }[];
  attachments: Record<string, { sha256: string; n_bytes: number }>;
  notes_occurrences_in_E1: { item: number; part: string; members: number[] }[];
  report_zip: { issues: Record<string, string[]>; read_state: Record<string, string> };
  truncated_zip: { listed: string[] };
  pst: { variant: string };
};
const GALLERY = process.env.FF_GALLERY;

async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  for (const width of [1440, 1920]) {
    await page.setViewportSize({ width, height: 1000 });
    await page.waitForTimeout(250);
    await page.screenshot({ path: join(GALLERY, `FF08-${name}-${width}.png`) });
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
}

async function seed(request: APIRequestContext): Promise<string> {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Mail and containers (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId: string = (await made.json()).case_id;
  for (const [fileId, ex] of Object.entries(EXP.exhibits)) {
    const route = ex.kind === "message" ? "files" : "exhibits";
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/${route}`, {
      multipart: { file_id: fileId, file: { name: ex.filename, mimeType: "application/octet-stream", buffer: readFileSync(join(DIR, ex.filename)) } },
    });
    expect(r.status(), await r.text()).toBe(201);
  }
  return caseId;
}

const history = async (request: APIRequestContext, caseId: string) =>
  ((await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json()).events as Record<string, unknown>[]).filter((x) => x.event === "content_viewed");

let caseId = "";
test.use({ viewport: { width: 1440, height: 1000 } });

test.beforeAll(async ({ request }) => {
  caseId = await seed(request);
});

test("containers are recognised from bytes, with support and reasons", async ({ page }) => {
  await page.goto(`/case/${caseId}#mail`);
  const table = page.getByTestId("mail-containers");
  for (const [fileId, ex] of Object.entries(EXP.exhibits)) {
    await expect(table.locator(`[data-file="${fileId}"]`)).toBeVisible({ timeout: 30_000 });
    await expect(table.locator(`[data-file="${fileId}"]`)).toHaveAttribute("data-support", ex.profile === "pst" ? "unsupported" : "read");
  }
  await expect(table.locator('[data-file="E4"]')).toContainText(EXP.pst.variant);
  await expect(table.locator('[data-file="E4"]')).toContainText("no PST reader");
  await table.locator('[data-file="E4"]').click();
  await expect(page.getByTestId("mail-unsupported")).toContainText("no PST reader");
  await shot(page, "containers");
});

test("record parts, ancestry, rows and repeated content", async ({ page }) => {
  await page.goto(`/case/${caseId}#mail?ml=E1`);
  const recs = page.getByTestId("mail-records");
  await expect(recs.locator("[data-item]")).toHaveCount(EXP.records.length, { timeout: 30_000 });
  for (const r of EXP.records) await expect(recs.locator(`[data-item="${r.item}"]`)).toHaveAttribute("data-imported", String(r.row !== null));
  await expect(recs.locator('[data-item="2"]')).toContainText("no plain-text body");
  const notes = EXP.attachments["notes.txt"]!;
  const rep = page.getByTestId("mail-repeats").locator(`[data-sha="${notes.sha256}"]`);
  await expect(rep).toHaveAttribute("data-count", String(EXP.notes_occurrences_in_E1.length));
  await expect(rep).toContainText("E1 > record 0 > part 2 > member 0: docs/notes.txt");

  await recs.locator('[data-item="0"]').click();
  const parts = page.getByTestId("mail-parts");
  const want = EXP.records[0]!.parts!;
  await expect(parts.locator("tbody tr")).toHaveCount(want.length);
  for (const [path, parent, , role] of want) {
    const row = parts.locator(`[data-part="${path}"]`);
    await expect(row).toHaveAttribute("data-role", role);
    await expect(row).toHaveAttribute("data-parent", parent ?? "");
  }
  await expect(page.getByTestId("mail-row-link")).toHaveText("E1 row 0");
  await shot(page, "record");
});

test("archive listing: unsafe names, encrypted, limits, nesting, truncation", async ({ page }) => {
  await page.goto(`/case/${caseId}#mail?ml=E1.0`);
  const members = page.getByTestId("mail-members").first();
  await expect(members).toBeVisible({ timeout: 30_000 });
  for (const [name, state] of Object.entries(EXP.report_zip.read_state)) await expect(members.locator(`[data-member="${name}"]`)).toHaveAttribute("data-state", state);
  await expect(members.locator('[data-member="../escape.txt"]')).toContainText("parent traversal");
  await expect(members.locator('[data-member="/etc/abs.txt"]')).toContainText("absolute path");
  await expect(members.locator('[data-member="locked.txt"]')).toContainText("no password tried");
  await expect(members.locator('[data-member="inner.zip/level2.zip"]')).toBeVisible();
  await expect(page.getByTestId("mail-archive").first()).toContainText("expansion ratio limit");
  await shot(page, "archive");

  await page.goto(`/case/${caseId}#mail?ml=E3`);
  const cut = page.getByTestId("mail-archive");
  await expect(cut).toHaveAttribute("data-status", "truncated", { timeout: 30_000 });
  for (const name of EXP.truncated_zip.listed) await expect(cut.locator(`[data-member="${name}"]`)).toBeVisible();
  await expect(cut.locator('[data-member="c.bin"]')).toHaveAttribute("data-state", "truncated");
});

test("bytes by pointer: exact, audited, one original copy", async ({ page, request }) => {
  await page.goto(`/case/${caseId}#mail?ml=E1.1`);
  const row = page.getByTestId("mail-parts").locator('[data-part="2"]');
  await expect(row).toBeVisible({ timeout: 30_000 });
  const before = (await history(request, caseId)).length;
  const [dl] = await Promise.all([page.waitForEvent("download"), row.getByTestId("mail-download").click()]);
  expect(dl.suggestedFilename()).toBe("notes.txt");
  const got = readFileSync(await dl.path());
  expect(createHash("sha256").update(got).digest("hex")).toBe(EXP.attachments["notes.txt"]!.sha256);
  await expect(row).toContainText("Recorded in the case history");
  const after = await history(request, caseId);
  expect(after.length).toBe(before + 1);
  expect(after.at(-1)).toMatchObject({ kind: "mail_bytes", file_id: "E1", pointer: { item: 1, part: "2", members: [] } });
  // The case still holds exactly the four exhibits as added.
  const manifest = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/manifest`)).json();
  const kept = (manifest.exhibits as { source: { file_id: string; file_sha256: string } }[]).map((x) => [x.source.file_id, x.source.file_sha256]);
  expect(Object.fromEntries(kept)).toEqual(Object.fromEntries(Object.entries(EXP.exhibits).map(([k, v]) => [k, EXP.sha256[v.filename]])));
});

test("HTML is shown sanitized, sandboxed, with no script and no remote load", async ({ page, request }) => {
  const remote: string[] = [];
  const host = EXP.records[0]!.html!.remote_host;
  page.on("request", (r) => {
    if (r.url().includes(host)) remote.push(r.url());
  });
  await page.goto(`/case/${caseId}#mail?ml=E1.0`);
  const title = await page.title();
  await page.getByTestId("mail-html-open").click();
  const frame = page.getByTestId("mail-html-frame");
  await expect(frame).toBeVisible({ timeout: 30_000 });
  await expect(frame).toHaveAttribute("sandbox", "");
  const doc = page.frameLocator('[data-testid="mail-html-frame"]');
  await expect(doc.locator("p").first()).toContainText("Crew update");
  const img = doc.locator('img[data-inline="resolved"]');
  await expect(img).toHaveCount(1);
  expect(await img.evaluate((x: HTMLImageElement) => x.complete && x.naturalWidth > 0)).toBe(true);
  await expect(doc.locator("script, iframe, form, link, base")).toHaveCount(0);
  await expect(doc.locator('[data-blocked="remote"]')).toHaveCount(2);
  await expect(doc.locator("a[href]")).toHaveCount(0);
  await page.waitForTimeout(500);
  expect(remote).toEqual([]);
  expect(await page.title()).toBe(title);
  await expect(page.getByTestId("mail-html")).toContainText("blocked");
  const viewed = await history(request, caseId);
  expect(viewed.some((e) => e.kind === "mail_html")).toBe(true);
  await page.getByTestId("mail-html").scrollIntoViewIfNeeded();
  await shot(page, "html");
});
