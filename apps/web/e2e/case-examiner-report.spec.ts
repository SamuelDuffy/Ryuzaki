// FF12: unified examiner report and reopened outputs, against the REAL API
// (scripts/e2e_live_api.py). The case holds a chat (harbour_mixed E10), a photo (harbour_mixed E7
// PNG) and report_mixed's clip (MP4), PDF statement, mail and the mail's attachment. Two findings
// cite all six. In Reports the examiner ticks originals, a preview and note text, prints, issues
// the report and saves the ZIP; the ZIP verifies offline (`python -m ryuzaki_api.report_verify`
// with the hash from the case history), its printable page and the exhibit viewer open from disk
// with the network off and the citations followed; the issued report reopens after a reload with
// the same bytes; a deleted exhibit is listed as expired and blocks a new report until the
// examiner lists it. Finding and note text are written here (synthetic); message text is read from
// the fixture only to check it is absent. With FF_GALLERY=<dir> it writes screenshots at 1440 and
// 1920.
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename, join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { FIX } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 240_000 });

const ROOT = join(__dirname, "..", "..", "..");
const MIXED = join(FIX, "harbour_mixed");
const RM = join(FIX, "report_mixed");
const RX = JSON.parse(readFileSync(join(RM, "expected.json"), "utf8")) as {
  exhibits: Record<string, { filename: string; media_type: string; role: string }>;
};
const CHAT_TEXT = (JSON.parse(readFileSync(join(MIXED, "E10-dispatch-notes.json"), "utf8")) as { messages: { content: string }[] }).messages.map(
  (m) => m.content,
);
const S1 = "Synthetic statement: the gate photo, the chat and the clip agree on the handover.";
const S2 = "Synthetic statement: the mailed checklist and the PDF statement describe one handover.";
const NOTE = "Synthetic note: the photo timestamp matches the dispatch.";
const GALLERY = process.env.FF_GALLERY;

async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  for (const [w, h] of [
    [1440, 900],
    [1920, 1080],
  ] as const) {
    await page.setViewportSize({ width: w, height: h });
    await page.waitForTimeout(250);
    await page.screenshot({ path: join(GALLERY, `FF12-${name}-${w}.png`), fullPage: false });
  }
  await page.setViewportSize({ width: 1440, height: 900 });
}

const work = mkdtempSync(join(tmpdir(), "ff12-"));
let caseId = "";
let zipPath = "";
const ids: Record<string, string> = {}; // role -> file id

function run(mod: string, args: string[]): { code: number; out: string } {
  try {
    return { code: 0, out: execFileSync("uv", ["run", "--frozen", "--offline", "python", "-m", mod, ...args], { cwd: ROOT, encoding: "utf8" }) };
  } catch (e) {
    const err = e as { status: number; stdout: string };
    return { code: err.status, out: err.stdout };
  }
}

async function add(request: APIRequestContext, path: string, mime: string, reader: string | null) {
  const multipart: Record<string, string | { name: string; mimeType: string; buffer: Buffer }> = {
    file: { name: basename(path), mimeType: mime, buffer: readFileSync(path) },
  };
  if (reader) multipart.reader = reader;
  const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/${reader ? "exhibits" : "files"}`, { multipart });
  expect(r.status(), await r.text()).toBe(201);
}

async function firstRef(request: APIRequestContext, fileId: string) {
  const page = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/artifacts?file_id=${fileId}&limit=1`)).json();
  return page.rows[0].ref as { file_id: string };
}

async function history(request: APIRequestContext, event: string) {
  const h = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json();
  return (h.events as { event: string; report_id?: string; package_sha256?: string; format?: string }[]).filter((e) => e.event === event);
}

test.beforeAll(async ({ request }) => {
  const made = await request.post(`${LIVE_API}/v1/cases`, { data: { name: "Harbour report (synthetic)" } });
  expect(made.status()).toBe(201);
  caseId = (await made.json()).case_id;
  await add(request, join(MIXED, "E10-dispatch-notes.json"), "application/json", null); // E1 chat
  await add(request, join(MIXED, "E7-gate-camera.png"), "image/png", "image_png"); // E2 photo
  ids.chat = "E1";
  ids.photo = "E2";
  let n = 3;
  for (const ex of Object.values(RX.exhibits)) {
    await add(request, join(RM, ex.filename), ex.media_type, "unsupported");
    ids[ex.role] = `E${n++}`;
  }
  const ref = async (role: string) => firstRef(request, ids[role]!);
  const photo = await ref("photo");
  expect((await request.post(`${LIVE_API}/v1/cases/${caseId}/review/notes`, { data: { anchor: { ref: photo }, body: NOTE } })).status()).toBeLessThan(300);
  expect(
    (await request.post(`${LIVE_API}/v1/cases/${caseId}/review/bulk`, { data: { action: "reviewed", items: [{ ref: photo, expected_rev: 0 }] } })).status(),
  ).toBe(200);
  const finding = async (statement: string, refs: object[]) => {
    const r = await request.post(`${LIVE_API}/v1/cases/${caseId}/findings`, {
      data: {
        statement,
        rationale: "Synthetic rationale: the cited records agree.",
        uncertainty: "Synthetic uncertainty: the clip's clock is not declared, so the time is ambiguous by up to an hour.",
        refs,
      },
    });
    expect(r.status(), await r.text()).toBe(201);
  };
  await finding(S1, [await ref("chat"), photo, await ref("clip")]);
  await finding(S2, [await ref("mail_attachment"), await ref("mail"), await ref("pdf")]);
});

test("preview, print and issue a report citing chat, photo, clip, mail attachment and PDF", async ({ page, request }) => {
  await page.goto(`/case/${caseId}#reports`);
  const preview = page.getByTestId("report-preview");
  await expect(preview).toContainText(S1, { timeout: 30_000 });
  await expect(preview).toContainText(S2);
  const table = page.getByRole("table", { name: "Cited records" });
  await expect(table.locator("tbody tr")).toHaveCount(6);
  for (const role of ["chat", "photo", "clip", "pdf", "mail", "mail_attachment"]) await expect(table.locator(`tr[data-record="${ids[role]}"]`)).toContainText("Resolves");
  await expect(table.locator(`tr[data-record="${ids.photo}"]`)).toContainText("Reviewed");
  // Nothing beyond references by default; the note is not shown.
  await expect(preview).not.toContainText(NOTE);
  await expect(page.getByRole("list", { name: "What the report leaves out" })).toContainText("Originals and message text");

  // Consent: originals of the photo, clip, PDF, mail and attachment, the photo's preview, note text.
  for (const role of ["photo", "clip", "pdf", "mail", "mail_attachment"])
    await table.getByRole("checkbox", { name: new RegExp(`Include the original of R\\d \\(${ids[role]}\\)`) }).check();
  await table.getByRole("checkbox", { name: /Include the preview of R2/ }).check();
  await page.getByRole("checkbox", { name: /Include note text/ }).check();
  await expect(preview).toContainText(NOTE);
  await expect(preview).toContainText("5 originals, 1 preview, note text");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  await shot(page, "preview");

  // Readable printing: in print media only the report document is visible.
  await page.emulateMedia({ media: "print" });
  await expect(preview).toBeVisible();
  await expect(page.getByRole("table", { name: "Cited records" })).toBeHidden();
  if (GALLERY) await page.screenshot({ path: join(GALLERY, "FF12-print.png"), fullPage: true });
  await page.emulateMedia({ media: "screen" });

  const [file] = await Promise.all([page.waitForEvent("download"), page.getByRole("button", { name: "Issue report" }).click()]);
  expect(file.suggestedFilename()).toMatch(/^ryuzaki-report-[0-9a-f]{8}-[0-9a-f]{12}\.zip$/);
  zipPath = join(work, file.suggestedFilename());
  await file.saveAs(zipPath);
  await expect(page.getByRole("status").filter({ hasText: "retained and recorded in the case history" })).toBeVisible();
  await expect(page).toHaveURL(/[#&?]ir=[0-9a-f]{32}/);
  const retained = page.getByTestId("retained-report");
  await expect(retained).toContainText(S1);
  await expect(page.getByTestId("report-integrity")).toContainText("Verified");
  await expect(page.getByTestId("issued-reports").locator("tbody tr")).toHaveCount(1);
  await shot(page, "issued");

  const [issued] = await history(request, "examiner_report_issued");
  expect(issued).toBeTruthy();
  const sha = createHash("sha256").update(readFileSync(zipPath)).digest("hex");
  expect(sha).toBe(issued!.package_sha256);
  await expect(page.getByTestId("recorded-sha")).toHaveText(sha);
});

test("the issued report verifies offline and its citations are followed with the network off", async ({ browser, request }) => {
  const [issued] = await history(request, "examiner_report_issued");
  const dir = join(work, "open");
  const ok = run("ryuzaki_api.report_verify", [zipPath, "--expect-package-sha256", issued!.package_sha256!, "--extract", dir]);
  expect(ok.code, ok.out).toBe(0);
  const v = JSON.parse(ok.out) as { ok: boolean; citations: { status: string; reason?: string }[] };
  expect(v.citations.map((c) => c.status)).toEqual(["unavailable", "replayed", "replayed", "replayed", "replayed", "replayed"]);
  expect(v.citations[0]!.reason).toBe("original_not_included"); // the chat: reference only
  // The embedded package replays the same citations with the RP09 verifier.
  const replay = run("ryuzaki_api.exhibit_verify", [join(dir, "exhibit"), "--citations", join(dir, "citations.json")]);
  expect((JSON.parse(replay.out) as { citations: { status: string }[] }).citations.filter((c) => c.status === "replayed")).toHaveLength(5);
  // No message text in any file; the consented note is present.
  const report = readFileSync(join(dir, "report.json"), "utf8");
  const html = readFileSync(join(dir, "report.html"), "utf8");
  for (const t of CHAT_TEXT) {
    expect(report).not.toContain(t);
    expect(html).not.toContain(t);
  }
  expect(html).toContain(NOTE);

  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  await ctx.setOffline(true);
  const requests: string[] = [];
  ctx.on("request", (r) => requests.push(r.url()));
  const p = await ctx.newPage();
  await p.goto(`file://${join(dir, "report.html")}`);
  await expect(p.getByRole("heading", { level: 1 })).toContainText("Examiner report");
  await expect(p.locator("main")).toContainText(S2);
  await expect(p.getByRole("table", { name: "Citations of finding 1" }).locator("tbody tr")).toHaveCount(3);
  await expect(p.locator("script")).toHaveCount(0);
  await expect(p.locator("figure img")).toHaveCount(2); // the photo's original and its preview
  if (GALLERY) await p.screenshot({ path: join(GALLERY, "FF12-offline-report.png") });
  // Follow a citation of finding 2 into the exhibit viewer, then open its original.
  await p.getByRole("table", { name: "Citations of finding 2" }).getByRole("link", { name: "package item" }).nth(2).click();
  await expect(p).toHaveURL(/exhibit\/viewer\.html#item-\d+$/);
  await expect(p.getByRole("heading", { name: "Exhibit package", level: 1 })).toBeVisible();
  const anchor = new URL(p.url()).hash.slice(1);
  await expect(p.locator(`#${anchor}`)).toContainText(ids.pdf!);
  if (GALLERY) await p.screenshot({ path: join(GALLERY, "FF12-offline-viewer.png") });
  expect(requests.filter((u) => !u.startsWith("file://") && !u.startsWith("data:"))).toEqual([]);
  await ctx.close();

  // A changed file in the extracted report fails and is named.
  writeFileSync(join(dir, "report.html"), html + "<!-- changed -->");
  const bad = run("ryuzaki_api.report_verify", [dir]);
  expect(bad.code).toBe(1);
  expect(bad.out).toContain("report.html");
});

test("reopen after reload gives the exact retained version; expired refs are explicit", async ({ page, request }) => {
  const [issued] = await history(request, "examiner_report_issued");
  await page.goto(`/case/${caseId}#reports?ir=${issued!.report_id}`);
  await expect(page.getByTestId("report-integrity")).toContainText("Verified", { timeout: 30_000 });
  await expect(page.getByTestId("retained-report")).toContainText(S1);
  const reopened = page.getByTestId("reopened-report");
  const [file] = await Promise.all([page.waitForEvent("download"), reopened.getByRole("button", { name: "Download retained ZIP" }).click()]);
  const again = join(work, "again.zip");
  await file.saveAs(again);
  expect(readFileSync(again).equals(readFileSync(zipPath))).toBe(true);
  await expect(reopened.getByRole("status")).toContainText("is the one recorded at issue");
  expect((await history(request, "examiner_report_downloaded")).length).toBeGreaterThanOrEqual(2);

  // The clip is deleted from the case after the report was issued.
  expect((await request.delete(`${LIVE_API}/v1/cases/${caseId}/files/${ids.clip}`)).status()).toBeLessThan(300);
  await page.reload();
  await expect(page.getByTestId("citations-now")).toContainText("1 of 6 no longer resolve", { timeout: 30_000 });
  await expect(page.getByRole("table", { name: "Citations that expired since the report was issued" })).toContainText(ids.clip!);
  await expect(page.getByTestId("retained-report")).toContainText("Now: The cited exhibit is no longer in the case.");
  await expect(page.getByTestId("report-integrity")).toContainText("Verified");
  await shot(page, "reopened-expired");

  // A new report: the unresolved citation blocks issuing until the examiner lists it.
  await page.getByRole("button", { name: "Back to the draft" }).click();
  await expect(page.getByTestId("report-preview")).toBeVisible();
  const issue = page.getByRole("button", { name: "Issue report" });
  await expect(page.getByRole("alert").filter({ hasText: "no longer resolves" })).toBeVisible({ timeout: 30_000 });
  await expect(issue).toBeDisabled();
  await page.getByRole("checkbox", { name: "List the unresolved citations in the report" }).check();
  await Promise.all([page.waitForEvent("download"), issue.click()]);
  await expect(page.getByTestId("issued-reports").locator("tbody tr")).toHaveCount(2);
  await expect(page.getByTestId("issued-reports").locator("tbody tr").first()).toContainText("1 unresolved at issue");
  await expect(page.getByTestId("retained-report")).toContainText("1 citation did not resolve at issue");
});
